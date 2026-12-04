# -*- coding: utf-8 -*-
"""/rtc wire 协议的唯一真源（protocol v5）。

`/rtc` 不是一个纯语音引擎，而是一个把 ASR→LLM→TTS 编排成「听—想—说」的
**组合虚拟模型**（云端端到端智能语音服务）。所以这里的字符串是**对话协议**，
不是语音协议：事件名、finish code、features、会话相位都归这里管。

规则：
  - 任何要拿事件名/状态名/features/code 做判断的代码，**只允许从这里引用**，
    不得再硬编码字符串字面量；
  - 云端加新事件时，先在这里登记；`KNOWN_EVENTS` 之外的都会被当未知事件报警；
  - 本模块是纯常量，零依赖（不 import app/voice 内部任何东西）。

协议权威文档：`xknot_tools_api/doc/rtc.md`（v5 · LLM 决策核心）。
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
EV_RESPONSE_DONE = "response.done"
EV_RESPONSE_CANCELED = "response.canceled"
EV_TEXT = "text"
EV_FINISH_TEXT = "finish_text"
EV_LLM_DELTA = "llm.delta"
EV_LLM_REASONING = "llm.reasoning"   # 仅 send_reasoning=true 时下发（推理过程文本）
EV_AGENT_THINKING = "agent.thinking"
EV_ASSIST_REQUEST = "assist.request"
EV_ASSIST_CANCELED = "assist.canceled"
EV_CANCEL_ACK = "cancel.ack"
EV_INPUT_IGNORED = "input.ignored"
EV_DONE = "done"          # 兼容收尾帧：某些门面/路径补发 done 而非 response.done
EV_FINISH = "finish"      # 会话终止帧（带 code）
EV_ERROR = "error"        # 标准错误帧

# ---------------------------------------------------------------- 上行事件（客户端 → 服务端）

EV_SESSION_CONFIGURE = "session.configure"      # 一次性、必填（含 prompt）
EV_SESSION_CONFIG = "session.config"            # 旧协议门面的配置帧
EV_SESSION_CONFIG_PATCH = "session.config.patch"
EV_FINISH_AUDIO = "finish_audio"
EV_CANCEL = "cancel"
EV_ASSIST_RESULT = "assist.result"
EV_SESSION_INJECT = "session.inject"
EV_SESSION_INTERRUPT = "session.interrupt"

# ---------------------------------------------------------------- finish code（会话终止原因）

FINISH_SUCCESS = "success"
FINISH_INPUT_TIMEOUT = "input_timeout"
FINISH_BUSY = "busy"                        # 同 token 已有别的会话 / 并发上限
FINISH_CONFIG_REQUIRED = "config_required"  # 10s 内没 configure / 缺 prompt
FINISH_RATE_LIMITED = "rate_limited"
FINISH_INVALID_INPUT = "invalid_input"
FINISH_SERVICE_ERROR = "service_error"
FINISH_REPLACED = "replaced"                # 同一 conversation_id 被另一连接接管（4001）

# 平台例行收尾：降级为 INFO，不算故障。
FINISH_NORMAL = frozenset({FINISH_SUCCESS, FINISH_INPUT_TIMEOUT})

# ---------------------------------------------------------------- features（连接时 ?features= 协商）

FEATURE_ASSIST = "assist"                          # 反向求助 + in-band 控制面
FEATURE_AUDIO_STARTED = "audio_started"            # response.audio_started 音频门
FEATURE_TURN_ID = "turn_id"
FEATURE_SEQ = "seq"
FEATURE_CANCEL_ACK = "cancel_ack"
FEATURE_PLAYED_MS_TRUNCATE = "played_ms_truncate"
FEATURE_INPUT_IGNORED = "input_ignored"

# ---------------------------------------------------------------- 会话相位（session.state.phase）

PHASE_LISTENING = "listening"
PHASE_RESPONDING = "responding"
PHASE_AWAITING = "awaiting"      # 委托等待期（等 assist.result）
PHASE_DECIDING = "deciding"      # 服务端内部瞬态（调用1 决策在途），客户端不应收到

# ---------------------------------------------------------------- 汇总表

# 适配器/mock/probe 认识的全部下行事件。新事件先登记，否则会被当未知事件报警。
KNOWN_EVENTS = frozenset({
    EV_SESSION_CREATED, EV_SESSION_READY,
    EV_SESSION_CONFIG_APPLIED, EV_SESSION_CONFIG_PATCHED,
    EV_SESSION_STATE, EV_RESPONSE_CREATED, EV_RESPONSE_AUDIO_STARTED,
    EV_RESPONSE_DONE, EV_RESPONSE_CANCELED, EV_DONE,
    EV_TEXT, EV_FINISH_TEXT, EV_LLM_DELTA, EV_LLM_REASONING, EV_AGENT_THINKING,
    EV_ASSIST_REQUEST, EV_ASSIST_CANCELED,
    EV_CANCEL_ACK, EV_INPUT_IGNORED, EV_FINISH, EV_ERROR,
})

# 历史兼容：早期门面/错误路径用过的 error 别名。判断「是错误吗」时一起认。
ERROR_ALIASES = frozenset({EV_ERROR, "failed", "exception"})

# 一轮回答的生命周期事件（出现即本轮开始/推进，用于 turn 归属）。
TURN_LIFECYCLE = frozenset({
    EV_RESPONSE_CREATED, EV_RESPONSE_AUDIO_STARTED, EV_FINISH_TEXT,
})

# 终止帧：收到即本轮结束。
TERMINAL_EVENTS = frozenset({EV_RESPONSE_DONE, EV_RESPONSE_CANCELED, EV_DONE, EV_FINISH})
