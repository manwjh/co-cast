# -*- coding: utf-8 -*-
"""本场笔记：转录/静默时记下的内容。

和 audio.jsonl 的 user.said 分开：
  - user.said 是**对话**（对方说的话，等回答）；
  - notes.jsonl 是**素材**（她记的笔记，可参考，不逐条回应）。
"""

from __future__ import annotations

import json

from .recorder import SESSIONS, current_id, get as _rec


def append(text: str, who: str = "王哥", kind: str = "transcript") -> None:
    text = (text or "").strip()
    if not text:
        return
    try:
        _rec("notes", "audio_server").emit("note", who=who, text=text, kind=kind)
    except Exception:
        pass


def rows(limit: int = 20) -> list[dict]:
    sid = current_id()
    if not sid:
        return []
    p = SESSIONS / sid / "notes.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text("utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out[-limit:]
