#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DSH 调用客户端自测：预算 / 取消 / 兜底 / 账本。不联网、不碰真 DSH。

  python3 tests/test_director_client.py
"""

import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 日志/状态写到临时目录，别污染 .private
_TMP = tempfile.mkdtemp(prefix="live-dsh-")
os.environ.setdefault("LIVE_STATE_FILE", os.path.join(_TMP, "state.json"))

from app.brain import ask  # noqa: E402
from app.brain import dsh, rtc_plan  # noqa: E402

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


def test_ok():
    print("正常返回")
    print("-" * 54)
    saved = dsh._cmd
    dsh._cmd = lambda t: [sys.executable, "-c",
                          "print('{\"final_response\": \"ok-answer\"}')"]
    try:
        r = asyncio.run(dsh.ask("x", deadline=5, purpose="test"))
    finally:
        dsh._cmd = saved
    case("解析 final_response", r == "ok-answer", repr(r))


def test_timeout():
    print("超时")
    print("-" * 54)
    saved = dsh._cmd
    dsh._cmd = lambda t: [sys.executable, "-c", "import time; time.sleep(5)"]
    t0 = time.monotonic()
    try:
        try:
            asyncio.run(dsh.ask("x", deadline=0.4, purpose="test"))
        except dsh.DshTimeout:
            raised = True
        else:
            raised = False
    finally:
        dsh._cmd = saved
    dt = time.monotonic() - t0
    case("抛 DshTimeout", raised)
    case("按预算返回，不干等", dt < 2.0, "%.2fs" % dt)


async def _cancel_case():
    saved = dsh._cmd
    dsh._cmd = lambda t: [sys.executable, "-c", "import time; time.sleep(5)"]
    task = asyncio.create_task(dsh.ask("x", deadline=30, purpose="cancel"))
    await asyncio.sleep(0.2)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        return True
    finally:
        dsh._cmd = saved
    return False


def test_cancel():
    print("取消")
    print("-" * 54)
    case("调用方 cancel 会中断并杀进程", asyncio.run(_cancel_case()))


def test_fallback():
    print("降级")
    print("-" * 54)
    saved_ask, saved_plan = dsh.ask, rtc_plan.plan

    async def boom(*a, **k):
        raise dsh.DshTimeout("test")

    async def plan(prompt, **k):
        return "PLAN-ANSWER"

    dsh.ask = boom
    rtc_plan.plan = plan
    try:
        r = asyncio.run(ask("x", purpose="delegate"))
    finally:
        dsh.ask = saved_ask
        rtc_plan.plan = saved_plan
    case("DSH 失败落 RTC PLAN", r == "PLAN-ANSWER", repr(r))


def test_stats():
    print("账本")
    print("-" * 54)
    s = dsh.stats()
    case("记了调用数", s["calls"] >= 3, str(s))
    case("记了超时数", s["timeouts"] >= 1)
    case("记了最近耗时", s["last_ms"] > 0)


def main():
    test_ok()
    test_timeout()
    test_cancel()
    test_fallback()
    test_stats()
    print("-" * 54)
    print(f"{sum(OK)}/{len(OK)} 通过")
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
