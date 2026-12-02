#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
同台 · 实时语音逻辑（库）—— 兼容薄壳。

真正的实现已拆到 app/turn / app/director / app/http：
  · app/turn/core.py       共享状态 + 纯函数（ENGINE / ACT / SHOW / log / prompt / 门控判定）
  · app/turn/engine.py      直播会话引擎管理（get_show_engine / build_secondary）
  · app/turn/rtc.py         轮次编排（rtc_loop / translate_loop / _pump / nudge / …）
  · app/turn/ws.py          WS 通道（ws_handler / TTS / say）
  · app/turn/session.py     半双工门控 Session
  · app/director/           导演编排（director_watch / _director_kick / …）
  · app/http/voice.py       语音控制端点

这个文件只做 re-export，让 server.py / live.py / tests 里的 `audio_server as A`
引用点不散。依赖方向单向：这里 → app 各层 → voice/show，无反向 import。
"""

import sys as _sys

# ---------------------------------------------------------------- 共享状态 + 纯函数
from app.turn.core import (  # noqa: F401
    ACT, ENGINE, HERE, IDLE_KICK, MAX_KICKS, SHOW, SR_IN, SR_OUT, VOICE,
    _BRIEF_MAIN, _HANDOFF, _LANG_CN, _MEM, _QUALITY_LOG, _SHOW, _SafeLock,
    _TTS_LOCK, _VERSION, _null_lock,
    _attribution_now, _broadcast, _emit_asr, _file_cached, _floor, _hold,
    _hotwords_block, _load_prompt, _memory, _mic_dump, _mic_event,
    _notes_block, _prep_context, _record_said, _spoken_lang, _studio,
    _translate_langs, _translate_on, _translate_prompt, _typed_attr,
    _warn_dir_mismatch, _watching, build_prompt, current_phase, is_echo,
    is_filler, is_listen_mode, is_muted, is_notes_mode, is_watching, log,
    tts_lock, VR_MIC_RE,
)

# ---------------------------------------------------------------- 引擎会话
from app.turn.engine import build_secondary, get_show_engine  # noqa: F401

# ---------------------------------------------------------------- 轮次编排
from app.turn.rtc import (  # noqa: F401
    _pump, _recent_block, _schedule_handoff, handle_delegate, idle_watch,
    nudge, reset_context, rtc_loop, set_phase, translate_loop, yield_floor,
)

# ---------------------------------------------------------------- WS 通道
from app.turn.session import Session  # noqa: F401
from app.turn.ws import (  # noqa: F401
    preview_voice, render_say, stream_engine_tts, stream_pcm, ws_handler,
)

# ---------------------------------------------------------------- 导演编排
from app.director.orchestrate import (  # noqa: F401
    _brief_mainline, _director_context, _director_engine, _director_enabled,
    _director_evaluate, _director_hush, _director_inject, _director_kick,
    _director_reply, director_watch,
)

# ---------------------------------------------------------------- 语音端点
from app.http.voice import (  # noqa: F401
    busy_endpoint, health_endpoint, hold_endpoint, interrupt_endpoint,
    mic_endpoint, mic_wav_endpoint, mute_endpoint, nudge_endpoint,
    phase_endpoint, session_info, subtitle_endpoint,
)


def _selfcheck():
    """启动自检：关键名字缺一个就不启动。

    宁可起不来，也不要带着半条命上线 —— 语音哑了比报错难查得多。
    """
    need = ("SHOW", "ACT", "ENGINE", "Session", "current_phase", "set_phase",
            "is_filler", "is_muted", "rtc_loop", "ws_handler", "build_prompt",
            "handle_delegate", "get_show_engine", "_pump", "_broadcast",
            # 每个路由的处理函数都必须在 —— 挂了一个不存在的名字，
            # 服务会直接起不来（控制台的「关我的麦」就这么哑过一次）
            "health_endpoint", "interrupt_endpoint", "phase_endpoint",
            "mute_endpoint", "hold_endpoint", "mic_endpoint", "subtitle_endpoint",
            "busy_endpoint", "nudge_endpoint", "mic_wav_endpoint")
    missing = [n for n in need if n not in globals()]
    if missing:
        print("✗ 启动自检失败，缺这些：%s" % ", ".join(missing), file=_sys.stderr)
        print("  这些名字通常是重构时被误删的。先修好再启动。", file=_sys.stderr)
        raise SystemExit(1)
