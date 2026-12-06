#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""端点收尾 A/B：min_silence 550ms vs 400ms 的触发延迟与切句率。

  python3 tools/probe_vad_endpoint.py
  python3 tools/probe_vad_endpoint.py --wav .private/mic-1013-post.wav --json

用一段**真实人声**（默认取上一次直播的麦克风录音）拼出
「一句话 → 停顿 P → 半句话 → 长静音」，对比两档收尾阈值：

  · 切句：停顿 P 被当成「说完」，后半句另起一段 —— 这是改短的风险；
  · 尾延迟：最后一段语音结束 → speech_stopped。rtc_loop 收到它就 trigger，
    所以这段延迟直接进回合 TTFB。

只读本地 VAD 与录音，不起服务、不碰直播。
"""

from __future__ import annotations

import argparse
import json
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.audio.vad import SR, VadConfig, build_detector  # noqa: E402

DEFAULT_WAV = ROOT / ".private" / "last-mic.wav"


def read_wav(path: Path) -> np.ndarray | None:
    try:
        w = wave.open(str(path))
        if w.getframerate() != SR or w.getnchannels() != 1 or w.getsampwidth() != 2:
            return None
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    except (OSError, wave.Error):
        return None


def voiced(x: np.ndarray, frame_ms: int = 20) -> np.ndarray:
    """掐掉首尾静音，只留有人声的一段。"""
    step = int(SR * frame_ms / 1000)
    rms = [float(np.sqrt(np.mean((x[i:i + step].astype(np.float32) / 32768) ** 2) + 1e-12))
           for i in range(0, len(x) - step + 1, step)]
    if not rms:
        return x
    peak = max(rms)
    keep = [i for i, v in enumerate(rms) if v > max(0.01, peak * 0.08)]
    if not keep:
        return x
    lo, hi = keep[0] * step, (keep[-1] + 1) * step
    return x[lo:hi]


def silence(ms: int) -> np.ndarray:
    return np.zeros(int(SR * ms / 1000), dtype=np.int16)


def feed(pcm: np.ndarray, min_silence: int, backend: str | None) -> list[tuple[float, str]]:
    cfg = VadConfig(min_speech_ms=100, min_silence_ms=min_silence)
    det = build_detector(cfg, backend=backend)
    step = int(SR * 0.02)
    out: list[tuple[float, str]] = []
    for i in range(0, len(pcm) - step + 1, step):
        ms = (i + step) / SR * 1000.0
        out += [(ms, ev) for ev in det.feed(pcm[i:i + step].tobytes())]
    return out


def case(sp: np.ndarray, min_silence: int, pause_ms: int,
         backend: str | None) -> dict:
    a = sp[: int(1.2 * SR)]
    b = sp[int(1.2 * SR): int(2.0 * SR)]
    if len(b) < SR // 4:
        b = sp[-int(0.8 * SR):]
    head = np.concatenate([a, silence(pause_ms), b])
    pcm = np.concatenate([head, silence(1500)])
    speech_end = len(head) / SR * 1000.0
    events = feed(pcm, min_silence, backend)
    starts = [ms for ms, ev in events if ev == "speech_started"]
    stops = [ms for ms, ev in events if ev == "speech_stopped"]
    tail = [ms for ms in stops if ms > speech_end]
    return {"min_silence": min_silence, "pause_ms": pause_ms,
            "starts": len(starts), "stops": len(stops),
            "split": len(starts) > 1,
            "tail_ms": None if not tail else round(min(tail) - speech_end)}


def main() -> int:
    ap = argparse.ArgumentParser(description="VAD 端点收尾 A/B")
    ap.add_argument("--wav", default=str(DEFAULT_WAV), help="真实人声 wav（16k/单声道/16bit）")
    ap.add_argument("--backend", default=None, help="silero / energy（默认取配置）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    sp = read_wav(Path(a.wav))
    if sp is None:
        print("读不到人声 wav：%s（用 --wav 指定）" % a.wav)
        return 2
    sp = voiced(sp)
    if len(sp) < int(1.5 * SR):
        print("人声太短（%.1fs），换一段" % (len(sp) / SR))
        return 2

    pauses = [250, 350, 400, 450, 500, 550, 600, 700]
    rows = [case(sp, ms, p, a.backend) for ms in (550, 400) for p in pauses]
    if a.json:
        print(json.dumps({"wav": a.wav, "voiced_s": round(len(sp) / SR, 2),
                          "rows": rows}, ensure_ascii=False))
        return 0

    print("人声 %.2fs ← %s" % (len(sp) / SR, Path(a.wav).name))
    print("停顿(ms)     sil=550        sil=400")
    for p in pauses:
        cells = []
        for ms in (550, 400):
            r = next(x for x in rows if x["min_silence"] == ms and x["pause_ms"] == p)
            cells.append("%s/%s" % ("切" if r["split"] else "不切",
                                    "-" if r["tail_ms"] is None else "%dms" % r["tail_ms"]))
        print("%8d     %-12s  %-12s" % (p, cells[0], cells[1]))
    print("\n切 = 停顿被当成「说完」，后半句另起一段；尾延迟 = 最后一段语音结束后多久触发（进 TTFB）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
