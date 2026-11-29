# -*- coding: utf-8 -*-
"""
准备记录：一场直播开播前，王哥和导演在后台说了什么、干了什么。

三种角色：
  王哥   主播交办的
  导演   主 agent（我）回的
  后台   干活进度（工作条的历史痕迹）

**半拍不在这里。** 准备阶段她是演员，不参加备料。
"""

from __future__ import annotations

import json
import time

from .recorder import SESSIONS, current_id

KEEP = ("who", "text", "kind", "name", "note", "done")


def path(sid: str | None = None):
    sid = sid or current_id()
    if not sid:
        # 没有场次就哪儿都别写：以前会写进 sessions/prep.jsonl（一个游离文件）
        return None
    d = SESSIONS / sid
    d.mkdir(parents=True, exist_ok=True)
    return d / "prep.jsonl"


def append(who: str, text: str, kind: str = "text", **extra) -> int:
    """落一条。返回总条数。写失败不抛（直播里记录是小事）。"""
    row = {"t": time.time(), "who": who, "text": (text or "")[:4000], "kind": kind}
    for k in KEEP:
        if extra.get(k):
            row[k] = extra[k]
    try:
        p = path()
        if p is None:
            return 0
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        return len(read())
    except Exception:
        return 0


def read(sid: str | None = None) -> list[dict]:
    try:
        p = path(sid)
        if p is None:
            return []
        rows = []
        for line in p.read_text("utf-8", errors="replace").splitlines():
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
        return rows
    except Exception:
        return []
