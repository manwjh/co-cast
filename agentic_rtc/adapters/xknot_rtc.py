# -*- coding: utf-8 -*-
"""
xknot_rtc 适配器。

它对外是「一个」虚拟模型（ASR→LLM→TTS 级联），所以适配层要处理：
**同一个 WS，多种用法。**

  FULL : input=audio|both, output=audio+text   （整轮托管；both=语音+键盘并行）
  ASR  : mode=transcribe（老网关：input=audio, output=text, bypass_llm）
  TTS  : mode=repeat    （老网关：input=text,  output=audio, bypass_llm）
  CHAT : mode=conversation, input=text, output=audio+text
  聆听/翻译 : mode=transcribe / mode=translate（rtc.md §4.8）

编排模式（`mode`）是 0.9.0 起的字段，服务端在 `capabilities.modes` 里声明支持面；
没有这个能力声明 = 老 v6 网关，适配器退回 `bypass_llm` 语义（translate 没有等价
别名，退回「conversation + 翻译 prompt」），见 `_plan_mode`。

应用层看不到这些，只看到 agentic_rtc.ports 里的 TurnRequest / 事件流。
依赖只有 websockets 和 app.config（装配参数）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import AsyncIterator

from ..ports import (
    AsrFinal, AsrPartial, AssistCanceled, AssistRequest, AudioChunk, AudioStarted,
    Capabilities, EngineError, Event, Mode, ResponseCanceled, ResponseDone,
    SessionOpened, SessionState, TextDelta, Thinking, TurnRequest, VoiceEngine,
)
from ..protocol import (
    EV_AGENT_THINKING, EV_ASSIST_CANCELED, EV_ASSIST_CONTENT, EV_ASSIST_DONE,
    EV_ASSIST_FETCH_FAILED, EV_ASSIST_REQUEST, EV_ASSIST_RESULT,
    EV_AUDIO_META, EV_CANCEL, EV_CANCEL_ACK, EV_CLOCK_HELLO, EV_CLOCK_PING,
    EV_DONE, EV_FINISH, EV_FINISH_AUDIO,
    EV_FINISH_TEXT, EV_INPUT_IGNORED, EV_INPUT_REJECTED, EV_LLM_DELTA,
    EV_RESPONSE_AUDIO_STARTED,
    EV_RESPONSE_CANCELED, EV_RESPONSE_CREATED, EV_RESPONSE_DONE,
    EV_SESSION_CONFIG_APPLIED, EV_SESSION_CONFIG_PATCH, EV_SESSION_CONFIG_PATCHED,
    EV_SESSION_CONFIGURE, EV_SESSION_CREATED, EV_SESSION_INJECT, EV_SESSION_INTERRUPT,
    EV_SESSION_READY, EV_SESSION_STATE,
    EV_SPEECH_TEXT, EV_TEXT, FEATURE_CLOCK,
    FINISH_BUSY, FINISH_CONFIG_REQUIRED,
    FINISH_INVALID_INPUT, FINISH_NORMAL, FINISH_RATE_LIMITED, FINISH_REPLACED,
    FINISH_SERVICE_ERROR,
    MODE_CONVERSATION, MODE_REPEAT, MODE_TRANSCRIBE, MODE_TRANSLATE, MODES,
    TRANSLATE_STYLE_TURN, TRANSLATE_STYLES,
)
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.config import cfg as _cfg

from ..downlink import DownlinkCodec
from ..opus import OpusError
from ..protocol import CODEC_OPUS
from ..uplink import UplinkCodec
from ..v6 import COMMAND_EVENTS, connection_state, new_command_id

try:                                   # websockets >= 13
    from websockets.asyncio.client import connect as ws_connect
except ImportError:                    # 旧版兜底
    from websockets.client import connect as ws_connect

try:                                   # websockets >= 10
    from websockets.protocol import State as _WsState
except ImportError:                    # 更老的版本只有 .closed
    _WsState = None

FRAME = 0.02

# 观测台日志类别：与 app.turn.core.KIND_CUE（"话"）对齐，归入「语音」页签。
# 适配器不 import 应用层（避免反向依赖），只对齐这个展示类别字面量。
_KIND_SPEECH = "话"


def _opt_int(v):
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _ws_open(ws) -> bool:
    """这条 WS 还活着吗；兼容 websockets 新旧实现的 state/closed 属性。"""
    if ws is None:
        return False
    state = getattr(ws, "state", None)
    if state is not None and _WsState is not None:
        return state is _WsState.OPEN
    closed = getattr(ws, "closed", None)
    if closed is not None:             # 老版本兜底
        return not closed
    return True


_adapter_logger = None


def _adapter_log():
    """适配器日志：复用 app 的 agentic-rtc 输出（进 agentic-rtc.log，观测台可见）。"""
    global _adapter_logger
    if _adapter_logger is None:
        try:
            from show.logging_setup import get as _get_logger
            _adapter_logger = _get_logger("agentic-rtc")
        except Exception:
            _adapter_logger = logging.getLogger("co-cast.agentic-rtc")
    return _adapter_logger


def _uri_param(uri: str, name: str) -> str:
    """URL 里显式写的某个 query 值。显式配置优先于默认值，不该被默默改掉。"""
    try:
        parts = urlsplit(uri)
        return str(dict(parse_qsl(parts.query)).get(name) or "")
    except ValueError:
        return ""


def _with_features(uri: str) -> str:
    features = _cfg.features
    remove = getattr(_cfg, "features_remove", "") or ""
    if not features and not remove:
        return uri
    parts = urlsplit(uri)
    q = dict(parse_qsl(parts.query))
    have = {x for x in (q.get("features") or "").split(",") if x}
    have.update(x for x in features.split(",") if x)
    # 强制移除（默认去掉 hold：不再「开口即暂停下行」）。rtc.json 的 base
    # 里可能硬编码了 hold，光改 features 默认值不够，这里显式减掉。
    for x in remove.split(","):
        have.discard(x.strip())
    q["features"] = ",".join(sorted(have))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q), parts.fragment))


class XknotRTC(VoiceEngine):
    name = "xknot-rtc"

    caps = Capabilities(
        owns_vad=False,
        owns_barge_in=True,
        owns_memory=True,
        streaming_asr=True,
        streaming_tts=True,
        sr_in=16000,
        sr_out=24000,
    )

    def __init__(self, uri: str, token: str, *, language: str = "zh",
                 prompt: str | None = None, voice: str | None = None,
                 speech_text: bool = False,
                 timeout: float = 20.0, open_timeout: float | None = None,
                 conversation_id: str = ""):
        self.uri = _with_features(uri)
        # /rtc v6 §9.7：conversation_id 是「对话」的身份，session_id 只是连接。
        # 一场直播一个 id，重连时带回来，服务端就能把 config/history 接上。
        self.conversation_id = conversation_id
        self.resumed = False
        self.history_turns = 0
        self.token = token
        self.language = language
        self.prompt = prompt
        self.voice = voice
        # 观察音频输出：下行在每段音频前回声该段将要朗读的确切文本。
        # 默认 False（不发送字段，原行为不变）；开启后 configure/patch 带上
        # speech_text:true，下行 speech.text 事件只记录日志、不参与业务。
        self.speech_text = bool(speech_text)
        self.timeout = timeout
        # WSS 握手单独设超时，避免偶发 TLS 挂起拖住重连。实测引擎网关握手
        # 约 2.5s（TLS + upgrade + 网关处理），3s 太紧——网关一忙就误判超时，
        # 反复打断重连。给 8s 留出余量，仍远小于 20s 的整连接超时。
        self.open_timeout = float(
            open_timeout if open_timeout is not None
            else (os.environ.get("RTC_OPEN_TIMEOUT") or 8.0))
        self._ws = None
        self._streamed = False
        self.session_id = ""
        self._buf: list[str] = []      # 上一轮没消费完的文本帧
        # protocol v2 握手/回执
        self.protocol_version = 1
        self.features: set[str] = set()
        self.capabilities: dict = {}
        # 服务端声明的编排模式（capabilities.modes）；空 = 老 v6 网关，没有 mode 字段。
        self.modes: tuple[str, ...] = ()
        # 常开流实际生效的编排模式（open_stream 的返回值也放在这里，便于观测）。
        self.stream_mode = ""
        self._legacy_mode_warned: set = set()
        self.rejected_features: dict = {}
        self.limits: dict = {}
        self.command_ids: dict[str, str] = {}
        self.session_request_id = ""
        self.config_applied: dict = {}
        self.unsupported: list = []
        self.invalid_fields: list = []
        self.configure_required = False
        self.configured = False
        self.configure_payload: dict = {}
        self._unsupported_logged: set = set()
        self.last_seq = 0
        self.current_turn_id = ""
        self.audio_active = False
        self.dropped_audio_frames = 0   # audio_started 之前被丢的二进制帧（可观测）
        self.finish_code = ""
        # features=clock：本条连接是否已经发过 clock.hello（重连要重发）。
        self.clock_bound = False
        # v6 上下行编码以 capabilities.audio 为准，与请求不一致就报错。
        self.uplink = UplinkCodec(_uri_param(self.uri, "codec") or _cfg.rtc_codec,
                                   logger=_adapter_log())
        self.downlink = DownlinkCodec(
            _uri_param(self.uri, "output_codec") or _cfg.rtc_output_codec,
            logger=_adapter_log())

    @property
    def codec(self) -> str:
        """本条连接**实际**在发的上行编码（pcm / opus）。"""
        return self.uplink.codec

    # ---------------- 连接 ----------------

    async def _drop_ws(self) -> None:
        """把当前连接**关掉**再丢引用，不是只把 `_ws` 置空。

        只置空的话，服务端那条会话还挂在旧连接上，只能等平台空闲超时回收。
        """
        ws, self._ws = self._ws, None
        self._streamed = False
        # 编解码器跟着连接走：重连是新的 Opus 流，旧状态（含不足一帧的尾巴）
        # 不带到新会话里。
        self.uplink.close()
        self.downlink.close()
        if ws is None:
            return
        try:
            await ws.close()
        except Exception:
            pass

    def _connect_url(self) -> str:
        """连接 URL：features 已在构造时拼好，这里补 codec 与 conversation_id。"""
        parts = urlsplit(self.uri)
        q = dict(parse_qsl(parts.query))
        q.update(self.uplink.query())
        q.update(self.downlink.query())
        if self.conversation_id:
            q["conversation_id"] = self.conversation_id
        return urlunsplit((parts.scheme, parts.netloc, parts.path,
                           urlencode(q), parts.fragment))

    async def open(self) -> None:
        # 幂等，但要判断连接是否还活着。只看 is None 的话，
        # 一旦掉线就永远不会重连 —— 之后每次请求都静默降级。
        if _ws_open(self._ws):
            return
        # 死了/半死的连接先明确关掉再重建，别把旧会话留在云端。
        await self._drop_ws()
        # 想发 Opus 就先建编码器；建不成当场退回 PCM。绝不能带着
        # codec=opus 去发 PCM —— 网关会按 Opus 解，整条会话直接 service_error。
        self.uplink.prepare()
        self.downlink.prepare()
        while True:
            try:
                await self._connect_once()
                return
            except (EngineError, OpusError):
                await self._drop_ws()
                # 服务端装不上 libopus 会在握手前 finish(service_error)：
                # 用 PCM 重连一次，别在「opus 被拒 → 重连 → 又被拒」里空转。
                # 两个方向共用同一个 libopus，任一侧被拒就一起退。
                up = self.uplink.retry_pcm()
                down = self.downlink.retry_pcm()
                if not (up or down):
                    raise

    async def _connect_once(self) -> None:
        url = self._connect_url()
        headers = {"Authorization": "Bearer " + self.token}
        try:
            self._ws = await ws_connect(
                url, additional_headers=headers,
                max_size=None, open_timeout=self.open_timeout,
            )
        except TypeError:              # 旧版 websockets 用 extra_headers
            self._ws = await ws_connect(
                url, extra_headers=headers,
                max_size=None, open_timeout=self.open_timeout,
            )
        except Exception as e:
            raise EngineError(f"连接失败 {url}: {e}") from e

        # 第一条一定是 session.created。握手失败就把这条连接关掉 ——
        # 留着的话 `_ws_open()` 会说「活着」，下一次 open() 直接复用一条
        # 从来没握过手的连接。
        try:
            raw = await asyncio.wait_for(self._ws.recv(), self.timeout)
            if isinstance(raw, bytes):
                raise EngineError("session.created 不是 JSON，服务端协议可能变了")
            m = json.loads(raw)
            if m.get("event") != EV_SESSION_CREATED:
                self.uplink.note_reject(m)
                self.downlink.note_reject(m)
                if m.get("event") == EV_FINISH: await self._on_finish(m)
                raise EngineError(f"期望 {EV_SESSION_CREATED}，收到 {m.get('event')}")
        except asyncio.TimeoutError as e:
            await self._drop_ws()
            raise EngineError("没有收到 session.created") from e
        except asyncio.CancelledError:
            # 建流看门狗取消了这次拨号：连接已经建起来但首帧没读完，
            # 必须把它关掉再抛，否则下一次 open() 会看到 _ws_open()==True
            # 直接复用这条从没握过手的连接。
            await self._drop_ws()
            raise
        except Exception:
            await self._drop_ws()
            raise
        self._accept_created(m)

    def _accept_created(self, m: dict) -> None:
        try:
            state = connection_state(m, self.conversation_id)
        except ValueError as exc:
            raise EngineError(str(exc)) from exc
        self.__dict__.update(state)
        if self.resumed:
            _adapter_log().info(
                "RTC 会话续接：conversation=%s 恢复 %d 轮历史",
                self.conversation_id, self.history_turns)
        elif self.conversation_id:
            _adapter_log().info(
                "RTC 新会话：conversation=%s（服务端没有可续历史）", self.conversation_id)
        self.uplink.on_created(m)
        self.downlink.on_created(m)
        _adapter_log().info("RTC protocol v6 features=%s", sorted(self.features))
        if self.rejected_features:
            _adapter_log().warning("RTC 拒绝特性：%s", self.rejected_features)

    async def _configure(self, prompt: str | None, cfg: dict,
                         *, wait_ready: bool = True) -> None:
        payload = {"event": EV_SESSION_CONFIGURE, "language": self.language,
                   **self._cfg_base(), **cfg}
        if prompt:
            payload["prompt"] = prompt
        self.configure_payload = {k: v for k, v in payload.items() if k != "event"}
        await self._send(payload)
        if not wait_ready:
            self.configured = True
            return
        loop = asyncio.get_running_loop()
        end = loop.time() + self.timeout
        while loop.time() < end:
            try:
                raw = await asyncio.wait_for(self._ws.recv(), end - loop.time())
            except Exception as e:
                raise EngineError(f"等待 {EV_SESSION_READY} 超时或收包失败: {e}") from e
            if isinstance(raw, bytes):
                continue
            m = json.loads(raw)
            ev = m.get("event")
            if ev == EV_SESSION_READY:
                expected = self.command_ids.get(EV_SESSION_CONFIGURE)
                if m.get("client_event_id") != expected:
                    raise EngineError("session.ready 的 client_event_id 不匹配")
                self._on_config_applied(m)
                self._track_seq(m)   # 这里也占一个 seq，别让它断档报警
                if self.invalid_fields:
                    raise EngineError("配置字段无效: %s" % self.invalid_fields)
                if not m.get("ready", True):
                    raise EngineError(f"{EV_SESSION_READY} false: %s" % m.get("reason"))
                self.configured = True
                return
            if ev == EV_INPUT_IGNORED and m.get("reason") == "already_configured":
                raise EngineError(f"{EV_SESSION_CONFIGURE} 被忽略: already_configured")
            if ev == EV_FINISH:
                await self._on_finish(m)
        raise EngineError(f"等待 {EV_SESSION_READY} 超时")

    def _cfg_base(self) -> dict:
        # 配置面：深想是 enable_thinking，token 上限统一为 max_tokens。
        cfg = {"agent": _cfg.agent_tool,
               "enable_thinking": _cfg.deep,
               "max_tokens": _cfg.max_tokens}
        if self.prompt:
            cfg["prompt"] = self.prompt
        if self.voice:
            cfg["voice_id"] = self.voice
        if self.speech_text:
            # 观察音频输出用：默认不发送此字段（原行为不变）。
            cfg["speech_text"] = True
        return cfg

    async def close(self) -> None:
        """收掉这条会话：先跟服务端道别，再关连接。

        顺序不能省：只 close 不 finish，服务端按「异常断开」记，会话要等
        空闲超时才清；发了 finish，它当场收尾。
        """
        ws, self._ws = self._ws, None
        self._streamed = False
        self.uplink.close()
        self.downlink.close()
        if ws is None:
            return
        try:
            if _ws_open(ws):
                await ws.send(json.dumps({"event": EV_FINISH}, ensure_ascii=False))
        except Exception:
            pass
        try:
            await ws.close()
        except Exception:
            pass

    async def cancel(self, played_ms: float | None = None,
                     reason: str = "client_cancel",
                     client_event_id: str | None = None) -> None:
        """protocol v2：cancel 带 reason + played_ms。

        played_ms 是客户端实际播放位置；不带的话服务端只能按已发送量估算，
        且不会返回 truncated_text（见 rtc-client-api.md §4.4/§7）。
        """
        obj = {"event": EV_CANCEL, "reason": reason or "client_cancel"}
        if client_event_id:
            obj["client_event_id"] = client_event_id
        if played_ms is not None:
            try:
                obj["played_ms"] = max(0, int(round(float(played_ms))))
            except (TypeError, ValueError):
                pass
        await self._send(obj)

    async def session_inject(self, text: str, client_event_id: str | None = None) -> None:
        obj = {"event": EV_SESSION_INJECT, "text": text}
        if client_event_id:
            obj["client_event_id"] = client_event_id
        await self._send(obj)

    async def session_interrupt(self, client_event_id: str | None = None) -> None:
        obj = {"event": EV_SESSION_INTERRUPT}
        if client_event_id:
            obj["client_event_id"] = client_event_id
        await self._send(obj)

    def has_feature(self, name: str) -> bool:
        return name in self.features

    # ---------------- 编排模式（session.configure.mode，rtc.md §4.8） ----------------

    def supports_mode(self, mode: str) -> bool:
        """服务端声明支持这条编排模式吗。

        `capabilities.modes` 缺席 = 0.9.0 之前的老 v6 网关：只认 conversation，
        其余模式退回 `bypass_llm` 语义（见 `_plan_mode`），不假装支持。
        """
        return str(mode or "") in self.modes

    def _plan_mode(self, mode: str, output: str, *,
                   translate_prompt: str | None = None,
                   target_language: str | None = None,
                   source_language: str | None = None,
                   translate_style: str | None = None,
                   bidirectional: bool | None = None
                   ) -> tuple[str, dict, str | None]:
        """把「想用哪种编排模式」落成本次的 configure 字段。

        返回 ``(实际生效的模式, 要并进 configure 的字段, prompt 覆盖)``。

        - 服务端声明了这条模式 → 发 ``mode``；老网关不认这个字段，会把它列进
          `session.ready.unsupported`，所以必须先看能力再发；
        - 没声明（0.8 的老 v6 网关）→ 退回 `bypass_llm` 语义：
          transcribe / repeat 有等价别名，translate 没有，只能退回
          「conversation + 翻译 prompt」（0.8 时代的做法，先于本次改动存在）。
        """
        wanted = str(mode or MODE_CONVERSATION).strip().lower()
        if wanted not in MODES:
            wanted = MODE_CONVERSATION
        if wanted == MODE_REPEAT and "audio" not in output:
            # 与 service 端同一降级：没有音频输出的 repeat 只是一次文本记录。
            wanted = MODE_TRANSCRIBE
        if self.supports_mode(wanted):
            extra: dict = {"mode": wanted}
            if wanted == MODE_CONVERSATION:
                # 服务端级 XKNOT_TOOLS_RTC_BYPASS_LLM 会把「没显式声明」的会话
                # 当 repeat/transcribe 跑（_effective_mode 里 conversation 不是
                # 「显式非默认模式」，会继续看 bypass_llm）。对话 lane 必须显式
                # 关掉——旧客户端一直发这个字段，换 mode 时别把它弄丢。
                extra["bypass_llm"] = False
            elif wanted == MODE_TRANSLATE:
                if target_language:
                    extra["target_language"] = str(target_language)
                if source_language:
                    extra["source_language"] = str(source_language)
                extra["translate_style"] = (
                    translate_style if translate_style in TRANSLATE_STYLES
                    else TRANSLATE_STYLE_TURN)
                if bidirectional is not None:
                    extra["bidirectional"] = bool(bidirectional)
            return wanted, extra, None
        if wanted == MODE_CONVERSATION:
            # 老网关同样要显式关：服务端默认值不该决定这条流是不是对话。
            return MODE_CONVERSATION, {"bypass_llm": False}, None
        if wanted in (MODE_TRANSCRIBE, MODE_REPEAT):
            if wanted not in self._legacy_mode_warned:
                self._legacy_mode_warned.add(wanted)
                _adapter_log().warning(
                    "服务端没有 capabilities.modes（老 v6 网关）：%s 退回 bypass_llm",
                    wanted)
            return wanted, {"bypass_llm": True}, None
        # translate：老网关没有翻译模板，退回 conversation + 翻译 prompt。
        # 这条也要显式关 bypass_llm，否则服务端默认值会把它变成 repeat（照读原文）。
        if wanted not in self._legacy_mode_warned:
            self._legacy_mode_warned.add(wanted)
            _adapter_log().warning(
                "服务端没有 capabilities.modes（老 v6 网关）："
                "translate 退回 conversation + 翻译 prompt")
        return MODE_CONVERSATION, {"bypass_llm": False}, translate_prompt

    # ---------------- 全局时间（features=clock） ----------------
    # 端侧时钟域以**场次开播**为原点：origin_mono_ms 恒为 0，
    # client_mono_ms 就是 show/clock.t_ms()（开播后第几毫秒）。
    # 服务端用 origin_epoch_ms 把它映射到 UTC，用 hello/ping 估 monotonic 偏移。

    def clock_ok(self) -> bool:
        """服务端是否通过 capabilities.clock.enabled 开启了时钟协商。"""
        return FEATURE_CLOCK in self.features

    async def clock_hello(self, clock_id: str, origin_epoch_ms: int,
                          client_mono_ms: int) -> bool:
        """绑定端侧时钟域（每连接一次；configure 前后都受理）。"""
        if not self.clock_ok() or not clock_id:
            return False
        try:
            await self._send({
                "event": EV_CLOCK_HELLO,
                "clock_id": str(clock_id)[:128],
                "origin_epoch_ms": max(0, int(origin_epoch_ms)),
                "origin_mono_ms": 0,
                "client_mono_ms": max(0, int(client_mono_ms)),
            })
            return True
        except Exception as e:
            _adapter_log().warning("clock.hello 发送失败 %s", e)
            return False

    async def clock_ping(self, ping_id: str, client_mono_ms: int) -> bool:
        """周期同步（建议 15s，重连后立即一次）；服务端回 clock.pong。"""
        if not self.clock_ok() or not self.clock_bound:
            return False
        try:
            await self._send({
                "event": EV_CLOCK_PING,
                "id": str(ping_id or ""),
                "client_mono_ms": max(0, int(client_mono_ms)),
            })
            return True
        except Exception as e:
            _adapter_log().warning("clock.ping 发送失败 %s", e)
            return False

    async def audio_meta_start(self, seg: int, t0_ms: int,
                               played_ms: int = 0, src: str = "vad") -> bool:
        """VAD 段第一帧 PCM **之前**发：服务端据此做声学 hold / 打断切点。"""
        if not self.clock_ok():
            return False
        try:
            await self._send({
                "event": EV_AUDIO_META, "phase": "start", "seg": int(seg),
                "t0_ms": max(0, int(t0_ms)),
                "played_ms": max(0, int(played_ms or 0)),
                "src": src,
            })
            return True
        except Exception as e:
            _adapter_log().warning("audio.meta start 发送失败 %s", e)
            return False

    async def audio_meta_end(self, seg: int, t1_ms: int, frames: int) -> bool:
        """段尾、finish_audio **之前**发：把区间和帧数带给服务端。"""
        if not self.clock_ok():
            return False
        try:
            await self._send({
                "event": EV_AUDIO_META, "phase": "end", "seg": int(seg),
                "t1_ms": max(0, int(t1_ms)),
                "frames": max(0, int(frames)),
            })
            return True
        except Exception as e:
            _adapter_log().warning("audio.meta end 发送失败 %s", e)
            return False

    async def finish_text(self, *, client_time_ms: int | None = None,
                          played_ms: int | None = None) -> None:
        """键盘提交定稿。回答期间可带切点字段（clock 协商后服务端才用）。"""
        obj = {"event": EV_FINISH_TEXT}
        if client_time_ms is not None:
            obj["client_time_ms"] = max(0, int(client_time_ms))
        if played_ms is not None:
            obj["played_ms"] = max(0, int(round(float(played_ms))))
        await self._send(obj)

    def _track_seq(self, m: dict) -> None:
        seq = m.get("seq")
        if not isinstance(seq, int):
            return
        if self.last_seq and seq != self.last_seq + 1:
            _adapter_log().warning("RTC seq 跳号：%d → %d（event=%s）",
                                   self.last_seq, seq, m.get("event"))
        self.last_seq = seq

    def _on_config_applied(self, m: dict) -> None:
        self.config_applied = m.get("applied") or {}
        uns = m.get("unsupported") or []
        self.unsupported = list(uns)
        self.invalid_fields = list(m.get("invalid_fields") or [])
        if self.invalid_fields:
            _adapter_log().warning("RTC 配置字段无效：%s", self.invalid_fields)
        new = {str(x) for x in uns} - self._unsupported_logged
        if new:
            self._unsupported_logged |= new
            _adapter_log().warning("RTC session.configure 不支持字段：%s", sorted(new))

    async def _on_finish(self, m: dict) -> None:
        code = str(m.get("code") or "")
        msg = str(m.get("message") or "")
        self.finish_code = code
        ws, self._ws = self._ws, None
        self._streamed = False        # 会话没了，stream_ready 必须如实说 false
        self.uplink.close()
        self.downlink.close()
        try:
            if ws is not None:
                await ws.close()
        except Exception:
            pass
        # success / input_timeout 是平台例行收尾，按 1000 降级；其余算故障。
        # busy / config_required / rate_limited / replaced 各给一句能看懂的说明。
        hint = {
            FINISH_BUSY: "同一 token 已有别的会话（或并发上限），本次被拒",
            FINISH_CONFIG_REQUIRED: "session.configure 超时/缺 prompt",
            FINISH_RATE_LIMITED: "触发限流",
            FINISH_INVALID_INPUT: "输入不合法（键盘文本超 max_text_chars，或参数越界）",
            FINISH_SERVICE_ERROR: "LLM/TTS/ASR 内部失败",
            FINISH_REPLACED: "另一条连接用同一个 conversation_id 接管了本会话"
                             "（不要自动重连，否则两个实例会互相抢）",
        }.get(code)
        if hint:
            _adapter_log().warning("RTC 会话结束 code=%s：%s", code, hint)
        normal = code in FINISH_NORMAL
        try:
            retry = int(m.get("retry_after_ms") or 0)
        except (TypeError, ValueError):
            retry = 0
        err = EngineError(f"会话结束 code={code or '?'}: {msg}",
                          code=1000 if normal else None,
                          retry_after_ms=retry or None)
        err.finish_code = code          # 上层据此区分 replaced（不能重连）
        raise err

    def _note_turn(self, m: dict) -> None:
        """记下当前轮 id；**只认 turn_id**。

        聆听事件（ASR 的 text / finish_text）属于「聆听轮」：真网关只给
        ``request_id``，不给 ``turn_id``（rtc.md §9.4）。以前把 request_id 也当
        轮身份，逐句翻译时第二句定稿一到就把 current_turn_id 顶成聆听轮 id，
        紧接着的 ``llm.delta`` 全被 ``_stale`` 判成旧轮丢掉 —— 页面只剩第一句
        译文。回答产物帧一定带 turn_id，所以这里不需要 request_id 兜底。
        """
        tid = str(m.get("turn_id") or "")
        if tid:
            self.current_turn_id = tid

    def _stale(self, m: dict) -> bool:
        """旧轮 assistant 事件：有 turn_id 且和当前轮不一致。

        只过滤回答产物（llm.delta/agent.thinking），ASR text/finish_text 和
        终止/控制事件一律放行 —— 否则新轮的 ASR 草稿可能被旧 turn_id 卡掉。
        """
        if m.get("event") not in (EV_LLM_DELTA, EV_AGENT_THINKING):
            return False
        tid = m.get("turn_id")
        return bool(tid and self.current_turn_id and str(tid) != self.current_turn_id)

    def _drop_late_audio(self, n: int) -> None:
        """audio_started 之前的二进制帧：协议要求丢弃，但不能静默。"""
        self.dropped_audio_frames += 1
        if self.dropped_audio_frames <= 3:
            _adapter_log().warning(
                "丢弃未标记 audio_started 的音频帧：%d 字节（第 %d 次）",
                n, self.dropped_audio_frames)

    def _audio_gate_required(self) -> bool:
        return self.protocol_version == 6

    async def _send(self, obj: dict) -> None:
        if self._ws is None:
            raise EngineError("未连接")
        event = obj.get("event")
        if event in COMMAND_EVENTS:
            obj = dict(obj)
            command_id = new_command_id(str(event), obj.get("client_event_id"))
            obj["client_event_id"] = command_id
            self.command_ids[str(event)] = command_id
        await self._ws.send(json.dumps(obj, ensure_ascii=False))

    # ---------------- 流式（常开） ----------------
    # 端点判定分层：本地 VAD（若开）提前 flush 扣 trigger()，服务端 finish_text 决定答不答。

    def stream_ready(self) -> bool:
        """流还活着吗。活着就别再发 session.config —— 那会清掉上下文。

        刷新页面 / 断线重连都靠它决定「接着用」还是「重拨」。
        """
        return bool(self._streamed and _ws_open(self._ws))

    async def open_stream(self, prompt: str | None = None,
                          output: str = "audio+text",
                          bypass_llm: bool = False,
                          input: str = "audio", *,
                          mode: str | None = None,
                          target_language: str | None = None,
                          source_language: str | None = None,
                          translate_style: str | None = None,
                          bidirectional: bool | None = None,
                          translate_prompt: str | None = None) -> str:
        """开常开流，返回**实际生效**的编排模式。

        ``input``：``audio``（只听麦）/ ``text``（只听键盘）/ ``both``（并行）。
        默认 audio；直播那条流用 both，键盘随时能进，麦克风不用关。

        ``mode``：conversation（默认）/ transcribe（只转写）/ translate /
        repeat（照读）。服务端 ``capabilities.modes`` 里没有的取值会退回
        `bypass_llm` 语义，见 `_plan_mode`；``translate`` 退回时用
        ``translate_prompt``（老网关的翻译走 conversation + 翻译提示词）。

        ``bypass_llm``：老参数，保留给探针/一次性调用。给了 mode 就忽略它，
        没给才按「output 含 audio → repeat，否则 transcribe」换算。
        """
        await self.open()
        mode = mode or ((MODE_REPEAT if "audio" in output else MODE_TRANSCRIBE)
                        if bypass_llm else MODE_CONVERSATION)
        eff, extra, prompt_override = self._plan_mode(
            mode, output,
            translate_prompt=translate_prompt,
            target_language=target_language,
            source_language=source_language,
            translate_style=translate_style,
            bidirectional=bidirectional)
        cfg = {"input": input, "output": output,
               "agent": _cfg.agent_tool, **extra}
        if eff == MODE_TRANSLATE and not extra.get("target_language"):
            # 服务端会回 session.ready{ready:false, reason:"target_language_required"}；
            # 在发出去之前就报清楚，免得监听方只看到一句超时。
            raise EngineError("mode=translate 需要 target_language")
        if self.voice:
            cfg["voice_id"] = self.voice
        # 只有 conversation 需要人格提示词：transcribe/translate/repeat 由服务端
        # 自己的模板承担（rtc.md §9.2：prompt 仅 conversation 必填）。
        prompt_text = None
        if eff == MODE_CONVERSATION:
            prompt_text = prompt_override or prompt or "你是实时语音助手。"
        try:
            await self._configure(prompt_text, cfg)
        except BaseException:
            await self._drop_ws()
            raise
        self._streamed = True
        self.stream_mode = eff
        return eff

    async def push_audio(self, pcm: bytes) -> None:
        """送一块 PCM 上行；opus 会话里由 uplink 切成 20 ms 包、一包一帧。"""
        if self._ws is None:
            raise EngineError("未连接")
        for frame in self.uplink.frames(pcm):
            await self._ws.send(frame)

    async def trigger(self) -> None:
        """扣扳机：让它开始回答。"""
        await self._send({"event": EV_FINISH_AUDIO})

    async def assist_result(self, call_id: str, content: str) -> bool:
        """回传某次 delegate 委托（assist.request）的结果（in-band）。

        旧契约（features 里没有 assist.pull）：正文直接回传。
        pull 契约用 assist_done / assist_content，正文留在端侧。
        """
        if not call_id:
            return False
        try:
            await self._send({"event": EV_ASSIST_RESULT, "id": call_id,
                              "content": content})
            return True
        except Exception as e:
            _adapter_log().warning("assist.result 发送失败 %s", e)
            return False

    async def assist_done(self, call_id: str, *, status: str, summary: str,
                          has_content: bool, content_type: str = "text/plain",
                          size_bytes: int = 0, expires_at: float = 0,
                          revision: int = 1) -> bool:
        """pull 契约：报「做完了」+ 有界摘要（≤200 字），正文不出端侧。"""
        if not call_id:
            return False
        try:
            await self._send({
                "event": EV_ASSIST_DONE, "id": call_id, "status": status,
                "summary": summary, "has_content": bool(has_content),
                "content_type": content_type,
                "size_bytes": int(size_bytes or 0),
                "expires_at": float(expires_at or 0),
                "revision": int(revision or 1),
            })
            return True
        except Exception as e:
            _adapter_log().warning("assist.done 发送失败 %s", e)
            return False

    async def assist_content(self, call_id: str, fetch_id: str, *,
                             content: str, content_type: str = "text/plain",
                             encoding: str = "utf-8", total_bytes: int = 0,
                             truncated: bool = False,
                             next_offset: int | None = None) -> bool:
        """pull 契约：按 assist.fetch 回一段有界切片（3 秒内必须回）。"""
        if not call_id or not fetch_id:
            return False
        try:
            await self._send({
                "event": EV_ASSIST_CONTENT, "id": call_id, "fetch_id": fetch_id,
                "content": content, "content_type": content_type,
                "encoding": encoding, "total_bytes": int(total_bytes or 0),
                "truncated": bool(truncated),
                "next_offset": (int(next_offset) if next_offset is not None else None),
            })
            return True
        except Exception as e:
            _adapter_log().warning("assist.content 发送失败 %s", e)
            return False

    async def assist_fetch_failed(self, call_id: str, fetch_id: str,
                                  reason: str) -> bool:
        """pull 契约：取不到正文时回失败原因（not_found / not_ready / expired…）。"""
        if not call_id or not fetch_id:
            return False
        try:
            await self._send({"event": EV_ASSIST_FETCH_FAILED, "id": call_id,
                              "fetch_id": fetch_id, "reason": reason})
            return True
        except Exception as e:
            _adapter_log().warning("assist.fetch.failed 发送失败 %s", e)
            return False

    async def recv_event(self, timeout: float = 30.0):
        """读一个事件（原始 JSON / AudioChunk / None）。

        这里消化协议握手/回执：`session.config.applied` / `session.config.patched`
        只更新能力状态，不进业务循环；`finish` 直接终止；`response.audio_started`
        与终止事件维护音频归属，丢掉终止后的迟到音频和旧轮 assistant 事件。
        """
        while True:
            try:
                raw = await asyncio.wait_for(self._ws.recv(), timeout)
            except asyncio.TimeoutError:
                return None
            except Exception as e:
                await self._drop_ws()
                raise EngineError(f"连接中断: {e}", code=getattr(e, "code", None)) from e
            if isinstance(raw, bytes):
                if self._audio_gate_required() and not self.audio_active:
                    self._drop_late_audio(len(raw))
                    continue          # 终止后的迟到音频：按 §5/§6 丢弃
                chunks = self._audio_chunks(raw)
                if chunks:
                    return chunks[0]
                continue
            try:
                m = json.loads(raw)
            except json.JSONDecodeError:
                continue
            ev = m.get("event", "")
            if ev in (EV_SESSION_CONFIG_APPLIED, EV_SESSION_CONFIG_PATCHED):
                self._on_config_applied(m)
                self._track_seq(m)
                continue
            if ev == EV_FINISH:
                await self._on_finish(m)
            if ev == EV_SESSION_CREATED:
                self._track_seq(m)
                continue
            self._track_seq(m)
            if ev == EV_SPEECH_TEXT:
                # 观察音频输出：每段音频前的朗读文本回声。先只记日志，不参与业务。
                # kind="话" 与 app.turn.core.KIND_CUE 对齐，观测台归入「语音」页签。
                _adapter_log().info("speech.text segment_id=%s text=%r",
                                    m.get("segment_id"), m.get("text"),
                                    extra={"kind": _KIND_SPEECH})
                continue
            if ev in (EV_RESPONSE_CREATED, EV_RESPONSE_AUDIO_STARTED, EV_FINISH_TEXT):
                self._note_turn(m)
            if ev in (EV_RESPONSE_CREATED, EV_RESPONSE_DONE, EV_RESPONSE_CANCELED):
                self.audio_active = False
            elif ev == EV_RESPONSE_AUDIO_STARTED:
                self.audio_active = True
            if self._stale(m):
                continue
            if ev == EV_INPUT_REJECTED:
                _adapter_log().warning(
                    "RTC 输入被拒：code=%s event=%s command=%s",
                    m.get("code"), m.get("event_name"), m.get("client_event_id"))
            return m

    def _audio_chunks(self, raw: bytes) -> list[AudioChunk]:
        """一个下行二进制帧 → AudioChunk 列表（Opus 先解成 48k PCM）。

        解不开只丢这一包并计数：一行音频坏掉不该让整段回答消失。
        """
        try:
            pcm = self.downlink.pcm(raw)
        except OpusError as exc:
            self.downlink.errors += 1
            if self.downlink.errors <= 3:
                _adapter_log().warning("下行 Opus 解码失败（丢包继续）：%s", exc)
            return []
        if not pcm:
            return []
        return [AudioChunk(pcm=pcm, sr=self.downlink.sr or self.caps.sr_out)]

    # ---------------- 一轮 ----------------

    async def turn(self, req: TurnRequest) -> AsyncIterator[Event]:
        if self._ws is None:
            await self.open()

        cfg = {"event": EV_SESSION_CONFIGURE, "language": req.language or self.language}
        cfg.update(self._cfg_base())
        if req.prompt:
            cfg["prompt"] = req.prompt
        if req.voice:
            cfg["voice_id"] = req.voice

        # 编排模式：ASR → transcribe，TTS → repeat，其余 conversation。
        # 老网关没有 capabilities.modes 时 _plan_mode 退回归档字段（bypass_llm）。
        want, output = {
            Mode.ASR: (MODE_TRANSCRIBE, "text"),
            Mode.TTS: (MODE_REPEAT, "audio"),
            Mode.CHAT: (MODE_CONVERSATION, "audio+text"),
            Mode.PLAN: (MODE_CONVERSATION, "text"),
        }.get(req.mode, (MODE_CONVERSATION, "audio+text"))
        eff, extra, _ = self._plan_mode(want, output)
        cfg.update(input=("text" if req.mode in (Mode.TTS, Mode.CHAT, Mode.PLAN)
                          else "audio"),
                   output=output, **extra)

        if not self.configured:
            prompt = None
            if eff == MODE_CONVERSATION:
                prompt = req.prompt or "你是实时语音助手。"
            await self._configure(prompt, {k: v for k, v in cfg.items() if k != "event"})
        else:
            cfg["event"] = EV_SESSION_CONFIG_PATCH
            await self._send(cfg)

        if req.mode in (Mode.TTS, Mode.CHAT, Mode.PLAN):
            if not req.text:
                raise EngineError("%s 模式需要 text" % req.mode.value)
            # RTC 协议没有 image 事件；图片参数在端口里保留，适配器暂不下发。
            await self._send({"event": EV_TEXT, "text": req.text})
            await self._send({"event": EV_FINISH_TEXT})
        else:
            if not req.pcm:
                raise EngineError("ASR/FULL 模式需要 pcm")
            await self._push_audio(req.pcm, req.sr)
            await self._send({"event": EV_FINISH_AUDIO})

        async for ev in self._drain(req.mode):
            yield ev

    async def _push_audio(self, pcm: bytes, sr: int) -> None:
        # 每帧样本数按 20ms 算；bytes 已经是 s16le，所以 ×2
        if self.uplink.codec == CODEC_OPUS and sr != 16000:
            # 一次性回合的调用方约定 16 kHz；别的采样率宁可报错，也别让网关
            # 按 16 kHz 去解一段 48 kHz 的 Opus。
            raise EngineError("Opus 上行只接受 16 kHz 输入（收到 %s Hz）" % sr)
        step = int(sr * FRAME) * 2
        for i in range(0, len(pcm), step):
            for frame in self.uplink.frames(pcm[i:i + step]):
                await self._ws.send(frame)
            await asyncio.sleep(0)     # 让出事件循环，别把服务端灌爆

    async def _drain(self, mode: Mode, first_timeout: float = 8.0) -> AsyncIterator[Event]:
        """
        消费到本轮结束。所有协议细节都在这里，应用层看不到。

        结束条件**因模式而异**：
          纯 ASR（``mode=transcribe``，老网关是 ``bypass_llm`` + output=text）在
          finish_text 之后，服务端还会补发 response.created + response.done 收尾。
          finish_text 才是本轮核心产出，收到就该结束；剩下的 done 扫掉即可
          （见下方扫帧逻辑）。不补发 done 的门面版本下，死等 response.done
          会一直挂到超时 —— 所以扫帧带了 1.5s 兜底。
        """
        first = True
        while True:
            # 等第一个事件要短：服务端收到噪声时不会回任何东西，
            # 干等 20 秒会把整条管道堵死，后面你说的话全进不来。
            wait = first_timeout if first else self.timeout
            try:
                raw = await asyncio.wait_for(self._ws.recv(), wait)
            except asyncio.TimeoutError as e:
                await self._drop_ws()
                raise EngineError("等待响应超时") from e
            except Exception as e:
                await self._drop_ws()
                raise EngineError(f"连接中断: {e}", code=getattr(e, "code", None)) from e

            first = False
            if isinstance(raw, bytes):
                if self._audio_gate_required() and not self.audio_active:
                    self._drop_late_audio(len(raw))
                    continue
                for chunk in self._audio_chunks(raw):
                    yield chunk
                continue

            try:
                m = json.loads(raw)
            except json.JSONDecodeError:
                continue

            ev = m.get("event", "")
            if ev in (EV_SESSION_CONFIG_APPLIED, EV_SESSION_CONFIG_PATCHED):
                self._on_config_applied(m)
                self._track_seq(m)
                continue
            if ev == EV_FINISH:
                await self._on_finish(m)
            self._track_seq(m)
            if ev in (EV_RESPONSE_CREATED, EV_RESPONSE_AUDIO_STARTED, EV_FINISH_TEXT):
                self._note_turn(m)

            if ev == EV_SPEECH_TEXT:
                # 观察音频输出：每段音频前的朗读文本回声。先只记日志，不参与业务。
                # kind="话" 与 app.turn.core.KIND_CUE 对齐，观测台归入「语音」页签。
                _adapter_log().info("speech.text segment_id=%s text=%r",
                                    m.get("segment_id"), m.get("text"),
                                    extra={"kind": _KIND_SPEECH})
            elif ev == EV_TEXT:
                yield AsrPartial(text=m.get("text", ""))
            elif ev == EV_FINISH_TEXT:
                yield AsrFinal(text=m.get("text", ""))
                if mode is Mode.ASR:
                    # 扫掉 finish_text 后的 response.created/done，避免旧轮终态污染下一轮；
                    # 1.5s 是没收到终态时的兜底。
                    try:
                        while True:
                            raw2 = await asyncio.wait_for(self._ws.recv(), 1.5)
                            if isinstance(raw2, bytes):
                                continue
                            m2 = json.loads(raw2)
                            e2 = m2.get("event")
                            if e2 == EV_FINISH:
                                await self._on_finish(m2)
                            if e2 in (EV_SESSION_CONFIG_APPLIED, EV_SESSION_CONFIG_PATCHED):
                                self._on_config_applied(m2)
                                continue
                            self._track_seq(m2)
                            if e2 in (EV_RESPONSE_DONE, EV_RESPONSE_CANCELED, EV_DONE):
                                break
                    except Exception:
                        pass
                    return
            elif ev == EV_RESPONSE_AUDIO_STARTED:
                self.audio_active = True
                yield AudioStarted(turn_id=str(m.get("turn_id") or ""),
                                   content_index=int(m.get("content_index") or 0))
            elif ev == EV_RESPONSE_CREATED:
                self.audio_active = False
            elif ev == EV_AGENT_THINKING:
                if not self._stale(m):
                    yield Thinking(stage=m.get("stage") or m.get("phase") or "")
            elif ev == EV_LLM_DELTA:
                if not self._stale(m):
                    yield TextDelta(text=m.get("text") or m.get("delta") or "")
            elif ev in (EV_RESPONSE_DONE, EV_DONE):
                self.audio_active = False
                yield ResponseDone(status=str(m.get("status") or "completed"),
                                   audio_end_ms=int(m.get("audio_end_ms") or 0),
                                   dropped_input_ms=int(m.get("dropped_input_ms") or 0),
                                   canceled=bool(m.get("canceled")))
                return
            elif ev == EV_INPUT_REJECTED:
                raise EngineError("RTC 输入被拒 %s: %s" % (m.get("code"), m.get("message")))
            elif ev == EV_RESPONSE_CANCELED:
                self.audio_active = False
                yield ResponseCanceled(
                    reason=str(m.get("reason") or ""),
                    audio_end_ms=int(m.get("audio_end_ms") or 0),
                    audio_end_ms_source=str(m.get("audio_end_ms_source") or ""),
                    requested_played_ms=_opt_int(m.get("requested_played_ms")),
                    clamped=bool(m.get("clamped")),
                    played_estimate_ms=_opt_int(m.get("played_estimate_ms")),
                    buffered_ms=_opt_int(m.get("buffered_ms")),
                    truncated_text=str(m.get("truncated_text") or ""),
                    truncated_approximate=bool(m.get("truncated_approximate")),
                    cancel_ms=int(m.get("cancel_ms") or 0),
                    dropped_input_ms=int(m.get("dropped_input_ms") or 0),
                )
                return
            elif ev == EV_CANCEL_ACK:
                # 空闲/重复 cancel：不是终止事件，不能当 ResponseCanceled。
                _adapter_log().info("cancel.ack active=%s state=%s already=%s",
                                    m.get("active"), m.get("state"),
                                    m.get("already_canceled"))
            elif ev == EV_INPUT_IGNORED:
                _adapter_log().warning("input.ignored reason=%s dropped_ms=%s",
                                       m.get("reason"), m.get("dropped_ms"))
            elif ev == EV_SESSION_CREATED:
                yield SessionOpened(session_id=m.get("session_id", ""),
                                    features=tuple(sorted(self.features)),
                                    limits=dict(m.get("limits") or {}))
            elif ev == EV_ASSIST_REQUEST:
                yield AssistRequest(call_id=str(m.get("id") or ""),
                                    task=str(m.get("task") or ""),
                                    deadline_ms=int(m.get("deadline_ms") or 0))
            elif ev == EV_ASSIST_CANCELED:
                yield AssistCanceled(call_id=str(m.get("id") or ""))
            elif ev == EV_SESSION_STATE:
                yield SessionState(phase=str(m.get("phase") or ""),
                                   turn_id=str(m.get("turn_id") or ""),
                                   pending_tools=int(m.get("pending_tools") or 0))
            # response.created / 未知事件不产生业务事件
