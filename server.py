#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
co-cast · 单进程服务（薄壳）

一个 aiohttp 进程、一个端口，同时是舞台 + 耳朵 + 嘴。
状态在同一个进程里，没有跨进程同步，也没有代理层。

职责只剩「路由组装 + 生命周期」，处理函数收在 app/http / app/turn /
app/director 里。

用法：python3 server.py [端口]     默认 8765
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

from aiohttp import web

from app.config import cfg
from app.runtime import spawn
from app.singleton import acquire as _acquire_singleton
from app.http.hotwords import get_hotwords, post_hotwords
from app.http import json_object_middleware, phase_gate_middleware
from app.http.rtc_config import get_rtc_config, post_rtc_config
from app.http.sky import get_sky
from app.http.avatar_io import get_motion_status, post_avatar_state
from app.http.stage import (
    MEDIA_MAX, console_page, delete_persona, events, get_cards, get_meta,
    get_jobs, get_personas, get_prep, get_sessions, get_state, get_summary,
    get_transcript, get_work, post_slide,
    media_file, observe_page, post_identity, post_link, post_media_file, post_newshow,
    post_persona, post_prep, post_reply, post_restart, post_rundown,
    post_performance_ack, post_motion,
    post_session_delete, post_stage,
    post_state, post_touch, post_upload, post_voice_preview, post_work,
    post_yield, stage_index, static_file, studio_page, tail_log, _watch_loop,
)
from app.http.voice import (
    busy_endpoint, health_endpoint, hold_endpoint,
    levels_push_loop, mic_device_endpoint, mic_endpoint, mic_refresh_endpoint,
    mic_wav_endpoint, mute_endpoint,
    push_jsonl_endpoint, push_wav_endpoint,
    nudge_endpoint, phase_endpoint, session_info, subtitle_endpoint,
)
from app.http.vision import vision_endpoint
from app.http.holo import (get_holo_glb, get_holo_worlds, holo_model_file,
                           post_holo_export, post_holo_world)
from app.http.studio import get_studio, post_studio_preset, post_studio_select
from app import holo_export
from app.turn import core as _core
from app.turn.ws import ws_handler
from show import recorder

# 进程内标志：state._touch 看到它就不再自 POST（会堵自己），靠下面的 watcher 推。
os.environ["LIVE_IN_PROCESS"] = "1"

PORT = cfg.stage_port

