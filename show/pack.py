# -*- coding: utf-8 -*-
"""本场包：热词表 + 开播校验 + 冻结记录。

热词是准备阶段的一等件，不是顺手抽的。四个消费方：

  · ASR 事后归一（英文大小写/近词、显式中文误听）
  · /rtc prompt 的【本场专名】
  · 话题/分发的首选词
  · 内容侧统一写法（claims / 卡片 / 检索）

开播那一刻（phase live → distill）由 compile_pack() 冻结成：

  hotwords.json   [{canonical, variants, kind, weight, source}]
  pack.json       {version, compiled_at, brief_chars, cards, hotwords, warnings}

不做的事：不碰 /rtc 协议，不把观点库塞进 prompt。
"""

from __future__ import annotations

import json
import re
from datetime import datetime

from . import prepared
from .recorder import SESSIONS, current_id
from .schema import problems

MAX_TERMS = 60
PROMPT_MAX = 40
MAX_VARIANTS = 4

# 这些词太泛，放进热词只会干扰
STOP = {"AI", "A股", "美股", "港股", "今天", "明天", "昨天", "我们", "他们", "这个", "那个",
        "the", "and", "for", "with", "that", "this", "you", "http", "https", "com",
        "www", "html", "pdf", "jpg", "png"}

# 显式声明优先：「热词：前海、芯片设计、半双工」
_DECL = re.compile(r"(?:热词|专名|术语|关键词)\s*[:：]\s*([^\n。]{2,400})")
_EN = re.compile(r"\b([A-Za-z][A-Za-z0-9\-\+/]{1,20})\b")
_ORG = re.compile(r"([\u4e00-\u9fa5]{2,8}(?:公司|集团|证券|银行|基金|研究院|实验室|大学))")
_PIPE = re.compile(r"[｜|]")
_VAR_SPLIT = re.compile(r"[,，、/；;]")
_ASCII = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+\-]*$")

# 常见模型/公司：只做大小写归一，不做发现（发现仍靠显式热词）。
_KNOWN = {
    "openai": "OpenAI", "anthropic": "Anthropic", "google": "Google",
    "deepseek": "DeepSeek", "kimi": "Kimi", "minimax": "MiniMax",
    "chatglm": "ChatGLM", "qwen": "Qwen", "gemini": "Gemini",
    "claude": "Claude", "llama": "Llama", "mistral": "Mistral",
}
_PAREN = re.compile(r"^(.+?)[（(](.+?)[)）]$")


def _read(path) -> str:
    try:
        return path.read_text("utf-8", errors="replace")
    except OSError:
        return ""


def _json(path, default):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return default


def _rows(sid: str, sessions) -> list[dict]:
    out = []
    for line in _read((sessions or SESSIONS) / sid / "prep.jsonl").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _clean(s: str) -> str:
    return (s or "").strip().strip("：:;；,，。.、|｜()（）[]【】\"'“”‘’ ")


def _add(out: list[dict], seen: dict, canonical: str, variants=(), kind="",
         weight=1.0, source="") -> None:
    c = _clean(canonical)
    if not c or len(c) < 2 or c in STOP or c.isdigit():
        return
    key = c.lower() if _ASCII.match(c) else c
    vs = []
    for v in variants:
        v = _clean(v)
        if v and v != c and len(v) >= 2 and v.lower() not in [x.lower() for x in vs]:
            vs.append(v)
    if key in seen:
        old = seen[key]
        old["weight"] = max(old["weight"], weight)
        for v in vs:
            if v.lower() not in [x.lower() for x in old["variants"]]:
                if len(old["variants"]) < MAX_VARIANTS:
                    old["variants"].append(v)
        return
    seen[key] = {"canonical": c, "variants": vs[:MAX_VARIANTS],
                 "kind": kind, "weight": float(weight), "source": source}
    out.append(seen[key])


def _pipe_entry(line: str, source: str, default_weight: float) -> tuple:
    """一行 → (canonical, variants, kind, weight)。格式：
    正式写法｜误听/别名（逗号分隔）｜类别｜权重
    """
    s = line.lstrip("-*· ").strip()
    if not s or s in ("暂无", "无", "没有"):
        return "", [], "", default_weight
    parts = [p.strip() for p in _PIPE.split(s)]
    canonical = _clean(parts[0])
    variants, kind, weight = [], "", default_weight
    if len(parts) > 1:
        variants = [p for p in _VAR_SPLIT.split(parts[1]) if p.strip()]
    if len(parts) > 2:
        kind = _clean(parts[2])
    if len(parts) > 3:
        try:
            weight = float(parts[3])
        except ValueError:
            weight = default_weight
    return canonical, variants, kind, weight


