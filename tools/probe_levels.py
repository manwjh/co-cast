#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""看一眼舞台页里真实的电平口径（环境声 vs 上行），用 CDP 直读页面变量。

波形条改读 `ambientLevels` 之后，光看服务端 /__health 是证明不了的：
那边只有"传上去的电平"。这里读的是页面里的两个数组，能直接看出
它们是不是真的不同 —— 相同就说明我接错了信号源。
"""
import asyncio
import json

PORT = 9791


async def main():
    import aiohttp
    s = aiohttp.ClientSession()
    try:
        page = None
        for _ in range(10):
            try:
                t = await (await s.get("http://127.0.0.1:%d/json" % PORT)).json()
                cand = [x for x in t
                        if x.get("type") == "page" and "8765" in (x.get("url") or "")]
                if cand:
                    page = cand[0]
                    break
            except Exception:
                pass
            await asyncio.sleep(0.5)
        if page is None:
            print("没找到舞台页（Chrome 调试端口 %d）" % PORT)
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

        has = await ev("!!(window.voice && voice.ambientLevels)")
        print("页面有 ambientLevels：", has)
        if not has:
            await ws.close()
            return 1

        for _ in range(3):
            a = await ev("voice.ambientLevels()")
            u = await ev("voice.upLevels()")
            amb = await ev("voice.ambient")
            up = await ev("voice.uplink")
            pa = max(a or [0]); pu = max(u or [0])
            print("环境声峰值 %-8.4f 上行峰值 %-8.4f  ambient=%-8.4f uplink=%s  比值 %.2f"
                  % (pa, pu, (amb or 0), up, (pu / pa) if pa > 0.0005 else 0))
            await asyncio.sleep(1.5)
        await ws.close()
        return 0
    finally:
        await s.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
