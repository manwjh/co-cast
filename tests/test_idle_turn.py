#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回归：长回合期间不能「主动续期」把回答掐掉。

2026-12-04 11:03:28 现场：A 股那轮委托 22.5s 才回传，引擎又开始生成，
回答刚出声，客户端就按「50s 没听到人声」重连了 —— 回答丢了，王哥只好
再问一遍。根因是续期只看 last_voice，而回答/委托期间麦克风是闭着的，
人声时刻永远不动。

这里把 LIVK_IDLE_REFRESH（笔误见下）压到 2s、让 mock 在
response.created 之后空等 6s，模拟「长回合里没有任何事件」：
  · 旧逻辑：2s 后主动续期 → 回答丢失
  · 新逻辑：回合没结束不续期 → 文字和音频都能收到

  python3 tests/test_idle_turn.py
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
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MOCK_PORT = 8819
SRV_PORT = 8818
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
    import urllib.request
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
    mock_env["MOCK_REPLY_DELAY_MS"] = "6000"   # 回合内 6s 没有任何事件
    mock = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(MOCK_PORT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=str(ROOT), env=mock_env)
    if not wait_port(MOCK_PORT):
        bad("模拟引擎起来了")
        mock.terminate()
        return 1
    ok("模拟引擎起来了（慢回答 6s）", ":%d" % MOCK_PORT)

    sandbox = tempfile.mkdtemp(prefix="idle-")
    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
        "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
        "LIVE_STAGE_PORT": str(SRV_PORT),
        "VOICE_ENGINE": "xknot://ws://127.0.0.1:%d/v1/tools/rtc" % MOCK_PORT,
        "LIVE_ECHO": "0",
        "VAD_BACKEND": "energy",
        "LIVE_HANDOFF": "0",
        # 续期窗口压到 2s：老代码会在回答出来之前就重连。
        "LIVE_IDLE_REFRESH": "2",
        "LIVE_TURN_TIMEOUT": "20",
    })
    logf = open(os.path.join(sandbox, "srv.out"), "w")
    srv = subprocess.Popen([sys.executable, "server.py"], env=env,
                           stdout=logf, stderr=subprocess.STDOUT, cwd=str(ROOT))
    try:
        if not wait_port(SRV_PORT):
            bad("语音服务起来了")
            return 1
        ok("语音服务起来了", ":%d" % SRV_PORT)

        subprocess.run([sys.executable, "live.py", "start", "续期回归", "长回合"],
                       env=env, capture_output=True, cwd=str(ROOT))
        st, d = post("/__phase", {"phase": "live"})
        (ok if st == 200 and d.get("ok") else bad)("切到 live", str(d)[:60])

        text, audio, done = [], [0], asyncio.Event()
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect("http://127.0.0.1:%d/ws?role=stage" % SRV_PORT) as ws:
                async def drain():
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.BINARY:
                            audio[0] += len(msg.data)
                        elif msg.type == aiohttp.WSMsgType.TEXT:
                            m = json.loads(msg.data)
                            if m.get("type") == "ai_text":
                                text.append(m.get("text") or "")
                            elif m.get("type") == "ai_done":
                                done.set()

                task = asyncio.create_task(drain())
                await asyncio.sleep(0.8)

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
                    await asyncio.wait_for(done.wait(), 25)
                except asyncio.TimeoutError:
                    pass
                task.cancel()

        joined = "".join(text)
        (ok if "这是替身回答" in joined else bad)(
            "慢回合仍然收到了完整回答", repr(joined[:50]))
        (ok if audio[0] > 0 else bad)("慢回合仍然收到了音频", "%d 字节" % audio[0])

        log = Path(sandbox) / "agentic-rtc.log"
        txt = log.read_text("utf-8", errors="replace") if log.exists() else ""
        # 只允许在回合开始之前续期；回合开始后不许再续期。
        idx = txt.find("转写已交服务端")
        after = txt[idx:] if idx >= 0 else ""
        (ok if "主动续期" not in after else bad)(
            "回合期间没有主动续期", "回合后仍出现续期日志" if "主动续期" in after else "")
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