def _section_lines(text: str) -> list[str]:
    out, on = [], False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("## "):
            on = any(k in s for k in ("热词", "专名", "术语"))
            continue
        if on and s:
            out.append(s)
    return out


def extract_entries(sid: str | None = None, sessions=None) -> list[dict]:
    """从准备记录 + 简报抽热词。显式 > 行内声明 > 引号 > 英文 > 机构。"""
    sid = sid or current_id()
    if not sid:
        return []
    preps = [(r.get("text") or "") for r in _rows(sid, sessions)]
    brief = _read((sessions or SESSIONS) / sid / "brief.md")
    text = "\n".join(preps) + "\n" + brief
    out, seen = [], {}

    # 按「每条准备记录」分别切热词段：不能把上一条的 ## 热词 一直延伸到下一条正文。
    section = []
    for one in preps:
        section.extend(_section_lines(one))
    for line in section + _section_lines(brief):
        c, vs, kind, w = _pipe_entry(line, "explicit", 3.0)
        _add(out, seen, c, vs, kind, w, "explicit")

    for m in _DECL.finditer(text):
        for part in _VAR_SPLIT.split(m.group(1)):
            c, vs = part, []
            pm = _PAREN.match(part.strip())
            if pm:
                c = pm.group(1)
                vs = _VAR_SPLIT.split(pm.group(2))
            _add(out, seen, c, vs, weight=2.0, source="inline")

    for m in _EN.finditer(text):
        w = m.group(1)
        if len(w) >= 2 and (w.isupper() or any(ch.isupper() for ch in w[1:])):
            _add(out, seen, w, weight=1.0, source="en")

    for m in _ORG.finditer(text):
        _add(out, seen, m.group(1), weight=1.0, source="org")

    for low, canon in _KNOWN.items():
        if re.search(r"\b" + re.escape(low) + r"\b", text, re.I):
            _add(out, seen, canon, weight=2.0, source="known")

    out.sort(key=lambda e: (-e["weight"], -len(e["canonical"])))
    return out[:MAX_TERMS]


def _normalize(data) -> list[dict]:
    """兼容旧格式（list[str]）与新格式（list[dict]）。"""
    out = []
    for item in data or []:
        if isinstance(item, str):
            out.append({"canonical": item, "variants": [], "kind": "",
                        "weight": 1.0, "source": "legacy"})
        elif isinstance(item, dict) and item.get("canonical"):
            out.append({"canonical": item["canonical"],
                        "variants": list(item.get("variants") or [])[:MAX_VARIANTS],
                        "kind": item.get("kind") or "",
                        "weight": float(item.get("weight") or 1.0),
                        "source": item.get("source") or ""})
    out.sort(key=lambda e: -e["weight"])
    return out[:MAX_TERMS]


def load_entries(sid: str | None = None, sessions=None, autosave=True) -> list[dict]:
    sid = sid or current_id()
    if not sid:
        return []
    p = (sessions or SESSIONS) / sid / "hotwords.json"
    if p.exists():
        return _normalize(_json(p, []))
    return save_entries(sid, sessions) if autosave else []


def _edits_path(sid: str, sessions):
    return (sessions or SESSIONS) / sid / "hotwords.edits.json"


def _key(c: str) -> str:
    c = (c or "").strip()
    return c.lower() if _ASCII.match(c) else c


def load_edits(sid: str | None = None, sessions=None) -> dict:
    sid = sid or current_id()
    if not sid:
        return {"added": [], "removed": []}
    d = _json(_edits_path(sid, sessions), {})
    if not isinstance(d, dict):
        d = {}
    return {"added": list(d.get("added") or []),
            "removed": list(d.get("removed") or [])}


def save_edits(edits: dict, sid: str | None = None, sessions=None) -> None:
    sid = sid or current_id()
    if not sid:
        return
    _write(_edits_path(sid, sessions),
           json.dumps(edits, ensure_ascii=False, indent=2))


def _apply_edits(entries: list[dict], edits: dict) -> list[dict]:
    removed = {_key(c) for c in edits.get("removed") or [] if c}
    out = [e for e in entries if _key(e["canonical"]) not in removed]
    by = {_key(e["canonical"]): e for e in out}
    for raw in edits.get("added") or []:
        if not isinstance(raw, dict):
            continue
        c = _clean(raw.get("canonical") or "")
        if not c:
            continue
        k = _key(c)
        if k in by:
            e = by[k]
            for v in raw.get("variants") or []:
                v = _clean(v)
                if v and v != c and v.lower() not in [x.lower() for x in e["variants"]]:
                    if len(e["variants"]) < MAX_VARIANTS:
                        e["variants"].append(v)
            e["kind"] = raw.get("kind") or e.get("kind") or ""
            e["weight"] = max(float(e["weight"]), 5.0)
            e["source"] = "manual"
        else:
            vs = [_clean(x) for x in (raw.get("variants") or [])]
            e = {"canonical": c, "variants": [v for v in vs if v][:MAX_VARIANTS],
                 "kind": raw.get("kind") or "", "weight": 5.0, "source": "manual"}
            out.append(e)
            by[k] = e
    out.sort(key=lambda e: (-e["weight"], -len(e["canonical"])))
    return out[:MAX_TERMS]


