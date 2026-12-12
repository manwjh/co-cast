# -*- coding: utf-8 -*-
"""/rtc wire 协议的唯一真源。

这里放的是**对话协议**（事件名、finish code、features、会话相位），
不是语音协议。任何要拿这些字符串做判断的代码都只许从这里引用。

规则：
  - 云端加新事件时先在这里登记；`KNOWN_EVENTS` 之外的会被当未知事件报警；
  - 本模块是纯常量，零依赖。
"""

from __future__ import annotations

# ---------------------------------------------------------------- 下行事件（服务端 → 客户端）

EV_SESSION_CREATED = "session.created"
EV_SESSION_READY = "session.ready"
EV_SESSION_CONFIG_APPLIED = "session.config.applied"
EV_SESSION_CONFIG_PATCHED = "session.config.patched"
EV_SESSION_STATE = "session.state"
EV_RESPONSE_CREATED = "response.created"
EV_RESPONSE_AUDIO_STARTED = "response.audio_started"
EV_SPEECH_TEXT = "speech.text"      # speech_text=true 时，每段音频前回声该段将要朗读的确切文本
EV_RESPONSE_DONE = "response.done"
EV_RESPONSE_CANCELED = "response.canceled"
EV_TEXT = "text"
EV_FINISH_TEXT = "finish_text"
EV_LLM_DELTA = "llm.delta"
EV_LLM_REASONING = "llm.reasoning"   # 仅 send_reasoning=true 时下发
EV_AGENT_THINKING = "agent.thinking"
EV_ASSIST_REQUEST = "assist.request"
EV_ASSIST_CANCELED = "assist.canceled"
# pull 契约（features=assist.pull）：端侧存正文、只报摘要，/rtc 按需拉。
EV_ASSIST_DONE = "assist.done"
EV_ASSIST_FETCH = "assist.fetch"
EV_ASSIST_CONTENT = "assist.content"
EV_ASSIST_FETCH_FAILED = "assist.fetch.failed"
# 全局时间（features=clock）：时钟域握手、周期同步、VAD 段元数据。
EV_CLOCK_ACK = "clock.ack"
EV_CLOCK_PONG = "clock.pong"
EV_CANCEL_ACK = "cancel.ack"
EV_INPUT_IGNORED = "input.ignored"
EV_INPUT_REJECTED = "input.rejected"
EV_SESSION_INJECTED = "session.injected"
EV_DONE = "done"          # 兼容收尾帧：某些路径补发 done 而非 response.done
EV_FINISH = "finish"      # 会话终止帧（带 code）
EV_ERROR = "error"        # 标准错误帧

# ---------------------------------------------------------------- 上行事件（客户端 → 服务端）

EV_SESSION_CONFIGURE = "session.configure"      # 一次性、必填（含 prompt）
EV_SESSION_CONFIG_PATCH = "session.config.patch"
EV_FINISH_AUDIO = "finish_audio"
EV_CANCEL = "cancel"
EV_ASSIST_RESULT = "assist.result"
EV_ASSIST_PROGRESS = "assist.progress"          # 委托进行中的进度事实（Live 暂未发送）
EV_SESSION_INJECT = "session.inject"
EV_SESSION_INTERRUPT = "session.interrupt"
# 全局时间（features=clock）：控制事件，configure 之前也受理。
EV_CLOCK_HELLO = "clock.hello"
EV_CLOCK_PING = "clock.ping"
EV_AUDIO_META = "audio.meta"                     # VAD 段起止（phase=start/end）

# ---------------------------------------------------------------- finish code（会话终止原因）

FINISH_SUCCESS = "success"
FINISH_INPUT_TIMEOUT = "input_timeout"
FINISH_BUSY = "busy"                        # 同 token 已有别的会话 / 并发上限
FINISH_CONFIG_REQUIRED = "config_required"  # 默认 30s 内没 configure / 缺 prompt
FINISH_RATE_LIMITED = "rate_limited"
FINISH_INVALID_INPUT = "invalid_input"
FINISH_SERVICE_ERROR = "service_error"
FINISH_REPLACED = "replaced"                # 同一 conversation_id 被另一连接接管（4001）

# 平台例行收尾：降级为 INFO，不算故障。
FINISH_NORMAL = frozenset({FINISH_SUCCESS, FINISH_INPUT_TIMEOUT})

