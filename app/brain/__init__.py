# -*- coding: utf-8 -*-
"""
主 agent（大脑）的端口与实现。

对齐 agentic_rtc/ports.py：应用层只 import 这里，不认识任何厂商。
实现链（优先级从高到低，和旧的三层一致）：

  dsh.py      DSH headless（deepseek-flash，自带搜索/抓取）—— 主
  rtc_plan.py RTC PLAN 模式（从 agentic_rtc.registry 拿地址/token）—— 兜底
  local.py    纯本地（材料/笔记/记忆/时间/画面）—— 最后一道

依赖方向单向：app.brain → (voice, show)。不 import server / live / turn / http。

所有调用统一走 ask()：带 purpose（日志/账本分类），**不设预算**。
直播里最贵的是「查到一半被杀」，不是多等几十秒；要收口由调用方自己取消。
将来换成常驻 sidecar 时，这一层不用改。
"""

from __future__ import annotations

from . import dsh, local, rtc_plan


async def ask(prompt: str, *, purpose: str = "ask") -> str:
    """慢活统一入口：先 DSH，失败再 RTC PLAN。返回最终文本（失败返回空串）。"""
    if not (prompt or "").strip():
        return ""
    # ① DSH（主，自带搜索/抓取）。不设 deadline：查完为止。
    try:
        t = await dsh.ask(prompt, purpose=purpose)
        if (t or "").strip():
            return t.strip()
    except Exception:
        pass
    # ② RTC PLAN（兜底）。直播常开流活跃时 rtc_plan 会立刻拒绝，不会踢断直播。
    try:
        return await rtc_plan.plan(prompt)
    except Exception:
        return ""


async def run(prompt: str) -> str:
    """兼容旧调用点：不传 purpose 时按 ask 处理。"""
    return await ask(prompt, purpose="ask")


def stats() -> dict:
    """给 /__health 用：DSH 调用账本。"""
    return dsh.stats()


__all__ = ["ask", "run", "stats", "dsh", "local", "rtc_plan"]
