# -*- coding: utf-8 -*-
"""
主 agent = DSH 本体。

不装 Python SDK，直接用 Desktop 自带的 dsh CLI headless 模式：
跑一个任务、拿最终回答、退出。默认模型是官方 deepseek-flash。

这里是**唯一**的 DSH 入口：ask() 一次问答（可取消、可传截止、统一记账）。

环境：
  - DSH_NODE_EXECUTABLE / DSH_INSTALL_DIR 优先用环境变量，否则用 Desktop 默认路径
  - DSH_DIRECTOR_PROFILE 默认 headless
  - key 从 ~/.dsh-cocast.env 读（不打印、不进仓库）
  - DSH_HOME 固定在 .private/dsh-home，不碰用户的 ~/.dsh
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from pathlib import Path

from show.logtext import preview

HERE = Path(__file__).resolve().parent.parent.parent
HOME = HERE / ".private" / "dsh-home"
KEY_FILE = Path.home() / ".dsh-cocast.env"

NODE = os.environ.get("DSH_NODE_EXECUTABLE") or \
    "/Applications/DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness"
INSTALL = os.environ.get("DSH_INSTALL_DIR") or \
    "/Applications/DeepSeek Harness.app/Contents/Resources/app.asar/dsh/node_modules/@deepseek-ai/dsh"
# bin.js 在 app.asar 归档**内部**：Electron 运行时可透明读，Python stat 探不到。
# 安装检测只能看归档文件本身在不在，别 stat 归档里的路径（否则永远判 False）。
ASAR = Path(INSTALL).parents[3] if len(Path(INSTALL).parents) > 3 else Path(INSTALL)  # 层级不足时退回自身
PROFILE = os.environ.get("DSH_DIRECTOR_PROFILE") or "headless"

# 一次调用的账本。/__health 和观测台直接读它，别再靠 stdout 猜。
STATS = {"calls": 0, "ok": 0, "empty": 0, "timeouts": 0, "active": 0, "last_state": "idle",
         "cancelled": 0, "failed": 0, "last_ms": 0, "last_purpose": ""}

# 事件里带内容的长度上限：观测台要读原文，但 SSE 不能被一份长简报塞死。
# 超了截断加「…」；字数仍报全文长度（chars），不让人误以为就这么多。
BRIEF_MAX = 2000
TEXT_MAX = 4000


def _clip(s: str, n: int) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[:n] + "…"


def _label(brief: str | None) -> str:
    """日志里的「这次问的是什么」：委托内容 / 小节名，截断后接分隔符。

    没有 brief 就只留空，不拿 prompt 顶替 —— prompt 里往往有整份准备记录，
    灌进一行日志就没法读了。
    """
    b = preview(brief or "", 48)
    return (b + " · ") if b else ""


class DshError(RuntimeError):
    """起不来 / 退出码异常。"""


class DshTimeout(DshError, asyncio.TimeoutError):
    """超过预算：进程已经被杀掉。"""

def stats() -> dict:
    installed = bool(shutil.which(NODE)) and ASAR.is_file()
    return {**STATS, "runtime": "local", "profile": PROFILE, "model": "deepseek-flash",
            "installed": installed, "has_credentials": KEY_FILE.is_file(), "ready": installed and KEY_FILE.is_file()}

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

    失败绝不影响主流程：查资料比观测台重要。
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
              purpose: str = "ask", brief: str | None = None) -> str:
    """跑一次 DSH，返回最终文本。

    · **默认不设超时**：直播里最贵的是「查到一半被杀」，不是多等几十秒；
    · 调用方显式传 deadline 时会杀进程并抛 DshTimeout；
    · 调用方 cancel 时杀进程，不留下继续烧 token 的孤儿；
    · 成败都记一笔（STATS + agentic-rtc.log），观测台能回答「这次为什么慢」；
    · ``brief`` 是给观测台看的「委托内容」（原始问题，不是包好人设/上下文的
      prompt）。事件里原样带出；结论也在 ok 事件里带 text。不传就只报
      标签/耗时/字数 —— 准备阶段的长 prompt 不该灌进事件流。
    """
    if not (task or "").strip():
        return ""
    t0 = time.monotonic()
    STATS["calls"] += 1; STATS["active"] += 1
    STATS["last_purpose"] = purpose; STATS["last_state"] = "running"

    def _rec(status: str) -> None:
        """记一单账：purpose / 任务 / 毫秒 / 状态。失败绝不打断调用。"""
        try:
            from show import jobs as _jobs
            _jobs.record(purpose, brief or task,
                         (time.monotonic() - t0) * 1000, status)
        except Exception:
            pass
    # 开始就落一行：观测台「导演」栏在调用进行中也能看到，不用等 30–60s 后的完成行。
    _log("DSH[%s] %s 开始" % (purpose, _label(brief)))
    base = {"purpose": purpose}
    if brief:
        base["task"] = _clip(brief, BRIEF_MAX)
    await _pub({**base, "state": "start"})

    try:
        proc = await asyncio.create_subprocess_exec(
            *_cmd(task), env=_env(), cwd=str(HERE),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except Exception as e:
        STATS["active"] = max(0, STATS["active"] - 1); STATS["failed"] += 1; STATS["last_state"] = "failed"
        _rec("failed")
        _log("DSH[%s] %s起不来：%s" % (purpose, _label(brief), e), warn=True)
        await _pub({**base, "state": "failed", "msg": str(e)[:120]})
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
        STATS["active"] = max(0, STATS["active"] - 1); STATS["timeouts"] += 1
        STATS["last_ms"] = int(dt * 1000); STATS["last_state"] = "timeout"
        _rec("timeout")
        _log("DSH[%s] %s超时 %.1fs（预算 %.1fs），已杀掉"
             % (purpose, _label(brief), dt, deadline), warn=True)
        await _pub({**base, "state": "timeout", "ms": int(dt * 1000)})
        raise DshTimeout("DSH[%s] 超时 %.1fs" % (purpose, dt)) from None
    except asyncio.CancelledError:
        await _kill(proc)
        STATS["active"] = max(0, STATS["active"] - 1); STATS["cancelled"] += 1; STATS["last_state"] = "cancelled"
        _rec("cancelled")
        _log("DSH[%s] %s被取消，进程已杀" % (purpose, _label(brief)), warn=True)
        await _pub({**base, "state": "cancelled"})
        raise
    except Exception:
        STATS["active"] = max(0, STATS["active"] - 1); STATS["failed"] += 1; STATS["last_state"] = "failed"; _rec("failed"); raise

    dt = time.monotonic() - t0
    STATS["active"] = max(0, STATS["active"] - 1); STATS["last_ms"] = int(dt * 1000)
    out = (out_b or b"").decode("utf-8", "replace").strip()
    err = (err_b or b"").decode("utf-8", "replace").strip()

    if proc.returncode != 0 and not out:
        STATS["failed"] += 1; STATS["last_state"] = "failed"
        _rec("failed")
        _log("DSH[%s] %s退出码 %s：%s"
             % (purpose, _label(brief), proc.returncode, err[-200:]), warn=True)
        await _pub({**base, "state": "failed",
                    "msg": "退出码 %s" % proc.returncode})
        return ""

    text = _parse_json_events(out) or (out if not out.startswith("{") else "")
    if text:
        STATS["ok"] += 1; STATS["last_state"] = "ok"
        _rec("ok")
        _log("DSH[%s] %s%.1fs · %d字 → %s"
             % (purpose, _label(brief), dt, len(text), preview(text, 80)))
        await _pub({**base, "state": "ok", "ms": int(dt * 1000),
                    "chars": len(text), "text": _clip(text, TEXT_MAX)})
    else:
        STATS["empty"] += 1; STATS["last_state"] = "empty"
        _rec("empty")
        _log("DSH[%s] %s%.1fs · 空回答（退出码 %s）"
             % (purpose, _label(brief), dt, proc.returncode), warn=True)
        await _pub({**base, "state": "empty", "ms": int(dt * 1000)})
    return text.strip()
