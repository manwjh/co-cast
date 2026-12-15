#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""默认直播前台自测：真实渲染 3D 演播室，并确认语音客户端活着。

先启动服务并构建前端，再运行：python3 tests/test_ui.py
"""
import asyncio
import os
import shutil
import subprocess
import tempfile

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = int(os.environ.get("LIVE_UI_CDP_PORT") or 0)
STAGE_PORT = int(os.environ.get("LIVE_STAGE_PORT") or 0)
OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


def isolation_error() -> str:
    """这个测试会打开舞台页并连语音 WS；默认不指向真实直播端口。"""
    stage = os.environ.get("LIVE_STAGE_PORT", "")
    cdp = os.environ.get("LIVE_UI_CDP_PORT", "")
    if not stage.isdigit() or not cdp.isdigit():
        return "需要显式设置 LIVE_STAGE_PORT 和 LIVE_UI_CDP_PORT 指向隔离服务/浏览器"
    if int(stage) == 8765 and os.environ.get("LIVE_TEST_ALLOW_LIVE") != "1":
        return "默认直播端口 8765 上通常有真实服务；确需带外测试请显式设置 LIVE_TEST_ALLOW_LIVE=1"
    return ""


_SESS = None


async def cdp():
    """返回 (ws, call, ev)。Session 必须活着，否则连接会随函数返回断开。"""
    import aiohttp
    global _SESS
    if _SESS is None:
        _SESS = aiohttp.ClientSession()
    page = None
    for _ in range(20):
        try:
            targets = await (await _SESS.get("http://127.0.0.1:%d/json" % PORT)).json()
            candidates = [x for x in targets if x.get("type") == "page" and str(STAGE_PORT) in (x.get("url") or "")]
            if candidates:
                page = candidates[0]
                break
        except Exception:
            pass
        await asyncio.sleep(0.5)
    if page is None:
        raise RuntimeError("找不到页面目标")
    ws = await _SESS.ws_connect(page["webSocketDebuggerUrl"], max_msg_size=2 ** 24)
    sequence = [0]

    async def call(method, params=None):
        sequence[0] += 1
        mid = sequence[0]
        await ws.send_json({"id": mid, "method": method, "params": params or {}})
        while True:
            response = await ws.receive_json()
            if response.get("id") == mid:
                return response

    async def ev(expression):
        response = await call("Runtime.evaluate", {"expression": expression, "returnByValue": True})
        result = response["result"]
        if result.get("exceptionDetails"):
            return "EXC " + str(result["exceptionDetails"])[:120]
        return result["result"].get("value")

    return ws, call, ev


async def main():
    err = isolation_error()
    if err:
        print("拒绝运行 test_ui：%s" % err)
        print("请用 tools/manual_gates.sh 的隔离服务，或显式提供隔离端口。")
        return 2

    tmp = tempfile.mkdtemp()
    proc = subprocess.Popen(
        # 演播室要真 WebGL：无头 Chrome 默认禁用 GPU，必须显式走 SwiftShader
        # 软件渲染（--disable-gpu 会让 THREE.WebGLRenderer 直接建不出上下文）。
        [CHROME, "--headless=new", "--no-sandbox",
         "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
         "--ignore-gpu-blocklist",
         "--hide-scrollbars", "--use-fake-ui-for-media-stream",
         "--use-fake-device-for-media-stream", "--user-data-dir=" + tmp,
         "--window-size=1280,720", "--remote-debugging-port=%d" % PORT,
         "http://localhost:%d/?debug" % STAGE_PORT],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        ws = call = ev = None
        for _ in range(4):
            await asyncio.sleep(2.5)
            try:
                ws, call, ev = await cdp()
                if await ev("typeof document.body !== 'undefined'") is True:
                    break
            except Exception:
                ws = call = ev = None
        if ws is None:
            case("连上浏览器", False)
            return 1
        case("连上浏览器", True)

        for _ in range(40):
            if await ev("!!document.querySelector('.scene-canvas canvas') && !!(window.__voice && window.__voice.connected())") is True:
                break
            await asyncio.sleep(0.5)

        case("默认页是 3D 演播室", await ev("!!document.querySelector('.studio-shell')") is True)
        case("3D 画布已渲染", await ev("!!document.querySelector('.scene-canvas canvas')") is True)
        case("没有场景启动错误", await ev("!document.querySelector('.scene-error')") is True)
        phase = await ev("document.querySelector('.live-status')?.dataset.phase")
        case("直播阶段已接入", phase in ("prep", "live", "pause", "end"), str(phase))
        case("语音 WebSocket 已连接", await ev("!!(window.__voice && window.__voice.connected())") is True)
        case("环境声快照可用", await ev("!!(window.__voice && window.__voice.ambientLevels)") is True)
        case("波形确有数据源", await ev(
            "(()=>{const a=window.__voice.ambientLevels();return Array.isArray(a)&&a.length===64})()"
        ) is True)
        case("上行状态可单独查", await ev("typeof window.__voice.uplink === 'boolean'") is True)
        case("前台不留 original-link 入口", await ev("!document.querySelector('.original-link')") is True)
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
