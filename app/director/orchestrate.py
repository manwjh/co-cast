# -*- coding: utf-8 -*-
"""导演编排（准备阶段）。

导演只在两处出现：
  · 准备阶段：王哥每发一段，帮他把工作往前推（_director_reply）；
  · 暗线问答：RTC 决策时请求外部答复（show/director.answer，由 turn 调用）。
"""

from __future__ import annotations

import asyncio

from app.turn.core import KIND_DIRECTOR, _broadcast, log

_LOCK: asyncio.Lock | None = None


def _lock() -> asyncio.Lock:
    """串行化准备阶段的导演调用：并发 DSH 只会重复烧 token。"""
    global _LOCK
    if _LOCK is None:
        _LOCK = asyncio.Lock()
    return _LOCK


async def _director_reply() -> None:
    """准备阶段：把当前 prep 全量交给导演，结果写回 prep 并发给控制台。"""
    from show import prep as _pp
    async with _lock():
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
