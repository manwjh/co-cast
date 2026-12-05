#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回归：直播中「让半拍说一句」走 session.inject，不另开引擎会话。

  python3 tests/test_nudge_live.py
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
MOCK_PORT = 8859
SRV_PORT = 8858
OK, BAD = [], []


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


def wait_port(port, timeout=15):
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
        return 0, {"why": str(e)[:60]}


def handshakes():
    import urllib.request
    with urllib.request.urlopen(
            "http://127.0.0.1:%d/__handshakes" % MOCK_PORT, timeout=3) as r:
        return json.loads(r.read().decode()).get("handshakes") or []


async def main():
    import aiohttp

    mock = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(MOCK_PORT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(ROOT))
    if not wait_port(MOCK_PORT):
        bad("模拟引擎起来了")
        mock.terminate()
        return 1
    ok("模拟引擎起来了", ":%d" % MOCK_PORT)

    sandbox = tempfile.mkdtemp(prefix="nudge-")
    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
        "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
        "LIVE_STAGE_PORT": str(SRV_PORT),
        "VOICE_ENGINE": "xknot://ws://127.0.0.1:%d/v1/tools/rtc" % MOCK_PORT,
        "LIVE_ECHO": "0",
        "VAD_BACKEND": "energy",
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

        subprocess.run([sys.executable, "live.py", "start", "主动发言回归", "手动递话"],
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
                # 等常开流 ready（会话没就绪时 nudge 会主动拒绝，不能制造第二条会话）
                import urllib.request
                ready = False
                for _ in range(40):
                    try:
                        with urllib.request.urlopen(
                                "http://127.0.0.1:%d/__health" % SRV_PORT, timeout=3) as r:
                            h = json.loads(r.read().decode())
                        if h.get("stream"):
                            ready = True
                            break
                    except Exception:
                        pass
                    await asyncio.sleep(0.25)
                (ok if ready else bad)("常开流已就绪", "")
                before = len(handshakes())

                st, d = post("/__nudge", {})
                (ok if st == 200 and d.get("ok") else bad)("直播中 nudge 被接受", str(d)[:60])

                try:
                    await asyncio.wait_for(done.wait(), 15)
                except asyncio.TimeoutError:
                    pass
                task.cancel()

                after = len(handshakes())
                (ok if after == before else bad)(
                    "没有另开引擎会话", "before=%d after=%d" % (before, after))

        joined = "".join(text)
        (ok if "替身回答" in joined else bad)(
            "注入后收到了回答", repr(joined[:50]))
        (ok if audio[0] > 0 else bad)("注入后收到了音频", "%d 字节" % audio[0])

        log = Path(sandbox) / "agentic-rtc.log"
        txt = log.read_text("utf-8", errors="replace") if log.exists() else ""
        (ok if "主动发言：已注入当前会话" in txt else bad)(
            "日志确认走了 session.inject", "")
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