def add_manual(canonical: str, variants=None, kind: str = "",
               sid: str | None = None, sessions=None) -> list[dict]:
    """手动加热词：优先级最高，自动抽取不会把它冲掉。"""
    sid = sid or current_id()
    c = _clean(canonical)
    if not sid or not c:
        return load_entries(sid, sessions)
    k = _key(c)
    edits = load_edits(sid, sessions)
    edits["removed"] = [x for x in edits["removed"] if _key(x) != k]
    edits["added"] = [x for x in edits["added"]
                      if _key((x or {}).get("canonical") or "") != k]
    edits["added"].append({"canonical": c,
                           "variants": list(variants or [])[:MAX_VARIANTS],
                           "kind": kind or "", "weight": 5.0})
    save_edits(edits, sid, sessions)
    return save_entries(sid, sessions)


def remove_manual(canonical: str, sid: str | None = None,
                  sessions=None) -> list[dict]:
    """手动删热词：留墓碑，下次自动抽取不会把它带回来。"""
    sid = sid or current_id()
    c = _clean(canonical)
    if not sid or not c:
        return load_entries(sid, sessions)
    k = _key(c)
    edits = load_edits(sid, sessions)
    edits["added"] = [x for x in edits["added"]
                      if _key((x or {}).get("canonical") or "") != k]
    if k not in {_key(x) for x in edits["removed"]}:
        edits["removed"].append(c)
    save_edits(edits, sid, sessions)
    return save_entries(sid, sessions)


def save_entries(sid: str | None = None, sessions=None) -> list[dict]:
    sid = sid or current_id()
    if not sid:
        return []
    entries = _apply_edits(extract_entries(sid, sessions), load_edits(sid, sessions))
    d = (sessions or SESSIONS) / sid
    try:
        d.mkdir(parents=True, exist_ok=True)
        (d / "hotwords.json").write_text(
            json.dumps(entries, ensure_ascii=False, indent=2), "utf-8")
    except OSError:
        return entries
    return entries


def canonical_terms(entries: list[dict]) -> list[str]:
    return [e["canonical"] for e in entries or []]


def prompt_block(limit: int = PROMPT_MAX, sessions=None, sid=None) -> str:
    entries = load_entries(sid, sessions)
    if not entries:
        return ""
    items = []
    for e in entries[:limit]:
        c = e["canonical"]
        vs = e["variants"][:2]
        items.append(c + ("（" + "/".join(vs) + "）" if vs else ""))
    return ("【本场专名】下面这些是本场的正式写法。"
            "如果转写里出现近音的错词，按这些理解，不要纠正用户，直接用对的：\n"
            + "、".join(items))


def _ascii_fix(text: str, c: str) -> str:
    """英文专名：大小写归一 + 差一个字母的近词。"""
    if len(c) < 3:
        return text
    pat = re.compile(r"\b" + re.escape(c) + r"\b", re.I)
    if pat.search(text):
        return pat.sub(c, text)
    for m in re.finditer(r"\b[A-Za-z][A-Za-z0-9\-\+/]{2,19}\b", text):
        w = m.group(0)
        if w.lower() == c.lower() or len(w) != len(c):
            continue
        diff = sum(1 for a, b in zip(w.lower(), c.lower()) if a != b)
        if diff == 1:
            return text[:m.start()] + c + text[m.end():]
    return text


def apply_fixes(text: str, terms=None, sessions=None, sid: str | None = None) -> str:
    """保守纠错：只改显式 variants 与英文大小写/近词，中文不做模糊匹配。"""
    if not text:
        return text
    if terms is None:
        entries = load_entries(sid, sessions)
    else:
        full = {e["canonical"]: e for e in load_entries(sid, sessions, autosave=False)}
        entries = [full.get(t) or {"canonical": t, "variants": []} for t in terms]

    pairs = []
    for e in entries:
        c = e["canonical"]
        for v in e.get("variants") or []:
            if v and v != c and len(v) >= 2:
                pairs.append((v, c))
    pairs.sort(key=lambda p: -len(p[0]))
    for v, c in pairs:
        text = text.replace(v, c)

    for e in entries:
        c = e["canonical"]
        if _ASCII.match(c):
            text = _ascii_fix(text, c)
    return text


