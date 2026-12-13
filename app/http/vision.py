# -*- coding: utf-8 -*-
"""
本地视觉感知端点：POST /__vision

前端抓「主播摄像头原始帧」（人类主播本人）
→ base64 → 这里转发给 Cactus worker → 结构化结果 → 拼成英文视觉观察
→ 注入半拍上下文（config.patch，不强制发言）。

依赖方向：http → (vision, turn)。不 import server / live。
"""

from __future__ import annotations

from aiohttp import web

from app.config import cfg
from app.turn.core import ACT, KIND_SESSION, KIND_ALERT, build_prompt, log, persona_prompt
from app.vision.client import describe_async, to_text

from agentic_rtc.protocol import EV_SESSION_CONFIG_PATCH


def _current_engine():
    """拿当前直播会话的引擎。没有就返回 None（还没开播/没连接）。"""
    sess = ACT.get("sess")
    return getattr(sess, "engine", None) if sess is not None else None


async def _patch_vision(eng, text: str) -> None:
    """把最新视觉观察拼进系统提示，下一轮起生效，不新开一轮、不强制发言。"""
    sess = ACT.get("sess")
    base = build_prompt(sess, persona_prompt())
    prompt = base
    if text:
        prompt = base + "\n\n【当前主播画面（摄像头，刚刚）】\n" + text
    await eng._send({"event": EV_SESSION_CONFIG_PATCH, "prompt": prompt})


async def vision_endpoint(request):
    """POST /__vision {image_b64}

    image_b64：主播摄像头原始帧（人类主播本人）。
    识别后把视觉观察 patch 进半拍上下文，不强制发言——
    下一轮王哥问起时，半拍自然知道刚才看到了什么。
    """
    if not cfg.vision_enabled:
        return web.json_response(
            {"ok": False, "why": "视觉感知未启用（VISION_ENABLED=1 + 起 worker）"},
            status=503)
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False, "why": "需要 JSON body"}, status=400)

    image_b64 = (data or {}).get("image_b64") or ""
    if not image_b64:
        return web.json_response({"ok": False, "why": "缺 image_b64"}, status=400)

    # 1. 本地感知：摄像头原始帧
    try:
        out = await describe_async(image_b64)
    except Exception as e:
        log("视觉感知失败：%s", e, kind=KIND_ALERT, warn=True)
        return web.json_response({"ok": False, "why": "worker 不可达：%s" % e},
                                 status=503)

    text = to_text(out.get("result") or {})

    # 2. 注入半拍上下文
    eng = _current_engine()
    injected = False
    if eng is not None:
        try:
            await _patch_vision(eng, text)
            injected = True
        except Exception as e:
            log("视觉观察注入提示失败：%s", e, kind=KIND_ALERT, warn=True)
    else:
        log("视觉观察未注入：没有在线直播会话", kind=KIND_SESSION)

    log("视觉观察（%d ms）：%s", int(out.get("ms") or 0), text[:60],
        kind=KIND_SESSION)
    return web.json_response({
        "ok": True,
        "text": text,
        "injected": injected,
        "ms": out.get("ms"),
    })
