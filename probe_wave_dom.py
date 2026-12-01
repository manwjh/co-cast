#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""量一下波形条的 DOM 成本：宽多少、几根、每帧写多少次样式。

背景：renderFrom 每帧对每根条各写一次 height 和 opacity。
900px 宽的舞台上这是 75 根 → 每帧 150 次样式写。这些属性会触发布局，
和 refresh rate 是乘法关系，所以刷新率不能孤立地谈。
"""
import asyncio
import json
import shutil
import subprocess
import tempfile

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = 9793


async def main():
    import aiohttp
    tmp = tempfile.mkdtemp()
    proc = subprocess.Popen(
        [CHROME, "--headless=new", "--no-sandbox", "--disable-gpu",
         "--hide-scrollbars", "--use-fake-ui-for-media-stream",
         "--use-fake-device-for-media-stream",
         "--user-data-dir=" + tmp, "--window-size=1080,1920",
         "--remote-debugging-port=%d" % PORT, "http://localhost:8765/?debug"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    s = aiohttp.ClientSession()
    try:
        page = None
        for _ in range(20):
            await asyncio.sleep(0.6)
            try:
                t = await (await s.get("http://127.0.0.1:%d/json" % PORT)).json()
                cand = [x for x in t if x.get("type") == "page" and "8765" in (x.get("url") or "")]
                if cand:
                    page = cand[0]
                    break
            except Exception:
                pass
        if page is None:
            print("连不上页面")
            return 1
        ws = await s.ws_connect(page["webSocketDebuggerUrl"], max_msg_size=2 ** 24)
        n = [0]

        async def ev(expr):
            n[0] += 1
            await ws.send_json({"id": n[0], "method": "Runtime.evaluate",
                                "params": {"expression": expr, "returnByValue": True,
                                           "awaitPromise": True}})
            while True:
                m = await ws.receive_json()
                if m.get("id") == n[0]:
                    r = m.get("result", {})
                    if "exceptionDetails" in r:
                        return {"__err": str(r["exceptionDetails"].get("text"))}
                    return r.get("result", {}).get("value")

        await asyncio.sleep(2.5)
        info = await ev("""(()=>{
          const w = document.getElementById('wave');
          const bars = w.querySelectorAll('.bar');
          // 一帧的成本：照 renderFrom 的做法把每根条的 height/opacity 都写一遍
          const t0 = performance.now();
          for (let k = 0; k < 60; k++) {
            const amp = 0.2 + 0.5*(k%7)/7;
            for (const b of bars) {
              b.style.height = Math.max(2, Math.round(amp * 40)) + 'px';
              b.style.opacity = 0.6;
            }
            w.getBoundingClientRect();     // 强制同步布局，模拟真实代价
          }
          const per = (performance.now() - t0) / 60;
          return {width: w.clientWidth, bars: bars.length,
                  msPerFrame: Math.round(per*100)/100,
                  writesPerFrame: bars.length*2,
                  stylesPerSec30: Math.round(bars.length*2*30),
                  heightPx: w.clientHeight};
        })()""")
        print(json.dumps(info, ensure_ascii=False, indent=2))
        await ws.close()
        return 0
    finally:
        await s.close()
        proc.terminate()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
