#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
上行入口自测（app/audio/mic.py）。

这个模块的底线只有一条：**观测可以少，音频不能少。**
所以每个用例都在验证"输出该等于输入"，而不是"统计对不对"。

  1 裸 PCM（老客户端）原样透传
  2 协商帧头后：剥头，PCM 一字节不差
  3 序号空洞被计数（第一次能发现丢帧）
  4 全零帧被计数；连续 10 秒全零才告警（安静不是异常）
  5 拆不开的帧：记账，但音频照旧送下去
  6 诊断环按实例隔离（不共享全局环）
  7 环有上限，不会无限长

  python3 test_mic.py
"""

import numpy as np
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.audio.mic import (FLAG_CLIENT_ZERO, FRAME_BYTES, HEADER, HEADER_V2,
                       MicIngest, analyze_pcm)

SR = 16000


def tone(amp=0.1, freq=220, samples=320, phase=0.0):
    t = (np.arange(samples) / SR) + phase
    return (amp * np.sin(2 * np.pi * freq * t) * 32767).astype(np.int16).tobytes()


def silence(samples=320):
    return np.zeros(samples, dtype=np.int16).tobytes()


def main():
    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        print(("  ✓ " if cond else "  ✗ ") + name + ("  " + detail if detail else ""))
        if not cond:
            ok = False

    # 1 裸 PCM：老客户端不握手，服务端必须原样透传
    ing = MicIngest()
    pcm = tone()
    out = ing.push(pcm)
    check("裸 PCM 透传", out == pcm, "len=%d" % len(out or b""))
    check("未协商时 framed=False", ing.framed is False)

    # 2 协商帧头：剥头后一字节不差
    ing = MicIngest()
    ing.enable_framed()
    pcm = tone(phase=0.3)
    framed = MicIngest.wrap(pcm, seq=7, flags=0)
    check("帧头长度", len(framed) == len(pcm) + HEADER,
          "%d+%d=%d" % (len(pcm), HEADER, len(framed)))
    out = ing.push(framed)
    check("剥头后 PCM 一致", out == pcm)
    check("seq 记录正确", ing.last_seq == 7, "last_seq=%s" % ing.last_seq)

    # 3 连续帧 + 一次空洞：gaps 要等于缺的帧数
    for i in range(8, 13):
        ing.push(MicIngest.wrap(tone(), seq=i))
    ing.push(MicIngest.wrap(tone(), seq=16))     # 13,14,15 丢了 → 3 帧
    check("序号空洞计数", ing.gaps == 3, "gaps=%d" % ing.gaps)
    check("体检测出丢帧", "丢了 3 帧" in ing.report()["issues"],
          str(ing.report()["issues"]))

    # 4 全零帧：计零率，并在窗口满时告警
    ing = MicIngest(window_frames=20)
    ing.enable_framed()
    for i in range(20):
        p = silence() if i % 2 == 0 else tone()
        ing.push(MicIngest.wrap(p, seq=i, flags=FLAG_CLIENT_ZERO if i % 2 == 0 else 0))
    ev = ing.take_events()
    kinds = [e["kind"] for e in ev]
    check("零帧被计数", ing.zeros == 10, "zeros=%d" % ing.zeros)
    check("零率约 50%", abs(ing.stats["zero_ratio"] - 0.5) < 0.01,
          "ratio=%.3f" % ing.stats["zero_ratio"])
    check("零率不再报警（安静不是异常）", "zero_ratio" not in kinds, str(kinds))
    check("客户端自报零也计数", ing.client_zero == 10, "client_zero=%d" % ing.client_zero)

    # 4b 连续 10 秒全零才报「麦克风没了」，同一个静默段只报一次
    ing = MicIngest(window_frames=20)
    ing.enable_framed()
    for i in range(600):
        ing.push(MicIngest.wrap(silence(), seq=i))
    kinds = [e["kind"] for e in ing.take_events()]
    check("连续静默告警一次", kinds.count("long_silence") == 1, str(kinds))

    # 说话后再次静默：新的一段，应该再报
    for i in range(30):
        ing.push(MicIngest.wrap(tone(), seq=600 + i))
    ing.take_events()
    for i in range(600):
        ing.push(MicIngest.wrap(silence(), seq=630 + i))
    kinds = [e["kind"] for e in ing.take_events()]
    check("新静默段再报一次", kinds.count("long_silence") == 1, str(kinds))

    # 5 拆不开的帧：不能吞音频
    ing = MicIngest()
    ing.enable_framed()
    raw = tone(amp=0.2)
    out = ing.push(raw)                       # 首字节不是 MAGIC
    check("坏帧仍透传音频", out == raw, "bad=%d" % ing.bad)
    check("坏帧被记账", ing.bad == 1, "bad=%d" % ing.bad)

    # 5b 没协商但明显带帧头：必须自动认下来，别把 4 字节头当音频送进引擎
    ing = MicIngest()
    pcm = tone(amp=0.3, phase=0.7)
    out = ing.push(MicIngest.wrap(pcm, seq=1))
    check("自动识别帧头", out == pcm and ing.framed,
          "out=%d framed=%s" % (len(out or b""), ing.framed))

    # 5c v2 帧头：多 4 字节采集时刻，剥头后 PCM 一致，时刻留给上游
    ing = MicIngest()
    ing.enable_framed(2)
    pcm = tone(amp=0.25, phase=0.9)
    framed = MicIngest.wrap(pcm, seq=3, cap_ms=123456)
    check("v2 帧头长度", len(framed) == len(pcm) + HEADER_V2,
          "%d+%d=%d" % (len(pcm), HEADER_V2, len(framed)))
    out = ing.push(framed)
    check("v2 剥头后 PCM 一致", out == pcm)
    check("v2 采集时刻留下", ing.last_cap_ms == 123456, str(ing.last_cap_ms))
    check("v2 版本认出来", ing.stats["hdr"] == 2, str(ing.stats["hdr"]))
    check("v2 seq 照常", ing.last_seq == 3, str(ing.last_seq))

    # 5d v2 里 cap_ms=0 是合法值（页面刚打开），不能被当成「没有时刻」
    out = ing.push(MicIngest.wrap(tone(), seq=4, cap_ms=0))
    check("cap_ms=0 保留", out is not None and ing.last_cap_ms == 0,
          str(ing.last_cap_ms))

    # 5e 一条连接里 v1/v2 混着来：按每帧长度认，别把帧头当音频
    out1 = ing.push(MicIngest.wrap(pcm, seq=5))
    check("混用：v1 仍按 4 字节剥", out1 == pcm and ing.last_cap_ms is None)
    out2 = ing.push(MicIngest.wrap(pcm, seq=6, cap_ms=9))
    check("混用：v2 仍带时刻", out2 == pcm and ing.last_cap_ms == 9)

    # 6 隔离：两个实例互不影响
    a, b = MicIngest(), MicIngest()
    a.enable_framed()
    for i in range(5):
        a.push(MicIngest.wrap(tone(), seq=i))
    check("实例隔离（b 空）", b.frames == 0 and a.frames == 5,
          "a=%d b=%d" % (a.frames, b.frames))

    # 7 环上限：只留最近 ring_seconds
    ing = MicIngest(ring_seconds=1.0)
    for _ in range(200):                      # 200*20ms = 4s
        ing.push(tone())
    cap = int(1.0 * 1000 / 20) * FRAME_BYTES
    check("环有上限", len(ing.ring_pcm()) <= cap,
          "%d <= %d" % (len(ing.ring_pcm()), cap))

    # 8 离线体检能认出"一半是零"
    pcm = b"".join(silence() if i % 2 == 0 else tone() for i in range(40))
    r = analyze_pcm(pcm, window_frames=40)
    check("离线体检报异常", r["ok"] is False and r["zero_ratio"] >= 0.35,
          str({k: r[k] for k in ("zero_ratio", "frames")}))
    clean = analyze_pcm(b"".join(tone() for _ in range(40)), window_frames=40)
    check("干净音频不误报", clean["ok"] is True,
          str({k: clean[k] for k in ("zero_ratio", "bad", "gaps")}))

    # 9 电平告警只在"状态翻转"时报 —— 同一状态连跑 5 个窗口只能出 1 条
    ing = MicIngest(window_frames=10)
    quiet = (np.ones(320, dtype=np.int16) * 3).tobytes()   # 约 -80 dBFS
    for _ in range(50):                                     # 5 个窗口
        ing.push(quiet)
    lows = [e for e in ing.take_events() if e["kind"] == "low_level"]
    check("电平告警不刷屏", len(lows) == 1, "low_level 条数=%d" % len(lows))

    # 10 电平恢复也要报一次（否则没人知道好了）
    loud = tone(amp=0.3)
    for _ in range(20):
        ing.push(loud)
    kinds = [e["kind"] for e in ing.take_events()]
    check("恢复也报一次", "low_level_ok" in kinds, str(kinds))

    # 11 report 里带电平与提示
    r = ing.report()
    check("report 给出电平与结论", "dbfs_median" in r,
          "dbfs_median=%s low_level=%s" % (r.get("dbfs_median"), r.get("low_level")))

    # 12 回滞：电平在门槛附近抖动，不许反复翻转（否则等于没修好刷屏）
    ing = MicIngest(window_frames=10)
    def push_db(dbfs, n=1):
        # 造一个指定 RMS 的 20ms 帧
        amp = 10 ** (dbfs / 20.0) * np.sqrt(2)
        for _ in range(n):
            ing.push((np.sin(np.arange(320) * 0.3) * amp * 32767)
                     .astype(np.int16).tobytes())
    push_db(-48.0, 30)          # 进入"过低"
    entry = [e["kind"] for e in ing.take_events()]
    check("首次进入报一次", entry == ["low_level"], str(entry))
    for _ in range(8):          # 在 -44 / -48 之间来回抖，都不该再报
        push_db(-44.0, 10)
        push_db(-48.0, 10)
    flip = len([e for e in ing.take_events()
                if e["kind"] in ("low_level", "low_level_ok")])
    check("门槛附近不反复翻转", flip == 0, "多报 %d 条" % flip)

    # 13 真的恢复了要报出来
    push_db(-20.0, 30)
    kinds = [e["kind"] for e in ing.take_events()]
    check("明显回升才报恢复", kinds == ["low_level_ok"], str(kinds))

    print("-" * 46)
    print("通过" if ok else "不通过")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
