# -*- coding: utf-8 -*-
"""导演编排（准备阶段）。

导演只在两处出现：
  · 准备阶段：王哥每发一段，帮他把工作往前推（dispatch → _director_reply）；
  · 暗线问答：RTC 决策时请求外部答复（show/director.answer，由 turn 调用）。
"""

from __future__ import annotations

import asyncio
import time

from app.turn.core import KIND_ALERT, KIND_DIRECTOR, _broadcast, log
from show.logtext import preview

_LOCK: asyncio.Lock | None = None
_TASK: asyncio.Task | None = None
_PENDING = False
DEBOUNCE = 0.6          # 连发合并窗口：等他这一串说完，再抓快照


def _lock() -> asyncio.Lock:
    """串行化准备阶段的导演调用：并发 DSH 只会重复烧 token。"""
    global _LOCK
    if _LOCK is None:
        _LOCK = asyncio.Lock()
    return _LOCK


def dispatch() -> asyncio.Task:
    """记一次准备阶段输入；忙就挂起，跑完再用最新快照补一次。

    准备阶段的消息多是「继续补材料」，不是「改主意」：杀掉在跑的 DSH，会把
    已经查到一半的新闻/资料一起丢掉（dsh.ask 收到取消会 kill 子进程）。
    所以这里不取消，只把「还有新输入」记成 pending：当前这次跑完，若期间
    又来材料，就带着最新快照再跑一次，中间连发的多条并成一次。
    """
    global _TASK, _PENDING
    _PENDING = True
    if _TASK is None or _TASK.done():
        _TASK = asyncio.create_task(_drain())
    return _TASK


async def _drain() -> None:
    """串行消费准备阶段输入：一次在跑，最多再补一次（总是最新快照）。"""
    global _PENDING
    await asyncio.sleep(DEBOUNCE)      # 连发的几条先合并，别让第一条刚起步就被追上
    while True:
        _PENDING = False
        await _director_reply()        # 每次开始前才读 prep，快照最新
        if not _PENDING:
            return
        await asyncio.sleep(DEBOUNCE)  # 等下一串停稳，再补一次


def resume_pending() -> bool:
    """服务重启后，若准备记录停在「王哥说了、导演没回」，自动续跑。

    重启会杀掉在跑的 DSH；不续跑的话，页面会一直停在「导演正在看」。
    """
    try:
        from app import state as _st
        if (_st.phase() or "prep") != "prep":
            return False
        from show import prep as _pp
        rows = _pp.read()
        if not rows or (rows[-1].get("who") or "") != "王哥":
            return False
        dispatch()
        log("准备记录有未回的交办，重启后自动续跑", kind=KIND_DIRECTOR)
        return True
    except Exception as e:
        log("续跑检查失败：%s", e, kind=KIND_ALERT, warn=True)
        return False


def _ask_brief(rows: list[dict]) -> str:
    """这一回是为什么响应的：王哥最后发的那段（附件/链接用名字）。"""
    for r in reversed(rows):
        if (r.get("who") or "") != "王哥":
            continue
        if r.get("kind") in ("file", "link"):
            return r.get("name") or ""
        return r.get("text") or ""
    return ""


async def _director_reply() -> None:
    """准备阶段：把当前 prep 全量交给导演，结果写回 prep 并发给控制台。"""
    from show import prep as _pp
    async with _lock():
        t0 = time.monotonic()
        rows = _pp.read()
        n_in = len(rows)          # 输入快照：append 之后 rows 就不是「输进去的」了
        why = preview(_ask_brief(rows), 30)
        where = ("针对「%s」 · " % why) if why else ""
        try:
            from show import director
            text = await director.reply(rows)
            dt = time.monotonic() - t0
            if not text.strip():
                # 这一次没拿到内容：不是「已回」，别让人以为导演说了话。
                text = "（导演没给出内容）"
                _pp.append("导演", text, "text")
                log("导演空答 · %s%.1fs · 输入 %d 条准备，已补占位",
                    where, dt, n_in, kind=KIND_DIRECTOR, warn=True)
            else:
                _pp.append("导演", text, "text")
                log("导演已回 · %s%.1fs · 输入 %d 条准备 · %d 字 → %s",
                    where, dt, n_in, len(text), preview(text),
                    kind=KIND_DIRECTOR)
            await _broadcast({"type": "prep", "count": len(_pp.read())})
        except Exception as e:
            log("导演失败 · %s%.1fs · 输入 %d 条准备：%s", where,
                time.monotonic() - t0, n_in, e,
                kind=KIND_DIRECTOR, warn=True)
            try:
                _pp.append("导演", "（导演没回：%s）" % e, "text")
                await _broadcast({"type": "prep", "count": len(_pp.read())})
            except Exception:
                pass