# ---------------------------------------------------------------- features（连接时 ?features= 协商）

FEATURE_ASSIST = "assist"                          # 反向求助 + in-band 控制面
FEATURE_ASSIST_PULL = "assist.pull"                # 委托结果留端侧，摘要 + 按需 fetch
FEATURE_CLOCK = "clock"                            # 全局时间：clock.hello/ping + audio.meta
FEATURE_HOLD = "hold"                              # 用户开口即暂停下行音频（依赖 clock）
FEATURE_AUDIO_STARTED = "audio_started"            # response.audio_started 音频门
FEATURE_TURN_ID = "turn_id"
FEATURE_SEQ = "seq"
FEATURE_CANCEL_ACK = "cancel_ack"
FEATURE_PLAYED_MS_TRUNCATE = "played_ms_truncate"
FEATURE_INPUT_IGNORED = "input_ignored"

# ---------------------------------------------------------------- 上行编码（连接时 ?codec= 协商）
# v6：一个二进制帧 = 一个 Opus 包；实际编码看 capabilities.audio 的协商结果。
CODEC_PCM = "pcm"
CODEC_OPUS = "opus"
CODECS = (CODEC_PCM, CODEC_OPUS)

# ---------------------------------------------------------------- 编排模式（session.configure.mode）
# 决定「ASR 之后走哪条腿」，与 input/output 正交（rtc.md §4.8）。
# 服务端从 0.9.0 起在 session.created.capabilities.modes 里列出支持的取值；
# 缺席表示老 v6 网关，只能退回 bypass_llm 语义（见 adapters/xknot_rtc.py）。

MODE_CONVERSATION = "conversation"   # 现状对话：决策核心（Call1+Call2）
MODE_TRANSCRIBE = "transcribe"       # 聆听记录：只转写，不调 LLM/TTS，不写 history
MODE_TRANSLATE = "translate"         # 翻译：翻译模板，无 Call 1，不写 history
MODE_REPEAT = "repeat"               # 复读：转写原样交 TTS（无 audio 时退化为 transcribe）
MODES = (MODE_CONVERSATION, MODE_TRANSCRIBE, MODE_TRANSLATE, MODE_REPEAT)
DEFAULT_MODE = MODE_CONVERSATION

# translate_style：turn = finish_audio 后整句翻；sentence = 每个 ASR 定稿句即翻。
TRANSLATE_STYLE_TURN = "turn"
TRANSLATE_STYLE_SENTENCE = "sentence"
TRANSLATE_STYLES = (TRANSLATE_STYLE_TURN, TRANSLATE_STYLE_SENTENCE)

# ---------------------------------------------------------------- 会话相位（session.state.phase）

PHASE_LISTENING = "listening"
PHASE_RESPONDING = "responding"
PHASE_AWAITING = "awaiting"      # 委托等待期（等 assist.result）
PHASE_DECIDING = "deciding"      # 服务端内部瞬态，客户端不应收到

# ---------------------------------------------------------------- 汇总表

# 适配器/mock/probe 认识的全部下行事件。新事件先登记，否则会被当未知事件报警。
KNOWN_EVENTS = frozenset({
    EV_SESSION_CREATED, EV_SESSION_READY,
    EV_SESSION_CONFIG_APPLIED, EV_SESSION_CONFIG_PATCHED,
    EV_SESSION_STATE, EV_RESPONSE_CREATED, EV_RESPONSE_AUDIO_STARTED,
    EV_SPEECH_TEXT, EV_RESPONSE_DONE, EV_RESPONSE_CANCELED, EV_DONE,
    EV_TEXT, EV_FINISH_TEXT, EV_LLM_DELTA, EV_LLM_REASONING, EV_AGENT_THINKING,
    EV_ASSIST_REQUEST, EV_ASSIST_CANCELED,
    EV_CLOCK_ACK, EV_CLOCK_PONG,
    EV_CANCEL_ACK, EV_INPUT_IGNORED, EV_INPUT_REJECTED, EV_SESSION_INJECTED,
    EV_ASSIST_FETCH, EV_FINISH, EV_ERROR,
})

# 早期门面/错误路径用过的 error 别名。判断「是错误吗」时一起认。
ERROR_ALIASES = frozenset({EV_ERROR, EV_INPUT_REJECTED, "failed", "exception"})
