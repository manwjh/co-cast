#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""弱人声不截断回归测试。

复现「从 1 数到 10，后面没了」的根因，钉死两处修复：

  1 AGC 要快 + 自适应底：-56 dBFS 的弱人声，起音 600ms 内就得抬起来，
    抬到 -42 dBFS 静音门阈值以上，否则静音门会把整句吞掉。
  2 端点 VAD 必须看「静音门之前」的信号：静音门填零只该影响送引擎，
    不能污染「说没说完」的判定，否则弱音/换气会被判成提前说完。

测试按 ws.py 的真实顺序跑整条链：VoiceChain(AGC+谱减) → pre_gate →
NoiseGate(-42dB 填零) → 端点 VAD。用 energy 后端保证可复现、不依赖 onnx。

  python3 tests/test_weak_speech.py
"""
import numpy as np
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.audio.enhance import EnhanceConfig, VoiceChain
from app.audio.dsp import NoiseGate, frame_dbfs
from app.audio.vad import VadConfig, build_detector, rms

HOP = 320
FRAME_BYTES = HOP * 2
OK = BAD = 0


def check(name, cond, detail=""):
    global OK, BAD
    if cond:
        OK += 1
        print("  ✓ " + name + (("  " + detail) if detail else ""))
    else:
        BAD += 1
        print("  ✗ " + name + (("  " + detail) if detail else ""))
    return cond


def counting(sr=16000, *, target_dbfs=-56.0, n_numbers=10, word_ms=300,
             pause_ms=200, trailing_ms=1000, f0=140.0):
    """造一段「数数」：n 个音节，每个 word_ms 语音 + pause_ms 停顿，
    末尾跟 trailing_ms 静音（让端点 VAD 能合法地判「说完」）。

    音节用基频+谐波+包络模拟人声，能量包络起伏；整体缩放到 target_dbfs 的
    RMS，模拟用户「坐远了/气不足」的弱输入。
    """
    def word():
        n = int(word_ms / 1000 * sr)
        t = np.arange(n, dtype=np.float32) / sr
        env = 0.5 + 0.5 * np.sin(2 * np.pi * 5.0 * t) ** 3
        x = sum((1.0 / (k + 1)) * np.sin(2 * np.pi * f0 * (k + 1) * t)
                for k in range(6))
        x = x / np.abs(x).max() * env
        # 头尾各 10ms 淡入淡出，别让门控瞬间爆
        fade = min(160, n // 4)
        ramp = np.linspace(0, 1, fade, dtype=np.float32)
        x[:fade] *= ramp
        x[-fade:] *= ramp[::-1]
        return x

    segs = []
    for _ in range(n_numbers):
        segs.append(word())
        segs.append(np.zeros(int(pause_ms / 1000 * sr), dtype=np.float32))
    segs.append(np.zeros(int(trailing_ms / 1000 * sr), dtype=np.float32))
    x = np.concatenate(segs)
    # 缩放到目标 RMS（dBFS）。x 是归一化 float（-1~1），rms 直接给 0~1 值。
    cur = 20 * np.log10(max(rms(x), 1e-12))
    x = x * (10 ** ((target_dbfs - cur) / 20))
    return np.clip(x * 32767, -32768, 32767).astype(np.int16)


def frames_of(pcm):
    return [pcm[i:i + FRAME_BYTES] for i in range(0, len(pcm), FRAME_BYTES)
            if len(pcm[i:i + FRAME_BYTES]) == FRAME_BYTES]


def run_pipeline(pcm, *, agc, vad_on_pre_gate):
    """按 ws.py 的顺序跑整条链，返回观测数据。

    vad_on_pre_gate=True  → 端点 VAD 看静音门之前的信号（修复后）
    vad_on_pre_gate=False → 端点 VAD 看填零后的信号（修复前的旧行为，作对照）
    """
    chain = VoiceChain(EnhanceConfig(agc=agc), backend="energy")
    gate = NoiseGate(threshold_db=-42.0)
    det = build_detector(VadConfig(min_speech_ms=100, min_silence_ms=550),
                         backend="energy")

    agc_db_curve, pre_dbfs, post_dbfs, starts, stops = [], [], [], [], []
    for fr in frames_of(pcm):
        enh = chain.process(fr)
        pre_gate = enh
        gated, was_gated = gate.process(enh)
        vad_in = pre_gate if vad_on_pre_gate else gated
        for ev in det.feed(vad_in):
            if ev == "speech_started":
                starts.append(len(agc_db_curve))
            elif ev == "speech_stopped":
                stops.append(len(agc_db_curve))
        agc_db_curve.append(chain.stats["agc_db"])
        pre_dbfs.append(frame_dbfs(pre_gate))
        post_dbfs.append(frame_dbfs(gated) if not was_gated else -120.0)
    return {
        "agc_db_curve": agc_db_curve,
        "pre_dbfs": pre_dbfs,
        "post_dbfs": post_dbfs,
        "starts": starts,
        "stops": stops,
    }


def main():
    print("弱人声不截断（数 1 到 10 的根因回归）")
    sig = counting(target_dbfs=-56.0)
    n_frames = len(frames_of(sig))
    print("  输入：%d 帧，整体 RMS %.1f dBFS" %
          (n_frames, 20 * np.log10(max(rms(sig), 1e-12))))

    # ── 修复后：AGC 开 + VAD 看 pre_gate ──────────────────────────────
    r = run_pipeline(sig, agc=True, vad_on_pre_gate=True)

    # 1 AGC 快：前 30 帧（600ms）内 gain 就得明显起来
    early = max(r["agc_db_curve"][:30]) if r["agc_db_curve"] else 0.0
    check("AGC 起音 600ms 内抬起来", early >= 6.0,
          "前 30 帧最大 %.1f dB" % early)

    # 2 AGC 把弱人声抬过静音门阈值：语音段 pre_gate 电平应高于 -42
    above = sum(1 for d in r["pre_dbfs"] if d > -42.0) / max(1, n_frames)
    check("语音段 pre_gate 抬过 -42dB", above > 0.3,
          "高于 -42 的帧占比 %.0f%%" % (above * 100))

    # 3 端点 VAD 整句只触发一次 start、一次 stop，且 stop 落在末尾静音区
    #    （不是数到一半就 premature stop）
    check("只 speech_started 一次", len(r["starts"]) == 1,
          "starts=%s" % r["starts"])
    check("只 speech_stopped 一次", len(r["stops"]) == 1,
          "stops=%s" % r["stops"])
    if r["stops"]:
        stop_at = r["stops"][0]
        # stop 必须落在末尾静音区（最后 ~1s = 50 帧里），而不是数数途中
        late = stop_at > n_frames - 55
        check("断句落在末尾（没中途截断）", late,
              "首个 stop @%d/%d" % (stop_at, n_frames))

    # 4 引擎这一侧收到的是真音频，不是被静音门填零的静音
    voiced = sum(1 for d in r["post_dbfs"] if d > -120.0) / max(1, n_frames)
    check("引擎收到真音频（未被填零）", voiced > 0.35,
          "非零帧占比 %.0f%%" % (voiced * 100))

    # ── 对照：旧行为（AGC 关 + VAD 看填零后的信号）应该会提前断 ───────
    r_old = run_pipeline(sig, agc=False, vad_on_pre_gate=False)
    gated_old = sum(1 for d in r_old["post_dbfs"] if d <= -120.0) / max(1, n_frames)
    print("  [对照] 旧链路（AGC 关 + VAD 看填零）starts=%s stops=%s 填零 %.0f%%"
          % (r_old["starts"], r_old["stops"], gated_old * 100))

    print("-" * 56)
    print("%d 通过，%d 失败" % (OK, BAD))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(main())
