#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回归：建流卡住（服务器重启期连接被半接受、首帧迟迟不来）时，
supervisor 的建流看门狗必须强制重连并恢复，而不是永远卡死。

模拟方式：mock 首次连接的 session.created 延迟 4s；客户端把建流看门狗
调到 1s。第一次拨号在 1s 就被看门狗取消，第二次拨号秒回，流应恢复。

  python3 tests/test_reconnect_watchdog.py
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
MOCK_PORT = 8849
SRV_PORT = 8848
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


def get_json(url):
    with urllib.request.urlopen(url, timeout=3) as r:
        return json.loads(r.read().decode() or "{}")


def post(path, body):
    r = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (SRV_PORT, path), method="POST",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=20) as resp:
        return resp.status, json.loads(resp.read().decode() or "{}")


async def main():
    import aiohttp

    mock_env = dict(os.environ)
    mock_env["MOCK_FIRST_SESSION_DELAY_MS"] = "4000"
    mock = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(MOCK_PORT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=str(ROOT), env=mock_env)
    if not wait_port(MOCK_PORT):
        bad("模拟引擎起来了")
        mock.terminate()
        return 1
    ok("模拟引擎起来了（首帧延迟 4s）", ":%d" % MOCK_PORT)

    sandbox = tempfile.mkdtemp(prefix="watchdog-")
    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
        "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
        "LIVE_STAGE_PORT": str(SRV_PORT),
        "VOICE_ENGINE": "xknot://ws://127.0.0.1:%d/v1/tools/rtc" % MOCK_PORT,
        "LIVE_ECHO": "0",
        "VAD_BACKEND": "energy",
        "LIVE_RTC_SETUP_DEADLINE": "1",
    })
    logf = open(os.path.join(sandbox, "srv.out"), "w")
    srv = subprocess.Popen([sys.executable, "server.py"], env=env,
                           stdout=logf, stderr=subprocess.STDOUT, cwd=str(ROOT))
    try:
        if not wait_port(SRV_PORT):
            bad("语音服务起来了")
            return 1
        ok("语音服务起来了", ":%d" % SRV_PORT)

        subprocess.run([sys.executable, "live.py", "start", "看门狗回归", "watchdog"],
                       env=env, capture_output=True, cwd=str(ROOT))
        st, d = post("/__phase", {"phase": "live"})
        (ok if st == 200 and d.get("ok") else bad)("切到 live", str(d)[:60])

        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(
                    "http://127.0.0.1:%d/ws?role=stage" % SRV_PORT) as ws:
                # 1s 看门狗 → 0.6s 重连 → 第二次秒回；留足 10s 观察窗口。
                deadline = time.time() + 10
                stream = False
                while time.time() < deadline:
                    await asyncio.sleep(0.3)
                    h = get_json("http://127.0.0.1:%d/__health" % SRV_PORT)
                    if h.get("stream"):
                        stream = True
                        break
                (ok if stream else bad)("看门狗触发后流恢复", str(stream))

        hs = get_json("http://127.0.0.1:%d/__handshakes" % MOCK_PORT)
        n = len(hs.get("handshakes") or [])
        (ok if n >= 2 else bad)("至少重连了一次", "%d 次握手" % n)

        txt = (Path(sandbox) / "agentic-rtc.log").read_text("utf-8", errors="replace")
        (ok if "建流超时" in txt else bad)(
            "日志有看门狗记录", "没有「建流超时」")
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
