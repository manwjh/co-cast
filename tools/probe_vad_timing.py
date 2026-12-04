#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""量一段 wav 的 VAD 端点时序：配置值 vs 实际值。

为什么需要它：`VAD_MIN_SILENCE_MS=550` 只是配置；实际事件受 VAD 后端的
hop 影响（energy 20ms / silero 32ms），还会被帧对齐量化。联调时拿一段
真实录音跑一遍，能直接看到「说完到 speech_stopped 到底多少毫秒」。

    python3 tools/probe_vad_timing.py --wav .private/last-mic.wav
    python3 tools/probe_vad_timing.py --wav /tmp/x.wav --backend both
"""

from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.audio.vad import SR, VadConfig, build_detector, rms


def load(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise ValueError("只支持 16bit 单声道 wav")
        sr = w.getframerate()
        pcm = w.readframes(w.getnframes())
    if sr != SR:
        a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        n = int(round(len(a) * SR / sr))
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)
        pcm = np.rint(a).astype(np.int16).tobytes()
    return pcm


def probe(pcm: bytes, backend: str, min_speech: int, min_silence: int) -> None:
    cfg = VadConfig(min_speech_ms=min_speech, min_silence_ms=min_silence)
    det = build_detector(cfg, backend=backend)
    frames = [pcm[i:i + 640] for i in range(0, len(pcm) - 639, 640)]
    # 最后一段有声帧：用 -40dBFS 粗判，只用于算「说完到 stopped」。
    last_voice = -1
    for i, f in enumerate(frames):
        a = np.frombuffer(f, dtype=np.int16)
        if rms(a) > 0.01:
            last_voice = i

    events = []
    for i, f in enumerate(frames):
        for ev in det.feed(f):
            events.append(((i + 1) * 20, ev))

    print("  backend=%s  hop=%dms  min_speech=%d帧  min_silence=%d帧  实际=%s"
          % (det.backend, det.hop_ms, det.min_speech_frames,
             det.min_silence_frames,
             "silero" if det.backend == "silero" else "energy"))
    if not events:
        print("  没有端点事件（可能整段静音/整段语音）")
        return
    for ms, ev in events:
        extra = ""
        if ev == "speech_stopped" and last_voice >= 0:
            extra = "  （距最后一个有声帧 %dms）" % (ms - last_voice * 20)
        elif ev == "speech_started":
            extra = "  （配置 min_speech=%dms）" % min_speech
        print("  %6dms  %s%s" % (ms, ev, extra))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="probe_vad_timing",
                                 description="量 wav 的 VAD 端点时序")
    ap.add_argument("--wav", required=True, help="16bit 单声道 wav（任意采样率）")
    ap.add_argument("--backend", default="both", choices=("silero", "energy", "both"))
    ap.add_argument("--min-speech", type=int, default=100)
    ap.add_argument("--min-silence", type=int, default=550)
    a = ap.parse_args(argv)
    pcm = load(Path(a.wav))
    print("输入 %s  %.2fs" % (a.wav, len(pcm) / 2 / SR))
    backends = ("silero", "energy") if a.backend == "both" else (a.backend,)
    for b in backends:
        probe(pcm, b, a.min_speech, a.min_silence)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