def _log_warn(warnings: list[str]) -> None:
    try:
        from .logging_setup import get
        get("agentic-rtc").warning("本场包：%s", "；".join(warnings))
    except Exception:
        return


def _write(path, text: str) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
        return True
    except OSError:
        return False


def _jsonl(path) -> list[dict]:
    out = []
    for line in _read(path).splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _clean_line(line: str) -> str:
    return re.sub(r"^\s*(?:[-*·]|\d+[.、])\s*", "", line.strip()).strip()


def _fields(line: str) -> list[str]:
    parts = [p.strip() for p in _PIPE.split(line)]
    if len(parts) < 2:
        alt = [p.strip() for p in line.split("→")]
        if len(alt) > len(parts):
            parts = alt
    return (parts + [""] * 4)[:4]


def _block_lines(lines: list[str], start: int) -> tuple:
    body, i = [], start + 1
    while i < len(lines) and not lines[i].startswith("## "):
        body.append(lines[i])
        i += 1
    return body, i


def _parse_outline(lines: list[str]) -> list[dict]:
    out = []
    for line in lines:
        s = _clean_line(line)
        if not s or s in ("暂无", "无"):
            continue
        title, goal, material, minutes = _fields(s)
        if not title:
            continue
        mm = re.search(r"\d+(?:\.\d+)?", minutes or "")
        out.append({"title": title, "goal": goal, "material": material,
                    "minutes": float(mm.group(0)) if mm else 0.0})
        if len(out) >= 8:
            break
    return out


def _parse_claims(lines: list[str]) -> list[dict]:
    out = []
    for line in lines:
        s = _clean_line(line)
        if not s or s in ("暂无", "无"):
            continue
        claim, wrong, counter, one = _fields(s)
        if not claim:
            continue
        out.append({"claim": claim, "wrong": wrong, "counter": counter, "line": one})
        if len(out) >= 30:
            break
    return out


def split_all(text: str) -> tuple:
    """拆掉 分段/观点库/预研/取舍；brief 只留台上要用的四节。"""
    lines = (text or "").splitlines()
    brief, outline, claims, pre, trade = [], [], [], [], []
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if s.startswith("## "):
            if "分段" in s or "观点库" in s or "预研" in s or "取舍" in s:
                body, i = _block_lines(lines, i)
                if "分段" in s:
                    outline = _parse_outline(body)
                elif "观点库" in s:
                    claims = _parse_claims(body)
                elif "预研" in s:
                    pre = prepared.parse_lines(body)
                else:
                    trade = [_clean_line(x) for x in body if _clean_line(x)]
                continue
        brief.append(lines[i])
        i += 1
    return "\n".join(brief).strip(), outline, claims, pre, trade


def split_brief(text: str) -> tuple:
    """兼容旧调用：只返回（brief, outline, claims）。"""
    return split_all(text)[:3]


def cards_from_outline(outline: list[dict], limit: int = 6) -> list[dict]:
    out = []
    for i, seg in enumerate(outline[:limit]):
        body = " · ".join([x for x in (seg.get("goal"), seg.get("material"))
                            if x and x not in ("无", "暂无")])
        title = seg.get("title") or ""
        out.append({"kicker": "%02d / 本场" % (i + 1),
                    "title": title[:24] + ("…" if len(title) > 24 else ""),
                    "body": body[:60]})
    return out


def ensure_identity(brief: str, meta: dict) -> str:
    if not (brief or "").strip() or brief.lstrip().startswith("本场："):
        return brief
    ident = "本场：《%s》" % (meta.get("title") or "未命名")
    if meta.get("subtitle"):
        ident += " · " + meta["subtitle"]
    if meta.get("topics"):
        ident += "｜话题：" + "、".join(meta["topics"])
    return ident + "\n\n" + brief


