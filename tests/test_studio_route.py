#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3D 演播室路由自测：默认前台和 /studio 别名都指向同一个构建页面。

不依赖真服务、不依赖前端构建产物：只查 make_app() 的路由表 + 源码语义。

  python3 tests/test_studio_route.py
"""
import inspect
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


def main():
    print("演播室路由")
    print("-" * 54)

    from server import make_app
    app = make_app()

    def handler_for(path):
        for route in app.router.routes():
            resource = getattr(route, "resource", None)
            if resource is not None and resource.canonical == path:
                return getattr(route, "handler", None)
        return None

    # /studio 和 /studio/ 必须命中 studio_page，而不是落到 /{name:.*} 的 static_file 兜底
    for path in ("/studio", "/studio/"):
        handler = handler_for(path)
        name = getattr(handler, "__name__", "") if handler else ""
        case("路由 %s 命中 studio_page" % path, name == "studio_page", name)

    case("默认 / 命中 stage_index", getattr(handler_for("/"), "__name__", "") == "stage_index")

    from app.http import stage as _stage
    for name in ("stage_index", "studio_page"):
        src = inspect.getsource(getattr(_stage, name))
        case("%s 托管 studio.html" % name, '_page("studio.html")' in src, src.strip())

    srv = (ROOT / "server.py").read_text(encoding="utf-8")
    case("启动横幅给出自动打开入口", "live.py open" in srv)
    case("启动检查使用 studio.html", '"dist" / "studio.html"' in srv)

    # 自检清单必须带上 studio_page，import 漏了当场拦
    case("自检清单含 studio_page", '"studio_page"' in srv)

    # 数字人模型是 .glb：静态白名单漏了它，avatar 加载失败就只剩名牌、没有形象。
    # 这条真实 HTTP 路径（/avatars/brunette.glb）单元测试覆盖不到，必须钉住白名单。
    from app.http.stage import _STATIC_EXT
    case("静态白名单放行 .glb（数字人模型）", ".glb" in _STATIC_EXT, str(_STATIC_EXT))

    # F-034（P1）回归：语音状态失败必须有人看得到。客户端行为由
    # test_client.cjs 覆盖；这里钉住演播室的状态 UI 与 useVoice 接线，
    # 防止后续删掉可视反馈而只有 console 日志。
    studio_vue = (ROOT / "frontend" / "src" / "views" / "studio" / "StudioApp.vue").read_text(
        encoding="utf-8")
    for token in ("voice-connect", "麦克风未开", "语音连接中", "只同步画面", "语音就绪", "voiceUi"):
        case("演播室语音状态接线：%s" % token, token in studio_vue)
    use_voice = (ROOT / "frontend" / "src" / "composables" / "useVoice.ts").read_text(
        encoding="utf-8")
    voice_client = (ROOT / "frontend" / "src" / "lib" / "voice-client.ts").read_text(
        encoding="utf-8")
    for token in ("onLink", "onMicError", "onRole"):
        case("useVoice 接 %s" % token, token in use_voice and token in voice_client)

    link_fn = re.search(r"onLink: \(on\) => \{(.*?)\n    \},", use_voice, re.S)
    link_body = link_fn.group(1) if link_fn else ""
    case("语音 WS 断开时清掉残留 busy",
         "if (!on)" in link_body and "busy.value = false" in link_body
         and "busyMode.value = ''" in link_body and "busySteps.value = []" in link_body)

    # F-045（P1）：准备屏和直播屏共用一块 3D 玻璃。离开直播进入 prep 时，
    # 若直播屏本来没开，closeLiveScreen 不能把 syncPrepScreen 刚打开的玻璃关掉；
    # 直播屏还开着时也要让 prep 屏接管这块玻璃。
    close_fn = re.search(r"function closeLiveScreen\(\) \{(.*?)\n\}", studio_vue, re.S)
    body = close_fn.group(1) if close_fn else ""
    guard = "if (!liveScreenOn.value) return"
    case("关直播屏先判断它是否真的打开", guard in body)
    case("有准备屏时 closeLiveScreen 不共享关玻璃",
         "prepScreenOn.value" in body
         and (not guard or body.index(guard) < body.index("setGlassScreen(false)")))
    case("共享玻璃的两处关闭都受 prepScreenOn 守卫",
         "if (!prepScreenOn.value) scene?.setGlassScreen(false)" in body
         and "if (!prepScreenOn.value) scene?.setGlassScreen(false, true)" in body)

    print("-" * 56)
    print("%d/%d 通过" % (sum(OK), len(OK)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
