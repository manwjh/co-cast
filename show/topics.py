# -*- coding: utf-8 -*-
"""
话题标签与分类。

平台靠话题分发，不靠标题。没有话题，直播进不了推荐流。
这里从本场材料里提几个候选，人工随时能覆盖。
"""

from __future__ import annotations

import re

# 分类判断用（顺序即优先级）
CATEGORY_HINTS = [
    (("股", "行情", "指数", "板块", "涨停", "成交"), "财经 · 闲聊"),
    (("芯片", "算力", "模型", "AI", "人工智能"), "科技 · 闲聊"),
    (("直播", "内容", "主持"), "生活 · 闲聊"),
]

BAD = {"我们", "今天", "明天", "这个", "那个", "什么", "可以", "因为", "所以",
       "没有", "就是", "一个", "两个", "自己", "时候", "问题", "东西",
       "上一场", "这一场", "这场", "那场", "直播", "王哥", "半拍",
       "周五", "数据", "资料", "大概", "大约", "进行", "开始", "准备"}


def _clean(t: str) -> bool:
    if not (2 <= len(t) <= 8):
        return False
    if t in BAD:
        return False
    if re.search(r"[0-9]", t):
        return False
    return bool(re.fullmatch(r"[\u4e00-\u9fa5A-Za-z]+", t))


def suggest(sid: str | None = None) -> tuple[list[str], str]:
    """返回 (话题列表, 分类)。拿不到就给安全默认。"""
    from .distill import prep_rows
    from .hotwords import load as hots
    from .memory import digest
    from .recorder import current_session

    sid = sid or current_session()["id"]
    if not sid:
        return [], "闲聊"
    text = ""
    try:
        text = "\n".join((r.get("text") or "") for r in prep_rows(sid))
    except Exception:
        pass
    if not text:
        try:
            text = digest(sid)
        except Exception:
            text = ""

    topics: list[str] = []
    for w in hots(sid):
        if _clean(w) and w not in topics:
            topics.append(w)
        if len(topics) >= 3:
            break

    if not topics:
        for w in re.findall(r"[\u4e00-\u9fa5]{2,6}", text or ""):
            if _clean(w) and w not in topics:
                topics.append(w)
            if len(topics) >= 3:
                break

    cat = "闲聊"
    for keys, name in CATEGORY_HINTS:
        if any(k in (text or "") for k in keys):
            cat = name
            break
    return topics[:3], cat
