# -*- coding: utf-8 -*-
"""
xknot_rtc 适配器。

它对外是"一个"虚拟模型（ASR→LLM→TTS 级联），所以适配层要处理一件事：
**同一个 WS，三种用法。**

  FULL : input=audio, output=audio+text   （整轮托管）
  ASR  : input=audio, output=text, bypass_llm
  TTS  : input=text,  output=audio, bypass_llm

应用层看不到这些，只看到 voice.ports 里的 TurnRequest / 事件流。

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
    SessionOpened, SessionState, TextDelta, Thinking, ToolCall, TurnRequest, VoiceEngine,
)
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

try:                                   # websockets >= 13
    from websockets.asyncio.client import connect as ws_connect
except ImportError:                    # 旧版兜底
    from websockets.client import connect as ws_connect

FRAME = 0.02


def _opt_int(v):
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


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

# 两段式快慢路由。开着的话同一句话有时走快路径、有时升级深想 ——
# 实测：开 >25 秒超时，关 0.3 秒出首字。直播里卡 20 秒是致命的，所以默认关。
AUTO_DEEP = _cfg.deep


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
                 timeout: float = 20.0):
        self.uri = _with_features(uri)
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
        self.finish_code = ""

    # ---------------- 连接 ----------------

    async def open(self) -> None:
        # 幂等，但要判断连接是否还活着。只看 is None 的话，
        # 一旦掉线就永远不会重连 —— 之后每次请求都静默降级。
        if self._ws is not None and not getattr(self._ws, "closed", True):
            return
        self._ws = None
        headers = {"Authorization": "Bearer " + self.token}
        try:
            self._ws = await ws_connect(
                self.uri, additional_headers=headers,
                max_size=None, open_timeout=self.timeout,
            )
        except TypeError:              # 旧版 websockets 用 extra_headers
            self._ws = await ws_connect(
                self.uri, extra_headers=headers,
                max_size=None, open_timeout=self.timeout,
            )
        except Exception as e:
            raise EngineError(f"连接失败 {self.uri}: {e}") from e

        # 第一条一定是 session.created
        try:
            raw = await asyncio.wait_for(self._ws.recv(), self.timeout)
        except asyncio.TimeoutError as e:
            raise EngineError("没有收到 session.created") from e

        if isinstance(raw, bytes):
            raise EngineError("session.created 不是 JSON，服务端协议可能变了")
        m = json.loads(raw)
        if m.get("event") != "session.created":
            raise EngineError(f"期望 session.created，收到 {m.get('event')}")
        self.session_id = m.get("session_id") or m.get("id") or ""
        self.session_request_id = m.get("session_request_id") or ""
        try:
            self.protocol_version = int(m.get("protocol_version") or 1)
        except (TypeError, ValueError):
            self.protocol_version = 1
        self.features = set(m.get("features") or [])
        self.limits = dict(m.get("limits") or {})
        self.configure_required = bool(m.get("configure_required"))
        self.last_seq = int(m.get("seq") or 0)
        if self.protocol_version >= 2:
            _adapter_log().info("RTC protocol v%d features=%s",
                                self.protocol_version, sorted(self.features))
        else:
            _adapter_log().warning(
                "RTC 服务端是 protocol v%d（没有 played_ms/truncated_text）", self.protocol_version)
    async def _configure(self, prompt: str | None, cfg: dict,
                         *, wait_ready: bool = True) -> None:
        event = "session.configure" if self.configure_required else "session.config"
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
            if ev == "session.ready":
                self.config_applied = dict(m.get("applied") or {})
                self.unsupported = list(m.get("unsupported") or [])
                if not m.get("ready", True):
                    raise EngineError("session.ready false: %s" % m.get("reason"))
                self.configured = True
                return
            if ev == "finish":
                await self._on_finish(m)
        raise EngineError("等待 session.ready 超时")

    def _cfg_base(self) -> dict:
        # 字段以平台 TESTING.md §5 为准：
        #   max_tokens 不存在（之前传了也没用），只有 fast/deep 两段上限
        #   max_answer_chars 在服务平台侧，客户端改不了
        cfg = {"agent": AGENT_TOOL, "auto_deep": AUTO_DEEP, "memory": True,
               "fast_max_tokens": int(os.environ.get("RTC_FAST_MAX_TOKENS") or 128),
               "deep_max_tokens": int(os.environ.get("RTC_DEEP_MAX_TOKENS") or 1024)}
        if self.prompt:
            cfg["prompt"] = self.prompt
        if self.voice:
            cfg["voice_id"] = self.voice
        return cfg

    async def close(self) -> None:
        if self._ws is not None:
            try:
                await self._send({"event": "finish"})
            except Exception:
                pass
            await self._ws.close()
            self._ws = None

    async def cancel(self, played_ms: float | None = None,
                     reason: str = "client_cancel") -> None:
        """protocol v2：cancel 带 reason + played_ms。

        played_ms 是客户端实际播放位置；不带的话服务端只能按已发送量估算，
        且不会返回 truncated_text（见 rtc-client-api.md §4.4/§7）。
        """
        obj = {"event": "cancel", "reason": reason or "client_cancel"}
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
            _adapter_log().warning("RTC session.config 不支持字段：%s", sorted(new))

    async def _on_finish(self, m: dict) -> None:
        code = str(m.get("code") or "")
        msg = str(m.get("message") or "")
        self.finish_code = code
        ws, self._ws = self._ws, None
        try:
            if ws is not None:
                await ws.close()
        except Exception:
            pass
        # success / input_timeout 是平台例行收尾，按 1000 降级；其余算故障。
        normal = code in ("success", "input_timeout")
        try:
            retry = int(m.get("retry_after_ms") or 0)
        except (TypeError, ValueError):
            retry = 0
        raise EngineError(f"会话结束 code={code or '?'}: {msg}",
                          code=1000 if normal else None,
                          retry_after_ms=retry or None)

    def _note_turn(self, m: dict) -> None:
        tid = m.get("turn_id") or m.get("request_id") or ""
        if tid:
            self.current_turn_id = str(tid)

    def _stale(self, m: dict) -> bool:
        """旧轮 assistant 事件：有 turn_id 且和当前轮不一致。

        只过滤回答产物（llm.delta/thinking/tool），ASR text/finish_text 和
        终止/控制事件一律放行 —— 否则新轮的 ASR 草稿可能被旧 turn_id 卡掉。
        """
        if m.get("event") not in ("llm.delta", "agent.thinking",
                                  "response.tool_call", "response.tool_waiting"):
            return False
        tid = m.get("turn_id")
        return bool(tid and self.current_turn_id and str(tid) != self.current_turn_id)

    def _audio_gate_required(self) -> bool:
        # v1 没有 response.audio_started；只有 v2 明确声明了才按它丢迟到音频。
        return self.protocol_version >= 2 and "audio_started" in self.features

    async def _send(self, obj: dict) -> None:
        if self._ws is None:
            raise EngineError("未连接")
        await self._ws.send(json.dumps(obj, ensure_ascii=False))

    # ---------------- 流式（常开） ----------------
    # 端点判定分层：本地 VAD（若开）提前 flush 扣 trigger()，服务端 finish_text 决定答不答。

    def stream_ready(self) -> bool:
        """流还活着吗。活着就别再发 session.config —— 那会把上下文清掉。"""
        try:
            ws = self._ws
            return bool(self._streamed and ws is not None and not ws.closed)
        except Exception:
            return False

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
        await self._send({"event": "finish_audio"})

    def _http_base(self) -> str:
        p = urlsplit(self.uri)
        scheme = "https" if p.scheme == "wss" else "http"
        return urlunsplit((scheme, p.netloc, p.path, "", ""))

    async def assist_result(self, call_id: str, content: str) -> bool:
        if not call_id:
            return False
        try:
            await self._send({"event": "assist.result", "id": call_id,
                              "content": content})
            return True
        except Exception as e:
            _adapter_log().warning("assist.result 发送失败 %s", e)
            return False

    async def tool_result(self, call_id: str, content: str) -> bool:
        """
        回传某次 agent.delegate 的结果。

        这是"续当前轮"，不是"插一句用户发言" —— 区别就在 call_id。
        """
        if not call_id:
            return False
        base = self._http_base()
        url = "%s/sessions/%s/tool_result" % (base, self.session_id)
        body = json.dumps({"call_id": call_id, "content": content}).encode("utf-8")
        try:
            import aiohttp
            async with aiohttp.ClientSession() as sess:
                async with sess.post(url, data=body, timeout=15, headers={
                        "Authorization": "Bearer " + self.token,
                        "Content-Type": "application/json"}) as r:
                    ok = r.status == 200
                    if not ok:
                        log_hint = await r.text()
                        _adapter_log().warning("tool_result 失败 %s %s", r.status, log_hint[:120])
                    return ok
        except Exception as e:
            _adapter_log().warning("tool_result 异常 %s", e)
            return False

    async def inject(self, text: str, role: str = "user") -> bool:
        if not (text or "").strip():
            return False
        try:
            await self._send({"event": "session.inject", "text": text, "role": role})
            return True
        except Exception as e:
            _adapter_log().warning("session.inject 失败 %s", e)
            return False

    async def session_interrupt(self) -> bool:
        try:
            await self._send({"event": "session.interrupt"})
            return True
        except Exception as e:
            _adapter_log().warning("session.interrupt 失败 %s", e)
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

        这里消化 protocol v2 的握手/回执：`session.config.applied` 只更新
        能力状态，不进业务循环；`finish` 直接终止；`response.audio_started`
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
                    continue          # 终止后的迟到音频：按 §5/§6 丢弃
                return AudioChunk(pcm=raw, sr=self.caps.sr_out)
            try:
                m = json.loads(raw)
            except json.JSONDecodeError:
                continue
            ev = m.get("event", "")
            if ev == "session.config.applied":
                self._on_config_applied(m)
                self._track_seq(m)
                continue
            if ev == "finish":
                await self._on_finish(m)
            if ev == "session.created":
                self._track_seq(m)
                continue
            self._track_seq(m)
            if ev in ("response.created", "response.audio_started", "finish_text"):
                self._note_turn(m)
            if ev in ("response.created", "response.done", "response.canceled"):
                self.audio_active = False
            elif ev == "response.audio_started":
                self.audio_active = True
            if self._stale(m):
                continue
            return m

    # ---------------- 一轮 ----------------

    async def turn(self, req: TurnRequest) -> AsyncIterator[Event]:
        if self._ws is None:
            await self.open()

        cfg = {"event": "session.config", "language": req.language or self.language}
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
                cfg["event"] = "session.config.patch"
                await self._send(cfg)
        else:
            await self._send(cfg)

        if req.mode in (Mode.TTS, Mode.CHAT, Mode.PLAN):
            if not req.text:
                raise EngineError("%s 模式需要 text" % req.mode.value)
            # 注意：RTC 协议没有 image 事件，发了会挂到超时。
            # 视觉接入需要服务端支持，先不用这里。
            await self._send({"event": "text", "text": req.text})
            await self._send({"event": "finish_text"})
        else:
            if not req.pcm:
                raise EngineError("ASR/FULL 模式需要 pcm")
            await self._push_audio(req.pcm, req.sr)
            await self._send({"event": "finish_audio"})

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
                    continue
                yield AudioChunk(pcm=raw, sr=self.caps.sr_out)
                continue

            try:
                m = json.loads(raw)
            except json.JSONDecodeError:
                continue

            ev = m.get("event", "")
            if ev == "session.config.applied":
                self._on_config_applied(m)
                self._track_seq(m)
                continue
            if ev == "finish":
                await self._on_finish(m)
            self._track_seq(m)
            if ev in ("response.created", "response.audio_started", "finish_text"):
                self._note_turn(m)

            if ev == "text":
                yield AsrPartial(text=m.get("text", ""))
            elif ev == "finish_text":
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
                            if e2 == "finish":
                                await self._on_finish(m2)
                            if e2 == "session.config.applied":
                                self._on_config_applied(m2)
                                continue
                            self._track_seq(m2)
                            if e2 in ("response.done", "response.canceled", "done"):
                                break
                    except Exception:
                        pass
                    return
            elif ev == "response.audio_started":
                self.audio_active = True
                yield AudioStarted(turn_id=str(m.get("turn_id") or ""),
                                   content_index=int(m.get("content_index") or 0))
            elif ev == "response.created":
                self.audio_active = False
            elif ev == "agent.thinking":
                if not self._stale(m):
                    yield Thinking(stage=m.get("stage") or m.get("phase") or "")
            elif ev == "llm.delta":
                if not self._stale(m):
                    yield TextDelta(text=m.get("text") or m.get("delta") or "")
            elif ev == "response.tool_call":
                if not self._stale(m):
                    yield ToolCall(name=m.get("name", ""), arguments=m.get("arguments") or {})
            elif ev in ("response.done", "done"):
                self.audio_active = False
                yield ResponseDone(status=str(m.get("status") or "completed"),
                                   audio_end_ms=int(m.get("audio_end_ms") or 0),
                                   dropped_input_ms=int(m.get("dropped_input_ms") or 0),
                                   canceled=bool(m.get("canceled")))
                return
            elif ev == "response.canceled":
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
            elif ev == "cancel.ack":
                # 空闲/重复 cancel：不是终止事件，不能当 ResponseCanceled。
                _adapter_log().info("cancel.ack active=%s state=%s already=%s",
                                    m.get("active"), m.get("state"),
                                    m.get("already_canceled"))
            elif ev == "input.ignored":
                _adapter_log().warning("input.ignored reason=%s dropped_ms=%s",
                                       m.get("reason"), m.get("dropped_ms"))
            elif ev == "session.created":
                yield SessionOpened(session_id=m.get("session_id", ""),
                                    features=tuple(m.get("features") or ()),
                                    limits=dict(m.get("limits") or {}))
            elif ev == "assist.request":
                yield AssistRequest(call_id=str(m.get("id") or ""),
                                    task=str(m.get("task") or ""),
                                    deadline_ms=int(m.get("deadline_ms") or 0))
            elif ev == "assist.canceled":
                yield AssistCanceled(call_id=str(m.get("id") or ""))
            elif ev == "session.state":
                yield SessionState(phase=str(m.get("phase") or ""),
                                   turn_id=str(m.get("turn_id") or ""),
                                   pending_tools=int(m.get("pending_tools") or 0))
            # response.created / tool_waiting / 未知事件不产生业务事件
