# -*- coding: utf-8 -*-
"""
xknot_rtc 适配器。

它对外是"一个"虚拟模型（ASR→LLM→TTS 级联），所以适配层要处理一件事：
**同一个 WS，三种用法。**

  FULL : input=audio, output=audio+text   （整轮托管）
  ASR  : input=audio, output=text, bypass_llm
  TTS  : input=text,  output=audio, bypass_llm

应用层看不到这些，只看到 agentic_rtc.ports 里的 TurnRequest / 事件流。

依赖只有 websockets。没有厂商 SDK。
"""

from __future__ import annotations

import os

import asyncio
import json
import logging
from typing import AsyncIterator

from ..ports import (
    AsrFinal, AsrPartial, AssistCanceled, AssistRequest, AudioChunk, AudioStarted,
    Capabilities, EngineError, Event, Mode, ResponseCanceled, ResponseDone,
    SessionOpened, SessionState, TextDelta, Thinking, TurnRequest, VoiceEngine,
)
from ..protocol import (
    EV_AGENT_THINKING, EV_ASSIST_CANCELED, EV_ASSIST_REQUEST, EV_ASSIST_RESULT,
    EV_CANCEL, EV_CANCEL_ACK, EV_DONE, EV_FINISH, EV_FINISH_AUDIO,
    EV_FINISH_TEXT, EV_INPUT_IGNORED, EV_LLM_DELTA, EV_RESPONSE_AUDIO_STARTED,
    EV_RESPONSE_CANCELED, EV_RESPONSE_CREATED, EV_RESPONSE_DONE, EV_SESSION_CONFIG,
    EV_SESSION_CONFIG_APPLIED, EV_SESSION_CONFIG_PATCH, EV_SESSION_CONFIG_PATCHED,
    EV_SESSION_CONFIGURE, EV_SESSION_CREATED, EV_SESSION_READY, EV_SESSION_STATE,
    EV_TEXT, FEATURE_AUDIO_STARTED, FINISH_BUSY, FINISH_CONFIG_REQUIRED,
    FINISH_INVALID_INPUT, FINISH_NORMAL, FINISH_RATE_LIMITED, FINISH_REPLACED,
    FINISH_SERVICE_ERROR,
)
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

try:                                   # websockets >= 13
    from websockets.asyncio.client import connect as ws_connect
except ImportError:                    # 旧版兜底
    from websockets.client import connect as ws_connect

try:                                   # websockets >= 10
    from websockets.protocol import State as _WsState
except ImportError:                    # 更老的版本只有 .closed
    _WsState = None

FRAME = 0.02


def _opt_int(v):
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _ws_open(ws) -> bool:
    """这条 WS 还活着吗。

    别用 `ws.closed`：websockets 13 起的 asyncio 实现把它删了，
    `getattr(ws, "closed", True)` 于是把**活着的连接当成死的**。后果不是
    「多连一次」那么轻：`open()` 会另拨一条，旧的那条既不关也不再读，
    云端那条会话就成了没人认领的僵尸——页面刷新几次，服务端面板上就
    多几条 `listening` 会话，一直挂到平台空闲超时才回收。
    """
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
    """适配器日志：复用 app 的 audio 输出（进 audio.log，观测台可见）。"""
    global _adapter_logger
    if _adapter_logger is None:
        try:
            from show.logging_setup import get as _get_logger
            _adapter_logger = _get_logger("audio")
        except Exception:
            _adapter_logger = logging.getLogger("co-cast.audio")
    return _adapter_logger

from app.config import cfg as _cfg
AGENT_TOOL = _cfg.agent_tool

# v5：深想降级为 enable_thinking 生成参数（取代 think.deep 伪工具）。
# 直播里深想延迟高，默认关（VOICE_DEEP）。
ENABLE_THINKING = _cfg.deep


