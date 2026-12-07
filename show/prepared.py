# -*- coding: utf-8 -*-
"""预研条目：王哥提前点过、live 可能问到的问答。

准备阶段允许乱；最后一次结构化时，DSH 把「他等一下会问到」的东西
落成这里的条目。live 委托先查这里，命中且未过期就直接回，不再启 DSH。

字段：
  question / answer / entities / as_of / ttl_s / source / expires_at
不是 RAG，只是本场的一份「预置答案」小表。
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime

from .recorder import SESSIONS, current_id

MAX = 40
DEFAULT_TTL = 2 * 3600


def _path(sid: str, sessions=None):
    return (sessions or SESSIONS) / sid / "prepared.jsonl"


def _read(path) -> str:
    try:
        return path.read_text("utf-8", errors="replace")
    except OSError:
        return ""


def load(sid: str | None = None, sessions=None) -> list[dict]:
    sid = sid or current_id()
    if not sid:
        return []
    out = []
    for line in _read(_path(sid, sessions)).splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("question") and r.get("answer"):
            out.append(r)
    return out


def save(entries: list[dict], sid: str | None = None, sessions=None) -> list[dict]:
    sid = sid or current_id()
    if not sid:
        return []
    seen, out = set(), []
    for e in entries or []:
        q = (e.get("question") or "").strip()
        if not q or q in seen:
            continue
        seen.add(q)
        out.append(e)
        if len(out) >= MAX:
            break
    d = (sessions or SESSIONS) / sid
    try:
        d.mkdir(parents=True, exist_ok=True)
        _path(sid, sessions).write_text(
            "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in out), "utf-8")
    except OSError:
        return out
    return out


def _terms(s: str) -> set:
    try:
        from .knowledge import _terms as kt
        return kt(s)
    except Exception:
        return set(re.findall(r"[A-Za-z0-9_.+\-]{2,}|[\u4e00-\u9fff]{2}", s or ""))


def _score(task: str, e: dict) -> float:
    q = _terms(task)
    if not q:
        return 0.0
    text = " ".join([e.get("question") or "", e.get("answer") or "",
                     " ".join(e.get("entities") or [])])
    return len(q & _terms(text)) / len(q)


def _fresh(e: dict, now: float | None = None) -> bool:
    try:
        return float(e.get("expires_at") or 0) > (now or time.time())
    except (TypeError, ValueError):
        return False


def find(task: str, sid: str | None = None, sessions=None,
         min_score: float = 0.35) -> dict | None:
    """命中一条未过期预研：实体命中或关键词覆盖够高。"""
    now = time.time()
    best, best_score = None, 0.0
    for e in load(sid, sessions):
        if not _fresh(e, now):
            continue
        s = _score(task, e)
        if s >= min_score and s > best_score:
            best, best_score = e, s
    return best


def block(limit: int = 3, sid: str | None = None, sessions=None) -> str:
    now = time.time()
    es = [e for e in load(sid, sessions) if _fresh(e, now)][:limit]
    if not es:
        return ""
    lines = ["【预研（问到可直接说，不必再查）】"]
    for e in es:
        lines.append("- 问：%s｜答：%s（截至 %s）" % (
            (e.get("question") or "")[:60], (e.get("answer") or "")[:220],
            (e.get("as_of") or "")[:16]))
    return "\n".join(lines)


def parse_lines(lines: list[str]) -> list[dict]:
    """一行：问题｜答案｜实体｜截至时间｜TTL 小时｜来源"""
    out = []
    for line in lines:
        s = line.strip().lstrip("-*· ")
        if not s or s in ("无", "暂无"):
            continue
        parts = [p.strip() for p in re.split(r"[｜|]", s)]
        if len(parts) < 2:
            parts = [p.strip() for p in s.split("→")]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            continue
        ents = [x.strip() for x in re.split(r"[,，、/]", parts[2]) if x.strip()] if len(parts) > 2 else []
        as_of = parts[3] if len(parts) > 3 else ""
        ttl_raw = parts[4] if len(parts) > 4 else ""
        src = parts[5] if len(parts) > 5 else ""
        try:
            ts = datetime.fromisoformat(as_of).timestamp() if as_of else time.time()
        except ValueError:
            ts = time.time()
        m = re.search(r"\d+(?:\.\d+)?", ttl_raw or "")
        ttl = int(float(m.group(0)) * 3600) if m else DEFAULT_TTL
        out.append({
            "question": parts[0],
            "answer": parts[1],
            "entities": ents,
            "as_of": datetime.fromtimestamp(ts).isoformat(timespec="minutes"),
            "ttl_s": ttl,
            "source": src,
            "expires_at": ts + ttl,
        })
    return out
