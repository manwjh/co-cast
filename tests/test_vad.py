#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
VAD 端点检测自测：用 energy 后端验基础语义；装了 onnxruntime 再额外验
silero 的 32ms cadence。

验证：
  1. 静音不触发，语音触发 speech_started
  2. 说完后静音满 min_silence 才 speech_stopped
  3. 一句话中间的小停顿（呼吸）不切碎
  4. 没有 onnxruntime 时 build_detector 自动降级 energy
  5. VadConfig 的毫秒数按实际 hop（energy 20 / silero 32）换算
  6. EnergyVad 的 release_ratio 回滞真的生效

  python3 test_vad.py
"""

import numpy as np
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.audio.vad import (SR, EnergyVad, TurnDetector, VadConfig, build_detector,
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
    from app.audio.vad import resolve_backend
    check("resolve energy", resolve_backend("energy") == "energy")
    check("resolve off → energy", resolve_backend("off") == "energy")

    # 8 电平回滞：打开态用 release_ratio，不在 2.5→1.5 倍之间逐帧翻
    def const(lvl):
        return np.full(320, int(lvl * 32767), dtype=np.int16).tobytes()

    v = EnergyVad()
    v._floor = 0.01
    check("能量 VAD 打开", v.feed(const(0.03)) == [True], "0.03 > 2.5×0.01")
    check("回滞内保持语音", v.feed(const(0.02)) == [True], "0.02 > 1.5×0.01")
    check("跌破 release 才关", v.feed(const(0.01)) == [False], "0.01 < 1.5×0.01")

    # 8.1 数字静音（客户端整段全零）不能把底噪训练到 0，否则房间底噪永久判人声
    z = EnergyVad()
    for _ in range(600):
        z.feed(const(0.0))
    check("数字静音不把底噪训练成 0", z._floor > 0.0001,
          "floor=%.6f" % z._floor)
    check("静音后的房间底噪不误开", z.feed(const(0.001)) == [False])
    check("房间底噪后真人声仍能开", z.feed(const(0.05)) == [True])
    check("人声后仍能回到静音", z.feed(const(0.001)) == [False])

    # 9 32ms hop：状态机必须按 32ms 算，而不是 20ms
    class Fake32:
        hop_ms = 32

        def __init__(self):
            self.value = False

        def feed(self, pcm, sr=SR):
            return [self.value]

        def reset(self):
            pass

    f = Fake32()
    d32 = TurnDetector(f, VadConfig(min_speech_ms=100, min_silence_ms=550))
    check("32ms hop 生效", d32.hop_ms == 32, f"hop={d32.hop_ms}")
    check("32ms: min_speech=4", d32.min_speech_frames == 4,
          str(d32.min_speech_frames))
    check("32ms: min_silence=18", d32.min_silence_frames == 18,
          str(d32.min_silence_frames))
    check("32ms: max_speech=625", d32.max_speech_frames == 625,
          str(d32.max_speech_frames))
    f.value = True
    ev = []
    for _ in range(4):
        ev += d32.feed(b"")
    check("32ms: 4 个判决触发 started", ev == ["speech_started"], f"events={ev!r}")
    f.value = False
    ev = []
    for _ in range(18):
        ev += d32.feed(b"")
    check("32ms: 18 个判决触发 stopped", ev == ["speech_stopped"], f"events={ev!r}")

    # 10 装了 onnxruntime 才验 silero 的真实 cadence：512 样本 = 32ms
    import importlib.util
    if importlib.util.find_spec("onnxruntime") is not None:
        from app.audio.vad import SileroVad, ensure_silero_model
        model = ensure_silero_model()
        if model and resolve_backend("silero") == "silero":
            sv = SileroVad(model)
            n = sum(len(sv.feed(bytes(640))) for _ in range(16))
            check("silero 16×20ms → 10 个 32ms 判决", n == 10, f"booleans={n}")
        else:
            print("  - silero 不可用，跳过真实 cadence")
    else:
        print("  - 无 onnxruntime，跳过真实 cadence")

    print("-" * 46)
    print("通过" if ok else "不通过")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
