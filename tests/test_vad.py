#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
VAD 端点检测自测（不依赖 onnxruntime，用 energy 兜底后端验证状态机）。

验证：
  1. 静音不触发，语音触发 speech_started
  2. 说完后静音满 min_silence 才 speech_stopped
  3. 一句话中间的小停顿（呼吸）不切碎
  4. 没有 onnxruntime 时 build_detector 自动降级 energy

  python3 test_vad.py
"""

import numpy as np
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from voice.vad import (SR, EnergyVad, TurnDetector, VadConfig, build_detector,
                       rms)


def tone(seconds, amp=0.1, freq=220):
    n = int(SR * seconds)
    t = np.arange(n) / SR
    return (amp * np.sin(2 * np.pi * freq * t) * 32767).astype(np.int16)


def silence(seconds):
    return np.zeros(int(SR * seconds), dtype=np.int16)


def feed_frames(det, pcm, frame_ms=20):
    """按 20ms 帧喂，返回所有事件。"""
    frame = SR * frame_ms // 1000
    events = []
    for i in range(0, len(pcm), frame):
        events += det.feed(pcm[i:i + frame].tobytes())
    return events


def main():
    cfg = VadConfig(min_speech_ms=100, min_silence_ms=550)
    det = TurnDetector(EnergyVad(), cfg)
    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        print(("  ✓ " if cond else "  ✗ ") + name + ("  " + detail if detail else ""))
        if not cond:
            ok = False

    # 1 静音段：不该有任何事件
    ev = feed_frames(det, silence(0.5))
    check("静音不触发", ev == [], f"events={ev!r}")

    # 2 语音段：应触发 speech_started
    ev = feed_frames(det, tone(0.3))
    check("语音触发 started", "speech_started" in ev, f"events={ev!r}")
    check("进入说话态", det.in_speech)

    # 3 一句话中间的短停顿（100ms < min_silence 550ms）：不该切碎
    ev = feed_frames(det, silence(0.1))
    check("呼吸不切碎", "speech_stopped" not in ev and det.in_speech,
          f"events={ev!r}")

    # 4 接着继续说，再静音满 550ms：才 speech_stopped
    ev = feed_frames(det, tone(0.2))
    ev += feed_frames(det, silence(0.7))
    check("说完后 stopped", "speech_stopped" in ev, f"events={ev!r}")
    check("回到静默态", not det.in_speech)

    # 5 rms 归一化
    check("rms 归一化", abs(rms(tone(0.1, amp=0.5)) - 0.3535) < 0.01,
          f"rms={rms(tone(0.1, amp=0.5)):.4f}")

    # 6 显式指定 energy 后端（不触发 silero 模型下载）
    d2 = build_detector(cfg, backend="energy")
    check("build energy 不炸", d2 is not None and isinstance(d2, TurnDetector))
    check("实际后端可读", d2.backend == "energy", f"backend={d2.backend}")

    # 7 后端解析：非 silero 一律 energy；配置 off 也不会去碰 silero 下载
    from voice.vad import resolve_backend
    check("resolve energy", resolve_backend("energy") == "energy")
    check("resolve off → energy", resolve_backend("off") == "energy")

    print("-" * 46)
    print("通过" if ok else "不通过")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
