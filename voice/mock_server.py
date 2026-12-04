#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
xknot_rtc 协议的**替身服务**（mock，protocol v5）。

为什么要有它：
  1. 真机连不上时也能把适配器写完、测完
  2. 以后换模型，拿它做回归基准
  3. 协议变了，改这里比改真服务便宜

它按 doc/rtc.md（protocol v5）的事件名和字段走，不实现智能：
  ASR   → 返回一段固定转写
  TTS   → 返回一段 24k 正弦
  FULL  → session.configure → session.ready → finish_text
          → response.created → audio_started → 音频 → done
  cancel → 有活动响应回 response.canceled（带 played_ms/truncated_text），
           空闲/重复只回 cancel.ack

  python3 -m voice.mock_server 8099
"""

from __future__ import annotations

import asyncio
import json
import math
import sys
import uuid

import numpy as np
from aiohttp import WSMsgType, web

from app.config import cfg as _cfg

TOKEN = _cfg.mock_api_key   # 只从环境变量来
SR_OUT = 24000

# session.configure 支持字段（见 rtc.md §9.2）
_CFG_FIELDS = {
    "input", "output", "voice_id", "speed", "language", "prompt",
    "send_reasoning", "enable_thinking", "history", "agent",
    "max_tokens", "top_p", "bypass_llm",
}
_FEATURES = ["turn_id", "seq", "cancel_ack", "played_ms_truncate",
             "input_ignored", "audio_started", "assist"]


def pcm_tone(seconds=0.3, freq=440, sr=SR_OUT) -> bytes:
    n = int(sr * seconds)
    t = np.arange(n, dtype=np.float32) / sr
    x = (np.sin(2 * math.pi * freq * t) * 0.25 * 32767).astype(np.int16)
    return x.tobytes()


def ok_auth(request) -> bool:
    # 没设 TOKEN = 测试模式，来者不拒。它是替身，不是真门面。
    if not TOKEN:
        return True
    h = request.headers.get("Authorization", "")
    if h == "Bearer " + TOKEN:
        return True
    # 浏览器场景：子协议携带
    for p in request.headers.get("Sec-WebSocket-Protocol", "").split(","):
        if p.strip() == "bearer." + TOKEN:
            return True
    return False


async def rtc(request):
    if not ok_auth(request):
        raise web.HTTPUnauthorized(text="bad token")

    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=64 * 1024 * 1024)
    await ws.prepare(request)

    sid = "mock-" + uuid.uuid4().hex[:8]
    cfg = {"input": "audio", "output": "audio", "bypass_llm": False}
    audio_bytes = 0
    text_in = []
    seq = 0
    current = None
    turn_no = 0
    dropped_ms = 0
    last_canceled = ""
    cur = {"turn_id": "", "answer": "", "sent_ms": 0}

    async def send(event: str, *, no_seq: bool = False, **fields):
        nonlocal seq
        obj = {"event": event}
        obj.update(fields)
        if not no_seq:
            seq += 1
            obj["seq"] = seq
        await ws.send_str(json.dumps(obj, ensure_ascii=False))
        return obj

    await send("session.created", session_id=sid, session_request_id=sid,
               request_id=sid, protocol_version=5, configure_required=True,
               features=_FEATURES)
    print(f"[mock] + {sid}", flush=True)

    async def reply():
        """按当前配置产出一轮回答。"""
        nonlocal turn_no, dropped_ms
        turn_no += 1
        tid = "turn-%d" % turn_no
        cur.update(turn_id=tid, answer="", sent_ms=0)
        dropped_ms = 0
        mode_text_out = "text" in str(cfg.get("output", ""))
        mode_audio_out = "audio" in str(cfg.get("output", ""))

        if cfg.get("input") == "text" and cfg.get("bypass_llm"):
            answer = "（TTS 照读）" + "".join(text_in)[:40]
        elif cfg.get("bypass_llm"):
            answer = "这是一段替身转写，用来验证 ASR 通道。"
        else:
            answer = "这是替身回答，服务端此刻不在线。"
        cur["answer"] = answer

        # 真实引擎在音频送完后会先回 ASR 定稿；编排层靠它把 answering 置真。
        if cfg.get("input") == "audio" and not cfg.get("bypass_llm"):
            await send("finish_text", text="（替身转写 %d）" % turn_no,
                       turn_id=tid, request_id=tid)

        await send("response.created", status="in_progress",
                   turn_id=tid, item_id=tid, request_id=tid)

        if not cfg.get("bypass_llm") and cfg.get("enable_thinking"):
            await send("agent.thinking", phase="deep",
                       turn_id=tid, item_id=tid, request_id=tid)
        if not cfg.get("bypass_llm"):
            for piece in [answer[:6], answer[6:12], answer[12:]]:
                await send("llm.delta", text=piece,
                           turn_id=tid, item_id=tid, request_id=tid)
                await asyncio.sleep(0.02)

        # ASR-only：text/finish_text 才是本轮产出（回答不走这两个事件）。
        if mode_text_out and cfg.get("bypass_llm"):
            await send("text", text=answer[:8], turn_id=tid, request_id=tid)
            await send("finish_text", text=answer, turn_id=tid, request_id=tid)

        if mode_audio_out:
            await send("response.audio_started", content_index=0,
                       turn_id=tid, item_id=tid, request_id=tid)
            dur = max(0.3, min(6.0, len(answer) * 0.06))
            tone = pcm_tone(dur)
            step = 960 * 2                 # 40ms/片，24k
            for i in range(0, len(tone), step):
                chunk = tone[i:i + step]
                if current is not None and current.cancelled():
                    return
                await ws.send_bytes(chunk)
                cur["sent_ms"] += (len(chunk) / 2) / SR_OUT * 1000.0
                await asyncio.sleep(0.02)

        await send("response.done", status="completed", canceled=False,
                   content_index=0, audio_end_ms=int(cur["sent_ms"]),
                   dropped_input_ms=int(dropped_ms),
                   turn_id=tid, item_id=tid, request_id=tid)

    async for msg in ws:
        if msg.type == WSMsgType.BINARY:
            audio_bytes += len(msg.data)
            if current is not None and not current.done():
                # 半双工：回答期间的音频被丢弃，显式计数
                dropped_ms += (len(msg.data) / 2) / 16000 * 1000.0
            continue
        if msg.type != WSMsgType.TEXT:
            break
        try:
            m = json.loads(msg.data)
        except json.JSONDecodeError:
            continue

        ev = m.get("event", "")
        if ev == "session.configure":
            for k in _CFG_FIELDS:
                if k in m:
                    cfg[k] = m[k]
            applied = {k: cfg[k] for k in _CFG_FIELDS if k in m}
            unsupported = [k for k in m if k not in _CFG_FIELDS and k != "event"]
            await send("session.ready", ready=True, applied=applied,
                       unsupported=unsupported, effective_at="now",
                       request_id="cfg-%d" % (seq + 1))
        elif ev == "session.config.patch":
            for k in _CFG_FIELDS:
                if k in m:
                    cfg[k] = m[k]
            applied = {k: cfg[k] for k in _CFG_FIELDS if k in m}
            unsupported = [k for k in m if k not in _CFG_FIELDS and k != "event"]
            await send("session.config.patched", applied=applied,
                       unsupported=unsupported, effective_at="next_turn",
                       request_id="cfg-%d" % (seq + 1))
        elif ev == "text":
            text_in.append(m.get("text", ""))
        elif ev in ("finish_text", "finish_audio"):
            if current is not None and not current.done():
                # 回答期间：按 §4.6 回 input.ignored，不排队到下一轮。
                if ev == "finish_audio":
                    await send("input.ignored", reason="response_in_progress",
                               dropped_ms=int(dropped_ms),
                               turn_id=cur["turn_id"], request_id=cur["turn_id"])
                else:
                    await send("input.ignored", reason="response_in_progress",
                               dropped_text_chars=len(m.get("text") or ""),
                               turn_id=cur["turn_id"], request_id=cur["turn_id"])
                continue
            current = asyncio.create_task(reply())
        elif ev == "cancel":
            played = m.get("played_ms")
            try:
                played = None if played is None else float(played)
            except (TypeError, ValueError):
                played = None
            if current is not None and not current.done():
                tid = cur["turn_id"]
                sent = cur["sent_ms"]
                current.cancel()
                try:
                    await current
                except asyncio.CancelledError:
                    pass
                end = sent if played is None else min(max(0.0, played), sent)
                source = "server_sent" if played is None else "client_played"
                cut = ""
                if cur["answer"]:
                    if played is None:
                        # §4.4 更新：server_sent 也给 best-effort 前缀，
                        # 它可能比实际播放多（客户端还有缓冲）。
                        cut = cur["answer"]
                    elif end > 0 and sent > 0:
                        ratio = max(0.0, min(1.0, end / sent))
                        cut = cur["answer"][:max(1, int(len(cur["answer"]) * ratio))]
                await send("response.canceled", turn_id=tid, item_id=tid,
                           content_index=0, status="cancelled", canceled=True,
                           reason=str(m.get("reason") or "client_cancel"),
                           audio_end_ms=int(end), audio_end_ms_source=source,
                           truncated_text=cut, truncated_chars=len(cut),
                           truncated_approximate=True, cancel_ms=1,
                           dropped_input_ms=int(dropped_ms), request_id=tid)
                last_canceled = tid
                dropped_ms = 0
            else:
                await send("cancel.ack", active=False,
                           state="canceled" if last_canceled else "idle",
                           turn_id=None, already_canceled=bool(last_canceled),
                           cancel_ms=1, request_id="ack-%d" % (seq + 1))
        elif ev == "finish":
            await send("finish", no_seq=True, code="success", message="bye",
                       request_id="finish-%d" % sid)
            break

    if current is not None and not current.done():
        current.cancel()
    print(f"[mock] - {sid}  audio_in={audio_bytes}B  text_in={''.join(text_in)[:20]!r}", flush=True)
    return ws


async def healthz(request):
    return web.json_response({"status": "ok", "service": "xknot-rtc-mock",
                              "protocol_version": 5})


def make_app():
    app = web.Application()
    app.router.add_get("/healthz", healthz)
    app.router.add_get("/v1/tools/rtc", rtc)
    return app


async def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    runner = web.AppRunner(make_app(), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    print(f"替身服务 http://127.0.0.1:{port}   ws://127.0.0.1:{port}/v1/tools/rtc", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
