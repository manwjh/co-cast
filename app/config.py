# -*- coding: utf-8 -*-
"""应用配置单点：引擎 / 音频 / 行为开关都在这里读。

用惰性属性（每次访问读 env），测试里「先 set env 再 import」就能生效。
每个变量只写一个默认值 —— 同一变量两处不同默认值会互相打脸。
工具与适配器的私有调试开关（MOCK_* / DSH_*）就近读，不在这里汇总。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from agentic_rtc.protocol import CODEC_OPUS, CODECS

ROOT = Path(__file__).resolve().parent.parent

_TRUE = ("1", "true", "yes", "on")


def _load_env_file(path: Path) -> None:
    """补读项目根的 .env（`KEY=VALUE` / `export KEY=VALUE`），只补**没设置**的变量。

    .env.example 一直写着「复制成 .env」，但此前没有任何代码读它：用 launcher
    起来的 server 继承的是 LaunchServices 的干净环境，终端里 export 的开关
    （比如 VOICE_SPEECH_TEXT）根本进不到进程里。真实环境变量优先于 .env。
    """
    try:
        lines = path.read_text("utf-8").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        if not key:
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        os.environ.setdefault(key, val)


_load_env_file(ROOT / ".env")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in _TRUE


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
        """带外凭据兜底：音频服务启动时会在 state 目录写一份 rtc.json。

        路径跟 state_file 走，测试沙盒把 LIVE_STATE_FILE 指到临时目录时，
        凭据也一并隔离，不会覆盖真实文件。
        """
        try:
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

    @property
    def speech_text(self) -> bool:
        """session.configure.speech_text：下行在每段音频前回声该段将要朗读的确切文本。

        仅用于观察音频输出，默认关闭（原行为完全不变）。
        """
        return _bool("VOICE_SPEECH_TEXT", False)

    @property
    def features(self) -> str:
        """连接时协商的 features（逗号分隔）。"""
        return os.environ.get(
            "VOICE_FEATURES",
            "assist,assist.pull,clock").strip()

    @property
    def features_remove(self) -> str:
        """强制移除的 features（逗号分隔），优先级高于一切来源。

        `hold` 的语义是「用户开口即暂停下行音频」——表现为一采集到语音就
        立刻打断 AI。rtc.json 的 base 里可能硬编码了 `features=…,hold`，
        光改 `features` 默认值不够；这里显式移除，且可被环境变量覆盖。
        要恢复 hold 就设 VOICE_FEATURES_REMOVE=""。
        """
        return os.environ.get("VOICE_FEATURES_REMOVE", "hold").strip()

    @property
    def rtc_codec(self) -> str:
        """上行编码：opus（默认）/ pcm。

        v6 以 `session.created.capabilities.audio.uplink.codec` 为准；
        本机没装 libopus 时先选 PCM，协商不一致会明确报错。
        """
        v = (os.environ.get("VOICE_CODEC") or CODEC_OPUS).strip().lower()
        return v if v in CODECS else CODEC_OPUS

    @property
    def rtc_output_codec(self) -> str:
        """下行编码：opus（默认）/ pcm。

        `output_codec=opus` 下发 48 kHz 裸包（20 ms/包）；v6 以
        `capabilities.audio.downlink.codec` 为准。本机没 libopus 时先选 PCM，
        与上行独立协商。
        """
        v = (os.environ.get("VOICE_OUTPUT_CODEC") or CODEC_OPUS).strip().lower()
        return v if v in CODECS else CODEC_OPUS

    @property
    def max_tokens(self) -> int:
        return _int("RTC_MAX_TOKENS", 1024)

    # ---- 行为开关 ----
    @property
    def vad_backend(self) -> str:
        """本地端点判定后端：silero / energy / off。

        默认 silero；onnxruntime 或模型不可用时自动降级 energy。
        `off` 只关**端点判定**，上行前处理里的门控 VAD 仍会跑。
        实际生效的后端看 /__health 的 vad.actual。
        """
        return os.environ.get("VAD_BACKEND") or "silero"

    @property
    def audio_enhance(self) -> str:
        """上行前处理：spectral（默认）/ off。

        默认开：多 20ms 延迟，换掉工频/啸叫这类稳态噪声
        （实测 50Hz 工频 SNR +6~8 dB、人声保真 0.98）。
        宽带噪声（白噪/风扇）收益很小，甚至可能反效果。
        `off` 只关「谱减 + 门控 + AGC」，帧级静音门（NOISE_GATE_DB）
        仍会跑；要彻底透传得把它也设到 -120。
        """
        v = (os.environ.get("AUDIO_ENHANCE") or "spectral").strip().lower()
        return v if v in ("off", "spectral") else "spectral"

    @property
    def audio_debug(self) -> bool:
        """观测开关：上行体检日志 + 异常留证 + 客户端帧级探针。不改音频内容。"""
        return _bool("AUDIO_DEBUG", False)

    @property
    def vad_silence_ms(self) -> int:
        """说「完了」要连续静音多久。

        550ms 稳；再短会更快开口，但会把自然停顿切成两段。
        实际会按 VAD 后端的 hop 量化（silero 32ms / energy 20ms）。
        """
        return _int("VAD_MIN_SILENCE_MS", 550)

    @property
    def noise_gate_db(self) -> float:
        """上行帧级静音门：低于此 dBFS 的帧替换成全零再送引擎。

        没人说话时麦克风底噪约 -45~-54 dBFS，服务端 VAD 会当成语音，
        ASR 于是在无人声输入上脑补出文本。填零后服务端才判得出「没在说」。
        实现带 3 dB 回滞 + 5 帧（100ms）拖尾，避免门槛附近逐帧翻转。
        量的是前处理后的电平；设到 -120 等于关闭（彻底透传的最后一层）。
        """
        return _float("NOISE_GATE_DB", -42.0)

    @property
    def turn_timeout(self) -> float:
        """扣了扳机一直没出声，多久算卡住（秒）。"""
        return _float("LIVE_TURN_TIMEOUT", 20.0)

    @property
    def research_reuse_s(self) -> float:
        """同一问题在这个窗口内重复问，直接复用知识库结论（0 = 关闭）。

        一场里「刚才不是查过吗」很常见；实测 14 次委托有 3 次逐字重复，
        白花 45–147s。窗口内天气/股价这类时效数据仍算新鲜；窗口外重新查。
        """
        return _float("LIVE_RESEARCH_REUSE_S", 600.0)

    # ---- 自动翻图（show/cues.py，端侧规则，不启 DSH）----

    @property
    def auto_cue(self) -> bool:
        """按 cue 自动翻图。没有 slides.json 的场次自然静默。"""
        return _bool("LIVE_AUTOCUE", True)

    @property
    def auto_cue_dwell(self) -> float:
        """一张图至少停多久（秒）。宁可停，不可乱跳。"""
        return _float("LIVE_AUTOCUE_DWELL", 8.0)

    @property
    def auto_cue_cooldown(self) -> float:
        """翻完冷却（秒），防同一段话连着翻两张。"""
        return _float("LIVE_AUTOCUE_COOLDOWN", 3.0)

    @property
    def auto_cue_hold(self) -> float:
        """手动切图/切版面后，自动翻图暂停多久（秒）。"""
        return _float("LIVE_AUTOCUE_HOLD", 30.0)

    @property
    def turn_stall(self) -> float:
        """出声之后音频停多久算卡住（秒）。

        6 秒：流式 TTS 的块间隔远小于这个数；用户自己说话的时间会被
        `last_user_speech` 扣掉，不会误伤 hold。
        """
        return _float("LIVE_TURN_STALL", 6.0)

    @property
    def decision_grace(self) -> float:
        """交完转写后等服务端「开一轮」的宽限（秒）。

        none 决策不发任何事件；过了这个点就认为这一句是空转，保持聆听。
        """
        return _float("LIVE_DECISION_GRACE", 2.5)

    @property
    def engine_stuck(self) -> float:
        """引擎说自己在 waiting/responding、本地却已经没有回合：多久算卡死（秒）。

        assist 被取消/打断后，网关偶尔没退回 listening，之后的输入全被
        input_ignored —— 表现就是「转写出来了，她一直不回」。没有上限时
        只能等平台把会话关掉（实测拖到 198s）。到点主动关会话让 supervisor 重连。
        """
        return _float("LIVE_ENGINE_STUCK", 20.0)

    @property
    def idle_refresh(self) -> float:
        """常开流多久没有动静就主动续期（秒）。

        平台按「收到上行」计空闲，约 60s 踢线；留 10s 余量。
        只在真正安静（无回合/无委托/无播放）时触发。
        """
        return _float("LIVE_IDLE_REFRESH", 50.0)

    @property
    def keepalive(self) -> float:
        """回合/委托在跑时的静音保活间隔（秒）。

        委托可能查几十秒，不往引擎顶帧的话，平台 60s「没收到上行」就踢线。
        """
        return _float("LIVE_KEEPALIVE", 20.0)

    @property
    def rtc_setup_deadline(self) -> float:
        """常开流（重）建的超时看门狗（秒）。

        正常建流 1 秒上下；服务器重启期 open() 可能挂住（连接被半接受、
        首帧不来，超时没按预期触发）。supervisor 靠它强制 cancel + 重试，
        否则音频通道会永久冻结。必须大于 open() 三段超时之和
        （连接 20s + session.created 20s + session.ready 20s）。
        """
        return _float("LIVE_RTC_SETUP_DEADLINE", 90.0)

    @property
    def state_file(self) -> Path:
        return Path(os.environ.get("LIVE_STATE_FILE")
                    or (ROOT / ".private" / "state.json"))

    @property
    def sessions_dir(self) -> Path:
        return Path(os.environ.get("LIVE_SESSIONS_DIR") or (ROOT / "sessions"))

    # ---- 天空（开口处天气/时间联动，见 app/http/sky.py）----
    @property
    def sky_lat(self) -> float:
        """天空默认位置纬度（北纬正）。"""
        return _float("LIVE_SKY_LAT", 22.54)

    @property
    def sky_lon(self) -> float:
        """天空默认位置经度（东经正）。"""
        return _float("LIVE_SKY_LON", 114.06)

    @property
    def sky_name(self) -> str:
        """天空默认位置的显示名。"""
        return os.environ.get("LIVE_SKY_NAME", "深圳")

    @property
    def sky_ttl(self) -> float:
        """天气缓存秒数：别每次页面刷新都打外网。"""
        return _float("LIVE_SKY_TTL", 600.0)

    # ---- 本地视觉感知（Cactus Mirage worker，见 tools/vision_worker.py）----
    @property
    def vision_enabled(self) -> bool:
        """是否启用本地视觉感知。worker 没起时 /__vision 会回 503。"""
        return _bool("VISION_ENABLED", False)

    @property
    def vision_worker(self) -> str:
        """Cactus worker 的基地址。"""
        return os.environ.get("VISION_WORKER", "http://127.0.0.1:8766")

    # ---- 替身 ----
    @property
    def mock_api_key(self) -> str:
        return os.environ.get("XKNOT_RTC_API_KEY", "")

    # ---- 派生：从 VOICE_ENGINE 的 query 里抠 token ----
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
        """给 /__health 或调试用：一眼看清当前配置（不含 token）。"""
        return {
            "stage_port": self.stage_port,
            "engine": self.engine.split("?")[0].split("://")[-1] or "local",
            "has_token": bool(self.token_or()),
            "language": self.language,
            "vad_backend": self.vad_backend,
            "audio_enhance": self.audio_enhance,
            "audio_debug": self.audio_debug,
            # 下行逐段朗读文本回声：开着才会收到 speech.text，观测台才有那几行日志。
            "speech_text": self.speech_text,
            # 上下行编码的**意愿**；实际值看 /__health 的 engine_protocol。
            "codec": self.rtc_codec,
            "output_codec": self.rtc_output_codec,
        }


cfg = Config()
