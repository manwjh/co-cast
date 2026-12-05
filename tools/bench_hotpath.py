# -*- coding: utf-8 -*-
"""热路径基准：60s 上行音频穿过 MicIngest → VoiceChain → NoiseGate，
同时调用 rtc_loop 每块都会碰的 is_muted / is_watching。

  python3 tools/bench_hotpath.py --seconds 30
  python3 tools/bench_hotpath.py --json

指标：
  rtf      处理耗时 / 音频时长（<1 表示能实时）
  reads    这段音频里 state.read() 被调用的次数（磁盘读）
  frame_ms 每 20ms 帧的平均处理耗时
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import state as state_mod  # noqa: E402
from app.audio.dsp import NoiseGate  # noqa: E402
from app.audio.enhance import EnhanceConfig, VoiceChain  # noqa: E402
from app.audio.mic import FRAME_BYTES, MicIngest  # noqa: E402
from app.config import cfg  # noqa: E402
from app.turn.core import is_muted, is_watching  # noqa: E402
from app.turn.session import Session  # noqa: E402

SR = 16000


def make_pcm(seconds: float) -> bytes:
    """1.2s 类语音 + 0.6s 静音，循环；确保 VAD/门控都真的跑起来。"""
    out = []
    t = 0.0
    while t < seconds:
        n = int(1.2 * SR)
        x = np.arange(n, dtype=np.float32) / SR
        env = 0.55 + 0.45 * np.sin(2 * np.pi * 3.0 * x) ** 2
        sig = (np.sin(2 * np.pi * 180 * x) + 0.5 * np.sin(2 * np.pi * 360 * x)) / 1.5
        out.append(np.clip(sig * env * 0.25 * 32767, -32768, 32767).astype(np.int16))
        out.append(np.zeros(int(0.6 * SR), dtype=np.int16))
        t += 1.8
    return np.concatenate(out)[:int(seconds * SR)].tobytes()


def run(seconds: float) -> dict:
    pcm = make_pcm(seconds)
    frames = [pcm[i:i + FRAME_BYTES] for i in range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES)]

    sess = Session()
    sess.mode = "talk"
    sess.enhancer = VoiceChain(EnhanceConfig(agc=True), backend="energy")
    sess.noise_gate = NoiseGate(cfg.noise_gate_db)
    mic = MicIngest()
    mic.enable_framed()

    reads = [0]
    orig = state_mod.read

    def counted():
        reads[0] += 1
        return orig()

    # 虚拟时钟：音频按 20ms 推进，让 100ms 的 state 缓存像在真实直播里一样
    # 过期；否则 30s 音频 0.1s 内跑完，缓存永远命中，指标失真。
    class _Clock:
        t = 0.0

        @classmethod
        def monotonic(cls):
            return cls.t

        @staticmethod
        def time():
            return time.time()

    orig_time = state_mod.time
    state_mod.time = _Clock
    state_mod.read = counted
    t0 = time.perf_counter()
    try:
        for i, body in enumerate(frames):
            _Clock.t += 0.02
            data = MicIngest.wrap(body, i)
            out = mic.push(data)
            if out is None:
                continue
            out = sess.enhancer.process(out)
            out, _ = sess.noise_gate.process(out)
            is_muted(sess)
            is_watching()
    finally:
        state_mod.read = orig
        state_mod.time = orig_time
    wall = time.perf_counter() - t0
    n = max(1, len(frames))
    return {
        "seconds": round(len(frames) * 0.02, 2),
        "frames": len(frames),
        "wall_s": round(wall, 4),
        "rtf": round(wall / max(0.001, len(frames) * 0.02), 4),
        "frame_ms": round(wall / n * 1000, 4),
        "reads": reads[0],
        "reads_per_s": round(reads[0] / max(0.001, len(frames) * 0.02), 1),
        "vad": getattr(sess.enhancer, "vad_backend", ""),
        "gate_ratio": sess.noise_gate.stats.get("gated_ratio"),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="音频热路径基准")
    ap.add_argument("--seconds", type=float, default=30.0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = run(a.seconds)
    if a.json:
        print(json.dumps(r, ensure_ascii=False))
    else:
        print("音频 %.1fs / %d 帧" % (r["seconds"], r["frames"]))
        print("处理 %.3fs  RTF=%.4f  每帧 %.4fms" % (r["wall_s"], r["rtf"], r["frame_ms"]))
        print("state.read=%d（%.1f/s）  VAD=%s  门控比例=%s" % (
            r["reads"], r["reads_per_s"], r["vad"], r["gate_ratio"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
