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
    AsrFinal, AsrPartial, AudioChunk, Capabilities, EngineError,
    Event, Mode, ResponseCanceled, ResponseDone, SessionOpened,
    TextDelta, Thinking, ToolCall, TurnRequest, VoiceEngine,
)

try:                                   # websockets >= 13
    from websockets.asyncio.client import connect as ws_connect
except ImportError:                    # 旧版兜底
    from websockets.client import connect as ws_connect

FRAME = 0.02                           # 上行按 20ms 切片推，别一把全灌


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

# agent.delegate：RTC 侧只做了"发起"，没有"带 id 回传结果"的通道，
# 调用后立刻 response.done，模型只能判定失败并说"主 agent 没接上"。
# 直播里这句话会出戏，所以在通道补齐前一律关掉。
from app.config import cfg as _cfg
AGENT_TOOL = _cfg.agent_tool

# 两段式快慢路由。开着的话同一句话有时走快路径、有时升级深想 ——
# 实测：开 >25 秒超时，关 0.3 秒出首字。直播里卡 20 秒是致命的，所以默认关。
AUTO_DEEP = _cfg.deep


class XknotRTC(VoiceEngine):
    name = "xknot-rtc"

    caps = Capabilities(
        owns_vad=True,                 # 服务端 VAD 兜底断句
        owns_barge_in=True,            # 半双工 + cancel
        owns_memory=True,              # history / memory 在服务端
        streaming_asr=True,
        streaming_tts=True,
        sr_in=16000,
        sr_out=24000,
    )

    def __init__(self, uri: str, token: str, *, language: str = "zh",
                 prompt: str | None = None, voice: str | None = None,
                 timeout: float = 20.0):
        self.uri = uri
        self.token = token
        self.language = language
        self.prompt = prompt
        self.voice = voice
        self.timeout = timeout
        self._ws = None
        self._streamed = False
        self.session_id = ""
        self._buf: list[str] = []      # 上一轮没消费完的文本帧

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
        await self._send({"event": "session.config", "language": self.language, **self._cfg_base()})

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

    async def cancel(self) -> None:
        await self._send({"event": "cancel"})

    async def interrupt(self) -> None:
        """别名。上层一直按这个名字叫它，协议里叫 cancel。"""
        await self.cancel()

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
        cfg = {"event": "session.config", "input": "audio", "output": output,
               "bypass_llm": bypass_llm, "agent": AGENT_TOOL}
        if prompt:
            cfg["prompt"] = prompt
        if self.voice:
            cfg["voice_id"] = self.voice
        await self._send(cfg)
        self._streamed = True

    async def push_audio(self, pcm: bytes) -> None:
        if self._ws is None:
            raise EngineError("未连接")
        await self._ws.send(pcm)

    async def trigger(self) -> None:
        """扣扳机：让它开始回答。"""
        await self._send({"event": "finish_audio"})

    async def tool_result(self, call_id: str, content: str) -> bool:
        """
        回传某次 agent.delegate 的结果。

        这是"续当前轮"，不是"插一句用户发言" —— 区别就在 call_id。
        """
        if not call_id:
            return False
        base = self.uri.replace("wss://", "https://").replace("ws://", "http://")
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

    async def inject(self, text: str) -> bool:
        """
        带外注入：把一段指令塞进正在跑的那一轮，让它接着接话/纠偏。

        和 tool_result 不同：这是导演的主动干预，不是回传委托结果。
        复用当前会话（不另开会话），所以直播中安全 —— 这正是「带外管理」的通道。
        """
        if not self.session_id or not (text or "").strip():
            return False
        base = self.uri.replace("wss://", "https://").replace("ws://", "http://")
        url = "%s/sessions/%s/inject" % (base, self.session_id)
        body = json.dumps({"text": text}).encode("utf-8")
        try:
            import aiohttp
            async with aiohttp.ClientSession() as sess:
                async with sess.post(url, data=body, timeout=15, headers={
                        "Authorization": "Bearer " + self.token,
                        "Content-Type": "application/json"}) as r:
                    ok = r.status == 200
                    if not ok:
                        hint = await r.text()
                        _adapter_log().warning("inject 失败 %s %s", r.status, hint[:120])
                    return ok
        except Exception as e:
            _adapter_log().warning("inject 异常 %s", e)
            return False

    async def interrupt_http(self) -> bool:
        """
        带外打断：停掉它正在说的那一轮。

        和 inject 搭配是完整的带外纠偏：先 interrupt 掐断跑题/卡壳的这句，
        再 inject 灌一句纠偏指令。语义对应 live.py 的 hush 命令。
        """
        if not self.session_id:
            return False
        base = self.uri.replace("wss://", "https://").replace("ws://", "http://")
        url = "%s/sessions/%s/interrupt" % (base, self.session_id)
        try:
            import aiohttp
            async with aiohttp.ClientSession() as sess:
                async with sess.post(url, data=b"", timeout=15, headers={
                        "Authorization": "Bearer " + self.token}) as r:
                    ok = r.status == 200
                    if not ok:
                        hint = await r.text()
                        _adapter_log().warning("interrupt 失败 %s %s", r.status, hint[:120])
                    return ok
        except Exception as e:
            _adapter_log().warning("interrupt 异常 %s", e)
            return False

    async def recv_event(self, timeout: float = 30.0):
        """读一个事件（原始 JSON 或 None）。超时返回 None。"""
        try:
            raw = await asyncio.wait_for(self._ws.recv(), timeout)
        except asyncio.TimeoutError:
            return None
        except Exception as e:
            self._ws = None
            raise EngineError(f"连接中断: {e}", code=getattr(e, "code", None)) from e
        if isinstance(raw, bytes):
            return AudioChunk(pcm=raw, sr=self.caps.sr_out)
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None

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
                yield AudioChunk(pcm=raw, sr=self.caps.sr_out)
                continue

            try:
                m = json.loads(raw)
            except json.JSONDecodeError:
                continue

            ev = m.get("event", "")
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
                            if json.loads(raw2).get("event") in ("response.done",
                                                                 "response.canceled",
                                                                 "done"):
                                break
                    except Exception:
                        pass
                    return
            elif ev == "agent.thinking":
                yield Thinking(stage=m.get("stage") or m.get("phase") or "")
            elif ev == "llm.delta":
                yield TextDelta(text=m.get("text") or m.get("delta") or "")
            elif ev == "response.tool_call":
                yield ToolCall(name=m.get("name", ""), arguments=m.get("arguments") or {})
            elif ev in ("response.done", "done"):
                yield ResponseDone()
                return
            elif ev == "response.canceled":
                yield ResponseCanceled()
                return
            elif ev == "session.created":
                yield SessionOpened(session_id=m.get("session_id", ""))
            # 其它事件（response.created 等）先忽略：未知事件不该让整轮失败
