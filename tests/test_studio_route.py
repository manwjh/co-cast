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

    # M4-F2-02：形象加载失败不能再用全屏遮罩挡住设置/重试入口。
    avatar_idx = studio_vue.find('v-if="avatarLoadError"')
    avatar_alert = studio_vue[avatar_idx:avatar_idx + 700] if avatar_idx >= 0 else ""
    case("形象错误提示非模态且带操作入口",
         "scene-error is-avatar" in avatar_alert
         and 'role="alert"' in avatar_alert
         and "settingsOpen = true" in avatar_alert
         and "retryAvatarLoad" in avatar_alert)
    retry_fn = re.search(r"function retryAvatarLoad\(\) \{(.*?)\n\}", studio_vue, re.S)
    case("形象错误重试会重建当前模型",
         bool(retry_fn) and "setAvatarModel" in retry_fn.group(1))
    studio_css = (ROOT / "frontend" / "src" / "styles" / "studio.css").read_text(
        encoding="utf-8")
    avatar_css = re.search(r"\.scene-error\.is-avatar\s*\{(.*?)\n\}", studio_css, re.S)
    card_css = re.search(
        r"\.scene-error\.is-avatar \.scene-error-card\s*\{(.*?)\n\}", studio_css, re.S)
    case("形象错误遮罩不拦截页面点击",
         bool(avatar_css) and "pointer-events: none" in avatar_css.group(1))
    case("形象错误卡片本身可点击",
         bool(card_css) and "pointer-events: auto" in card_css.group(1))

    # M4-F2-03：保存被拒/断网后要回到服务端已确认的预设，而不是停在乐观值上。
    save_fn = re.search(
        r"async function savePresetPatch\(patch: StudioPresetPatch\): Promise<boolean> \{(.*?)\n\}",
        studio_vue, re.S)
    save_body = save_fn.group(1) if save_fn else ""
    case("预设保存失败（拒绝/断网）都回滚", save_body.count("rollbackPreset()") == 2)
    rollback_fn = re.search(r"function rollbackPreset\(\) \{(.*?)\n\}", studio_vue, re.S)
    rollback_body = rollback_fn.group(1) if rollback_fn else ""
    case("回滚先作废旧 key 再按已确认快照复位",
         "appliedPresetKey = ''" in rollback_body
         and "applyPresetToScene(preset)" in rollback_body
         and "refreshPresets()" in rollback_body)

    # M4-F2-04：motion 的 stop 只是 cue 截断标记，不能吞掉前置步骤；
    # DSH 路径的 stop 还必须先过回合闸门。
    motion_fn = re.search(
        r"motion: \(event\) => \{(.*?)\n    \},\n  \}\)", studio_vue, re.S)
    motion_body = motion_fn.group(1) if motion_fn else ""
    accept_ext = motion_body.find("motionGate.acceptExternal(event)")
    mcp_stop = motion_body.find("} else if (event.stop) {")
    case("MCP stop 先过来源闸门且不吞前置步骤",
         accept_ext >= 0 and mcp_stop > accept_ext
         and motion_body.find("startPerformance(steps,") >= 0
         and motion_body.find("startPerformance(steps,") < mcp_stop)
    accept_idx = motion_body.find("if (!motionGate.accept(event)) return")
    dsh_stop_idx = motion_body.find("if (event.stop && !event.sequence?.length)")
    case("DSH stop 先过回合闸门",
         accept_idx >= 0 and dsh_stop_idx > accept_idx)
    dsh_part = motion_body[accept_idx:] if accept_idx >= 0 else ""
    dsh_exec = dsh_part.find("startPerformance(event.sequence,")
    case("DSH stop 带前置步骤时照常执行",
         dsh_exec >= 0 and dsh_stop_idx >= 0
         and dsh_part.find("if (event.stop && !event.sequence?.length)") >= 0
         and dsh_exec > dsh_part.find("if (event.stop && !event.sequence?.length)"))

    # M4-F3-01：DSH 导演卡片出现后是第 5 张卡，隐式行必须均分高度，
    # 否则日志卡片会被按内容高度挤成只有标题条。
    observe_vue = (
        ROOT / "frontend" / "src" / "views" / "observe" / "ObserveApp.vue").read_text(
        encoding="utf-8")
    case("观测台网格隐式行均分高度",
         "grid-auto-rows: minmax(0, 1fr)" in observe_vue
         and "grid-template-rows: 1fr 1fr" in observe_vue)

    # M4-F4-01/F4-03：模型加载失败要立刻广播；热换形象要回放最近状态并
    # 明确发一次 ready=false 的重载快照。
    avatar_lib = (ROOT / "frontend" / "src" / "lib" / "studio-avatar.ts").read_text(
        encoding="utf-8")
    scene_lib = (ROOT / "frontend" / "src" / "lib" / "studio-scene.ts").read_text(
        encoding="utf-8")
    case("形象加载失败立即广播", "if (!disposed) publishState()" in avatar_lib)
    case("热换回放最近语义/体态",
         "avatarSemantic = value" in scene_lib
         and "avatar.setSemantic(avatarSemantic)" in scene_lib
         and "avatar.setPhase(avatarPhase)" in scene_lib)
    case("热换显式广播 ready=false",
         "notifyAvatarEvent('modeChange', avatar.state())" in scene_lib)

    # M4-F5-01：抢占旧序列前必须先停旧序列（让旧 stopped 按旧 context 回执），
    # 不能让新请求的 context 被旧终态错误清掉。
    preempt_fn = re.search(
        r"function preemptPerformance\(\) \{(.*?)\n\}", studio_vue, re.S)
    start_fn = re.search(
        r"function startPerformance\(actions: PerformanceAction\[\],"
        r"(.*?)\n\}", studio_vue, re.S)
    preempt_body = preempt_fn.group(1) if preempt_fn else ""
    start_body = start_fn.group(1) if start_fn else ""
    case("开新序列前先停旧序列",
         "performance.stop()" in preempt_body
         and "preemptPerformance()" in start_body
         and "performanceContext = context" in start_body)
    case("MCP/DSH 序列都经过统一抢占入口",
         "startPerformance(steps," in studio_vue
         and "startPerformance(event.sequence," in studio_vue
         and "performance?.execute(steps)" not in studio_vue
         and "performance?.execute(event.sequence)" not in studio_vue)
    case("MCP 空序列 stop 也先停旧序列再挂新回执",
         bool(re.search(
             r"else if \(event\.stop\) \{\s*preemptPerformance\(\)\s*"
             r"performanceContext =", studio_vue)))

    print("-" * 56)
    print("%d/%d 通过" % (sum(OK), len(OK)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
