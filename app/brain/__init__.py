# -*- coding: utf-8 -*-
"""
主 agent（大脑）的端口与实现。

对齐 voice/ports.py：应用层只 import 这里，不认识任何厂商。
实现链（优先级从高到低，和旧的三层一致）：

  dsh.py       DSH headless（deepseek-flash，自带搜索/抓取）—— 主
  rtc_plan.py  RTC PLAN 模式（从 voice.registry 拿地址/token）—— 兜底
  local.py     纯本地（材料/笔记/记忆/时间/画面）—— 最后一道

依赖方向单向：app.brain → (voice, show)。不 import server / live / turn / http。
"""

from __future__ import annotations

import asyncio

from . import dsh, local, rtc_plan


async def run(prompt: str) -> str:
    """慢活统一入口：先 DSH，失败再 RTC PLAN。返回最终文本（失败返回空串）。"""
    if not (prompt or "").strip():
        return ""
    # ① DSH（主，自带搜索/抓取）
    try:
        t = await asyncio.to_thread(dsh.run, prompt)
        if (t or "").strip():
            return t.strip()
    except Exception:
        pass
    # ② RTC PLAN（兜底）
    try:
        return await rtc_plan.plan(prompt)
    except Exception:
        return ""


__all__ = ["run", "dsh", "local", "rtc_plan"]
