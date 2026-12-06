# -*- coding: utf-8 -*-
"""直播会话的引擎管理：按**场次**常驻，同一 token 只许一条。

rtc 和 director 都走这里拿会话，不要自己建。
"""

from __future__ import annotations

from app.runtime import CTX as _CTX
from app.turn.core import KIND_SESSION, SHOW, log
from app.turn.hub import HUB
from agentic_rtc import registry


async def prewarm_show_stream(timeout: float = 8.0) -> bool:
    """开播过渡页用：phase 还是 prep 时先把常开流握上。

    正常握手 ~0.5s，偶发 TLS 抖动 3s。放在过渡页里，用户看的是进度条，
    而不是「已经开播却没声」；失败不抛——切 live 后 rtc_loop 会照常重试。
    """
    import asyncio
    import time as _time

    from app.turn.core import build_prompt, persona_prompt
    try:
        eng = await get_show_engine()
    except Exception as e:
        log("开播前预连：拿引擎失败（切 live 后重试）：%s", e,
            kind=KIND_SESSION, warn=True)
        return False
    if eng is None:
        return False
    if getattr(eng, "stream_ready", lambda: False)():
        return True
    t0 = _time.monotonic()
    try:
        # 简报刚刚由过渡页第 2 步写好，这里拿到的就是本场最终 prompt。
        base = build_prompt(None, persona_prompt())
        await asyncio.wait_for(eng.open_stream(prompt=base, input="both"),
                               timeout=timeout)
        log("开播前预连：常开流已就绪（%.1fs）", _time.monotonic() - t0,
            kind=KIND_SESSION)
        return True
    except Exception as e:
        log("开播前预连失败（切 live 后照常重试）：%s", e,
            kind=KIND_SESSION, warn=True)
        return False


async def get_show_engine():
    """直播会话属于**场次**，不属于连接。

    会话按场次常驻：刷新页面不丢上下文，换场次时才关掉旧的。
    每个连接各开一条会失忆。
    """
    try:
        from show.recorder import current_session
        sid = current_session()["id"]
    except Exception:
        sid = None
    if SHOW["sid"] != sid:
        if SHOW["eng"] is not None:
            try:
                await HUB.release("talk", SHOW["eng"])
            except Exception:
                pass
            log("直播会话已关闭（换场次）", kind=KIND_SESSION)
        SHOW["eng"] = None
        SHOW["sid"] = sid
    if SHOW["eng"] is None:
        # 身份由中台统一发：一场直播一个 conversation_id，断线/刷新后
        # 带着它重连，服务端把 config/history 接上。
        _CTX.install_engine(sid, HUB.spawn("talk", registry.build))
        log("直播会话已建立（场次 %s）", sid, kind=KIND_SESSION)
    eng = HUB.adopt("talk", SHOW["eng"])
    try:
        from app import state as _st
        voice = (_st.read().get("voice") or "").strip()
        if eng is not None and voice:
            eng.voice = voice
    except Exception:
        pass
    return eng
