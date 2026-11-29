# -*- coding: utf-8 -*-
"""
一场直播的**最小结构化约束**。

以前没有约束：`start` 不给标题就写成"未命名直播"，副标题、话题、分类
一律可以为空。于是历史列表里三场全是"标题未存"——不是丢了，是从来没存过。

约束只做两件事：
  1. 开播前必须知道"这是哪一场"（标题 + 副标题）
  2. 缺什么，说清楚缺什么
"""

from __future__ import annotations

# 有就写，没写不影响开播
OPTIONAL = ("topics", "category", "host", "partner")

# 没有就不许进直播阶段
REQUIRED = ("title", "subtitle")

PLACEHOLDER_TITLES = {"", "未命名直播", "未命名", "无标题"}


def problems(meta: dict | None) -> list[str]:
    """缺什么，一条一条列出来。空列表 = 合规。"""
    m = meta or {}
    bad = []

    t = (m.get("title") or "").strip()
    if t in PLACEHOLDER_TITLES:
        bad.append("缺标题：这一场叫什么")
    s = (m.get("subtitle") or "").strip()
    if not s:
        bad.append("缺副标题：一句话说明这期聊什么")

    # 话题有就该是干净的标签
    tps = m.get("topics") or []
    if tps and not isinstance(tps, list):
        bad.append("话题格式不对：应该是列表")
    if tps and len(tps) > 6:
        bad.append("话题太多：平台一般 3-5 个就够")

    if m.get("id") and not m.get("started_at"):
        bad.append("缺开始时间")
    return bad


def ok(meta: dict | None) -> bool:
    return not problems(meta)
