# -*- coding: utf-8 -*-
"""最近 N 秒的音频峰值环（观测台画波形用）。

为什么不留原始 PCM：5 秒 16k 单声道就是 160KB，而 5 秒在画布上只有 ~1200px
（≈4ms/像素）——真画出来本来就得按像素取 min/max。所以这里只留每 20ms
一帧的 (t, lo, hi)：一个 5s 窗口 250 对，SSE 每 100ms 带 5 对，约 200 字节。

两类调用方：
  上行 —— MicIngest 每收到一帧就丢进来
  下行 —— rtc_loop 每发出去一块就丢进来（块可能 40~200ms，内部按 20ms 切）

时间戳是 epoch 秒：观测台的 x 轴本来就是真实时间，直接对齐，不做
「距现在多少秒」的换算 —— 那层换算正是左边缘错位的来源，别再引一次。
"""

from __future__ import annotations

import time
from collections import deque

import numpy as np

HOP_MS = 20


class PeakRing:
    """(epoch 秒, min, max) 的定长环，按 20ms 粒度切。"""

    def __init__(self, seconds: float = 12.0, hop_ms: int = HOP_MS) -> None:
        self.hop_ms = hop_ms
        self._q: deque = deque(maxlen=max(1, int(seconds * 1000 / hop_ms)))

    def add_array(self, a, sr: int, t: float | None = None) -> None:
        """a = int16 numpy 数组（调用方通常已经解过，别重复 frombuffer）。"""
        if a is None or getattr(a, "size", 0) == 0 or sr <= 0:
            return
        now = time.time() if t is None else t
        step = max(1, int(sr * self.hop_ms / 1000))
        n = int(a.size)
        dur = n / float(sr)
        # 一块 100ms 的音频要摊到它自己的 5 个 20ms 段上，而不是 5 段全压在
        # "现在"：否则下行（块大小 40~200ms 不等）会向右挤成一坨。
        for i in range(0, n, step):
            seg = a[i:i + step]
            end = now - dur + (i + seg.size) / float(sr)
            self._q.append((end, int(seg.min()), int(seg.max())))

    def add_pcm(self, pcm: bytes, sr: int, t: float | None = None) -> None:
        if not pcm:
            return
        self.add_array(np.frombuffer(pcm, dtype=np.int16), sr, t=t)

    def since(self, t: float) -> list:
        """t 之后的新峰值 → [[epoch_ms, lo, hi], ...]（lo/hi 是 int16 原值）。

        比较走整数毫秒：`秒 → 毫秒 → 秒` 来回取整会让边界那个点时而多时而少，
        增量游标一旦错一格，波形就会重复一段或漏一段。
        """
        cut = int(round(t * 1000))
        out = []
        for p in self._q:
            ms = int(round(p[0] * 1000))
            if ms > cut:
                out.append([ms, p[1], p[2]])
        return out

    def latest(self) -> float:
        return self._q[-1][0] if self._q else 0.0

    def clear(self) -> None:
        self._q.clear()


class WaveCursor:
    """把 PeakRing 变成 SSE 增量：每次 take() 只给「上次之后」的新点。

    没有它每次都得重发整个窗口（250 对 ≈ 5KB/100ms）。游标同时兜住两种
    异常：首帧（从 0.2 秒前开始，别把 12 秒环一次倒出来）和断流超过
    stale 秒（页面切走再回来，同样只补最近 0.2 秒，不刷一屏假历史）。
    """

    def __init__(self, stale: float = 2.0, warmup: float = 0.2) -> None:
        self.stale = stale
        self.warmup = warmup
        self._t = 0.0

    def take(self, ring, now: float) -> list:
        if ring is None:
            return []
        if self._t <= 0 or self._t > now or now - self._t > self.stale:
            self._t = now - self.warmup
        pts = ring.since(self._t)
        if pts:
            self._t = pts[-1][0] / 1000.0
        return pts