def make_app():
    # aiohttp 默认只收 1MB 请求体；媒体上传走 base64（体积 ×4/3），
    # 上限要按编码后的大小放宽，否则 MEDIA_MAX 根本到不了。
    app = web.Application(
        client_max_size=(MEDIA_MAX * 4) // 3 + 1024 * 1024,
        middlewares=[json_object_middleware, phase_gate_middleware])

    # 舞台页面
    app.router.add_get("/", stage_index)
    app.router.add_get("/console", console_page)
    app.router.add_get("/console/", console_page)
    app.router.add_get("/observe", observe_page)
    app.router.add_get("/observe/", observe_page)
    app.router.add_get("/studio", studio_page)
    app.router.add_get("/studio/", studio_page)

    # 语音通道（app/http/voice + app/turn/ws）
    app.router.add_get("/__session", session_info)
    app.router.add_post("/__busy", busy_endpoint)
    app.router.add_get("/__health", health_endpoint)
    app.router.add_get("/__rtc/config", get_rtc_config)
    app.router.add_post("/__rtc/config", post_rtc_config)
    app.router.add_get("/__mic.wav", mic_wav_endpoint)
    app.router.add_get("/__push.wav", push_wav_endpoint)
    app.router.add_get("/__push.jsonl", push_jsonl_endpoint)
    app.router.add_post("/__phase", phase_endpoint)
    app.router.add_post("/__nudge", nudge_endpoint)
    app.router.add_post("/__mute", mute_endpoint)
    app.router.add_post("/__hold", hold_endpoint)
    app.router.add_post("/__subtitle", subtitle_endpoint)
    app.router.add_post("/__mic", mic_endpoint)
    app.router.add_post("/__mic_device", mic_device_endpoint)
    app.router.add_post("/__mic_refresh", mic_refresh_endpoint)
    app.router.add_post("/__vision", vision_endpoint)
    app.router.add_get("/ws", ws_handler)

    # 舞台状态 / 数据（app/http/stage）
    app.router.add_get("/__state", get_state)
    app.router.add_post("/__state", post_state)
    app.router.add_post("/__stage", post_stage)
    app.router.add_post("/__newshow", post_newshow)
    app.router.add_post("/__identity", post_identity)
    app.router.add_post("/__restart", post_restart)
    app.router.add_post("/__rundown", post_rundown)
    app.router.add_post("/__performance/ack", post_performance_ack)
    app.router.add_post("/__motion", post_motion)
    app.router.add_get("/__motion/status", get_motion_status)
    app.router.add_post("/__motion/state", post_avatar_state)
    app.router.add_get("/__work", get_work)
    app.router.add_get("/__jobs", get_jobs)
    app.router.add_post("/__slide", post_slide)
    app.router.add_post("/__work", post_work)
    app.router.add_get("/__prep", get_prep)
    app.router.add_post("/__prep", post_prep)
    app.router.add_get("/__hotwords", get_hotwords)
    app.router.add_post("/__hotwords", post_hotwords)
    app.router.add_post("/__reply", post_reply)
    app.router.add_get("/__summary", get_summary)
    app.router.add_get("/__transcript", get_transcript)
    app.router.add_get("/__cards", get_cards)
    app.router.add_get("/__meta", get_meta)
    app.router.add_get("/__sessions", get_sessions)
    app.router.add_post("/__sessions/delete", post_session_delete)
    app.router.add_get("/__personas", get_personas)
    app.router.add_post("/__personas", post_persona)
    app.router.add_post("/__personas/delete", delete_persona)
    app.router.add_post("/__upload", post_upload)
    app.router.add_post("/__media", post_media_file)
    app.router.add_post("/__voice/preview", post_voice_preview)
    app.router.add_post("/__yield", post_yield)
    app.router.add_get("/media/{name:.*}", media_file)
    app.router.add_post("/__link", post_link)
    app.router.add_post("/__touch", post_touch)
    app.router.add_get("/__events", events)
    app.router.add_get("/__tail", tail_log)

    # 天空状态（开口处天气/时间联动，见 app/http/sky.py）
    app.router.add_get("/__sky", get_sky)

    # 演播室预设库（全局）+ 场次选用：导演台与演播室页共用同一份
    app.router.add_get("/__studio", get_studio)
    app.router.add_post("/__studio/preset", post_studio_preset)
    app.router.add_post("/__studio/select", post_studio_select)

    # 内层全息世界 · 自动导出的 GLB（清单 + 模型文件；队列在 app/holo_export.py）
    app.router.add_get("/__holo/glb", get_holo_glb)
    app.router.add_post("/__holo/export", post_holo_export)
    app.router.add_get("/models/holo/auto/{name}", holo_model_file)
    # 内层世界的「作者世界」：AI 即兴写的参数世界，CRUD + 摆到台上
    app.router.add_get("/__holo/worlds", get_holo_worlds)
    app.router.add_post("/__holo/world", post_holo_world)

    # 静态文件兜底（优先 frontend/dist，回退仓库根）
    app.router.add_get("/{name:.*}", static_file)
    return app

def _selfcheck():
    # 舞台 handler（直接 import 进本模块，逐名确认没漏绑路由）
    need = ("stage_index", "console_page", "get_state", "post_state", "get_work",
            "post_work", "get_prep", "post_prep", "post_reply", "get_cards",
            "get_meta", "get_sessions", "get_personas", "post_persona", "delete_persona",
            "post_upload", "post_link", "post_touch",
            "post_media_file", "media_file", "post_rundown", "post_newshow", "post_restart",
            "post_session_delete",
            "post_yield",
            "post_voice_preview",
            "studio_page",
            "get_holo_glb", "post_holo_export", "holo_model_file",
            "get_holo_worlds", "post_holo_world",
            "get_studio", "post_studio_preset", "post_studio_select",
            "events", "_watch_loop")
    missing = [n for n in need if n not in globals()]

    # 语音引擎入口跨层：core 是基层、不反向 import 上层，所以按模块 hasattr 查。
    # 清单唯一真源在 app/selfcheck.py；宁可起不来，也别带着半条命上线。
    from app.selfcheck import missing as _missing_critical
    missing += _missing_critical()

    if missing:
        print("✗ 启动自检失败，缺这些：%s" % ", ".join(missing), file=sys.stderr)
        print("  先修好再启动。", file=sys.stderr)
        raise SystemExit(1)


