# -*- coding: utf-8 -*-
"""
本地兜底引擎：只有 TTS（系统 say）。

它的存在是解耦的证明：同一个 VoiceEngine 端口，两种完全不同的实现，
应用层代码一行不改。**它只能做 TTS，所以 caps.modes 里只有 tts** ——
应用据此自动降级，而不是撞上去才报错。
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
from typing import AsyncIterator


from ..ports import (AudioChunk, Capabilities, EngineError, Event, Mode,
                     ResponseDone, TurnRequest, VoiceEngine)

SR_OUT = 48000


class LocalSay(VoiceEngine):
    name = "local-say"
    caps = Capabilities(
        owns_vad=False, owns_barge_in=False, owns_memory=False,
        streaming_asr=False, streaming_tts=False,
        text_in=True, text_out=False, audio_in=False, audio_out=True,
        sr_out=SR_OUT, modes=("tts",),
    )

    def __init__(self, voice: str | None = None):
        from app.config import cfg
        self.voice = voice or cfg.say_voice

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def cancel(self, played_ms: float | None = None,
                     reason: str = "client_cancel") -> None:
        pass

    async def turn(self, req: TurnRequest) -> AsyncIterator[Event]:
        if req.mode is not Mode.TTS:
            raise EngineError(f"{self.name} 只支持 tts，不支持 {req.mode.value}")
        if not req.text:
            raise EngineError("TTS 需要 text")

        loop = asyncio.get_running_loop()
        pcm = await loop.run_in_executor(None, self._render, req.text)
        step = SR_OUT // 20 * 2
        for i in range(0, len(pcm), step):
            yield AudioChunk(pcm=pcm[i:i + step], sr=SR_OUT)
        yield ResponseDone()

    def _render(self, text: str) -> bytes:
        with tempfile.TemporaryDirectory() as d:
            aiff = os.path.join(d, "a.aiff")
            cmd = ["say", "-o", aiff]
            if self.voice:
                cmd += ["-v", self.voice]
            cmd.append(text)
            subprocess.run(cmd, check=True, capture_output=True)
            out = subprocess.run(
                ["ffmpeg", "-v", "quiet", "-i", aiff, "-f", "s16le",
                 "-ac", "1", "-ar", str(SR_OUT), "-"],
                capture_output=True, check=True)
            return out.stdout