def _with_features(uri: str) -> str:
    features = os.environ.get("VOICE_FEATURES", "assist").strip()
    if not features:
        return uri
    parts = urlsplit(uri)
    q = dict(parse_qsl(parts.query))
    have = {x for x in (q.get("features") or "").split(",") if x}
    have.update(x for x in features.split(",") if x)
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
                 timeout: float = 20.0, conversation_id: str = ""):
        self.uri = _with_features(uri)
        # /rtc v5 §9.7：conversation_id 是「对话」的身份，session_id 只是连接。
        # 一场直播一个 id，重连时带回来，服务端就能把 config/history 接上。
        self.conversation_id = conversation_id
        self.resumed = False
        self.history_turns = 0
        self.token = token
        self.language = language
        self.prompt = prompt
        self.voice = voice
        self.timeout = timeout
        self._ws = None
        self._streamed = False
        self.session_id = ""
        self._buf: list[str] = []      # 上一轮没消费完的文本帧
        # protocol v2 握手/回执
        self.protocol_version = 1
        self.features: set[str] = set()
        self.limits: dict = {}
        self.session_request_id = ""
        self.config_applied: dict = {}
        self.unsupported: list = []
        self.configure_required = False
        self.configured = False
        self.configure_payload: dict = {}
        self._unsupported_logged: set = set()
        self.last_seq = 0
        self.current_turn_id = ""
        self.audio_active = False
        self.dropped_audio_frames = 0   # audio_started 之前被丢的二进制帧（可观测）
        self.finish_code = ""

    # ---------------- 连接 ----------------

    async def _drop_ws(self) -> None:
        """把当前连接**关掉**再丢引用——不是只把 `_ws` 置空。

        只置空的话，服务端那条会话还挂在旧连接上，只能等平台空闲超时
        回收；刷新一次就多一条僵尸会话。
        """
        ws, self._ws = self._ws, None
        self._streamed = False
        if ws is None:
            return
        try:
            await ws.close()
        except Exception:
            pass

    def _connect_url(self) -> str:
        """连接 URL：features 已在构造时拼好，这里补 conversation_id。"""
        if not self.conversation_id:
            return self.uri
        parts = urlsplit(self.uri)
        q = dict(parse_qsl(parts.query))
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
        url = self._connect_url()
        headers = {"Authorization": "Bearer " + self.token}
        try:
            self._ws = await ws_connect(
                url, additional_headers=headers,
                max_size=None, open_timeout=self.timeout,
            )
        except TypeError:              # 旧版 websockets 用 extra_headers
            self._ws = await ws_connect(
                url, extra_headers=headers,
                max_size=None, open_timeout=self.timeout,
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
                raise EngineError(f"期望 {EV_SESSION_CREATED}，收到 {m.get('event')}")
        except asyncio.TimeoutError as e:
            await self._drop_ws()
            raise EngineError("没有收到 session.created") from e
        except Exception:
            await self._drop_ws()
            raise
        self.session_id = m.get("session_id") or m.get("id") or ""
        self.session_request_id = m.get("session_request_id") or ""
        try:
            self.protocol_version = int(m.get("protocol_version") or 1)
        except (TypeError, ValueError):
            self.protocol_version = 1
        self.features = set(m.get("features") or [])
        self.limits = dict(m.get("limits") or {})
        # v5 §9.7：服务端回声 conversation_id / resumed / history_turns。
        # 不传 id 的旧客户端拿到的 conversation_id 就是本次 session_id。
        self.conversation_id = str(m.get("conversation_id") or self.conversation_id)
        self.resumed = bool(m.get("resumed"))
        try:
            self.history_turns = int(m.get("history_turns") or 0)
        except (TypeError, ValueError):
            self.history_turns = 0
        if self.resumed:
            _adapter_log().info(
                "RTC 会话续接：conversation=%s 恢复 %d 轮历史",
                self.conversation_id, self.history_turns)
        elif self.conversation_id:
            _adapter_log().info(
                "RTC 新会话：conversation=%s（服务端没有可续历史）",
                self.conversation_id)
        self.configure_required = bool(m.get("configure_required"))
        self.last_seq = int(m.get("seq") or 0)
        # 新连接 = 新会话：上一条会话的回执/配置不能带过来，否则 turn()
        # 会以为「已经 configure 过」，对一条没配过的新会话发 patch，
        # 服务端等不到 configure 就按 config_required 收掉。
        self.configured = False
        self.config_applied = {}
        self.unsupported = []
        self.configure_payload = {}
        self.audio_active = False
        self.current_turn_id = ""
        self.dropped_audio_frames = 0
        self.finish_code = ""
        if self.protocol_version >= 5:
            _adapter_log().info("RTC protocol v%d features=%s",
                                self.protocol_version, sorted(self.features))
        else:
            _adapter_log().warning(
                "RTC 服务端是 protocol v%d（本适配器已升级 v5 决策核心，旧协议不兼容）",
                self.protocol_version)
    async def _configure(self, prompt: str | None, cfg: dict,
                         *, wait_ready: bool = True) -> None:
        event = EV_SESSION_CONFIGURE if self.configure_required else EV_SESSION_CONFIG
        payload = {"event": event, "language": self.language, **self._cfg_base(), **cfg}
        if prompt:
            payload["prompt"] = prompt
        self.configure_payload = {k: v for k, v in payload.items() if k != "event"}
        await self._send(payload)
        if not self.configure_required or not wait_ready:
            self.configured = True
            return
        end = asyncio.get_event_loop().time() + self.timeout
        while asyncio.get_event_loop().time() < end:
            raw = await asyncio.wait_for(self._ws.recv(), self.timeout)
            if isinstance(raw, bytes):
                continue
            m = json.loads(raw)
            ev = m.get("event")
            if ev == EV_SESSION_READY:
                self.config_applied = dict(m.get("applied") or {})
                self.unsupported = list(m.get("unsupported") or [])
                self._track_seq(m)   # 这里也占一个 seq，别让它断档报警
                if not m.get("ready", True):
                    raise EngineError(f"{EV_SESSION_READY} false: %s" % m.get("reason"))
                self.configured = True
                return
            if ev == EV_FINISH:
                await self._on_finish(m)
        raise EngineError(f"等待 {EV_SESSION_READY} 超时")

    def _cfg_base(self) -> dict:
        # v5 配置面：深想降级为 enable_thinking，token 上限统一为 max_tokens。
        # 删除 v4 的 auto_deep / fast_max_tokens / deep_max_tokens / memory。
        cfg = {"agent": AGENT_TOOL,
               "enable_thinking": ENABLE_THINKING,
               "max_tokens": int(os.environ.get("RTC_MAX_TOKENS") or 1024)}
        if self.prompt:
            cfg["prompt"] = self.prompt
        if self.voice:
            cfg["voice_id"] = self.voice
        return cfg

    async def close(self) -> None:
        """收掉这条会话：先跟服务端道别，再关连接。

        顺序不能省：只 close 不 finish，服务端按「异常断开」记，会话要等
        空闲超时才清；发了 finish，它当场收尾。
        """
        ws, self._ws = self._ws, None
        self._streamed = False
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
                     reason: str = "client_cancel") -> None:
        """protocol v2：cancel 带 reason + played_ms。

        played_ms 是客户端实际播放位置；不带的话服务端只能按已发送量估算，
        且不会返回 truncated_text（见 rtc-client-api.md §4.4/§7）。
        """
        obj = {"event": EV_CANCEL, "reason": reason or "client_cancel"}
        if played_ms is not None:
            try:
                obj["played_ms"] = max(0, int(round(float(played_ms))))
            except (TypeError, ValueError):
                pass
        await self._send(obj)

    async def interrupt(self, played_ms: float | None = None) -> None:
        """别名。上层一直按这个名字叫它，协议里叫 cancel。"""
        await self.cancel(played_ms=played_ms, reason="barge_in")

    def has_feature(self, name: str) -> bool:
        return name in self.features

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
        try:
            if ws is not None:
                await ws.close()
        except Exception:
            pass
        # success / input_timeout 是平台例行收尾，按 1000 降级；其余算故障。
        # v5 新增：busy（同 token 已有别的会话）、config_required（10s 内没 configure）、
        # rate_limited。给一句能看懂的说明，别只留一个 code。
        hint = {
            FINISH_BUSY: "同一 token 已有别的会话（或并发上限），本次被拒",
            FINISH_CONFIG_REQUIRED: "session.configure 超时/缺 prompt",
            FINISH_RATE_LIMITED: "触发限流",
            FINISH_INVALID_INPUT: "输入不合法",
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
        tid = m.get("turn_id") or m.get("request_id") or ""
        if tid:
            self.current_turn_id = str(tid)

    def _stale(self, m: dict) -> bool:
        """旧轮 assistant 事件：有 turn_id 且和当前轮不一致。

        只过滤回答产物（llm.delta/agent.thinking），ASR text/finish_text 和
        终止/控制事件一律放行 —— 否则新轮的 ASR 草稿可能被旧 turn_id 卡掉。
        v5 已删 tool_call/tool_waiting。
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
        # v1 没有 response.audio_started；只有 v2 明确声明了才按它丢迟到音频。
        return self.protocol_version >= 2 and FEATURE_AUDIO_STARTED in self.features

    async def _send(self, obj: dict) -> None:
        if self._ws is None:
            raise EngineError("未连接")
        await self._ws.send(json.dumps(obj, ensure_ascii=False))

    # ---------------- 流式（常开） ----------------
    # 端点判定分层：本地 VAD（若开）提前 flush 扣 trigger()，服务端 finish_text 决定答不答。

    def stream_ready(self) -> bool:
        """流还活着吗。活着就别再发 session.config —— 那会把上下文清掉。

        刷新页面 / 断线重连都靠它决定「接着用」还是「重拨」。判活着要用
        `_ws_open()`，别用 `ws.closed`（websockets 13 起没有这个属性）。
        """
        return bool(self._streamed and _ws_open(self._ws))

    async def open_stream(self, prompt: str | None = None,
                          output: str = "audio+text",
                          bypass_llm: bool = False) -> None:
        await self.open()
        cfg = {"input": "audio", "output": output,
               "bypass_llm": bypass_llm, "agent": AGENT_TOOL}
        if self.voice:
            cfg["voice_id"] = self.voice
        await self._configure(prompt or "你是实时语音助手。" if self.configure_required else prompt,
                              cfg)
        self._streamed = True

    async def push_audio(self, pcm: bytes) -> None:
        if self._ws is None:
            raise EngineError("未连接")
        await self._ws.send(pcm)

    async def trigger(self) -> None:
        """扣扳机：让它开始回答。"""
        await self._send({"event": EV_FINISH_AUDIO})

    def _http_base(self) -> str:
        p = urlsplit(self.uri)
        scheme = "https" if p.scheme == "wss" else "http"
        return urlunsplit((scheme, p.netloc, p.path, "", ""))

    async def assist_result(self, call_id: str, content: str) -> bool:
        """回传某次 delegate 委托（assist.request）的结果（in-band）。

        v5 委托回传只走这一条 WS（不再有 HTTP tool_result 端点）。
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

    async def sessions(self) -> list[str]:
        data = await self._http_get("/sessions") or {}
        return list(data.get("session_ids") or [])

    async def snapshot(self) -> dict:
        if not self.session_id:
            return {}
        return await self._http_get("/sessions/%s" % self.session_id) or {}

    async def _http_get(self, path: str):
        import aiohttp
        try:
            async with aiohttp.ClientSession() as sess:
                async with sess.get(self._http_base() + path, timeout=10, headers={
                        "Authorization": "Bearer " + self.token}) as r:
                    return await r.json() if r.status == 200 else None
        except Exception as e:
            _adapter_log().warning("HTTP GET %s 失败 %s", path, e)
            return None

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
                self._ws = None
                raise EngineError(f"连接中断: {e}", code=getattr(e, "code", None)) from e
            if isinstance(raw, bytes):
                if self._audio_gate_required() and not self.audio_active:
                    self._drop_late_audio(len(raw))
                    continue          # 终止后的迟到音频：按 §5/§6 丢弃
                return AudioChunk(pcm=raw, sr=self.caps.sr_out)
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
            if ev in (EV_RESPONSE_CREATED, EV_RESPONSE_AUDIO_STARTED, EV_FINISH_TEXT):
                self._note_turn(m)
            if ev in (EV_RESPONSE_CREATED, EV_RESPONSE_DONE, EV_RESPONSE_CANCELED):
                self.audio_active = False
            elif ev == EV_RESPONSE_AUDIO_STARTED:
                self.audio_active = True
            if self._stale(m):
                continue
            return m

    # ---------------- 一轮 ----------------

    async def turn(self, req: TurnRequest) -> AsyncIterator[Event]:
        if self._ws is None:
            await self.open()

        cfg = {"event": EV_SESSION_CONFIG, "language": req.language or self.language}
        cfg.update(self._cfg_base())
        if req.prompt:
            cfg["prompt"] = req.prompt
        if req.voice:
            cfg["voice_id"] = req.voice

        if req.mode is Mode.PLAN:
            cfg.update(input="text", output="text", bypass_llm=False)
        elif req.mode is Mode.CHAT:
            cfg.update(input="text", output="audio+text", bypass_llm=False)
        elif req.mode is Mode.ASR:
            cfg.update(input="audio", output="text", bypass_llm=True)
        elif req.mode is Mode.TTS:
            cfg.update(input="text", output="audio", bypass_llm=True)
        else:
            cfg.update(input="audio", output="audio+text", bypass_llm=False)

        if self.configure_required:
            if not self.configured:
                await self._configure(req.prompt or "你是实时语音助手。",
                                      {k: v for k, v in cfg.items() if k != "event"})
            else:
                cfg["event"] = EV_SESSION_CONFIG_PATCH
                await self._send(cfg)
        else:
            await self._send(cfg)

        if req.mode in (Mode.TTS, Mode.CHAT, Mode.PLAN):
            if not req.text:
                raise EngineError("%s 模式需要 text" % req.mode.value)
            # 注意：RTC 协议没有 image 事件，发了会挂到超时。
            # 视觉接入需要服务端支持，先不用这里。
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
        step = int(sr * FRAME) * 2
        for i in range(0, len(pcm), step):
            await self._ws.send(pcm[i:i + step])
            await asyncio.sleep(0)     # 让出事件循环，别把服务端灌爆

    async def _drain(self, mode: Mode, first_timeout: float = 8.0) -> AsyncIterator[Event]:
        """
        消费到本轮结束。所有协议细节都在这里，应用层看不到。

        结束条件**因模式而异** —— 这是实测发现的：
          纯 ASR（bypass_llm + output=text）在 finish_text 之后，服务端会补发
          response.created + response.done 收尾（云端 rtc.py `_finish_turn` 里
          `bypass_llm and response_task is None` 分支）。finish_text 才是本轮核心
          产出，收到就该结束，剩下的 response.done 扫掉即可（见下方扫帧逻辑）。
          不补发 done 的门面版本下，死等 response.done 会一直挂到超时 ——
          所以扫帧带了 1.5s 兜底，兼容新旧门面。
        """
        first = True
        while True:
            # 等第一个事件要短：服务端收到噪声时不会回任何东西，
            # 干等 20 秒会把整条管道堵死，后面你说的话全进不来。
            wait = first_timeout if first else self.timeout
            try:
                raw = await asyncio.wait_for(self._ws.recv(), wait)
            except asyncio.TimeoutError as e:
                self._ws = None
                raise EngineError("等待响应超时") from e
            except Exception as e:
                self._ws = None
                raise EngineError(f"连接中断: {e}", code=getattr(e, "code", None)) from e

            first = False
            if isinstance(raw, bytes):
                if self._audio_gate_required() and not self.audio_active:
                    self._drop_late_audio(len(raw))
                    continue
                yield AudioChunk(pcm=raw, sr=self.caps.sr_out)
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

            if ev == EV_TEXT:
                yield AsrPartial(text=m.get("text", ""))
            elif ev == EV_FINISH_TEXT:
                yield AsrFinal(text=m.get("text", ""))
                if mode is Mode.ASR:
                    # 纯转写在 finish_text 就该结束，但**必须把后面的帧扫干净**：
                    # 服务端随后还会补发 response.created + response.done。不读完，
                    # 这些帧会留到下一轮，被当成"下一轮已结束" —— TTS 直接拿不到音频。
                    # 1.5s 是兜底：旧版门面不补发 done 时，别在这里无限等。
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
                                    features=tuple(m.get("features") or ()),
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
