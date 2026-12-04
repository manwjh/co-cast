# -*- coding: utf-8 -*-
"""
RTC PLAN 模式的文本提炼：只出文字，不出声、不打扰现场。

地址 / token 一律从 agentic_rtc.registry / app.config 拿，**不硬编码 wss:// 地址，
不反向 import live（CLI）**。这就是 P3 要拔掉的那根刺：之前这里硬写
`wss://llmworld.net/v1/tools/rtc` 并 `from live import _creds`，换引擎配了也白配。
"""

from __future__ import annotations

import asyncio

from app.turn.hub import HUB
from agentic_rtc import registry
from agentic_rtc.ports import Mode, TextDelta, TurnRequest


def _plan_engine():
    """拿一个能做 PLAN（文本进、文本出）的引擎。

    优先 agentic_rtc.registry（配置决定地址 / token）；registry 给的是 local 之类
    不能 PLAN 的实现时，退回 config 里的 uri/token 直接建 XknotRTC。
    """
    from app.config import cfg

    # ① 配置明确指了引擎（xknot://… 或 VOICE_URI/VOICE_TOKEN）
    try:
        eng = registry.build()
        if eng.caps.supports("plan"):
            return eng
        # build 出来的是 local-say 之类不能 PLAN 的，别硬用
    except Exception:
        pass

    # ② 兜底：config 里的 uri/token 直接建 XknotRTC
    tok = cfg.token_or()
    uri = cfg.uri or ""
    if not uri:
        spec = cfg.engine
        if spec.startswith("xknot://"):
            uri = spec.split("?", 1)[0].split("://", 1)[1]
    if not tok:
        raise RuntimeError("没有引擎凭据")
    if not uri:
        raise RuntimeError("没有引擎地址")
    from agentic_rtc.adapters.xknot_rtc import XknotRTC
    return XknotRTC(uri, tok)


async def plan(prompt: str, image_b64: str | None = None,
               image_mime: str = "image/png") -> str:
    """只出文字的一次调用。不出声、不打扰现场。"""
    from app.runtime import CTX
    sess = CTX.act.get("sess")
    if sess is not None and getattr(sess, "rtc_q", None) is not None:
        # 直播常开流在跑：同一 token 只允许一条会话，这里再开会把直播语音踢断。
        # 这是「语音莫名断掉」的一个漏网入口 —— 宁可慢活失败，也不许踢断直播。
        raise RuntimeError("直播常开流活跃，禁止另开引擎会话")

    # 中台身份：计划也是一条 lane（<本场>-plan），刷新/重试不会每次新建会话。
    # 同一个 id 只允许一条活连接，所以并发调用要串行 —— 串行只是慢一点，
    # 并发会让后一条把前一条 replaced 掉，两边都拿不到完整结果。
    async with _plan_lock():
        eng = HUB.spawn("plan", _plan_engine)
        out = []
        try:
            async for ev in eng.turn(TurnRequest(mode=Mode.PLAN, text=prompt,
                                                 image_b64=image_b64,
                                                 image_mime=image_mime)):
                if isinstance(ev, TextDelta):
                    out.append(ev.text)
        finally:
            await HUB.release("plan", eng)
    return "".join(out).strip()


_LOCK: asyncio.Lock | None = None


def _plan_lock() -> asyncio.Lock:
    global _LOCK
    if _LOCK is None:
        _LOCK = asyncio.Lock()
    return _LOCK
