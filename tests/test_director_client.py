#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DSH 调用客户端自测：预算 / 取消 / 兜底 / 账本。不联网、不碰真 DSH。

  python3 tests/test_director_client.py
"""

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 日志/状态/任务账本都写到临时目录，别污染 .private 与真实场次
_ENV_KEYS = ("LIVE_STATE_FILE", "LIVE_SESSIONS_DIR")
_SAVED_ENV = {k: os.environ.get(k) for k in _ENV_KEYS}
_TMP = tempfile.mkdtemp(prefix="live-dsh-")
os.environ["LIVE_STATE_FILE"] = os.path.join(_TMP, "state.json")
os.environ["LIVE_SESSIONS_DIR"] = os.path.join(_TMP, "sessions")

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
    s = dsh.stats()
    case("完成后没有残留活动任务", s["active"] == 0 and s["last_state"] == "ok", str(s))
    case("账本带本地配置健康", s["runtime"] == "local" and s["profile"] == dsh.PROFILE
         and isinstance(s["installed"], bool) and isinstance(s["has_credentials"], bool), str(s))


def test_content():
    """观测台要能看到「问的是什么 / 查回来什么」，事件里就得带原文。"""
    print("事件带内容")
    print("-" * 54)
    evs = []
    saved_cmd, saved_pub = dsh._cmd, dsh._pub

    async def pub(ev):
        evs.append(dict(ev))

    dsh._cmd = lambda t: [sys.executable, "-c",
                          "print('{\"final_response\": \"答-事实\"}')"]
    dsh._pub = pub
    try:
        r = asyncio.run(dsh.ask("包好人设的长 prompt", purpose="delegate",
                                brief="查询OpenAI最新融资"))
    finally:
        dsh._cmd, dsh._pub = saved_cmd, saved_pub
    start = next((e for e in evs if e["state"] == "start"), {})
    okv = next((e for e in evs if e["state"] == "ok"), {})
    case("start 带委托内容", start.get("task") == "查询OpenAI最新融资", repr(start))
    case("ok 带回传内容", okv.get("text") == "答-事实", repr(okv))
    case("ok 仍报全文字数", okv.get("chars") == len("答-事实"), repr(okv.get("chars")))
    case("返回值不受影响", r == "答-事实", repr(r))

    # 不传 brief（准备阶段的长 prompt）就不往事件里灌原文。
    evs.clear()
    dsh._cmd = lambda t: [sys.executable, "-c",
                          "print('{\"final_response\": \"ok\"}')"]
    dsh._pub = pub
    try:
        asyncio.run(dsh.ask("很长的准备 prompt", purpose="prep"))
    finally:
        dsh._cmd, dsh._pub = saved_cmd, saved_pub
    case("没给 brief 就不带 task",
         all("task" not in e for e in evs), repr(evs))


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
    case("超时后活动任务归零", dsh.stats()["active"] == 0
         and dsh.stats()["last_state"] == "timeout")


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


def test_install_path():
    print("安装路径校验")
    print("-" * 54)
    env = dict(os.environ, DSH_INSTALL_DIR="/x")
    p = subprocess.run(
        [sys.executable, "-c", "from app.brain import dsh"],
        cwd=str(ROOT), env=env, text=True, capture_output=True)
    case("层级不足的安装路径不崩", p.returncode == 0, (p.stderr or "")[-80:])


def main():
    try:
        test_ok()
        test_content()
        test_timeout()
        test_cancel()
        test_fallback()
        test_stats()
        test_install_path()
        print("-" * 54)
        print(f"{sum(OK)}/{len(OK)} 通过")
        return 0 if all(OK) else 1
    finally:
        for key, value in _SAVED_ENV.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(_TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
