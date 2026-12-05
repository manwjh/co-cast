#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
页面自测（真的开一个浏览器，看它渲染出什么）。

为什么需要它：函数被删掉时，代码不报错、页面自己变空 ——
接口测试查不出来，只有真渲染才看得见。

  python3 test_ui.py
"""
import asyncio, json, os, shutil, subprocess, tempfile

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = int(os.environ.get("LIVE_UI_CDP_PORT", "9791"))
STAGE_PORT = int(os.environ.get("LIVE_STAGE_PORT", "8765"))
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
    page = None
    for _ in range(20):
        try:
            t = await (await s.get("http://127.0.0.1:%d/json" % PORT)).json()
            cand = [x for x in t if x.get("type") == "page" and str(STAGE_PORT) in (x.get("url") or "")]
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
         "--remote-debugging-port=%d" % PORT, "http://localhost:%d/?debug" % STAGE_PORT],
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
        case("准备页可见", await ev("!document.querySelector('.prep').hidden") is True or phase != "prep")

        # 跟接口对账：接口有什么，页面就该显示什么。
        # 比对 DOM 与 API 一致，而不是"非空就通过"（后者会误报未设副标题的场次）
        import urllib.request
        api = json.loads(urllib.request.urlopen(
            "http://localhost:%d/__prep" % STAGE_PORT, timeout=5).read())

        title = await ev("document.querySelector('.ph-title').textContent")
        # 没有场次时标题本来就为空 —— 比对 DOM 与接口，而不是"非空就通过"
        case("标题和接口一致", (title or "").strip() == (api.get("title") or "").strip(),
             repr(title))
        sub = await ev("document.querySelector('.ph-sub').textContent")
        case("副标题和接口一致", (sub or "").strip() == (api.get("subtitle") or "").strip(),
             repr(sub))
        tax = await ev("document.querySelector('.ph-tax').textContent")
        want = (api.get("category") or "") + "".join(api.get("topics") or [])
        case("分类/话题和接口一致", (tax or "").replace(" ", "") == want.replace(" ", ""),
             repr(tax))
        case("主播行在", await ev("!!document.querySelector('.ph-hosts')") is True)

        # 波形条读的是环境声，不是上行 —— 这两个信号口径不同，接错会让
        # 安静房间的波形跟着 AGC 一起动、断线时反而全平。
        # 函数名消失时代码不报错、波形只是"不动了"，只有真渲染能查出来。
        case("环境声快照可用", await ev("!!(window.__voice && window.__voice.ambientLevels)") is True)
        case("波形确有数据源", await ev(
            "(()=>{const a=window.__voice.ambientLevels();return Array.isArray(a)&&a.length===64})()"
        ) is True)
        case("上行状态可单独查", await ev("typeof window.__voice.uplink === 'boolean'") is True)

        # 两个窗口的声带各读各的源：王哥的窗口读麦克风，半拍的窗口读她自己的
        # 播放。模块是共用的（audio-display.ts），这里钉住「两个实例都在、
        # 名字能区分」；来源接线在 StageApp 里，靠页面无异常兜底。
        case("音频显示模块在", await ev("!!window.__audio") is True)
        names = await ev(
            "(()=>{const a=window.__audio.meters||[];return a.map(m=>m.name).sort()})()"
        )
        case("两个窗口各有一个声带", names == ["ai", "host"], str(names))

        # 波形的时间常数：这三条钉住"窗宽用 RMS 而不是 max"和攻击/释放的快慢。
        # 用纯函数测，因为 headless 没有真实麦克风音频（micRms 恒为 0），
        # 只有把口径本身钉住，才不会又退回峰值保持表。
        rms4 = await ev("window.__audio.rmsOf([0.9,0,0,0])")
        case("窗宽用 RMS 不是 max（[0.9,0,0,0] → 0.45）",
             rms4 is not None and abs(rms4 - 0.45) < 0.01, str(rms4))
        tau = await ev("window.__audio.tau()") or {}
        case("显示窗取最近 4 个采样", tau.get("winSamples") == 4, str(tau.get("winSamples")))
        rise = await ev("window.__audio.step(0, 0.5, 1/60)")
        case("攻击 20ms：一帧到六成", rise is not None and 0.25 < rise < 0.31, str(rise))
        fall = await ev("window.__audio.step(0.5, 0, 0.5)")
        case("释放 180ms：半秒后只剩零头", fall is not None and fall < 0.05, str(fall))
        envv = await ev(
            "(()=>{const m=(window.__audio.meters||[]).find(x=>x.name==='ai');return m?m.level():null})()"
        )
        case("包络状态是有限数", envv is not None and 0 <= envv <= 1, str(envv))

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
