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
    def _rtc_file(self) -> tuple[str, str]:
        """带外凭据兜底：音频服务跑过一次会在 state 目录留一份 rtc.json。
        这样裸 `python3 server.py` 也能直接起，不用手动 export。

        路径跟 state_file 走（默认 .private/rtc.json）—— 测试沙盒把
        LIVE_STATE_FILE 指到临时目录时，凭据也一并隔离，不会再污染真实文件。"""
        try:
            import json
            d = json.loads((self.state_file.parent / "rtc.json").read_text("utf-8"))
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
        # 本地端点判定后端：silero / energy / off。
        # 默认 silero（神经网络，最准）：本地先把静音段判掉，挡住没人声的
        # 底噪段；onnxruntime/模型不可用时自动降级 energy。
        # `off` 只关**端点判定**；上行前处理里的门控 VAD 仍会跑（降级 energy）。
        # 实际跑的是哪个后端看 /__health 的 vad.actual，不要只看这个配置值。
        return os.environ.get("VAD_BACKEND") or "silero"

    @property
    def audio_enhance(self) -> str:
        """上行前处理：spectral（默认）/ off（只关这一层，静音门仍生效）。

        **默认开**：宁可多 20ms 延迟，也要把工频/啸叫这类稳态噪声先抠掉。
        实测（合成语音 + 噪声、AGC 关）50Hz 工频 SNR +6~8 dB、人声保真 0.98；
        宽带噪声（白噪/风扇粉红噪）只有 +0.1~0.4 dB、保真 0.72~0.95 ——
        那种环境开了收益很小，甚至有反效果。

        要关就用 `AUDIO_ENHANCE=off`。注意 off 只关「谱减 + 门控 + AGC」这一层，
        帧级静音门（NOISE_GATE_DB）仍会跑；要彻底透传得再把它设到 -120。
        """
        v = (os.environ.get("AUDIO_ENHANCE") or "spectral").strip().lower()
        return v if v in ("off", "spectral") else "spectral"

    @property
    def audio_debug(self) -> bool:
        # 观测开关：开上行体检日志 + 异常自动留证 + 客户端帧级探针。
        # 不影响任何音频内容，只多写日志和 wav。
        return _bool("AUDIO_DEBUG", False)

    @property
    def vad_silence_ms(self) -> int:
        # 说"完了"要连续静音多久。550 是稳的；往下压能更快开口，
        # 但太短会把主持人的自然停顿切成两段。
        # 实际会按 VAD 后端的 hop 量化：silero 32ms、energy 20ms
        # （550ms → 18 个 silero 判决 = 576ms）。
        return _int("VAD_MIN_SILENCE_MS", 550)

    @property
    def noise_gate_db(self) -> float:
        # 上行静音门控：帧电平低于此 dBFS 就替换成全零帧再送引擎。
        #
        # 根因（王哥报的"幽灵"）：没人说话时麦克风收进来的是 -45~-54 dBFS
        # 的底噪，服务端 VAD 把它判成"语音"→ 断句 → ASR 在没人声的输入上
        # 脑补出无意义文本。把低于阈值的帧填零，服务端才判得出"没在说"。
        #
        # 门控是「帧级」判定：轻声说话（-40 上下）保留、纯底噪（-45 以下）
        # 填零。和 mic.py 的「电平过低告警」是两套独立机制，阈值不必对齐。
        # 实现带 3 dB 回滞 + 5 帧（100ms）拖尾，避免门槛附近一帧一帧地翻。
        # **量的是前处理后的电平**（enhancer 之后、送引擎之前）；开了谱减/AGC
        # 时，它不等于麦克风原始电平 —— 关掉 AUDIO_ENHANCE 时才是同一个域。
        # 设到 -120（或更负）等于关闭门控 —— 这是「彻底透传」的最后一层。
        return _float("NOISE_GATE_DB", -42.0)

    @property
    def handoff(self) -> bool:
        return _bool("LIVE_HANDOFF", False)

    @property
    def turn_timeout(self) -> float:
        # 扣了扳机一直没出声，多久算卡住（秒）。e2e 用短值验证 none。
        return _float("LIVE_TURN_TIMEOUT", 20.0)

    @property
    def turn_stall(self) -> float:
        # 出声之后音频停多久算卡住（秒）。
        return _float("LIVE_TURN_STALL", 12.0)

    @property
    def decision_grace(self) -> float:
        # v5：交完转写后等服务端“开一轮”的宽限（秒）。none 决策不发任何事件，
        # 过了这个点就认为这一句是空转，保持聆听，不开轮次。
        return _float("LIVE_DECISION_GRACE", 2.5)

    @property
    def idle_refresh(self) -> float:
        # 常开流多久没有动静就主动续期（秒）。平台按「收到上行」计空闲，
        # ~60s 会踢线；留 10s 余量。只在真正安静（无回合/无委托）时触发。
        return _float("LIVE_IDLE_REFRESH", 50.0)

    @property
    def keepalive(self) -> float:
        # 回合/委托在跑时的静音保活间隔（秒）。委托可能查几十秒，
        # 不往引擎顶帧的话，平台 60s「没收到上行」就把会话踢了。
        return _float("LIVE_KEEPALIVE", 20.0)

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
            "audio_enhance": self.audio_enhance,
            "audio_debug": self.audio_debug,
            "echo": self.echo,
            "handoff": self.handoff,
        }


cfg = Config()
