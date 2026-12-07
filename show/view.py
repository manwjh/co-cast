# -*- coding: utf-8 -*-
"""本场会话视图（SessionView）：端侧唯一事实源。

为什么需要它：导演每次委托都是一次**新的 DSH 会话**（`dsh --json` 一次性
调用，见 docs/director-plan.md §0），它不记得上一单说过什么。"现在讲到哪、
刚才说了什么、有什么还没答"只能由端侧维护，再按任务切一小段随 prompt
带过去。

只存摘要：每句 ≤160 字、最多 8 句、问题最多 6 条。整场全文在
`audio.jsonl`，这里不是第二份日志，也不进版本控制。
"""

from __future__ import annotations

import json
import threading
import time

from .recorder import SESSIONS, current_id

RECENT_MAX = 8
NOTE_MAX = 160
QUESTIONS_MAX = 6
PERSIST_EVERY = 2.0

_LOCK = threading.Lock()
_S = {
    "sid": "",
    "recent": [],      # [{"who": "...", "text": "...", "t": 12.3}]
    "slide": -1,       # 0 起的图序号；-1 = 还没上过图
    "segment": "",     # 当前这段的标题
    "questions": [],   # 还没答的问题（字符串）
    "updated": 0.0,
    "persisted": 0.0,
}


def _path(sid: str):
    return SESSIONS / sid / "view.json"


def _ensure() -> str:
    """跟当前场次对齐。换场就清空——上一场的现场不该污染这一场。"""
    sid = current_id()
    if sid == _S["sid"]:
        return sid
    with _LOCK:
        if sid != _S["sid"]:
            _S.update({"sid": sid, "recent": [], "slide": -1, "segment": "",
                       "questions": [], "updated": time.time(),
                       "persisted": 0.0})
    return sid


def note(who: str | None, text: str) -> None:
    """记一句现场对白（只留摘要）。空句和语气词由调用方挡掉。"""
    text = " ".join((text or "").split())
    if not text:
        return
    sid = _ensure()
    with _LOCK:
        _S["recent"].append({"who": who or "", "text": text[:NOTE_MAX],
                             "t": round(time.time(), 1)})
        _S["recent"] = _S["recent"][-RECENT_MAX:]
        _S["updated"] = time.time()
    _persist(sid)


def set_slide(index: int, title: str = "") -> None:
    """记当前上到第几张图。index 从 0 起。"""
    sid = _ensure()
    with _LOCK:
        _S["slide"] = int(index)
        if title:
            _S["segment"] = str(title)[:80]
        _S["updated"] = time.time()
    _persist(sid)


def open_question(q: str) -> None:
    """记一条还没答的问题（委托晚到、被打断时用）。"""
    q = " ".join((q or "").split())[:120]
    if not q:
        return
    sid = _ensure()
    with _LOCK:
        if q not in _S["questions"]:
            _S["questions"].append(q)
            _S["questions"] = _S["questions"][-QUESTIONS_MAX:]
        _S["updated"] = time.time()
    _persist(sid)


def resolve_question(q: str | None = None) -> None:
    """答上了：传问题就删那一条，不传就清空。"""
    sid = _ensure()
    with _LOCK:
        if q is None:
            _S["questions"] = []
        else:
            _S["questions"] = [x for x in _S["questions"] if x != q]
        _S["updated"] = time.time()
    _persist(sid)


def snapshot() -> dict:
    _ensure()
    with _LOCK:
        return {"sid": _S["sid"], "recent": list(_S["recent"]),
                "slide": _S["slide"], "segment": _S["segment"],
                "questions": list(_S["questions"]),
                "updated": _S["updated"]}


def slice_for(task: str = "", limit: int = 800) -> str:
    """给导演的一小段现场上下文。没内容返回空串。

    task 目前不参与筛选（先全给最近几句）；保留参数是为了以后按任务取。
    """
    _ensure()
    with _LOCK:
        slide, segment = _S["slide"], _S["segment"]
        recent = list(_S["recent"])[-5:]
        questions = list(_S["questions"])[-3:]
    parts = []
    if slide >= 0 or segment:
        head = "【现场】"
        if slide >= 0:
            head += "第 %d 张" % (slide + 1)
        if segment:
            head += ("：" if slide >= 0 else "") + segment
        parts.append(head)
    if recent:
        parts.append("【最近】")
        for r in recent:
            parts.append("%s：%s" % (r["who"] or "现场", r["text"]))
    if questions:
        parts.append("【还没答】")
        for q in questions:
            parts.append("- " + q)
    out = "\n".join(parts)
    if len(out) > limit:
        out = out[-limit:]      # 留尾部：最近说的比开头重要
    return out


def reset() -> None:
    """换场/收播：清空内存视图。"""
    with _LOCK:
        _S.update({"sid": "", "recent": [], "slide": -1, "segment": "",
                   "questions": [], "updated": 0.0, "persisted": 0.0})


def _persist(sid: str) -> None:
    """节流落盘，给观测台/CLI 看。失败不抛：直播里视图是辅助，不是主链路。"""
    now = time.monotonic()
    if now - _S["persisted"] < PERSIST_EVERY or not sid:
        return
    _S["persisted"] = now
    try:
        with _LOCK:
            body = {"sid": _S["sid"], "slide": _S["slide"],
                    "segment": _S["segment"], "recent": list(_S["recent"]),
                    "questions": list(_S["questions"]),
                    "updated": _S["updated"]}
        p = _path(sid)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(body, ensure_ascii=False, indent=2), "utf-8")
    except Exception:
        pass
