# -*- coding: utf-8 -*-
"""日志正文的一行摘要。

观测台的「实时日志」一行一条：正文里的换行会把一条记录撑成好几行，
把后面的记录挤出视野；不截断则一条日志读不完。所以写日志时统一走
preview()：压掉换行/缩进，超长截断加「…」。

保留全文长度（调用方另行报 chars），这里只负责让人一眼看清
「这次问的是什么 / 回来的是什么」。
"""

from __future__ import annotations


def preview(text: str | None, n: int = 100) -> str:
    s = " ".join((text or "").split())
    return s if len(s) <= n else s[:n] + "…"
