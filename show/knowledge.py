# -*- coding: utf-8 -*-
"""本轮知识库：导演受托时**先查这里**，库里没有才联网。

一场直播里半拍会反复委托同一类问题（「现在上证多少」「外面下雨吗」）。
如果每次都从零搜索：慢、贵，而且同一个事实两次查出两个数，台上就打架。
所以本场查回来的每条结论都落盘（`research.jsonl`），下一问先在本地找。

三个动作：
  · `block(task)`  把本场已有材料按这一问挑出来，排在导演 prompt 最前面；
  · `best(task)`   最相关的一条，给本地兜底（导演没答上时别回「查不了」）；
  · `remember()`   导演查回来的结论写回本地，重复的不再写第二遍。

材料来源（都是 sessions/<场次>/ 下的磁盘真源，不另建缓存）：
  research.jsonl  本场查回来的结论 —— 主来源，带时间，可以当事实引用
  brief.md        本场简报
  prep.jsonl      准备记录
  notes.jsonl     聆听笔记（来源不确定，只作线索）

为什么排序而不是全塞：一场直播能攒几十条，全塞进 prompt 既慢又会淹掉
真正相关的那条；按这一问的词重排，相关的前面，其余按时间兜底。
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime

from .recorder import SESSIONS, current_id

MAX_ENTRY = 600        # 单条进 prompt 的上限（字）
MAX_BLOCK = 1800       # 整块上限：再长就挤掉导演自己的判断
RECENT_FALLBACK = 4    # 没命中任何关键词时，至少给它最近几条

# 条目来源 → prompt 里的标签。标签就是可信度：查/简报可引用，准备是材料，笔记只是线索。
_KIND_TAG = {"查": "查", "简报": "简报", "观点": "观点", "准备": "准备",
             "笔记": "笔记·来源存疑"}

_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_.+\-]{1,}|[0-9]+(?:\.[0-9]+)?")
_CJK = re.compile(r"[\u4e00-\u9fff]+")


# ---------------------------------------------------------------- 词法

def _terms(s: str) -> set[str]:
    """切词：拉丁词/数字整取；中文取二元组（不用分词库，够用且零依赖）。"""
    s = (s or "").lower()
    out = set(_WORD.findall(s))
    for run in _CJK.findall(s):
        if len(run) <= 4:
            out.add(run)
        for i in range(len(run) - 1):
            out.add(run[i:i + 2])
    return out


def score(query: str, text: str) -> float:
    """这一问和一个条目有多相关：查询词被覆盖的比例，0~1。"""
    q = _terms(query)
    if not q:
        return 0.0
    return len(q & _terms(text)) / len(q)


def _flat(s: str, n: int = MAX_ENTRY) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[:n] + "…"


def ago(ts) -> str:
    """人话的「多久以前」：导演据此判断实时数据还能不能用。"""
    try:
        d = max(0.0, time.time() - float(ts or 0))
    except Exception:
        return "时间未知"
    if d < 90:
        return "刚刚"
    if d < 3600:
        return "%d 分钟前" % int(d // 60)
    return "%d 小时前" % int(d // 3600)


# ---------------------------------------------------------------- 收料

def _jsonl(path, limit: int = 80) -> list[dict]:
    """读 JSONL 尾部若干行；坏行跳过，文件不在就是空。"""
    try:
        from .recorder import tail_jsonl
        lines = tail_jsonl(path, limit)
    except Exception:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def _meta(d) -> dict:
    try:
        return json.loads((d / "meta.json").read_text("utf-8"))
    except Exception:
        return {}


def _entries(sid: str) -> list[dict]:
    """本场全部材料 → 统一条目 {kind, task, text, ts}。"""
    from . import research

    d = SESSIONS / sid
    meta = _meta(d)
    # 场次开播的墙钟：prep/notes 里存的是相对场次的秒数
    t0 = float(meta.get("started") or 0) or time.time()
    out: list[dict] = []

    # ① 本场查回来的结论：主来源，带时间，可当事实引用
    for r in research.rows(limit=40, sid=sid):
        text = (r.get("result") or "").strip()
        if not text:
            continue
        out.append({
            "kind": "查",
            "task": (r.get("task") or "").strip(),
            "text": text,
            "ts": _stamp(r, t0),
        })

    # ② 本场简报：开播前提炼过的那份，等于「这场的标准答案底稿」
    brief = d / "brief.md"
    try:
        b = brief.read_text("utf-8", errors="replace").strip()
    except Exception:
        b = ""
    if b:
        try:
            ts = brief.stat().st_mtime
        except Exception:
            ts = t0
        out.append({"kind": "简报", "task": "", "text": b, "ts": ts})

    # ②.5 本场观点库：准备阶段拆出的观点/反例，委托时优先命中
    for r in _jsonl(d / "claims.jsonl", 40):
        claim = (r.get("claim") or "").strip()
        if not claim:
            continue
        parts = [claim, (r.get("wrong") or "").strip(),
                 (r.get("counter") or "").strip(), (r.get("line") or "").strip()]
        out.append({"kind": "观点", "task": claim,
                    "text": "；".join(x for x in parts if x), "ts": t0})

    # ③ 准备记录 / ④ 笔记：面更宽，但来源不如上面硬
    for r in _jsonl(d / "prep.jsonl", 60):
        if (r.get("who") or "") in ("导演", "后台"):
            # 导演的展开建议不是材料，brief 里已有提炼版；混进库会被当成事实引用
            continue
        t = (r.get("text") or "").strip()
        if not t:
            continue
        kind = r.get("kind") or "text"
        if kind in ("file", "link"):
            t = "[%s] %s" % (r.get("name") or kind, t)
        out.append({"kind": "准备", "task": "", "text": t,
                    "ts": _abs(r.get("t"), t0)})

    for r in _jsonl(d / "notes.jsonl", 60):
        t = (r.get("text") or "").strip()
        if not t:
            continue
        out.append({"kind": "笔记", "task": "", "text": t,
                    "ts": _abs(r.get("t"), t0)})

    return out


def _abs(v, t0: float) -> float:
    """把 jsonl 里的 t 还原成墙钟时间。

    写入方不统一：recorder 写「相对开播的秒数」，prep.append 直接写 epoch。
    按量级区分，别把 46 分钟前的准备记录算成「刚刚」。
    """
    try:
        v = float(v or 0)
    except Exception:
        return t0
    if v <= 0:
        return t0
    return v if v > 1e9 else t0 + v


def _stamp(r: dict, t0: float):
    """research 行的时间：优先 wall（跨进程可读），退回相对场次的 t。"""
    try:
        w = r.get("wall")
        if w:
            return datetime.fromisoformat(w).timestamp()
    except Exception:
        pass
    return _abs(r.get("t"), t0)


# ---------------------------------------------------------------- 查

def _pick(es: list[dict], query: str, k: int, kinds: tuple = ()) -> list[dict]:
    """命中的按相关度在前，其余按时间兜底（保证库不是空的）。"""
    es = [e for e in es if e.get("kind") in kinds] if kinds else es
    for e in es:
        e["score"] = score(query, (e.get("task") or "") + " " + (e.get("text") or ""))
    hit = sorted((e for e in es if e["score"] > 0), key=lambda e: -e["score"])
    miss = sorted((e for e in es if e["score"] == 0),
                  key=lambda e: -float(e.get("ts") or 0))[:RECENT_FALLBACK]
    return (hit + miss)[:max(1, k)]


def lookup(query: str, *, sid: str = "", k: int = 6, kinds: tuple = ()) -> list[dict]:
    """按相关度挑条目。没有场次/没有材料时返回空。"""
    sid = sid or current_id()
    if not sid:
        return []
    return _pick(_entries(sid), query, k, kinds)


def block(query: str = "", *, sid: str = "", max_chars: int = MAX_BLOCK) -> str:
    """拼成导演 prompt 里的「本轮知识库」块。没有材料返回空串。"""
    sid = sid or current_id()
    if not sid:
        return ""
    es = _entries(sid)
    if not es:
        return ""
    picked = _pick(es, query, 6)
    lines = [
        "【本轮知识库 · 先查这里，再决定要不要联网】",
        "本场已攒下 %d 条材料，与这一问相关的排在前面；括号里是查到/记下的时间。"
        % len(es),
    ]
    used = sum(len(x) for x in lines)
    shown = 0
    for e in picked:
        head = "[%s·%s]" % (_KIND_TAG.get(e["kind"], e["kind"]), ago(e.get("ts")))
        body = _flat(e.get("text") or "")
        if e.get("task"):
            body = "问：%s｜答：%s" % (_flat(e["task"], 80), body)
        item = "- %s %s" % (head, body)
        if shown and used + len(item) > max_chars:
            break
        lines.append(item)
        used += len(item)
        shown += 1
    if shown < len(picked):
        lines.append("- …（还有 %d 条没列出）" % (len(picked) - shown))
    lines.append("（查回来的结论和简报可以直接引用；准备记录是王哥的材料；"
                 "笔记来源存疑，只作线索。库里没有、或实时数据已过时，才去搜。）")
    return "\n".join(lines)


def size(sid: str = "") -> int:
    """本场知识库现有多少条（日志/自检用）。"""
    sid = sid or current_id()
    return len(_entries(sid)) if sid else 0


def best(query: str, *, sid: str = "", min_score: float = 0.3) -> dict | None:
    """最相关的一条（够相关才返回）。给本地兜底用：库里有答案时别回「查不了」。

    门槛：覆盖 ≥30% 且至少命中两个词——只重合一个「天气」会顶出别的条目。
    """
    q = _terms(query)
    if not q:
        return None
    for e in lookup(query, sid=sid, k=3, kinds=("查", "简报")):
        if e.get("kind") not in ("查", "简报"):
            continue          # 笔记/准备是线索，不适合直接当回答
        if float(e.get("score") or 0) < min_score:
            continue
        if len(q & _terms((e.get("task") or "") + " " + (e.get("text") or ""))) < 2:
            continue
        return e
    return None


def recent(query: str, *, sid: str = "", within: float = 600.0,
           min_score: float = 0.9) -> dict | None:
    """同问在 ``within`` 秒内已经查过 → 返回那条，直接复用，不再委托。

    实测一场 14 次委托里有 3 次是逐字重复（各花 45–147s）。时间窗内复用是
    安全的；窗口外（天气/股价会变）仍重新查。``within=0`` 等于关闭。
    """
    if within <= 0:
        return None
    q = _terms(query)
    if not q:
        return None
    now = time.time()
    best = None
    for e in _entries(sid):
        if e.get("kind") != "查":
            continue
        age = now - float(e.get("ts") or 0)
        if age < 0 or age > within:
            continue
        qt = _terms(e.get("task") or "")
        if len(q & qt) < 2:
            continue
        cov = len(q & qt) / max(1, len(q))
        if cov < min_score:
            continue
        if best is None or cov > best["score"]:
            best = dict(e, score=round(cov, 3), age=round(age, 1))
    return best


# ---------------------------------------------------------------- 存

def _norm(s: str) -> str:
    return "".join((s or "").split()).lower()


def _same(a: str, b: str) -> bool:
    """同一份答案的判定：空白无关的完全相同，或词面几乎重合。"""
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if len(na) < 12 or len(nb) < 12:
        return False
    ta, tb = _terms(na), _terms(nb)
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= 0.9


def remember(task: str, answer: str, *, source: str = "dsh",
             elapsed: float | None = None, sid: str = "") -> bool:
    """把查到的一段写回本轮知识库。重复的不再写（返回 False）。

    sid 是**发起委托那一刻**的场次：委托可能跨场次才回来，
    落盘写错场次会把上一场的答案带进下一场。
    """
    answer = (answer or "").strip()
    if not answer:
        return False
    from . import research
    try:
        known = research.rows(limit=50, sid=sid or current_id())
    except Exception:
        known = []
    for r in known:
        if _same(r.get("result") or "", answer):
            return False
    research.append(task, answer, elapsed=elapsed, source=source, sid=sid)
    return True
