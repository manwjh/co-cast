# -*- coding: utf-8 -*-
"""
开播前的一次提炼。
准备阶段主播和 AI 会聊一堆：想法、顾虑、要举的例子、贴进来的链接和文件。
开播时需要的是**一小份能塞进 prompt 的东西**，不是全部聊天记录。
所以：调一次 LLM，把准备阶段压成四块，写进 brief.md / cards.json。
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime

from .pack import compile_brief, compile_pack, fallback_brief
from .recorder import SESSIONS, current_session
from .compose import director_task

MAX_INPUT = 6000        # 准备记录太长会挤爆上下文，截断

# 开播前提炼简报的模板，外置到 prompts/tasks/distill_brief.md；代码替换时间与身份占位符及 {content}。


async def _brain(prompt: str, brief: str = "") -> str:
    """慢活统一入口：DSH → RTC PLAN，不设截止。

    brief 只进日志/观测台（这次提炼的是什么），不参与 prompt。
    """
    from app.brain import ask
    return await ask(prompt, purpose="prep", brief=brief or None)


def prep_rows(sid: str) -> list[dict]:
    if not sid:
        return []
    p = SESSIONS / sid / "prep.jsonl"
    if not p.exists():
        return []
    rows = []
    for line in p.read_text("utf-8", errors="replace").splitlines():
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def render(rows: list[dict]) -> str:
    out = []
    for r in rows:
        who = r.get("who", "王哥")
        text = (r.get("text") or "").strip()
        kind = r.get("kind", "text")
        if kind == "file":
            out.append("[附件·%s] %s" % (r.get("name", ""), text))
        elif kind == "link":
            out.append("[链接] %s\n%s" % (r.get("name", ""), text))
        elif text:
            out.append("%s：%s" % (who, text))
    text = "\n".join(out)
    return text if len(text) <= MAX_INPUT else "（前略）\n" + text[-MAX_INPUT:]


def cards_from_brief(brief: str) -> list[dict]:
    """
    卡片取"要聊的点"里的条目，不是小节标题。

    小节名（本场主线/要聊的点）是给模型看的结构，
    观众看到的卡片应该是可以直接念出来的内容。
    """
    import re
    bullets = []
    in_points = False
    for line in (brief or "").split("\n"):
        if line.startswith("## "):
            in_points = "要聊的点" in line or "主线" in line
            continue
        if in_points:
            m = re.match(r"^\s*[-*·]\s*(.+)$", line)
            if m:
                bullets.append(m.group(1).strip())
    if not bullets:
        # 退路：没有条目就用小节名
        bullets = [l[3:].strip() for l in (brief or "").split("\n") if l.startswith("## ")]

    out = []
    for b in bullets[:6]:
        b = re.sub(r"\s+", " ", b)
        out.append({"kicker": "%02d / 本场" % (len(out) + 1),
                    "title": b[:24] + ("…" if len(b) > 24 else ""),
                    "body": b[:60]})
    return out


# 下播后写本场总结的模板，外置到 prompts/tasks/distill_summary.md，占位符 {content}。


async def summarize_show(sid: str | None = None, *, on_stage=None) -> dict:
    """下播后跑一次：把整场对白压成本场总结。

    ``on_stage`` 是给「收播过程卡」用的进度回调，事件名 ``read`` / ``generate`` /
    ``save``。收播是十几秒的静默活，外面靠它把进度说给人听；不传就什么都不变。
    回调失败绝不影响总结本身。
    """
    sid = sid or current_session()["id"]
    if not sid:
        return {"ok": False, "why": "没有当前场次"}

    async def _stage(name: str) -> None:
        if on_stage is None:
            return
        try:
            await on_stage(name)
        except Exception:
            pass

    await _stage("read")
    rows = []
    f = SESSIONS / sid / "audio.jsonl"
    if f.exists():
        for line in f.read_text("utf-8", errors="replace").splitlines():
            try:
                rows.append(json.loads(line))
            except Exception:
                continue

    said = []
    for r in rows:
        t = (r.get("text") or "").strip()
        if not t:
            continue
        if r.get("type") == "user.said":
            said.append("王哥：" + t)
        elif r.get("type") == "ai.said":
            said.append("半拍：" + t)
    said_text = "\n".join(said); clipped = len(said_text) > MAX_INPUT
    content = ("（前略）\n" + said_text[-MAX_INPUT:]) if clipped else said_text
    if len(content) < 40:
        return {"ok": False, "why": "这一场几乎没有对白，跳过总结"}

    await _stage("generate")
    text = await _brain(director_task("distill_summary").replace("{content}", content),
                        brief="下播总结")
    if not text:
        return {"ok": False, "why": "模型没有返回内容"}

    await _stage("save")
    text = ("（前略）\n" + text) if clipped else text
    (SESSIONS / sid / "summary.md").write_text(text, "utf-8")
    return {"ok": True, "chars": len(text), "text": text}


async def distill(sid: str | None = None) -> dict:
    """把准备阶段压成简报。返回 {ok, chars, cards}。"""
    meta = current_session()
    sid = sid or meta["id"]
    if not sid:
        return {"ok": False, "why": "没有当前场次", "chars": 0, "cards": 0, "pack": compile_pack(None)}
    rows = prep_rows(sid)
    content = render(rows)
    if len(content) < 20:
        fallback_brief(sid)
        return {"ok": False, "why": "准备阶段没有内容，跳过提炼", "chars": len(content), "cards": 0, "pack": compile_pack(sid)}

    prompt = director_task("distill_brief").replace("{content}", content)
    prompt = (prompt.replace("{now}", datetime.now().astimezone().isoformat(timespec="seconds"))
              .replace("{title}", meta.get("title") or "未命名")
              .replace("{subtitle}", meta.get("subtitle") or "")
              .replace("{topics}", "、".join(meta.get("topics") or []) or "（未设）"))
    text = await _brain(prompt, brief="开播前：整理本场包")
    if not text:
        fallback_brief(sid)
        return {"ok": False, "why": "模型没有返回内容", "chars": 0, "cards": 0, "pack": compile_pack(sid)}

    from .publish import restore, snapshot
    snap = snapshot(sid)
    try:
        brief, cards = compile_brief(sid, text, cards_from_brief)
        from .slides import prepare
        try:
            slide_result = await asyncio.get_running_loop().run_in_executor(None, prepare, sid)
        except Exception as e:
            slide_result = {"ok": False, "count": 0, "error": str(e)}
        pack = compile_pack(sid, slides=slide_result)
    except Exception as e:
        if snap:
            restore(sid)
        fallback_brief(sid)
        return {"ok": False, "why": "发布失败：%s" % e, "chars": 0, "cards": 0,
                "pack": compile_pack(sid)}

    # live 阶段的 prompt 读的是本场 brief.md（build_prompt 会加【本场简报】标签）
    return {"ok": True, "chars": len(brief), "cards": len(cards), "text": brief, "pack": pack}
