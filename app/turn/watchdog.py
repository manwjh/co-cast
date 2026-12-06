# -*- coding: utf-8 -*-
"""回合看门狗：只决定「什么时候收尾」，不负责怎么收尾。

Phase 1 第二块：从 `rtc_loop` 拆出。计时与阈值判定是纯函数（可单测），
真正的中断动作（cancel / end_turn / emit）仍由调用方执行。
"""

from __future__ import annotations

# 看门狗轮询间隔（秒）。2s 是「死声最长多忍一轮」与 CPU 开销的平衡。
TICK_S = 2.0


def stall_reason(*, now: float, turn_t0: float, first_audio: float,
                 last_delta: float, last_audio: float, last_user_speech: float,
                 assist_pending: bool, awaiting_engine: bool,
                 turn_stall: float, turn_timeout: float) -> str | None:
    """这一轮是否卡住；卡住返回人话原因，否则 None。

    三条规则（顺序不能换）：
    1. 引擎在等 assist / 刚拿到结果正在写：静音是设计内的，不判卡；
    2. 还没出声：从「开轮」和「最后一个 delta」的较晚者起算，避免把长句
       生成慢误判成死回合；
    3. 已出声：从「最后一段音频」和「用户最后一次说话」的较晚者起算——
       v5 全双工下用户插话会让下行停住，那不是卡住。
    """
    if assist_pending or awaiting_engine:
        return None
    if first_audio == 0:
        since = max(turn_t0, last_delta)
        if now - since <= turn_timeout:
            return None
        return "没有出声"
    last = max(last_audio or first_audio, last_user_speech or 0.0)
    if now - last <= turn_stall:
        return None
    return "音频停了 %.1fs" % (now - last)
