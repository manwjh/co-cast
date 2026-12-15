#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""前端长场次：舞台页开 40 回合后，JS 堆与 DOM 有没有一路涨。

  python3 tools/ui_longrun.py 40

沙盒端口 + 临时目录，不碰 8765。驱动连接先接管 leader，页面以跟随者身份
接收广播事件（转录会累积），正好检验「页面越跑越重」这个常见问题。
"""

from __future__ import annotations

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

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
MOCK, SRV, CDP = 8798, 8797, 9794


def wait_port(port, timeout=15):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            socket.create_connection(("127.0.0.1", port), 0.3).close()
            return True
        except OSError:
            time.sleep(0.2)
    return False


async def cdp_connect(session):
    for _ in range(30):
        try:
            tabs = await (await session.get("http://127.0.0.1:%d/json" % CDP)).json()
            page = [t for t in tabs if t.get("type") == "page" and str(SRV) in (t.get("url") or "")]
            if page:
                return await session.ws_connect(page[0]["webSocketDebuggerUrl"],
                                                max_msg_size=2 ** 24)
        except Exception:
            pass
        await asyncio.sleep(0.5)
    raise RuntimeError("找不到页面目标")


async def main(n: int) -> int:
    import aiohttp
    sandbox = Path(tempfile.mkdtemp(prefix="ui-longrun-"))
    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": str(sandbox / "state.json"),
        "LIVE_SESSIONS_DIR": str(sandbox / "sessions"),
        "LIVE_STAGE_PORT": str(SRV),
        "LIVE_ECHO": "0", "VAD_BACKEND": "energy",
        "VOICE_ENGINE": "xknot://ws://127.0.0.1:%d/v1/tools/rtc?token=x" % MOCK,
    })
    mock = subprocess.Popen([sys.executable, "-m", "agentic_rtc.mock_server", str(MOCK)],
                            cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    srv = subprocess.Popen([sys.executable, "server.py"], env=env, cwd=str(ROOT),
                           stdout=open(sandbox / "srv.log", "w"), stderr=subprocess.STDOUT)
    chrome = None
    try:
        if not (wait_port(MOCK) and wait_port(SRV)):
            print("✗ 服务没起来")
            return 2
        subprocess.run([sys.executable, "live.py", "start", "长场次", "前端"],
                       env=env, cwd=str(ROOT), capture_output=True)
        import urllib.request
        req = urllib.request.Request("http://127.0.0.1:%d/__phase" % SRV,
                                     data=json.dumps({"phase": "live"}).encode(),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).read()

        async with aiohttp.ClientSession() as s:
            # 先接管 leader，页面随后以跟随者身份接收广播。
            ws = await s.ws_connect("http://127.0.0.1:%d/ws?role=stage&cid=driver" % SRV)
            await asyncio.sleep(0.5)

            prof = sandbox / "chrome-profile"
            chrome = subprocess.Popen(
                [CHROME, "--headless=new", "--no-sandbox", "--disable-gpu",
                 "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                 "--user-data-dir=%s" % prof, "--window-size=1080,1920",
                 "--remote-debugging-port=%d" % CDP,
                 "http://localhost:%d/?debug" % SRV],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            cws = await cdp_connect(s)
            mid = [0]

            async def call(method, params=None):
                mid[0] += 1
                await cws.send_json({"id": mid[0], "method": method,
                                     "params": params or {}})
                while True:
                    r = await cws.receive_json()
                    if r.get("id") == mid[0]:
                        return r

            async def ev(expr):
                r = await call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
                if r.get("error") or (r.get("result") or {}).get("exceptionDetails"):
                    raise RuntimeError("JS 求值失败：%s" % (r.get("error") or r["result"]["exceptionDetails"]))
                return (r.get("result") or {}).get("result", {}).get("value")

            await call("Performance.enable")

            async def metrics():
                r = await call("Performance.getMetrics")
                m = {x["name"]: x["value"] for x in r["result"]["metrics"]}
                nodes = await ev("document.getElementsByTagName('*').length")
                return {"nodes": nodes,
                        "heap_kb": round(m.get("JSHeapUsedSize", 0) / 1024.0)}

            await asyncio.sleep(2.0)
            samples = []
            hot = (np.sin(np.arange(640) * 0.35) * 12000).astype(np.int16).tobytes()
            quiet = np.zeros(640, dtype=np.int16).tobytes()
            for i in range(n):
                for _ in range(20):
                    await ws.send_bytes(hot)
                    await asyncio.sleep(0.02)
                for _ in range(30):
                    await ws.send_bytes(quiet)
                    await asyncio.sleep(0.02)
                await asyncio.sleep(0.8)
                if i in (4, 9, n // 2, n - 1):
                    samples.append((i + 1, await metrics()))
            first, last = samples[0][1], samples[-1][1]
            print("回合   DOM 节点   JS 堆")
            for i, m in samples:
                print("%4d   %8s   %7s KB" % (i, m.get("nodes"), m.get("heap_kb")))
            # 对话屏默认收起（v-if），改从页面可读的 /__transcript 统计累计文本。
            seen = await ev("fetch('/__transcript').then(r=>r.json()).then(d=>(d.lines||[]).reduce((n,l)=>n+(l.text||'').length,0))")
            print("场次累计文本（页面读取 /__transcript）：%s 字（0 说明事件没到，结论作废）" % seen)
            dn = (last.get("nodes") or 0) - (first.get("nodes") or 0)
            dh = (last.get("heap_kb") or 0) - (first.get("heap_kb") or 0)
            print("\n节点增长 %+d，堆增长 %+d KB（%d 回合）" % (dn, dh, n))
            ok = dn <= 80 and dh <= 8000 and (seen or 0) > 0
            print(("✓ 页面没有累积（节点/堆都在阈值内）" if ok else "✗ 页面在涨，需要查"))
            await asyncio.gather(cws.close(), ws.close())
            return 0 if ok else 1
    finally:
        for p in (chrome, srv, mock):
            if p is not None:
                p.terminate()
        await asyncio.sleep(0.4)
        shutil.rmtree(sandbox, ignore_errors=True)


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 40
    raise SystemExit(asyncio.run(main(n)))
