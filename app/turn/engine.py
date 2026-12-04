# -*- coding: utf-8 -*-
"""
直播会话的引擎管理：按**场次**常驻，同一 token 只许一条。

从 audio_server.py 抽出。rtc 和 director 都走这里拿会话，谁也别绕过。
"""

from __future__ import annotations

from app.runtime import CTX as _CTX
from app.turn.core import KIND_SESSION, SHOW, log
from app.turn.hub import HUB
from agentic_rtc import registry


async def get_show_engine():
    """
    直播会话属于**场次**，不属于连接。

    引擎会话按**场次**常驻：刷新页面不丢上下文，换场次时才关掉旧的。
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
        # /rtc v5 §9.7 的身份由中台统一发：一场直播一个 conversation_id，
        # 断线/刷新/NAT 超时后带着它重连，服务端会把 config/history 接上。
        _CTX.install_engine(sid, HUB.spawn("talk", registry.build))
        log("直播会话已建立（场次 %s）", sid, kind=KIND_SESSION)
    eng = HUB.adopt("talk", SHOW["eng"])
    try:
        from app import state as _st
        st = _st.read()
        voice = (st.get("voice") or "").strip()
        if eng is not None and voice:
            eng.voice = voice
    except Exception:
        pass
    return eng