def compile_brief(sid: str | None, text: str, fallback=None, sessions=None) -> tuple:
    """把 distill 的原始输出编译成 brief/outline/claims/cards 四件。"""
    sid = sid or current_id()
    if not sid:
        return text, []
    base, outline, claims, pre, trade = split_all(text)
    d = (sessions or SESSIONS) / sid
    meta = _json(d / "meta.json", {})
    brief = ensure_identity(base, meta)
    if not _write(d / "brief.md", brief):
        raise OSError("brief.md")
    if not _write(d / "outline.json", json.dumps(outline, ensure_ascii=False, indent=2)):
        raise OSError("outline.json")
    if not _write(d / "claims.jsonl",
                  "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in claims)):
        raise OSError("claims.jsonl")
    prepared.save(pre, sid, sessions)
    if pre and not prepared.load(sid, sessions):
        raise OSError("prepared.jsonl")
    if not _write(d / "tradeoffs.json", json.dumps(trade, ensure_ascii=False, indent=2)):
        raise OSError("tradeoffs.json")
    cards = cards_from_outline(outline) or (fallback(brief) if fallback else [])
    if not _write(d / "cards.json", json.dumps(cards, ensure_ascii=False, indent=2)):
        raise OSError("cards.json")
    return brief, cards


def fallback_brief(sid: str | None = None, sessions=None) -> str:
    """首场最终编译失败时的最小包：只从标题/王哥原话拼，不编。

    不覆盖已有的好 brief；只在没有 brief 时兜底，避免把原始 prep 杂讯
    直接喂给 /rtc。
    """
    sid = sid or current_id()
    if not sid:
        return ""
    d = (sessions or SESSIONS) / sid
    p = d / "brief.md"
    current = _read(p)
    if current.strip():
        return current
    meta = _json(d / "meta.json", {})
    humans = [(r.get("text") or "").strip() for r in _jsonl(d / "prep.jsonl")
              if (r.get("who") or "") == "王哥" and (r.get("text") or "").strip()]
    main = (humans[-1] if humans else (meta.get("title") or "未命名"))[:300]
    points = humans[-3:] if humans else [meta.get("title") or ""]
    brief = "## 本场主线\n%s\n\n## 要聊的点\n%s\n\n## 观众可能问\n- 暂无\n\n## 不要碰\n- 暂无" % (
        main, "\n".join("- " + x[:120] for x in points))
    brief = ensure_identity(brief, meta)
    _write(p, brief)
    cards = [{"kicker": "%02d / 本场" % (i + 1), "title": x[:24], "body": x[:60]}
             for i, x in enumerate(points[:6]) if x]
    _write(d / "cards.json", json.dumps(cards, ensure_ascii=False, indent=2))
    return brief


def compile_pack(sid: str | None = None, sessions=None, slides=None) -> dict:
    """开播那一刻：存热词 → 补身份行 → 写清单 → 返回警告。"""
    sid = sid or current_id()
    if not sid:
        return {"ok": False, "warnings": ["没有当前场次"]}
    base = sessions or SESSIONS
    d = base / sid

    entries = save_entries(sid, sessions)
    brief = _read(d / "brief.md")
    meta = _json(d / "meta.json", {})
    cards = _json(d / "cards.json", [])
    outline = _json(d / "outline.json", [])
    claims = _jsonl(d / "claims.jsonl")
    pre = prepared.load(sid, sessions)
    trade = _json(d / "tradeoffs.json", [])
    warnings = list(problems(meta))

    if brief.strip():
        fixed = ensure_identity(brief, meta)
        if fixed != brief:
            brief = fixed
            if not _write(d / "brief.md", brief):
                warnings.append("身份行没写进简报")
        if "## 本场主线" not in brief:
            warnings.append("简报缺「本场主线」")
    else:
        warnings.append("本场简报为空")

    if not entries:
        warnings.append("热词为空：ASR 专名不会纠正")
    if not outline:
        warnings.append("没有分段（outline.json 为空）")
    if not claims:
        warnings.append("没有观点库（claims.jsonl 为空）")
    if not (meta.get("topics") or []):
        warnings.append("话题为空（平台分发没抓手）")

    manifest = {
        "version": 1,
        "compiled_at": datetime.now().isoformat(timespec="seconds"),
        "brief_chars": len(brief),
        "cards": len(cards) if isinstance(cards, list) else 0,
        "hotwords": len(entries),
        "outline": len(outline),
        "claims": len(claims),
        "prepared": len(pre),
        "tradeoffs": trade,
        "warnings": warnings,
    }
    if slides is not None:
        count = int(slides.get("count") or 0)
        manifest["slides"] = count
        manifest["slides_registered"] = int(slides.get("registered") or 0)
        if slides.get("error"):
            manifest["slides_error"] = slides["error"]
            warnings.append("幻灯片未生成：%s" % slides["error"])
        elif isinstance(cards, list) and cards and count < len(cards):
            warnings.append("幻灯片不完整：%d/%d 张" % (count, len(cards)))
    if not _write(d / "pack.json",
                  json.dumps(manifest, ensure_ascii=False, indent=2)):
        warnings.append("pack.json 没写进去")
    if warnings:
        _log_warn(warnings)
    return {"ok": True, **manifest}
