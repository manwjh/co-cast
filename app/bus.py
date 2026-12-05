# -*- coding: utf-8 -*-
"""推送总线：把状态/事件推给所有 SSE 订阅者。

只持有「订阅者队列」这一个运行时资源，不碰状态、不碰引擎、不碰磁盘。
"""

from __future__ import annotations

import asyncio

# 每个活跃的 /__events 连接对应一个队列。
SUBSCRIBERS: list[asyncio.Queue] = []


async def publish(ev: str, payload: dict) -> None:
    """把 (event, payload) 推给所有订阅者。慢消费者丢帧，不阻塞生产者。"""
    dead = []
    for q in list(SUBSCRIBERS):
        try:
            q.put_nowait((ev, payload))
            continue
        except asyncio.QueueFull:
            pass
        except Exception:
            dead.append(q)
            continue
        # 队列满：丢掉最旧的一帧再试。仍放不进就放弃这一帧，
        # 但保留订阅者 —— 一次突发不该把 SSE 连接整个摘掉。
        try:
            q.get_nowait()
            q.put_nowait((ev, payload))
        except Exception:
            pass
    for q in dead:
        try:
            SUBSCRIBERS.remove(q)
        except Exception:
            pass
