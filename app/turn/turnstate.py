# -*- coding: utf-8 -*-
"""当前回合的状态：一个对象，代替 `rtc_loop` 里散落的 `nonlocal` 变量。

字段语义（名字即契约）：
  answering   是否已确认在回答（挡住重复扣扳机；不是闭麦）
  id          当前回合号（0 = 没有回合）；看门狗据此判断「这一轮还在不在」
  seq         回合号计数器（进程内单调）
  t0          扣扳机的时刻（量延迟、看门狗起算）
  first_audio 本轮第一次出声的时刻（0 = 还没出声）
  last_delta  最后一个文本增量的时刻（长句生成慢不算卡）
  awaiting    引擎在等 assist / 刚拿到结果正在写（静音是设计内的）

只放状态，不放行为：开轮/收轮的流程仍由 rtc_loop 决定。
"""

from __future__ import annotations


class TurnState:
    __slots__ = ("answering", "id", "seq", "t0", "first_audio",
                 "last_delta", "awaiting")

    def __init__(self) -> None:
        self.answering = False
        self.id = 0
        self.seq = 0
        self.t0 = 0.0
        self.first_audio = 0.0
        self.last_delta = 0.0
        self.awaiting = False

    def begin(self, now: float) -> int:
        """开一轮：新回合号，时钟归零。返回新 id。"""
        self.seq += 1
        self.id = self.seq
        self.answering = True
        self.awaiting = False
        self.first_audio = 0.0
        self.t0 = now
        return self.id

    def reset(self) -> None:
        """收轮/放弃：回到「没有回合」。"""
        self.answering = False
        self.id = 0
        self.t0 = 0.0
        self.first_audio = 0.0
        self.awaiting = False

    def rearm(self, now: float) -> None:
        """引擎从这一刻才开始写回答：重置出声/时钟，看门狗重新计时。"""
        self.t0 = now
        self.first_audio = 0.0
        self.awaiting = True
