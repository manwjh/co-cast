# -*- coding: utf-8 -*-
"""
语音引擎的端口定义（Port）。

应用层只允许 import 这个文件，**永远不 import 任何厂商 SDK**。
换模型 = 新写一个 adapter + 改一行配置，应用代码不动。

事件流是一轮对话的全部产物，按到达顺序 yield：

    AsrFinal / TextDelta / Thinking / ToolCall / AudioStarted / AudioChunk /
    Done / Canceled
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import AsyncIterator, Protocol, runtime_checkable


# ---------------------------------------------------------------- 能力声明

@dataclass(frozen=True)
class Capabilities:
    """
    引擎自己承担哪些职责。应用据此决定自己的哪一层要让位。

    这是解耦里最容易漏掉的一半：只抽象"调用方式"不够，
    还要抽象"谁拥有哪个环节"，否则换引擎就会双保险变双阻塞。
    """

    owns_vad: bool = False
    owns_barge_in: bool = False
    owns_memory: bool = False     # 引擎自己保存多轮
    streaming_asr: bool = False   # ASR 出 partial
    streaming_tts: bool = False   # TTS 边生成边出音频
    text_in: bool = True          # 收文本
    text_out: bool = True         # 出文本
    audio_in: bool = True         # 收音频
    audio_out: bool = True        # 出音频

    sr_in: int = 16000
    sr_out: int = 24000
    # 这个引擎支持哪几种用法。不同模型的短板不一样，应用要按这个降级
    modes: tuple[str, ...] = ("full", "asr", "tts", "chat", "plan")

    def supports(self, mode: str) -> bool:
        return mode in self.modes


# ---------------------------------------------------------------- 请求

class Mode(str, enum.Enum):
    """三种用法。级联引擎往往三种都能干，这也是适配层要处理的分叉。"""
    FULL = "full"          # 语音进、语音出（含 LLM）
    CHAT = "chat"          # 文本进、语音出（含 LLM）——它自己想说话时用
    PLAN = "plan"          # 文本进、文本出（含 LLM）——开播前提炼素材用
    ASR = "asr"            # 语音进、文本出
    TTS = "tts"            # 文本进、语音出


@dataclass
class TurnRequest:
    mode: Mode = Mode.FULL
    pcm: bytes | None = None          # int16 little-endian mono
    sr: int = 16000
    text: str | None = None
    prompt: str | None = None         # 系统提示词（本轮覆盖）
    voice: str | None = None          # 音色
    language: str | None = None       # zh / en / auto
    image_b64: str | None = None       # 图片（base64），主 agent 有多模态时用
    image_mime: str | None = None      # image/png 等


# ---------------------------------------------------------------- 事件

@dataclass
class Event:
    pass


@dataclass
class SessionOpened(Event):
    session_id: str = ""
    features: tuple[str, ...] = ()
    limits: dict = field(default_factory=dict)


@dataclass
class AsrPartial(Event):        # 过程转写
    text: str = ""


@dataclass
class AsrFinal(Event):          # 定稿转写
    text: str = ""


@dataclass
class Thinking(Event):          # 快慢路由/工具阶段
    stage: str = ""


@dataclass
class ToolCall(Event):
    name: str = ""
    arguments: dict = field(default_factory=dict)


@dataclass
class TextDelta(Event):         # 回答正文增量
    text: str = ""


@dataclass
class AudioStarted(Event):      # 本轮第一片 PCM 前的标记（protocol v2）
    turn_id: str = ""
    content_index: int = 0


@dataclass
class AssistRequest(Event):
    call_id: str = ""
    task: str = ""
    deadline_ms: int = 0


@dataclass
class AssistCanceled(Event):
    call_id: str = ""


@dataclass
class SessionState(Event):
    phase: str = ""
    turn_id: str = ""
    pending_tools: int = 0


@dataclass
class AudioChunk(Event):
    pcm: bytes = b""
    sr: int = 24000


@dataclass
class ResponseDone(Event):      # 本轮说完
    status: str = "completed"
    audio_end_ms: int = 0      # 服务端已发送音频时长（不是客户端播放位置）
    dropped_input_ms: int = 0  # 回答期间被丢弃的上行音频
    canceled: bool = False


@dataclass
class ResponseCanceled(Event):
    reason: str = ""
    audio_end_ms: int = 0
    audio_end_ms_source: str = ""
    requested_played_ms: int | None = None
    clamped: bool = False
    played_estimate_ms: int | None = None
    buffered_ms: int | None = None
    truncated_text: str = ""
    truncated_approximate: bool = False
    cancel_ms: int = 0
    dropped_input_ms: int = 0


# ---------------------------------------------------------------- 端口

@runtime_checkable
class VoiceEngine(Protocol):
    """
    一个"能听—能想—能说"的引擎。

    生命周期：open() → 多次 turn() → close()
    每次 turn() 返回一个 async iterator，消费完即一轮结束。
    """

    name: str
    caps: Capabilities

    async def open(self) -> None: ...
    async def close(self) -> None: ...
    def turn(self, req: TurnRequest) -> AsyncIterator[Event]: ...
    async def cancel(self, played_ms: float | None = None,
                     reason: str = "client_cancel") -> None:
        """打断当前轮（barge-in）。引擎不支持时应当是 no-op。

        played_ms：从 response.audio_started 起**实际播放**的毫秒数；
        protocol v2 用它换 truncated_text / 上下文对齐。没有可靠时钟就不传。
        """
        ...


class EngineError(RuntimeError):
    """适配层统一抛这个，应用层不需要认识各家 SDK 的异常类型。

    可选 code 携带底层 WebSocket 的关闭码：code==1000 表示服务端
    「正常关闭」（会话到期/空闲踢线），应用层据此降级日志、不走告警。
    """

    def __init__(self, msg: str, code: int | None = None,
                 retry_after_ms: int | None = None):
        super().__init__(msg)
        self.code = code
        # protocol v2 finish: rate_limited/busy 会带 retry_after_ms，
        # supervisor 用它做退避；没有就是 None。
        self.retry_after_ms = retry_after_ms
