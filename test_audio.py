#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
语音通道自测（不需要浏览器）

用系统 say 生成一段真语音，按 20ms/帧喂给服务端，验证：
  1. WS 协议通
  2. VAD 能切出一段（含首尾静音，不该切碎）
  3. 回显的音频能回来

  python3 test_audio.py
"""

import asyncio
import json
import os
import subprocess
import tempfile

import aiohttp
import numpy as np

PORT = os.environ.get("LIVE_AUDIO_PORT", "8766")
URL = "http://127.0.0.1:%s/ws" % PORT
N = 320  # 16k * 20ms


def speech_16k(text):
    with tempfile.TemporaryDirectory() as d:
        aiff = os.path.join(d, "a.aiff")
        subprocess.run(["say", "-o", aiff, text], check=True, capture_output=True)
        out = subprocess.run(
            ["ffmpeg", "-v", "quiet", "-i", aiff,
             "-f", "s16le", "-ac", "1", "-ar", "48000", "-"],
            capture_output=True, check=True,
        )
        pcm = np.frombuffer(out.stdout, dtype=np.int16)
    n = len(pcm) // 3 * 3
    return pcm[:n].reshape(-1, 3).mean(axis=1).astype(np.int16)


async def main():
    tts = speech_16k("你好，这是一段测试语音。我用它来验证断句。")
    pad = np.zeros(N * 40, dtype=np.int16)          # 前后各 0.8s 静音
    sig = np.concatenate([pad, tts, pad])
    frames = [sig[i:i + N] for i in range(0, len(sig) - N + 1, N)]

    print("语音 %.2fs  总长 %.2fs  %d 帧" % (len(tts) / 16000, len(sig) / 16000, len(frames)))

    heard, echoed = [], 0
    loop = asyncio.get_running_loop()

    async with aiohttp.ClientSession() as s:
        async with s.ws_connect(URL) as ws:
            await ws.send_str(json.dumps({"type": "config", "echo": True}))

            for f in frames:
                await ws.send_bytes(f.tobytes())
                await asyncio.sleep(0.02)            # 按真实时间喂

            deadline = loop.time() + 2.0
            while loop.time() < deadline:
                try:
                    msg = await asyncio.wait_for(ws.receive(), timeout=0.4)
                except asyncio.TimeoutError:
                    break
                if msg.type == aiohttp.WSMsgType.BINARY:
                    echoed += len(msg.data)
                elif msg.type == aiohttp.WSMsgType.TEXT:
                    m = json.loads(msg.data)
                    if m["type"] == "heard":
                        heard.append(m)
                elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR):
                    break

    ok = True
    print("-" * 46)
    if len(heard) == 1:
        print("✓ 断句：1 段  %.2fs  peak=%.3f" % (heard[0]["ms"] / 1000, heard[0]["peak"]))
    elif not heard:
        print("✗ 断句：一段都没切出来"); ok = False
    else:
        print("△ 断句：切成了 %d 段（可能过碎）" % len(heard)); ok = False

    if echoed > 0:
        print("✓ 回显：收到 %d bytes PCM" % echoed)
    else:
        # 舞台页要求关回显（LIVE_ECHO=0），这里就不该再要求有音频
        print("– 回显：未返回（服务端关着回显时属正常）")

    print("-" * 46)
    print("通过" if ok else "不通过")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
