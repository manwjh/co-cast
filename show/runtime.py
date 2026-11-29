# -*- coding: utf-8 -*-
"""
运行时状态：**有主人才不会被误删**。

以前这些东西是散在 audio_server.py 里的模块级全局：

    ACT = {"ws": None, "sess": None, ...}
    SHOW = {"sid": None, "eng": None}
    ENGINE = ...

问题不在于"全局变量不好"，在于：
  · 测试没法重置（跑一次测试就污染一次）
  · 没人负责不变量（同 token 只能有一条会话，写在注释里）
  · 重构时容易连人带椅子一起删掉（今晚五次）

现在它们住在这里，有名字、有重置、有守卫。调用点不变：
    ACT 和 SHOW 仍然指向同一份数据，只是所有权变清楚了。
"""

from __future__ import annotations

import logging
import time

log = logging.getLogger("co-cast.runtime")


class Runtime:
    """一次进程运行期间的活状态。进程死了就没了，不是真源。"""

    def __init__(self) -> None:
        # 连接级：谁在台上、哪个会话、最后活动时间
        self.act: dict = {
            "leader": None,      # 台上那一页的 ws
            "ws": None,
            "sess": None,
            "emit": None,
            "last": time.monotonic(),
            "kicks": 0,
            "loop_task": None,
        }
        # 场次级：本场的引擎会话（同一 token 只许一条）
        self.show: dict = {"sid": None, "eng": None}
        self.engine = None       # 能力探测用的默认引擎
        self.locks: dict = {}

    # ---- 不变量：同一时间只允许一条直播会话 ----
    def install_engine(self, sid: str, eng) -> None:
        old = self.show.get("eng")
        if old is not None and old is not eng:
            log.warning("替换直播会话：旧会话还在就装了新的（sid=%s）", sid)
            try:
                old.close()
            except Exception:
                pass
        self.show["sid"] = sid
        self.show["eng"] = eng

    def drop_engine(self) -> None:
        eng = self.show.get("eng")
        self.show["eng"] = None
        if eng is not None:
            try:
                eng.close()
            except Exception:
                pass

    def engine_count(self) -> int:
        """活着的直播会话数（应当恒为 0 或 1）。测试用。"""
        return 1 if self.show.get("eng") is not None else 0

    def reset(self) -> None:
        """把进程内的活状态清空。测试用；**不碰磁盘**。"""
        self.drop_engine()
        self.act.update({
            "leader": None, "ws": None, "sess": None, "emit": None,
            "last": time.monotonic(), "kicks": 0, "loop_task": None,
        })
        self.show["sid"] = None


CTX = Runtime()
