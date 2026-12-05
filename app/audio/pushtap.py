# -*- coding: utf-8 -*-
"""最近 N 秒「真正送给引擎」的 PCM 环，带逐帧来源标记。

为什么需要它：排查云端 ASR 幻觉时，只有「麦克风收到什么」（MicIngest 的
10 秒环）不够 —— 中间还有 AGC/谱减/静音门，最后送出去的字节可能已经
是本地填的零。这里在 **rtc_q / tr_q 入队时** 留一份后处理 PCM，
并给每一帧标来源：

  gate_zero       NoiseGate 判定低于阈值，整帧填零（本地填的静音）
  enhancer_zero   前处理后整帧为零（谱减/门控造成）
  client_zero     客户端发来就全零（浏览器侧静音）
  audio           非零音频

聆听模式（专职会话）下 kind 会带 `tr_` 前缀（tr_audio / tr_gate_zero…），
和主会话分开计数。

`__push.wav` 是最近 N 秒实际入队的 PCM；`__push.jsonl` 是逐帧元数据。
两者时间戳一致，可以直接和 ASR 的 finish_text 对齐。
"""

from __future__ import annotations

import io
import json
import time
import wave
from collections import deque
from typing import Optional

SR = 16000


class PushTap:
    """按连接持有的推送环。PCM 只留最近 seconds 秒，元数据对应帧。"""

    def __init__(self, seconds: float = 30.0) -> None:
        self.seconds = float(seconds)
        self.max_bytes = int(self.seconds * SR * 2)
        self._pcm = bytearray()
        self._frames: deque = deque(maxlen=max(100, int(self.seconds * 50) + 20))
        self.frames = 0
        self.by_kind: dict = {}

    def add(self, pcm: bytes, kind: str = "audio",
            raw_db: Optional[float] = None, out_db: Optional[float] = None,
            seq: Optional[int] = None) -> None:
        if not pcm:
            return
        self._pcm.extend(pcm)
        if len(self._pcm) > self.max_bytes:
            del self._pcm[: len(self._pcm) - self.max_bytes]
        self._frames.append({
            "t": round(time.time(), 3),
            "n": len(pcm),
            "kind": kind,
            "raw_db": raw_db,
            "out_db": out_db,
            "seq": seq,
        })
        self.frames += 1
        self.by_kind[kind] = self.by_kind.get(kind, 0) + 1

    def wav(self) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(bytes(self._pcm))
        return buf.getvalue()

    def jsonl(self) -> str:
        return "\n".join(json.dumps(f, ensure_ascii=False) for f in self._frames)

    @property
    def stats(self) -> dict:
        return {
            "frames": self.frames,
            "seconds": self.seconds,
            "bytes": len(self._pcm),
            "kinds": dict(self.by_kind),
        }
