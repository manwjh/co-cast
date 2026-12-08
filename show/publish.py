# -*- coding: utf-8 -*-
"""发布点：开播前最后一次结构化的快照 / 回退。

准备阶段允许脏；phase live 只编译一次。编译中途失败不能把半套文件
留给 /rtc，也不能把原始杂讯直接喂进去——先快照上一版，失败就恢复。
"""

from __future__ import annotations

import shutil

from .recorder import SESSIONS

FILES = ("brief.md", "outline.json", "claims.jsonl", "prepared.jsonl",
         "cards.json", "slides.json", "hotwords.json", "tradeoffs.json", "pack.json")


def _dirs(sid: str, sessions=None):
    d = (sessions or SESSIONS) / sid
    return d, d / "publish.prev"


def snapshot(sid: str, sessions=None) -> bool:
    """把当前发布包复制到 publish.prev；没有文件也建空目录。"""
    d, prev = _dirs(sid, sessions)
    try:
        if prev.exists():
            shutil.rmtree(prev)
        prev.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            src = d / name
            if src.exists():
                shutil.copy2(src, prev / name)
        return True
    except OSError:
        return False


def restore(sid: str, sessions=None) -> bool:
    """编译失败：把 publish.prev 拷回发布目录。没有快照就什么都不做。"""
    d, prev = _dirs(sid, sessions)
    if not prev.exists():
        return False
    try:
        # 先清掉这次可能写了一半的新文件，再整体拷回上一版。
        for name in FILES:
            target = d / name
            if target.exists():
                target.unlink()
        for name in FILES:
            src = prev / name
            if src.exists():
                shutil.copy2(src, d / name)
        return True
    except OSError:
        return False
