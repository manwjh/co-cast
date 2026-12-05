# -*- coding: utf-8 -*-
"""
ASR 热词表。

错在哪儿：ASR 丢字不会丢，**错基本都错在专有名词上**——
公司名、产品名、英文缩写、行业黑话。而这些名字在准备阶段就已经全说过了。

当前服务端没有热词配置接口（session.config 里塞 hotwords 会被忽略），
所以分两层用：

  1) 进 prompt：告诉模型"这些是正式写法"，转写里出现近音错词时按这个理解
  2) 留在盘上：等服务端支持了，直接喂过去
"""

from __future__ import annotations

import json
import re


from .recorder import SESSIONS, current_session

MAX_TERMS = 60

# 显式声明优先：「热词：前海、芯片设计、半双工」
DECL_RE = re.compile(r"(?:热词|专名|术语|关键词)\s*[:：]\s*([^\n。]{2,200})")
QUOTED_RE = re.compile(r"[「『\"“]([^」』\"”]{2,20})[」』\"”]")
EN_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9\-\+/]{1,20})\b")
ORG_RE = re.compile(r"([\u4e00-\u9fa5]{2,8}(?:公司|集团|证券|银行|基金|研究院|实验室|大学))")

# 这些词太泛，放进热词只会干扰
STOP = {"A股", "美股", "港股", "今天", "明天", "昨天", "我们", "他们", "这个", "那个",
        "the", "and", "for", "with", "that", "this", "you", "http", "https", "com",
        "www", "html", "pdf", "jpg", "png"}


def _rows(sid: str) -> list[dict]:
    p = SESSIONS / sid / "prep.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text("utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def _brief_text(sid: str) -> str:
    f = SESSIONS / sid / "brief.md"
    return f.read_text("utf-8", errors="replace") if f.exists() else ""


def extract(sid: str | None = None) -> list[str]:
    """
    从准备材料里抽专名。

    顺序即重要度：显式声明 > 引号里的 > 英文/缩写 > 机构名。
    宁少勿多 —— 热词表塞进一堆泛词，模型反而会被带偏。
    """
    sid = sid or current_session()["id"]
    if not sid:
        return []
    text = "\n".join((r.get("text") or "") for r in _rows(sid))
    text += "\n" + _brief_text(sid)

    terms: list[str] = []
    seen = set()

    def add(w: str):
        w = (w or "").strip()
        if not w or len(w) < 2 or w in seen or w in STOP:
            return
        if w.isdigit():
            return
        seen.add(w)
        terms.append(w)

    for m in DECL_RE.finditer(text):
        for part in re.split(r"[、,，/；;]", m.group(1)):
            add(part)

    for m in QUOTED_RE.finditer(text):
        add(m.group(1))

    for m in EN_RE.finditer(text):
        w = m.group(1)
        if len(w) >= 2 and (w.isupper() or any(c.isupper() for c in w[1:])):
            add(w)

    for m in ORG_RE.finditer(text):
        add(m.group(1))

    return terms[:MAX_TERMS]


def save(sid: str | None = None) -> list[str]:
    sid = sid or current_session()["id"]
    if not sid:
        return []
    terms = extract(sid)
    d = SESSIONS / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / "hotwords.json").write_text(
        json.dumps(terms, ensure_ascii=False, indent=2), "utf-8")
    return terms


def load(sid: str | None = None) -> list[str]:
    sid = sid or current_session()["id"]
    if not sid:
        return []
    f = SESSIONS / sid / "hotwords.json"
    if not f.exists():
        return save(sid)
    try:
        return json.loads(f.read_text("utf-8"))
    except Exception:
        return []


def prompt_block(limit: int = 40) -> str:
    """给模型看的一段。让它按正确写法理解，而不是照着错字往下聊。"""
    try:
        terms = load()
    except Exception:
        return ""
    if not terms:
        return ""
    return ("【本场专名】下面这些是本场的正式写法。"
            "如果转写里出现近音的错词，按这些理解，不要纠正用户，直接用对的：\n"
            + "、".join(terms[:limit]))


def apply_fixes(text: str, terms: list[str]) -> str:
    """
    保守纠错。

    只改**纯英文/数字**的专名（大小写、少一个字母、多个 s 这类），
    中文一律不动 —— 没有拼音库就判断不了同音，硬改会把用户的话改走样。
    中文错词靠 prompt 里的【本场专名】让模型自己理解。
    """
    if not text or not terms:
        return text
    out = text
    for t in terms:
        if not re.fullmatch(r"[A-Za-z0-9\-\+/]{3,20}", t):
            continue                       # 只处理 ASCII 专名
        pat = re.compile(r"\b" + re.escape(t) + r"\b", re.I)
        if pat.search(out):
            out = pat.sub(t, out)          # 大小写归一（最容易也最安全）
            continue
        # 差一个字母的近似词（仅限纯 ASCII 单词）
        for m in re.finditer(r"\b[A-Za-z][A-Za-z0-9\-\+/]{2,19}\b", out):
            w = m.group(0)
            if w.lower() == t.lower() or len(w) != len(t):
                continue
            diff = sum(1 for a, b in zip(w.lower(), t.lower()) if a != b)
            if diff == 1:
                out = out[:m.start()] + t + out[m.end():]
                break
    return out
