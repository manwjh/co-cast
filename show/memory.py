# -*- coding: utf-8 -*-
"""
跨场记忆。

一个不记得上一场的搭档，每场都像第一次见面。
原材料不用新增：每场的双方原话已经躺在 sessions/<id>/audio.jsonl 里。

做法很朴素——**不调模型，规则提炼**：
  上一场聊了什么、你关心什么、它哪里没接住。
写成一段话，塞进下一场的 prompt。
"""

from __future__ import annotations

import json

from app.config import cfg
from .recorder import SESSIONS, current_session


def _rows(sid: str) -> list[dict]:
    p = SESSIONS / sid / "audio.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text("utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def _clip(s: str, n: int = 42) -> str:
    s = (s or "").strip().replace("\n", " ")
    return s if len(s) <= n else s[:n] + "…"


def digest(sid: str) -> str:
    """把一场直播压成一段可以塞进 prompt 的话。"""
    if not sid:
        return ""
    rows = _rows(sid)
    said = [r for r in rows if r.get("type") == "user.said"]
    ans = [r for r in rows if r.get("type") == "ai.said"]
    fails = [r for r in rows if r.get("type") == "ai.error"]
    if not said:
        return ""

    meta = {}
    try:
        meta = json.loads((SESSIONS / sid / "meta.json").read_text("utf-8"))
    except Exception:
        # 本场没有 meta 时只认「指针正好指向这一场」，别拿当前场的标题冒充历史场。
        try:
            cur = json.loads((SESSIONS / ".current.json").read_text("utf-8"))
            if cur.get("id") == sid:
                meta = cur
        except Exception:
            pass

    lines = []
    title = meta.get("title") or ""
    dur = int((rows[-1].get("t", 0)) // 60) if rows else 0
    # 用第三人称写：第一/第二人称在 prompt 里会被模型搞混（它会把"你"当成自己）
    lines.append("上一场《%s》，大约 %d 分钟。王哥说了 %d 次，你（半拍）答了 %d 次。"
                 % (title, dur, len(said), len(ans)))

    # 你反复问的 → 说明你在意
    heads = [_clip(r.get("text", ""), 18) for r in said[:3]]
    if heads:
        lines.append("开场王哥说的大意是：" + "；".join(h for h in heads if h) + "。")

    tails = [_clip(r.get("text", ""), 18) for r in said[-2:]]
    if tails:
        lines.append("最后王哥说的大意是：" + "；".join(t for t in tails if t) + "。")

    if fails:
        lines.append("有 %d 次你没接上（是服务断了，不是王哥没说清楚）。" % len(fails))

    # 没答上的问题：连着两句 user.said 中间没有 ai.said
    gaps, streak = 0, 0
    for r in rows:
        if r.get("type") == "user.said":
            streak += 1
        elif r.get("type") == "ai.said":
            if streak > 1:
                gaps += 1
            streak = 0
    if gaps:
        lines.append("上一场有 %d 处王哥连着说，你没接上。" % gaps)

    return "\n".join(lines)


def previous_session() -> str | None:
    """当前场次之前的那一场。没有当前场次时返回 None。"""
    if not SESSIONS.exists():
        return None
    cur = current_session()["id"]
    if not cur:
        return None
    dirs = sorted(d.name for d in SESSIONS.iterdir() if d.is_dir())
    before = [d for d in dirs if d < cur]
    return before[-1] if before else None


def write_memory_file(prev_id: str | None = None) -> str:
    """
    开播时调用：把**刚结束的那一场**（也就是当前场次）提炼成 state 目录下的 memory.md。
    注意不是"上一场"——开播那一刻，current 正是刚讲完的那一场。
    它没内容时才往前一场找。
    """
    text = ""
    found = None
    order = ([prev_id] if prev_id else []) + [current_session()["id"], previous_session()]
    for sid in order:
        if not sid:
            continue
        try:
            text = digest(sid)
        except Exception:
            text = ""
        if text:
            found = sid
            break
    if not text:
        # 没有任何可记的内容时不要把上一份记忆覆盖成空。
        return ""
    # 这段要写成"你的记忆"，不能写成"上一场的记录"——
    # 后者模型会当成别人的东西，直接不认。
    text = ("【你记得的事】以下内容你亲身经历过，是你自己记得的，不是别人转述：\n"
            + text
            + "\n细节记不清就直说记不清，但不要否认这些事发生过。"
            + "\n不要复述你并不确定的原话——宁可不提。")
    # 场次归档：这份记忆属于刚才那一场
    if found:
        own = SESSIONS / found / "memory.md"
        own.parent.mkdir(parents=True, exist_ok=True)
        own.write_text(text, "utf-8")
    # 全局指针：只保留「最后一场」的记忆，给 delegate 召回。
    # 跟 cfg.state_file 走，沙盒测试重定向 state 目录时记忆也隔离。
    p = cfg.state_file.parent / "memory.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, "utf-8")
    return text
