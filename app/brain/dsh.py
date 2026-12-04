# -*- coding: utf-8 -*-
"""
主 agent = DSH 本体。

不另装 Python SDK，直接用 Desktop 自带的 dsh CLI 的 headless 模式：
跑一个任务、拿最终回答、退出。默认模型就是官方 deepseek-flash。

这里同时是**唯一**的 DSH 入口：
  · ask()   一次问答（可取消、有截止、统一记账）——上层只认这个

CLI 传输是「冷启动」的一种；将来换成常驻 sidecar 时，只替换 ask() 的实现，
调用方（app/brain/__init__.py）和契约（deadline / purpose / stats）都不用动。

环境：
  - DSH_NODE_EXECUTABLE / DSH_INSTALL_DIR 优先用环境变量，否则用 Desktop 默认路径
  - DSH_DIRECTOR_PROFILE 默认 headless（换成 sdk/sidecar 时在这里改）
  - key 从 ~/.dsh-cocast.env 读（不打印、不进仓库）
  - DSH_HOME 固定在 .private/dsh-home，不碰用户的 ~/.dsh
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent.parent
HOME = HERE / ".private" / "dsh-home"
KEY_FILE = Path.home() / ".dsh-cocast.env"

NODE = os.environ.get("DSH_NODE_EXECUTABLE") or \
    "/Applications/DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness"
INSTALL = os.environ.get("DSH_INSTALL_DIR") or \
    "/Applications/DeepSeek Harness.app/Contents/Resources/app.asar/dsh/node_modules/@deepseek-ai/dsh"
PROFILE = os.environ.get("DSH_DIRECTOR_PROFILE") or "headless"

# 一次调用的账本。/__health 和观测台直接读它，别再靠 stdout 猜。
STATS = {"calls": 0, "ok": 0, "empty": 0, "timeouts": 0,
         "cancelled": 0, "failed": 0, "last_ms": 0, "last_purpose": ""}


class DshError(RuntimeError):
    """起不来 / 退出码异常。"""


class DshTimeout(DshError, asyncio.TimeoutError):
    """超过预算：进程已经被杀掉。"""


def stats() -> dict:
    return dict(STATS)


def _env() -> dict:
    env = dict(os.environ)
    env["ELECTRON_RUN_AS_NODE"] = "1"
    env["DSH_HOME"] = str(HOME)
    try:
        for line in KEY_FILE.read_text("utf-8").splitlines():
            line = line.strip()
            if line.startswith("export "):
                line = line[7:]
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    except Exception:
        pass
    return env


def _cmd(task: str) -> list[str]:
    """命令行。测试会替换它来模拟超时/输出，不要内联到 ask() 里。"""
    return [NODE, str(Path(INSTALL) / "lib" / "bin.js"),
            "--profile", PROFILE, "--json", task]


def _parse_json_events(out: str) -> str:
    """--json 输出：取最后一条带文本的事件。"""
    text = ""
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        if not isinstance(ev, dict):
            continue
        for k in ("final_response", "finalResponse", "text", "content", "message"):
            v = ev.get(k)
            if isinstance(v, str) and v.strip():
                text = v.strip()
    return text


def _log(msg: str, warn: bool = False) -> None:
    """写进 agentic-rtc.log（观测台能看见），不 import turn，避免反向依赖。"""
    try:
        from show.logging_setup import get
        lg = get("agentic-rtc")
        (lg.warning if warn else lg.info)(msg, extra={"kind": "导"})
    except Exception:
        pass


async def _pub(ev: dict) -> None:
    """导演活动推给 SSE `director` 事件（观测台实时看，不用等日志轮询）。

    观测台现在是「整个系统运行状态」的看板，导演/委托这条第二脑链
    必须有实时事件，不能只有 STATS 账本 + 日志。失败绝不影响主流程：
    查资料比观测台重要。
    """
    try:
        from app.bus import publish
        await publish("director", ev)
    except Exception:
        pass


async def _kill(proc) -> None:
    try:
        if proc.returncode is None:
            proc.kill()
    except Exception:
        pass
    try:
        await asyncio.wait_for(proc.wait(), 2.0)
    except Exception:
        pass


async def ask(task: str, *, deadline: float | None = None,
              purpose: str = "ask") -> str:
    """跑一次 DSH，返回最终文本。

    · **默认不设超时**：直播里最贵的是「查到一半被杀」，不是多等几十秒。
      真要收口，由调用方显式传 deadline（会杀进程并抛 DshTimeout）；
    · 调用方 cancel 时杀进程，不留下继续烧 token 的孤儿；
    · 成败都记一笔（STATS + 一条 agentic-rtc.log），观测台能回答「这次为什么慢」。
    """
    if not (task or "").strip():
        return ""
    t0 = time.monotonic()
    STATS["calls"] += 1
    STATS["last_purpose"] = purpose
    await _pub({"purpose": purpose, "state": "start"})

    try:
        proc = await asyncio.create_subprocess_exec(
            *_cmd(task), env=_env(), cwd=str(HERE),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except Exception as e:
        STATS["failed"] += 1
        _log("DSH[%s] 起不来：%s" % (purpose, e), warn=True)
        await _pub({"purpose": purpose, "state": "failed", "msg": str(e)[:120]})
        raise DshError("DSH 起不来：%s" % e) from e

    try:
        if deadline is None:
            out_b, err_b = await proc.communicate()
        else:
            out_b, err_b = await asyncio.wait_for(
                proc.communicate(), max(0.5, float(deadline)))
    except asyncio.TimeoutError:
        await _kill(proc)
        dt = time.monotonic() - t0
        STATS["timeouts"] += 1
        STATS["last_ms"] = int(dt * 1000)
        _log("DSH[%s] 超时 %.1fs（预算 %.1fs），已杀掉" % (purpose, dt, deadline),
             warn=True)
        await _pub({"purpose": purpose, "state": "timeout",
                    "ms": int(dt * 1000)})
        raise DshTimeout("DSH[%s] 超时 %.1fs" % (purpose, dt)) from None
    except asyncio.CancelledError:
        await _kill(proc)
        STATS["cancelled"] += 1
        _log("DSH[%s] 被取消，进程已杀" % purpose, warn=True)
        await _pub({"purpose": purpose, "state": "cancelled"})
        raise

    dt = time.monotonic() - t0
    STATS["last_ms"] = int(dt * 1000)
    out = (out_b or b"").decode("utf-8", "replace").strip()
    err = (err_b or b"").decode("utf-8", "replace").strip()

    if proc.returncode != 0 and not out:
        STATS["failed"] += 1
        _log("DSH[%s] 退出码 %s：%s" % (purpose, proc.returncode, err[-200:]), warn=True)
        await _pub({"purpose": purpose, "state": "failed",
                    "msg": "退出码 %s" % proc.returncode})
        return ""

    text = _parse_json_events(out) or (out if not out.startswith("{") else "")
    if text:
        STATS["ok"] += 1
        _log("DSH[%s] %.1fs %d字" % (purpose, dt, len(text)))
        await _pub({"purpose": purpose, "state": "ok",
                    "ms": int(dt * 1000), "chars": len(text)})
    else:
        STATS["empty"] += 1
        _log("DSH[%s] %.1fs 空回答（退出码 %s）" % (purpose, dt, proc.returncode),
             warn=True)
        await _pub({"purpose": purpose, "state": "empty",
                    "ms": int(dt * 1000)})
    return text.strip()
