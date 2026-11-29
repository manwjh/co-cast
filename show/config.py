# -*- coding: utf-8 -*-
"""
配置单点。所有环境变量在这里读，别处引用 cfg.xxx。

用**惰性属性**（每次访问读 env）而不是 import 时冻结——
这样测试里"先 set env 再 import/reload"的语义和以前完全一致，
迁移不会改变任何行为。

同一变量出现两处不同默认值，是今晚之前反复出问题的根源之一；
这里每个变量只写一个默认值。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _bool(name: str, default: bool) -> bool:
    return os.environ.get(name, "1" if default else "0") == "1"


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


class Config:
    # ---- 端口 ----
    @property
    def stage_port(self) -> int:
        # 历史包袱：live.py 曾用 LIVE_PORT，统一到 LIVE_STAGE_PORT，
        # 但留 LIVE_PORT 作别名，别让旧脚本突然断掉。
        return _int("LIVE_STAGE_PORT", _int("LIVE_PORT", 8765))

    @property
    def audio_port(self) -> int:
        return _int("LIVE_AUDIO_PORT", 8766)

    # ---- 引擎 ----
    @property
    def engine(self) -> str:
        return os.environ.get("VOICE_ENGINE") or "local"

    @property
    def token(self) -> str:
        return os.environ.get("VOICE_TOKEN", "")

    @property
    def uri(self) -> str:
        return os.environ.get("VOICE_URI", "")

    @property
    def language(self) -> str:
        return os.environ.get("VOICE_LANGUAGE", "zh")

    @property
    def prompt(self) -> str | None:
        return os.environ.get("VOICE_PROMPT") or None

    @property
    def voice(self) -> str | None:
        return os.environ.get("VOICE_VOICE") or None

    @property
    def say_voice(self) -> str:
        return os.environ.get("LIVE_VOICE", "")

    @property
    def agent_tool(self) -> bool:
        return _bool("VOICE_AGENT_TOOL", True)

    @property
    def deep(self) -> bool:
        return _bool("VOICE_DEEP", False)

    # ---- 行为开关 ----
    @property
    def echo(self) -> bool:
        return _bool("LIVE_ECHO", True)

    @property
    def idle_kick(self) -> float:
        return _float("LIVE_IDLE_KICK", 0.0)

    @property
    def max_kicks(self) -> int:
        return _int("LIVE_MAX_KICKS", 6)

    @property
    def vad_backend(self) -> str:
        return os.environ.get("VAD_BACKEND") or "silero"

    @property
    def vad_silence_ms(self) -> int:
        # 说"完了"要连续静音多久。550 是稳的；往下压能更快开口，
        # 但太短会把主持人的自然停顿切成两段。
        return _int("VAD_MIN_SILENCE_MS", 550)

    @property
    def handoff(self) -> bool:
        return _bool("LIVE_HANDOFF", False)

    # ---- 存储 ----
    @property
    def state_file(self) -> Path:
        return Path(os.environ.get("LIVE_STATE_FILE")
                    or (ROOT / ".private" / "state.json"))

    @property
    def sessions_dir(self) -> Path:
        return Path(os.environ.get("LIVE_SESSIONS_DIR") or (ROOT / "sessions"))

    # ---- 替身 ----
    @property
    def mock_api_key(self) -> str:
        return os.environ.get("XKNOT_RTC_API_KEY", "")

    # ---- 派生：从 VOICE_ENGINE 的 query 里抠 token（三处重复过，收成一处）----
    def token_from_engine(self) -> str:
        spec = self.engine
        m = re.search(r"[?&]token=([^&]+)", spec)
        return m.group(1) if m else ""

    def token_or(self) -> str:
        """优先显式 VOICE_TOKEN，退到 VOICE_ENGINE 里的 token。"""
        return self.token or self.token_from_engine()

    def has_token(self) -> bool:
        return bool(self.token_or())

    def dump(self) -> dict:
        """给 /__health 或调试用：一眼看清当前配置。"""
        return {
            "stage_port": self.stage_port,
            "audio_port": self.audio_port,
            "engine": self.engine.split("?")[0].split("://")[-1] or "local",
            "has_token": bool(self.token_or()),
            "language": self.language,
            "vad_backend": self.vad_backend,
            "echo": self.echo,
            "handoff": self.handoff,
        }


cfg = Config()
