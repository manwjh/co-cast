# -*- coding: utf-8 -*-
"""后台任务账本：每次 DSH 调用一单一行，能算 p50/p95。

为什么单独记：`agentic-rtc.log` 只有一行行文字，观测台能看"这一次多慢"，
回答不了"这个月委托的 p95 是多少"。直播里要按尾部做设计，就得有分布。

不记正文：只留 purpose / 任务前 200 字 / 毫秒 / 状态。正文在
`delegations/` 和 `research.jsonl`，这里不是第二份日志。
"""

from __future__ import annotations

import json
import threading
from datetime import datetime

from .recorder import SESSIONS, current_id, tail_jsonl

_LOCK = threading.Lock()
TASK_MAX = 200
RECENT = 20


def _path(sid: str):
    return SESSIONS / sid / "jobs.jsonl"


def record(kind: str, task: str, ms: float, status: str = "ok",
           sid: str | None = None) -> None:
    """记一单。失败不抛：账本是观测，不该影响直播。"""
    sid = sid or current_id()
    if not sid:
        return
    row = {
        "t": datetime.now().isoformat(timespec="seconds"),
        "kind": (kind or "ask")[:24],
        "task": " ".join((task or "").split())[:TASK_MAX],
        "ms": int(max(0.0, float(ms))),
        "status": (status or "ok")[:16],
    }
    try:
        p = _path(sid)
        p.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


def rows(sid: str | None = None, limit: int = 500) -> list[dict]:
    sid = sid or current_id()
    if not sid:
        return []
    out = []
    for line in tail_jsonl(_path(sid), limit):
        try:
            r = json.loads(line)
        except Exception:
            continue
        if not isinstance(r, dict):
            continue
        try:
            float(r["ms"])
        except (KeyError, TypeError, ValueError):
            continue
        out.append(r)
    return out


def _pct(vals: list[float], q: float) -> int:
    if not vals:
        return 0
    s = sorted(vals)
    i = min(len(s) - 1, max(0, int(round((len(s) - 1) * q))))
    return int(s[i])


def stats(sid: str | None = None) -> dict:
    """按 kind 汇总：单数、p50、p95。没有数据就是 0，不编。"""
    rs = rows(sid)
    by: dict[str, list[float]] = {}
    for r in rs:
        try:
            by.setdefault(str(r.get("kind") or "ask"), []).append(float(r["ms"]))
        except (KeyError, TypeError, ValueError):
            continue
    kinds = {}
    for k, vals in sorted(by.items()):
        kinds[k] = {"n": len(vals), "p50": _pct(vals, 0.50),
                    "p95": _pct(vals, 0.95), "max": int(max(vals))}
    return {"sid": sid or current_id(), "total": len(rs),
            "kinds": kinds, "recent": rs[-RECENT:]}
