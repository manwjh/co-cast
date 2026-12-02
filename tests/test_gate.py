# -*- coding: utf-8 -*-
"""帧级静音门（NoiseGate）的回滞/拖尾测试。

这条门在实时链路上，出错的表现不是报错，而是「尾音被切碎」或
「底噪没压掉」。所以把三个语义钉死：

  · 关闭态：低于阈值就填零（长度不变）
  · 打开态：阈值下方 3 dB 内继续放行（回滞）
  · 跌破下限后：再放 5 帧（100ms）才关（拖尾）

阈值用 -42 dBFS，和 config.noise_gate_db 默认值一致。
"""
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.audio.dsp import NoiseGate, frame_dbfs, noise_gate

HOP = 320
TH = -42.0


def check(name, ok, detail=""):
    print(("  ✓ " if ok else "  ✗ ") + name + ("  " + detail if detail else ""))
    return ok


def tone(dbfs, n=HOP, f=440.0):
    """生成一段 RMS 约等于 dbfs 的正弦（16k，单声道 int16）。"""
    amp = (10 ** (dbfs / 20.0)) * math.sqrt(2)
    i = np.arange(n)
    return np.rint(np.sin(2 * np.pi * f * i / 16000) * amp * 32768).astype(np.int16)


def main():
    ok = True
    print("帧级静音门（回滞 + 拖尾）")

    quiet = tone(-60).tobytes()
    speech = tone(-30).tobytes()
    edge = tone(-43).tobytes()       # 阈值下方 1 dB：只在打开态该放行
    loud = tone(-41).tobytes()       # 阈值上方 1 dB：关闭态也能开

    # 1 关闭态：静音填零，但长度必须一进一出相等
    g = NoiseGate(TH)
    out, gated = g.process(quiet)
    ok &= check("关闭态填零", gated and out == bytes(len(quiet)),
                "len %d → %d" % (len(quiet), len(out)))

    # 2 阈值上方：打开并原样透传
    out, gated = g.process(loud)
    ok &= check("阈值上方开闸", (not gated) and out == loud,
                "%.1f dBFS" % frame_dbfs(loud))
    ok &= check("开闸后 open=True", g.open)

    # 3 回滞：打开态下 -43 dBFS 仍放行（关闭态则会被压）
    out, gated = g.process(edge)
    ok &= check("打开态回滞放行 -43", not gated, "%.1f dBFS" % frame_dbfs(edge))

    g2 = NoiseGate(TH)
    out, gated = g2.process(edge)
    ok &= check("关闭态 -43 仍压", gated, "%.1f dBFS" % frame_dbfs(edge))

    # 4 拖尾：话音结束后 5 帧静音放行，第 6 帧才关
    flags = []
    for _ in range(6):
        _out, gated = g.process(quiet)
        flags.append(gated)
    ok &= check("拖尾 5 帧后关闭", flags == [False] * 5 + [True], str(flags))

    # 5 再次开口能立即打开（不因为刚关过而滞后）
    _out, gated = g.process(loud)
    ok &= check("再开口立即开闸", not gated)

    # 6 stats：累计 + 瞬时 + 阈值都可读
    st = g.stats
    ok &= check("stats 可读",
                {"frames", "gated", "gated_ratio", "gate_now", "open",
                 "threshold_db"} <= set(st), str(st))
    ok &= check("gate_now 在 0~1", 0.0 <= st["gate_now"] <= 1.0, str(st["gate_now"]))

    # 7 无状态版本仍按单帧判决（离线工具用）
    out, gated = noise_gate(quiet, TH)
    ok &= check("无状态门：静音填零", gated and out == bytes(len(quiet)))
    out, gated = noise_gate(speech, TH)
    ok &= check("无状态门：语音透传", (not gated) and out == speech)

    # 8 帧长不变（等长是下游协议时序的前提）
    g3 = NoiseGate(TH)
    same = all(len(g3.process(tone(-60 + i).tobytes())[0]) == HOP * 2 for i in range(20))
    ok &= check("任意电平输出等长", same)

    print("----------------------------------------------")
    print("通过" if ok else "不通过")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
