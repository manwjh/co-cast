# -*- coding: utf-8 -*-
"""本场查到的资料：委托结果落盘，后面的对话还能接着用。

和 notes.jsonl 的区别：notes 是现场听到/记下的素材，来源可能不确定，
只作参考；research 是主动查回来的结论（DSH 委托结果），可以当事实引用。
委托经常比引擎窗口慢（可达数十秒），窗口外继续查，查完写在这里；
`build_prompt` 会把它拼进系统提示，下一轮对话（以及下一次重连）就能用上。
"""

from __future__ import annotations

import json
from datetime import datetime

from .recorder import SESSIONS, current_id

MAX_RESULT = 4000      # 单条结果上限，防止一次把 prompt 撑爆


def append(task: str, result: str, *, elapsed: float | None = None,
           source: str = "dsh", sid: str = "") -> None:
    """记一条查到的资料。空结果不记；sid 是发起查询那一刻的场次。"""
    task = (task or "").strip()
    result = (result or "").strip()
    sid = sid or current_id()
    if not result or not sid:
        return
    try:
        d = SESSIONS / sid; d.mkdir(parents=True, exist_ok=True)
        now = datetime.now()
        try:
            t0 = float(json.loads((d / "meta.json").read_text("utf-8")).get("started") or 0)
        except Exception:
            t0 = now.timestamp()
        row = {"t": round(now.timestamp() - (t0 or now.timestamp()), 3),
               "wall": now.isoformat(timespec="milliseconds"), "src": "agentic-rtc",
               "type": "research", "sid": sid, "task": task[:300],
               "result": result[:MAX_RESULT],
               "elapsed": round(elapsed, 1) if elapsed is not None else None,
               "source": source}
        with open(d / "research.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


def rows(limit: int = 10, sid: str = "") -> list[dict]:
    """本场最近的资料，旧 → 新。

    sid 可显式指定：委托跨场次回来时，写的是发起那一刻的场次；
    知识库要按那个场次读，不能拿「现在」的场次冒充。
    """
    sid = sid or current_id()
    if not sid:
        return []
    p = SESSIONS / sid / "research.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except Exception:
            continue
        if r.get("type") != "research" or not (r.get("result") or "").strip():
            continue
        if r.get("sid") and r["sid"] != sid:
            continue          # 上一场的查询结果，别混进这一场
        out.append(r)
    return out[-limit:]


def block(limit: int = 5, max_chars: int = 1200, sid: str = "") -> str:
    """拼进系统提示的「本场资料」块。没有就返回空串。"""
    rs = rows(limit, sid=sid)
    if not rs:
        return ""
    lines = ["【本场查到的资料（可以当作事实引用，不必再查一遍）】"]
    used = 0
    for r in reversed(rs):           # 新的在前
        task = (r.get("task") or "").strip()
        result = (r.get("result") or "").strip()
        if not result:
            continue
        item = "- 问：%s\n  答：%s" % (task[:80], result.replace("\n", " ")[:400])
        if used + len(item) > max_chars and len(lines) > 1:
            break
        lines.append(item)
        used += len(item)
    return "\n".join(lines) if len(lines) > 1 else ""
