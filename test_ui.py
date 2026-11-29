#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
页面自测（真的开一个浏览器，看它渲染出什么）。

为什么需要它：函数被删掉时，代码不报错、页面自己变空 ——
接口测试查不出来，只有真渲染才看得见。

  python3 test_ui.py
"""
import asyncio, json, shutil, subprocess, tempfile

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = 9791
OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


_SESS = None


async def cdp():
    """返回 (ws, call, ev)。**Session 必须活着**，否则一返回连接就断。"""
    import aiohttp
    global _SESS
    if _SESS is None:
        _SESS = aiohttp.ClientSession()
    s = _SESS
    if True:
        page = None
        for _ in range(20):
            try:
                t = await (await s.get("http://127.0.0.1:%d/json" % PORT)).json()
                cand = [x for x in t if x.get("type") == "page" and "8765" in (x.get("url") or "")]
                if cand:
                    page = cand[0]
                    break
            except Exception:
                pass
            await asyncio.sleep(0.5)
        if page is None:
            raise RuntimeError("找不到页面目标")
        ws = await s.ws_connect(page["webSocketDebuggerUrl"], max_msg_size=2 ** 24)
        n = [0]

        async def call(method, params=None):
            n[0] += 1
            mid = n[0]
            await ws.send_json({"id": mid, "method": method, "params": params or {}})
            while True:
                r = await ws.receive_json()
                if r.get("id") == mid:
                    return r

        async def ev(expr):
            r = await call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
            res = r["result"]
            if res.get("exceptionDetails"):
                return "EXC " + str(res["exceptionDetails"])[:120]
            return res["result"].get("value")

        return ws, call, ev


async def main():
    tmp = tempfile.mkdtemp()
    proc = subprocess.Popen(
        [CHROME, "--headless=new", "--no-sandbox", "--disable-gpu",
         "--hide-scrollbars", "--use-fake-ui-for-media-stream",
         "--use-fake-device-for-media-stream",
         "--user-data-dir=" + tmp, "--window-size=1080,1920",
         "--remote-debugging-port=%d" % PORT, "http://localhost:8765/"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        # 页面可能还在导航，CDP 目标会换。重试几次直到连上并活下来。
        ws = call = ev = None
        for attempt in range(4):
            await asyncio.sleep(2.5)
            try:
                ws, call, ev = await cdp()
                if await ev("typeof document.body !== 'undefined'") is True:
                    break
            except Exception:
                ws = call = ev = None
        if ws is None:
            case("连上浏览器", False)
            raise SystemExit(1)
        case("连上浏览器", True)

        phase = await ev("document.body.dataset.phase")
        case("阶段有值", phase in ("prep", "live", "pause", "end"), str(phase))
        case("准备页可见", await ev("!document.getElementById('prep').hidden") is True or phase != "prep")

        # 跟接口对账：接口有什么，页面就该显示什么。
        # 比对 DOM 与 API 一致，而不是"非空就通过"（后者会误报未设副标题的场次）
        import urllib.request
        api = json.loads(urllib.request.urlopen(
            "http://localhost:8765/__prep", timeout=5).read())

        title = await ev("document.getElementById('prepTitle').textContent")
        # 没有场次时标题本来就为空 —— 比对 DOM 与接口，而不是"非空就通过"
        case("标题和接口一致", (title or "").strip() == (api.get("title") or "").strip(),
             repr(title))
        sub = await ev("document.getElementById('prepSub').textContent")
        case("副标题和接口一致", (sub or "").strip() == (api.get("subtitle") or "").strip(),
             repr(sub))
        tax = await ev("document.getElementById('prepTax').textContent")
        want = (api.get("category") or "") + "".join(api.get("topics") or [])
        case("分类/话题和接口一致", (tax or "").replace(" ", "") == want.replace(" ", ""),
             repr(tax))
        case("主播行在", await ev("!!document.querySelector('.ph-hosts')") is True)

        # 控制台有没有报错
        r = await call("Runtime.evaluate", {"expression": "window.__err||''", "returnByValue": True})
        case("页面无异常", not (r["result"]["result"].get("value") or "").startswith("EXC"))
        await ws.close()
        if _SESS is not None:
            await _SESS.close()
    finally:
        proc.terminate()
        shutil.rmtree(tmp, ignore_errors=True)

    print("-" * 54)
    print("%d/%d 通过" % (sum(OK), len(OK)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
