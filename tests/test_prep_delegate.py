#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""准备阶段的委托自测：一条消息只问一次导演 / 新输入顶掉旧的。

  python3 tests/test_prep_delegate.py

不联网、不碰真 DSH：把 app.brain.ask 换成本地假实现，只看「问了几次、
问的是什么、有没有把整份准备记录重复灌进去」。
"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SANDBOX = tempfile.mkdtemp(prefix="prep-delegate-")
os.environ["LIVE_SESSIONS_DIR"] = os.path.join(SANDBOX, "sessions")
os.environ["LIVE_STATE_FILE"] = os.path.join(SANDBOX, "state.json")

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


FOUR = """## 我理解的主线
讲 AI 编程工具的选型与适用人群。

## 建议的段落
- 三类人各需要什么
- 两个真实案例

## 需要他补的
- 补一个身边团队的案例

## 可能被问到的
- 会不会取代程序员：讲清边界"""

ROWS = [
    {"who": "王哥", "text": "明天讲 AI 编程，重点是哪几类人适合用", "kind": "text"},
    {"who": "导演", "text": "## 我理解的主线\n……", "kind": "text"},
    {"who": "王哥", "text": "补一个 Copilot 的例子", "kind": "text"},
]


def test_reply_single_call():
    print("准备回复：一次委托")
    print("-" * 54)
    from show import director

    calls = []

    async def fake(prompt, *, purpose="ask", brief=None):
        calls.append({"prompt": prompt, "purpose": purpose, "brief": brief})
        return FOUR

    import app.brain
    saved = app.brain.ask
    app.brain.ask = fake
    try:
        out = asyncio.run(director.reply(ROWS))
    finally:
        app.brain.ask = saved

    case("只问一次导演", len(calls) == 1, "%d 次" % len(calls))
    case("purpose=prep", calls and calls[0]["purpose"] == "prep",
         repr(calls[0]["purpose"] if calls else None))
    # v0.34.32 起 brief 用王哥最后一条原话（观测台直接看到「这一轮在查什么」）。
    case("brief 用王哥最后一条原话",
         calls and calls[0]["brief"] == "补一个 Copilot 的例子",
         repr(calls[0]["brief"] if calls else None))
    p = calls[0]["prompt"] if calls else ""
    case("prompt 带四节标题要求",
         all(h in p for h in ("## 我理解的主线", "## 建议的段落",
                              "## 需要他补的", "## 可能被问到的")))
    case("prompt 带王哥最后一段", "补一个 Copilot 的例子" in p)
    case("整份记录只灌一次", p.count("王哥：") == 2, "%d 处" % p.count("王哥："))
    case("原样返回导演文本", out == FOUR)


def test_reply_empty():
    print("准备回复：没有记录就不空跑")
    print("-" * 54)
    from show import director

    calls = []

    async def fake(prompt, *, purpose="ask", brief=None):
        calls.append(purpose)
        return FOUR

    import app.brain
    saved = app.brain.ask
    app.brain.ask = fake
    try:
        out = asyncio.run(director.reply([]))
    finally:
        app.brain.ask = saved

    case("空记录不调模型", calls == [], repr(calls))
    case("空记录返回空串（由调用方补占位）", out == "")


def test_dispatch_coalesce():
    print("连发合并：不杀在跑的，跑完再补一次")
    print("-" * 54)
    from app.director import orchestrate as O

    state = {"calls": 0, "done": 0, "cancelled": 0}

    async def fake():
        state["calls"] += 1
        try:
            await asyncio.sleep(0.08)
            state["done"] += 1
        except asyncio.CancelledError:
            state["cancelled"] += 1
            raise

    saved_reply, saved_debounce = O._director_reply, O.DEBOUNCE
    O._director_reply = fake
    O.DEBOUNCE = 0.02
    try:
        async def run():
            first = O.dispatch()
            await asyncio.sleep(0.06)      # 第一次已在跑
            second = O.dispatch()          # 运行中又来一条材料
            await asyncio.sleep(0.05)
            mid = {
                "calls": state["calls"],
                "cancelled": state["cancelled"],
                "drain_alive": not first.done(),
                "same_task": first is second,
            }
            await asyncio.sleep(0.35)
            return mid

        mid = asyncio.run(run())
    finally:
        O._director_reply, O.DEBOUNCE = saved_reply, saved_debounce

    case("运行中不取消", mid["cancelled"] == 0 and mid["drain_alive"])
    case("第一次只跑一次", mid["calls"] == 1, "%d 次" % mid["calls"])
    case("还是同一个 worker 接着干", mid["same_task"])
    case("新输入触发补一次", state["calls"] == 2, "%d 次" % state["calls"])
    case("两次都跑完", state["done"] == 2, "%d 次" % state["done"])


def main():
    sessions = Path(os.environ["LIVE_SESSIONS_DIR"])
    sid = "0001"
    (sessions / sid).mkdir(parents=True, exist_ok=True)
    (sessions / ".current.json").write_text(json.dumps({
        "id": sid, "no": 1, "started": time.time(),
        "started_at": "2026-12-05T12:00:00", "title": "单测",
    }), "utf-8")

    test_reply_single_call()
    test_reply_empty()
    test_dispatch_coalesce()

    shutil.rmtree(SANDBOX, ignore_errors=True)
    print("-" * 54)
    print("%d 通过，%d 失败" % (len(OK), OK.count(False)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