async def main():
    # 单机只允许一个实例：拿不到锁说明已有 server.py 在跑，直接退出。
    # 句柄保持打开（进程存活期间持锁），退出/被杀后内核自动释放。
    _singleton_lock = _acquire_singleton()
    _selfcheck()
    _core._TTS_LOCK = asyncio.Lock()

    # 首次解析 VAD 后端可能要下载 silero 模型（同步网络 IO，最长 5s）。
    # 在启动阶段丢进线程，别阻塞事件循环或第一个麦克风连接。
    try:
        from app.audio.vad import resolve_backend
        await asyncio.get_running_loop().run_in_executor(
            None, resolve_backend, cfg.vad_backend)
    except Exception as e:
        print("[warn] VAD 预热失败：%s" % e, flush=True)

    spawn(_watch_loop())
    spawn(levels_push_loop())
    # holo-src/ 里的 .blend → GLB → 「内层世界」选项（直播中不开新的导出）。
    spawn(holo_export.watch_loop())

    # 带外凭据（live.py tell/hush 用）。路径跟 state_file 走：沙盒测试指到
    # 临时目录时凭据也一并隔离，不会覆盖真实 .private/rtc.json。
    try:
        tok = cfg.token_or()
        base = ""
        if _core.ENGINE and getattr(_core.ENGINE, "uri", ""):
            base = _core.ENGINE.uri.replace("wss://", "https://").replace("ws://", "http://")
        if tok and base:
            priv = cfg.state_file.parent
            priv.mkdir(exist_ok=True)
            f = priv / "rtc.json"
            f.write_text(json.dumps({"base": base, "token": tok}), "utf-8")
            os.chmod(f, 0o600)
    except Exception as e:
        print("[warn] 写不了带外凭据：%s" % e, flush=True)

    # 不预连引擎：预连的是 core.ENGINE（能力探测用），而直播跑的是
    # get_show_engine() 按场次新建的会话。两个对象 = 同一个 token 两条 WS，
    # 平台只留一条；真正的会话在开播/接管时按需建立（rtc_loop → open_stream）。
    print("    引擎：按需连接（不预连，避免同 token 双会话）", flush=True)

    runner = web.AppRunner(make_app(), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", PORT).start()

    # 重启会杀掉在跑的 DSH；准备阶段有「王哥说了、导演没回」就自动续跑一次。
    try:
        from app.director.orchestrate import resume_pending
        resume_pending()
    except Exception as e:
        print("[warn] 未回交办续跑失败：%s" % e, flush=True)

    line = "─" * 56
    from show.version import VERSION
    print(line)
    print("  co-cast v%s · 已启动（单机）" % VERSION)
    print(line)
    if (_core.HERE / "frontend" / "dist" / "studio.html").is_file():
        print("  页面    Vue 构建产物（frontend/dist）")
    else:
        print("  页面    [warn] frontend/dist 未构建，页面 404：请 `cd frontend && npm run build`")
    print("  演播室  http://localhost:%d/（运行 live.py open 自动打开应用窗口）" % PORT)
    print("  控制台  http://localhost:%d/console" % PORT)
    print("  观测台  http://localhost:%d/observe" % PORT)
    print("  语音引擎：%s" % (_core.ENGINE.name if _core.ENGINE else "本地 say"))
    _sid = recorder.current_id()
    print("  本场记录：%s" % (("sessions/" + _sid) if _sid else "（还没有场次，live.py start 开一场）"))
    print(line, flush=True)

    await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n已停止")
