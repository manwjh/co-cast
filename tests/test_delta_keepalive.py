#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长内容走 stream 后的看门狗回归：出字（llm.delta）必须算「还活着」。

服务端把数数/列举/长解释降级到 stream 后，TTS 要等整句生成完才出声。
若客户端只看「有没有音频」，生成 20s 以上的长句会被误判成死回合，
正好复现升级前「数数静默超时」的体感。这里用替身把 delta 拉开：

  · LIVE_TURN_TIMEOUT=3s
  · 3 个 delta，间隔 1.5s（最后一个在 3s，音频在 4.5s）
  · 旧逻辑在 4s 的巡检点看不到音频 → 收轮；新逻辑从最后一个 delta 起算 → 放过

  python3 tests/test_delta_keepalive.py
"""

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MOCK_PORT = 8939
SRV_PORT = 8938
OK, BAD = [], []


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


def wait_port(port, timeout=12):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.3):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def post(path, body, port=SRV_PORT):
    r = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (port, path), method="POST",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except Exception as e:
        return 0, {"why": str(e)[:50]}


async def main():
    import aiohttp

    mock_env = dict(os.environ)
    mock_env["MOCK_DELTA_SPREAD_MS"] = "1500"
    mock = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(MOCK_PORT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=str(ROOT), env=mock_env)
    if not wait_port(MOCK_PORT):
        bad("模拟引擎起来了")
        mock.terminate()
        return 1
    ok("模拟引擎起来了（delta 间隔 1.5s）", ":%d" % MOCK_PORT)

    sandbox = tempfile.mkdtemp(prefix="delta-keep-")
    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
        "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
        "LIVE_STAGE_PORT": str(SRV_PORT),
        "VOICE_ENGINE": "xknot://ws://127.0.0.1:%d/v1/tools/rtc" % MOCK_PORT,
        "LIVE_ECHO": "0",
        "VAD_BACKEND": "energy",
        "LIVE_TURN_TIMEOUT": "3",
        "LIVE_DECISION_GRACE": "1.0",
    })
    logf = open(os.path.join(sandbox, "srv.out"), "w")
    srv = subprocess.Popen([sys.executable, "server.py"], env=env,
                           stdout=logf, stderr=subprocess.STDOUT, cwd=str(ROOT))
    try:
        if not wait_port(SRV_PORT):
            bad("语音服务起来了")
            return 1
        ok("语音服务起来了", ":%d" % SRV_PORT)

        subprocess.run([sys.executable, "live.py", "start", "delta 续命", "看门狗"],
                       env=env, capture_output=True, cwd=str(ROOT))
        st, d = post("/__phase", {"phase": "live"})
        (ok if st == 200 and d.get("ok") else bad)("切到 live", str(d)[:60])

        turns, timeouts, texts, done = [], [], [], asyncio.Event()
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect("http://127.0.0.1:%d/ws?role=stage" % SRV_PORT) as ws:
                async def drain():
                    async for msg in ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            continue
                        m = json.loads(msg.data)
                        if m.get("type") == "turn" and m.get("state") == "start":
                            turns.append(1)
                        elif m.get("type") == "ai_text":
                            texts.append(m.get("text") or "")
                        elif m.get("type") == "ai_done":
                            if m.get("timeout"):
                                timeouts.append(1)
                            done.set()

                task = asyncio.create_task(drain())
                await asyncio.sleep(1.0)

                # 1.2s 说话 + 1.6s 静音，让本地 VAD 端点触发 finish_audio。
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
                    await asyncio.wait_for(done.wait(), 10.0)
                except asyncio.TimeoutError:
                    pass
                task.cancel()

        (ok if turns else bad)("服务端开了回合")
        (ok if "".join(texts) else bad)("收到了正文增量")
        ok("没有超时收尾") if not timeouts else bad("没有超时收尾", "%d 次" % len(timeouts))

        log = Path(sandbox) / "agentic-rtc.log"
        text = log.read_text("utf-8", errors="replace") if log.exists() else ""
        ok("没有「这一轮卡住」") if "这一轮卡住" not in text \
            else bad("没有「这一轮卡住」", "看门狗把出字误判成死回合")
    finally:
        for p in (srv, mock):
            p.terminate()
        time.sleep(0.4)
        shutil.rmtree(sandbox, ignore_errors=True)

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
