# -*- coding: utf-8 -*-
"""
直播会话的引擎管理：按**场次**常驻，同一 token 只许一条。

从 audio_server.py 抽出。rtc 和 director 都走这里拿会话，谁也别绕过。
"""

from __future__ import annotations

from app.runtime import CTX as _CTX
from app.turn.core import ACT, KIND_ALERT, KIND_SESSION, SHOW, log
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


def build_secondary(what: str = ""):
    """**直播中不许开第二条引擎会话。**

    同一个 token 只允许一条。多开一条，服务端会把正在跑的那条 1000 断开，
    表现就是语音莫名断掉。所以任何地方都不许绕过 get_show_engine() 自己建会话。

    所以：从今往后所有"临时用一下引擎"的地方都走这里。
    直播中调用会直接抛错——宁可功能不可用，也不许把语音踢断。
    """
    sess = ACT.get("sess")
    if sess is not None and getattr(sess, "rtc_q", None) is not None:
        log("拒绝开第二条会话（%s）：直播进行中", what or "未命名", kind=KIND_ALERT, warn=True)
        raise RuntimeError("直播中不允许开第二条引擎会话：%s" % (what or "未命名"))
    return registry.build()
