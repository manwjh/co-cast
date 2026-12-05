# -*- coding: utf-8 -*-
"""音频语料与帧化工具。

L1 用合成音即可：mock 引擎不看波形内容，VAD/门控只看能量包络。
真实引擎场景可传 `{"kind": "wav", "path": ...}`，用 tools/make_audio_fixtures.py
从系统 TTS 生成的 16k 单声道 wav。
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent.parent
SR = 16000
FRAME_MS = 20
FRAME_SAMPLES = SR * FRAME_MS // 1000
FRAME_BYTES = FRAME_SAMPLES * 2
MAGIC = 0xA7


def _fade(x: np.ndarray, ms: int = 10) -> np.ndarray:
    n = max(1, SR * ms // 1000)
    if len(x) <= 2 * n:
        return x
    ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
    x[:n] *= ramp
    x[-n:] *= ramp[::-1]
    return x


def speech(seconds: float = 1.5, *, amp: float = 0.25, f0: float = 180.0,
           sr: int = SR) -> np.ndarray:
    """带音节包络的类人声谐波，足够触发 energy VAD。"""
    n = max(1, int(seconds * sr))
    t = np.arange(n, dtype=np.float32) / sr
    # 3Hz 音节包络；基频 + 两个谐波，避免纯正弦被某些 VAD 当噪声
    env = 0.55 + 0.45 * np.sin(2 * np.pi * 3.0 * t) ** 2
    x = (np.sin(2 * np.pi * f0 * t)
         + 0.5 * np.sin(2 * np.pi * f0 * 2 * t)
         + 0.25 * np.sin(2 * np.pi * f0 * 3 * t))
    x = (x / 1.75) * env * amp
    x = _fade(x.astype(np.float32))
    return np.clip(x * 32767.0, -32768, 32767).astype(np.int16)


def silence(seconds: float = 1.0, sr: int = SR) -> np.ndarray:
    return np.zeros(max(1, int(seconds * sr)), dtype=np.int16)


def noise(seconds: float = 1.0, *, amp: float = 0.01, seed: int = 0,
          sr: int = SR) -> np.ndarray:
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(max(1, int(seconds * sr))).astype(np.float32) * amp
    return np.clip(x * 32767.0, -32768, 32767).astype(np.int16)


def filler(*, sr: int = SR) -> np.ndarray:
    """几声很短的「嗯」：有能量、但转写出来是语气词。"""
    out = []
    for _ in range(5):
        out.append(speech(0.12, amp=0.18, f0=160, sr=sr))
        out.append(silence(0.10, sr=sr))
    return np.concatenate(out) if out else silence(0.2, sr=sr)


def load_wav(path) -> np.ndarray:
    """读 16bit 单声道 wav；其它采样率线性重采样到 16k。"""
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError("只支持 16bit PCM：%s" % path)
        ch, sr = w.getnchannels(), w.getframerate()
        raw = w.readframes(w.getnframes())
    a = np.frombuffer(raw, dtype=np.int16)
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1).astype(np.int16)
    if sr != SR:
        n = int(round(len(a) * SR / sr))
        a = np.interp(np.linspace(0, len(a) - 1, n),
                      np.arange(len(a)), a.astype(np.float32)).astype(np.int16)
    return a


def write_wav(path, pcm, sr: int = SR) -> str:
    """pcm 可以是 int16 ndarray，也可以是原始字节。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(pcm, (bytes, bytearray)):
        data = bytes(pcm)
    else:
        data = np.asarray(pcm, dtype=np.int16).tobytes()
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data)
    return str(p)


def make_audio(spec: dict) -> np.ndarray:
    """按场景里的 audio 声明造/读一段 16k PCM。"""
    kind = (spec or {}).get("kind", "speech")
    if kind == "speech":
        return speech(float(spec.get("seconds", 1.5)),
                      amp=float(spec.get("amp", 0.25)),
                      f0=float(spec.get("freq", 180.0)))
    if kind == "filler":
        return filler()
    if kind == "silence":
        return silence(float(spec.get("seconds", 2.0)))
    if kind == "noise":
        return noise(float(spec.get("seconds", 2.0)),
                     amp=float(spec.get("amp", 0.01)),
                     seed=int(spec.get("seed", 0)))
    if kind == "wav":
        p = Path(spec["path"])
        if not p.is_absolute():
            p = ROOT / p
        return load_wav(p)
    raise ValueError("未知音频类型：%s" % kind)


def frames(pcm: np.ndarray, *, framed: bool = True,
           start_seq: int = 0, cap0_ms: int | None = None) -> list[bytes]:
    """切成 20ms 帧；framed=True 时加 magic+seq 帧头。

    cap0_ms 给了就是 v2 帧头（多 4 字节采集时刻，逐帧 +20ms），
    不给保持 v1 —— 老用例一个字都不用改。
    """
    raw = np.asarray(pcm, dtype=np.int16).tobytes()
    out = []
    seq = start_seq
    for i in range(0, len(raw) - FRAME_BYTES + 1, FRAME_BYTES):
        body = raw[i:i + FRAME_BYTES]
        if framed:
            head = bytes([MAGIC, seq & 0xFF, (seq >> 8) & 0xFF, 0])
            if cap0_ms is not None:
                head += ((int(cap0_ms) + (i // FRAME_BYTES) * FRAME_MS)
                         & 0xFFFFFFFF).to_bytes(4, "little")
            out.append(head + body)
        else:
            out.append(body)
        seq = (seq + 1) & 0xFFFF
    return out
