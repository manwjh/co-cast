# -*- coding: utf-8 -*-
"""
开播前的准备阶段。

一场直播有三种开头：
  1. 你给了一堆素材 → 我先消化，编成卡片，开播时它就知道这场聊什么
  2. 你只给一句话（主题）→ 我按主题起几张卡
  3. 你什么都不给 → 空手，现场发挥

素材存两处：
  .private/next/brief.md   开播前的暂存区（可以反复追加、随时丢弃）
  <场次>/brief.md          开播后冻结的副本（这一场的依据）

重要：素材不光是给观众看的卡片，**它也要进 prompt**——
不然台上聊的是准备好的内容，台下答的却是通用话术。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .recorder import SESSIONS, ROOT

NEXT = ROOT / ".private" / "next"
BRIEF = NEXT / "brief.md"
META = NEXT / "meta.json"
MAX_CARDS = 8


def _ensure() -> None:
    NEXT.mkdir(parents=True, exist_ok=True)


def add(text: str, kind: str = "note") -> int:
    """追加一段素材。返回当前素材总字数。"""
    _ensure()
    text = (text or "").strip()
    if not text:
        return len(read())
    with open(BRIEF, "a", encoding="utf-8") as f:
        f.write(text + "\n\n")
    return len(read())


def add_file(path: str) -> int:
    p = Path(path).expanduser()
    if not p.exists():
        raise FileNotFoundError(path)
    body = p.read_text("utf-8", errors="replace")
    name = p.name
    return add("### 素材：%s\n%s" % (name, body.strip()), "file")


def read() -> str:
    try:
        return BRIEF.read_text("utf-8").strip()
    except Exception:
        return ""


def set_title(title: str, subtitle: str = "") -> None:
    _ensure()
    m = {}
    try:
        m = json.loads(META.read_text("utf-8"))
    except Exception:
        pass
    m["title"] = title
    if subtitle:
        m["subtitle"] = subtitle
    META.write_text(json.dumps(m, ensure_ascii=False, indent=2), "utf-8")


def get_meta() -> dict:
    try:
        return json.loads(META.read_text("utf-8"))
    except Exception:
        return {}


def discard() -> None:
    for f in (BRIEF, META):
        try:
            f.unlink()
        except Exception:
            pass


def _clip(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n] + "…"


def build_cards(text: str | None = None) -> list[dict]:
    """
    把素材编成卡片。规则很朴素，但够用：
      有 ## 小标题 → 一块一张卡
      没有 → 按段落切，第一句当标题
    """
    body = (text if text is not None else read()).strip()
    if not body:
        return []

    cards = []
    blocks = re.split(r"\n(?=##\s+)", body)
    for blk in blocks:
        m = re.match(r"##\s+(.+)", blk.strip())
        if m:
            title = m.group(1).strip()
            rest = re.sub(r"^##\s+.+\n?", "", blk.strip()).strip()
            cards.append({"title": _clip(title, 22), "body": _clip(rest, 48)})
        else:
            for para in [p for p in blk.split("\n\n") if p.strip()][:MAX_CARDS]:
                para = para.strip()
                if para.startswith("# "):
                    continue
                first = re.split(r"[。！？\n]", para)[0]
                cards.append({"title": _clip(first, 22), "body": _clip(para, 48)})

    # 编号 + 去掉空卡
    out = []
    for c in cards:
        if not c["title"]:
            continue
        c["kicker"] = "%02d / 本场" % (len(out) + 1)
        out.append(c)
        if len(out) >= MAX_CARDS:
            break
    return out


def consume(sid: str) -> dict:
    """
    开播那一刻调用：把暂存区搬进本场，生成卡片和 prompt 素材。
    返回 {title, subtitle, cards, chars}
    """
    text = read()
    meta = get_meta()
    d = SESSIONS / sid
    d.mkdir(parents=True, exist_ok=True)

    if text:
        (d / "brief.md").write_text(text, "utf-8")

    cards = build_cards(text)
    (d / "cards.json").write_text(json.dumps(cards, ensure_ascii=False, indent=2), "utf-8")

    # 给它看的素材摘要：太长会挤占 prompt，截到 1800 字
    show_brief = ""
    if text:
        show_brief = ("【本场素材】以下是王哥为这场准备的材料。你可以引用它，"
                      "但不要照本宣科，也不要念标题。\n\n" + text[:1800])

    from show.recorder import SESSIONS
    p = SESSIONS.parent / ".private" / "show.md"
    p.parent.mkdir(exist_ok=True)
    p.write_text(show_brief, "utf-8")

    # 素材是给这一场的。用完清空暂存区，
    # 否则下一场会莫名其妙继承上一场的材料。
    discard()

    return {
        "title": meta.get("title") or "",
        "subtitle": meta.get("subtitle") or "",
        "cards": cards,
        "chars": len(text),
    }


def cards_for(sid: str) -> list[dict]:
    try:
        return json.loads((SESSIONS / sid / "cards.json").read_text("utf-8"))
    except Exception:
        return []
