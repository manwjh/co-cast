#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v5 `reply_mode=none` 回归：服务端只回 ASR 定稿、不发任何事件。

客户端必须保持聆听：
  · 不能 emit turn start（那会开一个假回合）
  · 3 秒后不能出现 ai_done{timeout}
  · 日志里不能有「这一轮卡住」

  python3 tests/test_none_silent.py
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.e2e.support import free_port, wait_port  # noqa: E402

OK, BAD = [], []


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


def post(path, body, port):
    r = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (port, path), method="POST",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except Exception as e:
        return 0, {"why": str(e)[:50]}


def stop_proc(proc):
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


async def main():
    import aiohttp

    mock_port, srv_port = free_port(), free_port()
    while srv_port == mock_port:
        srv_port = free_port()

    mock_env = dict(os.environ)
    mock_env["MOCK_NONE"] = "1"
    mock = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(mock_port)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=str(ROOT), env=mock_env)
    if not wait_port(mock_port, proc=mock):
        bad("模拟引擎起来了")
        stop_proc(mock)
        return 1
    ok("模拟引擎起来了（none 模式）", ":%d" % mock_port)

    sandbox = tempfile.mkdtemp(prefix="none-")
    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
        "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
        "LIVE_STAGE_PORT": str(srv_port),
        "VOICE_ENGINE": "xknot://ws://127.0.0.1:%d/v1/tools/rtc" % mock_port,
        "LIVE_ECHO": "0",
        "VAD_BACKEND": "energy",
        # 把假卡死加速：none 决策若被误判成回合，3 秒就会报「没有出声」。
        "LIVE_TURN_TIMEOUT": "3",
        "LIVE_DECISION_GRACE": "0.8",
    })
    logf = open(os.path.join(sandbox, "srv.out"), "w")
    srv = subprocess.Popen([sys.executable, "server.py"], env=env,
                           stdout=logf, stderr=subprocess.STDOUT, cwd=str(ROOT))
    try:
        if not wait_port(srv_port, proc=srv):
            bad("语音服务起来了")
            return 1
        ok("语音服务起来了", ":%d" % srv_port)

        subprocess.run([sys.executable, "live.py", "start", "none 回归", "静默决策"],
                       env=env, capture_output=True, cwd=str(ROOT))
        st, d = post("/__phase", {"phase": "live"}, srv_port)
        (ok if st == 200 and d.get("ok") else bad)("切到 live", str(d)[:60])

        turns, timeouts, done = [], [], asyncio.Event()
        states = []
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect("http://127.0.0.1:%d/ws?role=stage" % srv_port) as ws:
                async def drain():
                    async for msg in ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            continue
                        m = json.loads(msg.data)
                        if m.get("type") == "turn" and m.get("state") == "start":
                            turns.append(1)
                        elif m.get("type") == "ai_done" and m.get("timeout"):
                            timeouts.append(1)
                            done.set()

                async def sample():
                    while True:
                        try:
                            async with s.get(
                                    "http://127.0.0.1:%d/__health" % srv_port,
                                    timeout=aiohttp.ClientTimeout(total=2)) as r:
                                h = await r.json(content_type=None)
                            u = h.get("uplink") or {}
                            states.append((u.get("turn_state"), bool(u.get("busy"))))
                        except Exception:
                            pass
                        await asyncio.sleep(0.05)

                task = asyncio.create_task(drain())
                sampler = asyncio.create_task(sample())
                await asyncio.sleep(1.0)

                # 1.2s 说话 + 1.6s 静音（和 e2e 一样，让本地 VAD 端点触发 finish_audio）
                import numpy as np
                hot = (np.sin(np.arange(640) * 0.35) * 12000).astype(np.int16).tobytes()
                quiet = np.zeros(640, dtype=np.int16).tobytes()
                for _ in range(60):
                    await ws.send_bytes(hot)
                    await asyncio.sleep(0.02)
                for _ in range(80):
                    await ws.send_bytes(quiet)
                    await asyncio.sleep(0.02)

                try:
                    await asyncio.wait_for(done.wait(), 5.0)
                except asyncio.TimeoutError:
                    pass
                sampler.cancel()
                task.cancel()

        ok("没有开假回合") if not turns else bad("没有开假回合", "%d 次" % len(turns))
        ok("没有超时收尾") if not timeouts else bad("没有超时收尾", "%d 次" % len(timeouts))

        log = Path(sandbox) / "agentic-rtc.log"
        text = log.read_text("utf-8", errors="replace") if log.exists() else ""
        ok("日志确认走了 none 宽限") if "服务端未应答（none/空转）" in text \
            else bad("日志确认走了 none 宽限", "没有对应日志")
        ok("没有「这一轮卡住」") if "这一轮卡住" not in text \
            else bad("没有「这一轮卡住」")
        (ok if any(st == "waiting" for st, _ in states)
         else bad)("none 宽限期间等待态可观察", str(states[-4:]))
        last = states[-1] if states else (None, None)
        (ok if last == ("listening", False) else bad)(
            "none 宽限结束后回到聆听", str(last))
    finally:
        for p in (srv, mock):
            stop_proc(p)
        logf.close()
        shutil.rmtree(sandbox, ignore_errors=True)

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
