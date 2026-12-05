# -*- coding: utf-8 -*-
"""
委托执行的本地兜底：RTC 说「我需要外部能力」时，这边真的去办。

只做**能秒回**的事：本场材料、上一场记忆、本场记录、时间、笔记。
实时信息（新闻/股价/天气…）由导演（DSH）在 handle_delegate 的第一层
原生接住；本地兜底只在导演也没答上时走到，对外网类诚实说「没有拿到」。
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


def handle(task: str, memory: str = "") -> str:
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

    # ①.6 本轮知识库：本场查回来过的结论，先于「查不了」说出口。
    # 走到这里说明导演这次没答上（超时/空），但这一场可能早就查过同一件事。
    try:
        from show import knowledge
        hit = knowledge.best(t)
        if hit:
            return ("本场 %s查到的（库里存着，可直接引用）：%s"
                    % (knowledge.ago(hit.get("ts")),
                       (hit.get("text") or "")[:1200]))
    except Exception:
        pass

    # ② 外网类：DSH 那一层已联网查过；走到这里说明没查到，诚实兜底。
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

    return "这个我本地没有能力，查不了。"
