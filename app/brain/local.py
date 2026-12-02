# -*- coding: utf-8 -*-
"""
委托执行的本地兜底：27B 说「我需要外部能力」，我们这边真的去办。

它的等待窗口是 60 秒（实测），所以这里只做**能秒回**的事：
本场材料、上一场记忆、本场记录、时间、画面。

实时信息（新闻/股价/天气…）由**导演（DSH）**在 handle_delegate 的第一层就
原生接住了 —— DSH 自带 DeepSeek 网页搜索/抓取工具。本地兜底只在导演也没答上
时走到，这里对外网类诚实说「没有拿到」，不编、也不假称查不到就完事。
"""

from __future__ import annotations

import time

OUTBOUND = ("天气", "新闻", "股价", "汇率", "最新", "搜一下", "搜索",
            "网上", "百度", "谷歌", "热搜", "比分", "航班")

MATERIAL_KEYS = ("盘面", "行情", "指数", "涨跌", "股市", "市场", "数据", "收盘")


def _prep_rows():
    from show.distill import prep_rows
    from show.recorder import current_session
    return prep_rows(current_session()["id"])


def handle(task: str, vision: dict | None = None, memory: str = "") -> str:
    """
    返回要回传给模型的一段话。

    顺序即优先级：先翻本场材料（有就直说，别让它在台上说「查不了」），
    再挡外网，最后才是记忆、记录、时间、画面。
    """
    t = (task or "").strip()
    if not t:
        return "任务描述是空的。"

    # ① 本场材料
    if any(k in t for k in MATERIAL_KEYS):
        try:
            mats = [r for r in _prep_rows()
                    if r.get("kind") == "work"
                    and ("【资料" in (r.get("text") or "") or "收盘" in (r.get("text") or ""))]
            if mats:
                return (mats[-1].get("text") or "")[:1500]
        except Exception:
            pass

    # ①.5 本场笔记（转录/静默时记的素材）
    if any(k in t for k in ("记了", "笔记", "记下", "刚才记")):
        try:
            from show.notes import rows
            rs = rows(20)
            if rs:
                return ("你记的笔记（素材，不是对话）：\n"
                        + "\n".join("- " + (r.get("text") or "")[:160] for r in rs))
            return "这一场还没记笔记。"
        except Exception as e:
            return "读笔记失败：%s" % e

    # ② 外网类：导演（DSH）那一层已原生联网查过了；走到这里说明没查到。
    #    诚实兜底，不编事实。
    if any(k in t for k in OUTBOUND):
        return "我这边没有拿到实时信息（联网检索没结果），不能凭印象编。"

    # ③ 上一场
    if any(k in t for k in ("上一场", "上次", "之前那场")):
        return memory or "上一场的记录我这边没有。"

    # ④ 本场记录
    if any(k in t for k in ("聊过", "说过", "聊了什么", "记录", "复盘", "这场")):
        try:
            from show.memory import digest
            from show.recorder import current_session
            d = digest(current_session()["id"])
            return d or "这一场到目前为止还没聊过什么。"
        except Exception as e:
            return "读记录失败：%s" % e

    # ⑤ 时间
    if any(k in t for k in ("几点", "时间", "日期", "星期")):
        return time.strftime("%Y-%m-%d %H:%M")

    # ⑥ 画面
    if any(k in t for k in ("画面", "看见", "镜头")):
        if vision:
            try:
                from vision import lines as _vlines
                return "\n".join(_vlines(vision))
            except Exception:
                return vision.get("desc", "现在没有画面。")
        return "现在没有画面。"

    return "这个我本地没有能力，查不了。"
