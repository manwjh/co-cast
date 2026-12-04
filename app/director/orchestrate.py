# -*- coding: utf-8 -*-
"""导演编排（准备阶段）。

直播中的「带外递话 / 纠偏打断」已删除：导演不再在直播里主动 inject 或打断。
现在导演只在两处出现：
  · 准备阶段：王哥每发一段，帮他把工作往前推（_director_reply）；
  · 暗线问答：RTC 决策时主动请求外部答复（show/director.answer，由 turn 调用）。
"""

from __future__ import annotations

from app.turn.core import KIND_DIRECTOR, _broadcast, log


async def _director_reply() -> None:
    """准备阶段：把当前 prep 全量交给导演，结果写回 prep 并发给控制台。"""
    from show import prep as _pp
    try:
        rows = _pp.read()
        from show import director
        text = await director.reply(rows)
        if not text.strip():
            text = "（导演没给出内容）"
        _pp.append("导演", text, "text")
        log("导演已回：%d 字", len(text), kind=KIND_DIRECTOR)
        await _broadcast({"type": "prep", "count": len(_pp.read())})
    except Exception as e:
        log("导演失败：%s", e, kind=KIND_DIRECTOR, warn=True)
        try:
            _pp.append("导演", "（导演没回：%s）" % e, "text")
            await _broadcast({"type": "prep", "count": len(_pp.read())})
        except Exception:
            pass
