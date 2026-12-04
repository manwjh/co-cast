#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回归：收到 finish(code=replaced) 后绝不能自动重连（/rtc v5 §9.7）。

同一个 conversation_id 只允许一条活连接。另一条连接（双开/旧连接没死透）
接管时，本连接收 finish{code:"replaced"} 并以 4001 关闭。这时候如果还按
常开流 supervisor 的习惯重连，两个实例就会永远互相顶 —— 所以必须停。

  python3 tests/test_replaced.py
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
MOCK_PORT = 8869
SRV_PORT = 8868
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
    mock_env["MOCK_REPLACED_AFTER_MS"] = "1500"
    mock = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(MOCK_PORT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=str(ROOT), env=mock_env)
    if not wait_port(MOCK_PORT):
        bad("模拟引擎起来了")
        mock.terminate()
        return 1
    ok("模拟引擎起来了（会发 replaced）", ":%d" % MOCK_PORT)

    sandbox = tempfile.mkdtemp(prefix="replaced-")
    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
        "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
        "LIVE_STAGE_PORT": str(SRV_PORT),
        "VOICE_ENGINE": "xknot://ws://127.0.0.1:%d/v1/tools/rtc" % MOCK_PORT,
        "LIVE_ECHO": "0",
        "VAD_BACKEND": "energy",
        "LIVE_HANDOFF": "0",
    })
    logf = open(os.path.join(sandbox, "srv.out"), "w")
    srv = subprocess.Popen([sys.executable, "server.py"], env=env,
                           stdout=logf, stderr=subprocess.STDOUT, cwd=str(ROOT))
    try:
        if not wait_port(SRV_PORT):
            bad("语音服务起来了")
            return 1
        ok("语音服务起来了", ":%d" % SRV_PORT)

        subprocess.run([sys.executable, "live.py", "start", "接管回归", "replaced"],
                       env=env, capture_output=True, cwd=str(ROOT))
        st, d = post("/__phase", {"phase": "live"})
        (ok if st == 200 and d.get("ok") else bad)("切到 live", str(d)[:60])

        async with aiohttp.ClientSession() as s:
            async with s.ws_connect("http://127.0.0.1:%d/ws?role=stage" % SRV_PORT) as ws:
                await asyncio.sleep(6)       # 1.5s 被接管 + 留足重连窗口
                hs = get_json("http://127.0.0.1:%d/__handshakes" % MOCK_PORT)
                n = len(hs.get("handshakes") or [])
                (ok if n == 1 else bad)("被接管后没有再连", "%d 次握手" % n)

                health = get_json("http://127.0.0.1:%d/__health" % SRV_PORT)
                (ok if not health.get("stream") else bad)(
                    "常开流已停（不是半死重连）", str(health.get("stream")))

        txt = (Path(sandbox) / "agentic-rtc.log").read_text("utf-8", errors="replace")
        (ok if "停止自动重连" in txt else bad)(
            "日志说明是 replaced 停止", "没有「停止自动重连」")
        (ok if "本页停止重连" in txt else bad)(
            "supervisor 停下来了", "没有「本页停止重连」")
        (ok if "常开流重连" not in txt else bad)(
            "没有走「常开流重连」", "仍出现重连日志")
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
