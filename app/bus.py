# -*- coding: utf-8 -*-
"""
推送总线：把状态/事件推给所有 SSE 订阅者。

从 server.py 抽出。之前 audio_server 的 `_broadcast` 要反向
`from server import _publish`——现在独立成模块，两端都正向依赖它，
反向 import 清零。

只持有「订阅者队列」这一个运行时资源，不碰状态、不碰引擎、不碰磁盘。
"""

from __future__ import annotations

import asyncio

# SSE 订阅者：每个活跃的 /__events 连接对应一个队列。
SUBSCRIBERS: list[asyncio.Queue] = []


async def publish(ev: str, payload: dict) -> None:
    """把 (event, payload) 推给所有订阅者。落后的丢一帧，别阻塞。"""
    dead = []
    for q in list(SUBSCRIBERS):
        try:
            q.put_nowait((ev, payload))
        except asyncio.QueueFull:
            try:
                q.get_nowait()                  # 落后的丢一帧，别阻塞
                q.put_nowait((ev, payload))
            except Exception:
                dead.append(q)
        except Exception:
            dead.append(q)
    for q in dead:
        try:
            SUBSCRIBERS.remove(q)
        except Exception:
            pass
