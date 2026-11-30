# -*- coding: utf-8 -*-
"""
开播前的一次提炼。

准备阶段主播和 AI 会聊一堆：想法、顾虑、要举的例子、贴进来的链接和文件。
开播时需要的是**一小份能塞进 prompt 的东西**，不是全部聊天记录。

所以：调一次 LLM，把准备阶段压成四块，写进 brief.md / cards.json / show.md。
"""

from __future__ import annotations

import asyncio

import json


from .recorder import SESSIONS, current_session

MAX_INPUT = 6000        # 准备记录太长会挤爆上下文，截断

PROMPT = """你是这场直播的策划。下面是开播前主播和搭档的对话、以及他提供的材料。

请把它整理成一份开播用的简报，严格按下面四节输出，每节用 ## 开头：

## 本场主线
一两句话。这场到底想说什么，不要场面话。

## 要聊的点
3-5 条，每条一行，具体到能直接开口说，不要"探讨XX的意义"这种空话。

## 观众可能问
2-3 条，以及一句话的应对方向。

## 不要碰
主播明确不想聊的、或者容易出事的。没有就写"无"。

要求：
- 只用给出的材料，不要自己编事实、数字、人名。
- 短句，不要排比，不要形容词堆砌。
- 全部用中文。

--- 准备阶段记录 ---
{content}
"""


async def _run_plan(prompt: str, image_b64: str | None = None,
                    image_mime: str = "image/png") -> str:
    """只出文字的一次调用。不出声、不打扰现场。"""
    from .runtime import CTX
    sess = CTX.act.get("sess")
    if sess is not None and getattr(sess, "rtc_q", None) is not None:
        # 直播常开流在跑：同一 token 只允许一条会话，这里再开会把直播语音踢断。
        # 这是「语音莫名断掉」的一个漏网入口 —— 宁可慢活失败，也不许踢断直播。
        raise RuntimeError("直播常开流活跃，禁止另开引擎会话")

    from voice.adapters.xknot_rtc import XknotRTC
    from voice.ports import Mode, TextDelta, TurnRequest

    tok = ""
    try:
        from live import _creds  # 复用同一份凭据，注意返回顺序是 (token, base)
        tok, _base = _creds()
    except Exception:
        from .config import cfg
        tok = cfg.token_or()
        base = cfg.engine.split("token=")[0]

    if not tok:
        raise RuntimeError("没有引擎凭据")

    uri = "wss://llmworld.net/v1/tools/rtc"
    eng = XknotRTC(uri, tok)
    out = []
    try:
        async for ev in eng.turn(TurnRequest(mode=Mode.PLAN, text=prompt,
                                             image_b64=image_b64,
                                             image_mime=image_mime)):
            if isinstance(ev, TextDelta):
                out.append(ev.text)
    finally:
        try:
            await eng.close()
        except Exception:
            pass
    return "".join(out).strip()


async def _brain(prompt: str) -> str:
    """慢活统一入口：先让 DSH（headless, deepseek-flash）做，失败再回 RTC。"""
    try:
        from .dsh_director import run as _dsh_run
        t = await asyncio.to_thread(_dsh_run, prompt)
        if (t or "").strip():
            return t.strip()
    except Exception:
        pass
    return await _run_plan(prompt)


def prep_rows(sid: str) -> list[dict]:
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
    return "\n".join(out)[:MAX_INPUT]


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


SHOW_PROMPT = """下面是一场直播的完整对白。请写成一份**本场总结**，严格按四节输出，每节 ## 开头：

## 这一场聊了什么
两三句。说清主线，不要罗列。

## 最有价值的几个点
2-4 条，每条一行，要具体（有数字、有判断），不要"探讨了XX"这种。

## 没聊完的
1-3 条。哪些问题抛出来了但没答，或者答得含糊。

## 一句话
整场用一句话概括。不超过 20 字。

要求：只根据对白，不要编。短句，不要形容词堆砌。全中文。

--- 对白 ---
{content}
"""


async def summarize_show(sid: str | None = None) -> dict:
    """下播后跑一次：把整场对白压成本场总结。"""
    sid = sid or current_session()["id"]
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
    content = "\n".join(said)[:MAX_INPUT]
    if len(content) < 40:
        return {"ok": False, "why": "这一场几乎没有对白，跳过总结"}

    text = await _brain(SHOW_PROMPT.replace("{content}", content))
    if not text:
        return {"ok": False, "why": "模型没有返回内容"}

    (SESSIONS / sid / "summary.md").write_text(text, "utf-8")
    return {"ok": True, "chars": len(text), "text": text}


async def distill(sid: str | None = None) -> dict:
    """把准备阶段压成简报。返回 {ok, chars, cards}。"""
    sid = sid or current_session()["id"]
    rows = prep_rows(sid)
    content = render(rows)
    if len(content) < 20:
        return {"ok": False, "why": "准备阶段没有内容，跳过提炼", "chars": len(content), "cards": 0}

    text = await _brain(PROMPT.replace("{content}", content))
    if not text:
        return {"ok": False, "why": "模型没有返回内容", "chars": 0, "cards": 0}

    d = SESSIONS / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / "brief.md").write_text(text, "utf-8")

    cards = cards_from_brief(text)
    (d / "cards.json").write_text(json.dumps(cards, ensure_ascii=False, indent=2), "utf-8")

    # live 阶段的 prompt 读的是本场 brief.md（build_prompt 会加【本场简报】标签）
    return {"ok": True, "chars": len(text), "cards": len(cards), "text": text}
