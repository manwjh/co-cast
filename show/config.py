# -*- coding: utf-8 -*-
"""
配置单点。所有环境变量在这里读，别处引用 cfg.xxx。

用**惰性属性**（每次访问读 env），测试里"先 set env 再 import"就能生效。
每个变量只写一个默认值 —— 同一变量两处不同默认值会互相打脸。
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
        return _int("LIVE_STAGE_PORT", 8765)

    # ---- 引擎 ----
    @staticmethod
    def _rtc_file() -> tuple[str, str]:
        """带外凭据兜底：音频服务跑过一次会在 .private/rtc.json 留一份。
        这样裸 `python3 server.py` 也能直接起，不用手动 export。"""
        try:
            import json
            d = json.loads((ROOT / ".private" / "rtc.json").read_text("utf-8"))
            base = (d.get("base") or "").replace("https://", "wss://")
            tok = d.get("token") or ""
            if base and tok:
                return base, tok
        except Exception:
            pass
        return "", ""

    @property
    def engine(self) -> str:
        v = os.environ.get("VOICE_ENGINE")
        if v:
            return v
        base, tok = self._rtc_file()
        if base and tok:
            return "xknot://%s?token=%s" % (base, tok)
        return "local"

    @property
    def token(self) -> str:
        v = os.environ.get("VOICE_TOKEN")
        if v:
            return v
        return self._rtc_file()[1]

    @property
    def uri(self) -> str:
        return os.environ.get("VOICE_URI", "")

    @property
    def language(self) -> str:
        return os.environ.get("VOICE_LANGUAGE", "auto")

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
        return os.environ.get("VAD_BACKEND") or "off"

    @property
    def vad_silence_ms(self) -> int:
        # 说"完了"要连续静音多久。550 是稳的；往下压能更快开口，
        # 但太短会把主持人的自然停顿切成两段。
        return _int("VAD_MIN_SILENCE_MS", 550)

    @property
    def handoff(self) -> bool:
        return _bool("LIVE_HANDOFF", False)

    @property
    def director(self) -> bool:
        # 导演自主化的初始默认值（env LIVE_DIRECTOR）。控制台开关切的是
        # state.json 里的 director 字段，这里只决定第一次启动时的默认。
        return _bool("LIVE_DIRECTOR", False)

    @property
    def director_cooldown(self) -> float:
        # 冷场多久才让导演观察一次（秒）。太小会频繁调 DSH、太大会显得木。
        return _float("LIVE_DIRECTOR_COOLDOWN", 8.0)

    @property
    def director_tick(self) -> float:
        # 导演观察周期（秒）。
        return _float("LIVE_DIRECTOR_TICK", 4.0)

    @property
    def director_hush(self) -> bool:
        # 纠偏打断：她开口后持续太久（可能跑题/卡壳），让导演判断是否
        # 打断 + 注入纠偏。风险高（可能误伤正常长回答），单独开关，默认关。
        return _bool("LIVE_DIRECTOR_HUSH", False)

    @property
    def director_hush_after(self) -> float:
        # 她持续说多久（秒）才让导演考虑打断纠偏。设长一点，别误伤。
        return _float("LIVE_DIRECTOR_HUSH_AFTER", 30.0)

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
            "engine": self.engine.split("?")[0].split("://")[-1] or "local",
            "has_token": bool(self.token_or()),
            "language": self.language,
            "vad_backend": self.vad_backend,
            "echo": self.echo,
            "handoff": self.handoff,
        }


cfg = Config()
