# -*- coding: utf-8 -*-
"""本场笔记：转录/静默时记下的内容。

和 audio.jsonl 的 user.said 分开：
  - user.said 是**对话**（对方说的话，等回答）；
  - notes.jsonl 是**素材**（她记的笔记，可参考，不逐条回应）。

归属规则：`who=None` 表示**不知道是谁说的**，不是"没填"。
聆听时音频全部来自同一支麦克风，分辨不出人；此时写一个人名
就是把不确定性伪装成事实，而且会经 `_notes_block` 回流进 prompt。
"""

from __future__ import annotations

import json

from .recorder import SESSIONS, current_id, get as _rec


def append(text: str, who: str | None = None, kind: str = "transcript",
           known: bool = False, basis: str = "") -> None:
    """记一条笔记。

    who/known 必须由调用方从 attribution 取，不许在这里默认一个人名。
    """
    text = (text or "").strip()
    if not text:
        return
    try:
        _rec("notes", "audio_server").emit(
            "note", who=who, text=text, kind=kind,
            known=bool(known), basis=basis)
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
            r = json.loads(line)
        except Exception:
            continue
        # 旧账：v0.30 之前的转录一律写 who="王哥"，其实从没判过。
        # 不改原始文件，读的时候还原成「不知道」—— 旧笔记本来就是未知来源。
        if r.get("kind") == "transcript" and "known" not in r:
            r["who"] = None
            r["known"] = False
            r["basis"] = r.get("basis") or "史前记录：未做归属判断"
        out.append(r)
    return out[-limit:]
