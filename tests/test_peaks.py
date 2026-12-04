#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
波形环自测（app/audio/peaks.py + 上行接线）。

图上的波形要能当证据用，底线是三条：
  1 时间戳是真的（20ms 一格，贴在该段音频的结尾，不是全压在"现在"）
  2 峰值是真的（min/max 取的是原始样本，不缩放、不取平均）
  3 增量是真的（SSE 只推新点；断流不会糊出一屏假历史）

  python3 test_peaks.py
"""

import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.audio.mic import MicIngest
from app.audio.peaks import HOP_MS, PeakRing, WaveCursor

SR = 16000
OK = []


def check(name, cond, detail=""):
    OK.append(bool(cond))
    print(("✓ " if cond else "× ") + name + (("  " + detail) if detail and not cond else ""))


def wave(amp=0.5, samples=4800, sr=48000, freq=220):
    t = np.arange(samples) / sr
    return (amp * np.sin(2 * np.pi * freq * t) * 32767).astype(np.int16)


def main():
    print("=" * 52)
    print("波形环")

    # 1 一块 100ms 的下行音频 → 5 段 20ms，末段贴 now
    now = time.time()
    r = PeakRing(12.0)
    r.add_array(wave(samples=4800, sr=48000), 48000, t=now)
    pts = r.since(0)
    check("100ms 切成 5 段", len(pts) == 5, str(len(pts)))
    check("末段贴 now", abs(pts[-1][0] / 1000.0 - now) < 0.001,
          "%.4f vs %.4f" % (pts[-1][0] / 1000.0, now))
    gaps = [pts[i + 1][0] - pts[i][0] for i in range(len(pts) - 1)]
    check("段间隔 20ms", all(g == HOP_MS for g in gaps), str(gaps))

    # 2 峰值是原始样本的 min/max（正负对称的正弦 ≈ ±amp）
    lo, hi = pts[2][1], pts[2][2]
    check("峰值取原始样本", -17000 < lo < -15000 and 15000 < hi < 17000, "%d~%d" % (lo, hi))

    # 3 静音段是 0，不是"没有点"（没声音也要能画成一条中线）
    r2 = PeakRing(12.0)
    r2.add_array(np.zeros(320, dtype=np.int16), SR, t=now)
    quiet = r2.since(0)
    check("静音也留点", quiet and quiet[0][1] == 0 and quiet[0][2] == 0, str(quiet[:1]))

    # 4 since 只给新的
    newer = r.since(pts[2][0] / 1000.0)
    check("since 只给增量", len(newer) == 2, str(len(newer)))

    # 5 环有上限，不会无限长
    r3 = PeakRing(0.2)
    for i in range(100):
        r3.add_array(np.ones(320, dtype=np.int16) * 100, SR, t=now + i * 0.02)
    check("环有上限", len(r3.since(0)) <= int(0.2 * 1000 / HOP_MS) + 1, str(len(r3.since(0))))

    # 6 游标：首帧只补最近 0.2s，第二次只给新增
    r4 = PeakRing(12.0)
    t0 = time.time()
    for i in range(50):                       # 1 秒历史
        r4.add_array(np.ones(320, dtype=np.int16) * 500, SR, t=t0 + i * 0.02)
    cur = WaveCursor()
    first = cur.take(r4, t0 + 1.0)
    check("首帧只补最近 0.2s", 5 <= len(first) <= 12, str(len(first)))
    again = cur.take(r4, t0 + 1.05)
    check("同一时刻不重复推", again == [], str(len(again)))
    r4.add_array(np.ones(320, dtype=np.int16) * 500, SR, t=t0 + 1.06)
    more = cur.take(r4, t0 + 1.1)
    check("新点会推出来", len(more) == 1, str(len(more)))

    # 7 断流 3 秒（超过 stale）：只补最近 0.2s，不刷一屏假历史
    stale = cur.take(r4, t0 + 4.5)
    check("断流后重新对齐", len(stale) <= 1, str(len(stale)))

    # 8 上行接线：麦克风收到的帧也进了波形环
    ing = MicIngest()
    ing.push(wave(0.4, samples=320, sr=SR).tobytes())
    up = ing.peaks.since(0)
    check("上行进波形环", len(up) == 1 and up[0][2] > 10000, str(up))

    print("-" * 52)
    good = all(OK)
    print("通过" if good else "不通过（%d/%d）" % (sum(OK), len(OK)))
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
