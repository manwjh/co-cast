# -*- coding: utf-8 -*-
"""本场语音段：一段人声从什么时候开始、到什么时候结束。

VAD 判出 `speech_started` / `speech_stopped`，这里把两端（相对开播的毫秒）
落成一行，给三件事用：

  · 对轴：ASR 文本、录音、日志、画面都按同一把全场时钟（show/clock.py）回查；
  · 反查：`user.said` 行会带上这段的 `t0_ms/t1_ms`，一眼知道这句话对应哪段音频；
  · 体检：这段里推给引擎多少帧、VAD 判的边界和实际送音边界差多少。

只记事实，不做判断：一段是不是「有效说话」由 VAD/ASR 决定，这里只负责
「声音出现在第几毫秒到第几毫秒」。
"""

from __future__ import annotations

import json

from .recorder import SESSIONS, current_id, get as _rec

MAX_ROWS = 5000     # rows() 只读尾部，别把一场几小时的段落全读进内存


def append(t0_ms: int, t1_ms: int, *, frames: int = 0,
           vad_t0_ms: int | None = None, vad_t1_ms: int | None = None,
           sid: str = "") -> dict | None:
    """记一段语音。t1 < t0 或没场次时不写（宁可少一条，不留脏数据）。"""
    try:
        a, b = int(t0_ms), int(t1_ms)
    except Exception:
        return None
    if b < a:
        return None
    if not (sid or current_id()):
        return None          # 还没开播：没有场次目录，不假装写成功
    row = {"type": "speech", "t0_ms": a, "t1_ms": b, "ms": b - a,
           "frames": int(frames)}
    if vad_t0_ms is not None:
        row["vad_t0_ms"] = int(vad_t0_ms)
    if vad_t1_ms is not None:
        row["vad_t1_ms"] = int(vad_t1_ms)
    try:
        _rec("speech", "agentic-rtc").emit("speech", **{
            k: v for k, v in row.items() if k != "type"})
    except Exception:
        return None
    return row


def rows(limit: int = 50, sid: str = "") -> list[dict]:
    """本场最近的语音段，旧 → 新。"""
    sid = sid or current_id()
    if not sid:
        return []
    p = SESSIONS / sid / "speech.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text("utf-8", errors="replace").splitlines()[-MAX_ROWS:]:
        try:
            r = json.loads(line)
        except Exception:
            continue
        if r.get("type") != "speech":
            continue
        out.append(r)
    return out[-limit:]
