#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
xknot_rtc 协议的**替身服务**（mock）。

为什么要有它：
  1. 真机连不上时也能把适配器写完、测完
  2. 以后换模型，拿它做回归基准
  3. 协议变了，改这里比改真服务便宜

它严格按 doc/TESTING.md 的事件名和字段走，不实现任何智能：
  ASR   → 返回一段固定文本
  TTS   → 返回 0.3 秒 440Hz 正弦
  FULL  → 先吐两个 llm.delta，再吐音频，最后 response.done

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

    await ws.send_str(json.dumps({"event": "session.created", "session_id": sid}))
    print(f"[mock] + {sid}", flush=True)

    current = None
    turn_no = 0

    async def reply():
        """按当前配置产出一轮回答。"""
        nonlocal turn_no
        mode_text_out = "text" in str(cfg.get("output", ""))
        mode_audio_out = "audio" in str(cfg.get("output", ""))

        if cfg.get("input") == "text" and cfg.get("bypass_llm"):
            answer = "（TTS 照读）" + "".join(text_in)[:40]
        elif cfg.get("bypass_llm"):
            answer = "这是一段替身转写，用来验证 ASR 通道。"
        else:
            answer = "这是替身回答，服务端此刻不在线。"

        # 真实引擎在音频送完后会先回一个 ASR 定稿，编排层靠它把
        # answering 置真；少了这一步，先到的回答音频会被当成
        # 「未经请求」掐掉。这里补一个合成定稿，模拟真实时序。
        if cfg.get("input") == "audio" and not cfg.get("bypass_llm"):
            turn_no += 1
            await ws.send_str(json.dumps({
                "event": "finish_text", "text": "（替身转写 %d）" % turn_no}))

        await ws.send_str(json.dumps({"event": "response.created"}))

        if not cfg.get("bypass_llm"):
            await ws.send_str(json.dumps({"event": "agent.thinking", "stage": "fast"}))
            for piece in [answer[:6], answer[6:12], answer[12:]]:
                await ws.send_str(json.dumps({"event": "llm.delta", "text": piece}))
                await asyncio.sleep(0.02)

        # text / finish_text 是 **ASR 事件**（用户说完话），不是回答。
        # 回答不能走 text/finish_text 发 —— 那是 ASR 事件，
        # 编排层会当成"用户又说话了"，触发下一轮，自己跟自己无限对话。
        if mode_text_out and cfg.get("bypass_llm"):
            await ws.send_str(json.dumps({"event": "text", "text": answer[:8]}))
            await ws.send_str(json.dumps({"event": "finish_text", "text": answer}))

        if mode_audio_out:
            # 音频长度跟文本长度成正比，否则 cancel 根本来不及
            dur = max(0.3, min(6.0, len(answer) * 0.06))
            tone = pcm_tone(dur)
            step = 960 * 2
            for i in range(0, len(tone), step):
                await ws.send_bytes(tone[i:i + step])
                await asyncio.sleep(0.02)

        await ws.send_str(json.dumps({"event": "response.done"}))

    async for msg in ws:
        if msg.type == WSMsgType.BINARY:
            audio_bytes += len(msg.data)
            continue
        if msg.type != WSMsgType.TEXT:
            break
        try:
            m = json.loads(msg.data)
        except json.JSONDecodeError:
            continue

        ev = m.get("event", "")
        if ev == "session.config":
            for k in ("input", "output", "bypass_llm", "prompt", "voice_id", "language"):
                if k in m:
                    cfg[k] = m[k]
        elif ev == "text":
            text_in.append(m.get("text", ""))
        elif ev in ("finish_text", "finish_audio"):
            if current and not current.done():
                # 已经在回答：这多半是服务端收到我们补发的 finish_text 后
                # 又扣了一次扳机。重开会把本轮的音频掐断，直接忽略。
                continue
            current = asyncio.create_task(reply())
        elif ev == "cancel":
            if current and not current.done():
                current.cancel()
                try:
                    await current
                except asyncio.CancelledError:
                    pass
            await ws.send_str(json.dumps({"event": "response.canceled"}))
        elif ev == "finish":
            break

    if current and not current.done():
        current.cancel()
    print(f"[mock] - {sid}  audio_in={audio_bytes}B  text_in={''.join(text_in)[:20]!r}", flush=True)
    return ws


async def healthz(request):
    return web.json_response({"status": "ok", "service": "xknot-rtc-mock"})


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
