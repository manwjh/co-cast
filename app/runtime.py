# -*- coding: utf-8 -*-
"""进程内活状态：有主人、可重置、带单会话守卫。

这里只放连接级瞬时态（leader / 当前会话 / 引擎实例），不是真源。
真源在磁盘（app.state）。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time

log = logging.getLogger("co-cast.runtime")


class Runtime:
    """一次进程运行期间的活状态。进程死了就没了。"""

    def __init__(self) -> None:
        # 连接级：谁在台上、哪个会话、最后活动时间
        self.act: dict = {
            "leader": None,      # 台上那一页的 ws
            "ws": None,
            "sess": None,
            "emit": None,
            "last": time.monotonic(),
            "loop_task": None,
        }
        # 场次级：本场的引擎会话（同一 token 只许一条）
        self.show: dict = {"sid": None, "eng": None}
        self.engine = None       # 能力探测用的默认引擎
        self.locks: dict = {}

    @staticmethod
    def _close_soon(eng) -> None:
        """尽力关闭引擎。

        VoiceEngine.close() 是协程，而 install/drop/reset 是同步 API：
        有运行中的事件循环就排一个任务，没有就明确放弃（不发未 await 警告）。
        """
        try:
            coro = eng.close()
        except Exception:
            return
        if not inspect.isawaitable(coro):
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            coro.close()
            return
        spawn(coro)

    # ---- 不变量：同一时间只允许一条直播会话 ----
    def install_engine(self, sid: str, eng) -> None:
        old = self.show.get("eng")
        if old is not None and old is not eng:
            log.warning("替换直播会话：旧会话还在就装了新的（sid=%s）", sid)
            self._close_soon(old)
        self.show["sid"] = sid
        self.show["eng"] = eng

    def drop_engine(self) -> None:
        eng = self.show.get("eng")
        self.show["eng"] = None
        if eng is not None:
            self._close_soon(eng)

    def engine_count(self) -> int:
        """活着的直播会话数（应当恒为 0 或 1）。测试用。"""
        return 1 if self.show.get("eng") is not None else 0

    def reset(self) -> None:
        """把进程内的活状态清空。测试用；**不碰磁盘**。"""
        self.drop_engine()
        self.act.update({
            "leader": None, "ws": None, "sess": None, "emit": None,
            "last": time.monotonic(), "loop_task": None,
        })
        self.show["sid"] = None


# 后台任务的强引用：asyncio 只对 task 持弱引用，不留引用可能在执行到一半被 GC。
# 完成即从集合里移除，不会无限增长。
_BG: set[asyncio.Task] = set()


def spawn(coro) -> asyncio.Task:
    """发起一个「发了就不管」的后台任务，并持强引用直到它结束。"""
    task = asyncio.get_running_loop().create_task(coro)
    _BG.add(task)
    task.add_done_callback(_BG.discard)
    return task


CTX = Runtime()
