# -*- coding: utf-8 -*-
"""数字人的状态与动作回执：MCP / 外部 agent 的观察面。

单独成文件的原因：`app/http/stage.py` 已经被门禁冻结在 1488 行，只许减不许长。
新端点应该开新模块，而不是继续往那个文件里堆。
"""

from __future__ import annotations

import asyncio
import time

from aiohttp import web

# 前端在模式变化时推上来：数字人现在在干什么。
AVATAR_STATE: dict = {}

_STATE_KEYS = ("ready", "loadError", "mode", "pose", "action", "walking", "busy", "revision")


async def post_avatar_state(request):
    """只记状态，不触发任何动作。"""
    global AVATAR_STATE
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        return web.json_response({"ok": False, "error": "请求体必须是对象"}, status=400)
    AVATAR_STATE = {key: data.get(key) for key in _STATE_KEYS}
    AVATAR_STATE["ts"] = time.time()
    return web.json_response({"ok": True})


async def get_motion_status(request):
    """最近一次执行终态 + 数字人现在在干什么。

    avatar 是实时快照；feedback 是上一次执行的终态。两个都有，调用方才能既判断
    "能不能下发"，又判断"上一条做完没有"。
    """
    from app.turn.motion import status_snapshot
    return web.json_response({"ok": True, **status_snapshot(), "avatar": dict(AVATAR_STATE)})


async def wait_rejection(turn_id: int, timeout: float = 0.8) -> str | None:
    """等一个"被门禁拒绝"的回执，返回原因；没等到返回 None。

    前端收到 SSE 后同步判断，被挡下会立刻 POST /__performance/ack。
    不等的话外部调用方会拿到假成功——动作没发生，却以为发生了。
    """
    from app.turn.motion import status_snapshot
    deadline = time.time() + timeout
    while time.time() < deadline:
        await asyncio.sleep(0.05)
        feedback = status_snapshot().get("feedback") or {}
        if feedback.get("turn_id") == turn_id and feedback.get("status") == "rejected":
            return str(feedback.get("reason") or "动作指令被挡下")
    return None


async def wait_terminal(turn_id: int, timeout: float) -> dict | None:
    """轮询到这一条指令的终态（done/stopped/failed/rejected）；超时返回 None。

    前端只在整段跑完后回报，所以这一个等待能替代调用方自己 sleep 猜时长。
    被后来的指令覆盖时旧序列不会回报终态，只能等到超时——这正是 pending
    的 settled=false 要表达的情况。
    """
    from app.turn.motion import status_snapshot
    deadline = time.time() + max(0.0, timeout)
    while time.time() < deadline:
        feedback = status_snapshot().get("feedback") or {}
        if feedback.get("turn_id") == turn_id and feedback.get("status") in (
                "done", "stopped", "failed", "rejected"):
            return feedback
        await asyncio.sleep(0.1)
    return None


async def complete_motion(cmd: dict, result: dict):
    """下发之后的收尾：登记 issued → 等门禁拒绝 → 可选等终态 → 回响应。

    从 app/http/stage.py 的 post_motion 里抽出来的原因：那个文件被门禁冻结在
    1488 行、只许减不许长，新逻辑应该长在 avatar_io 里。
    """
    from app.turn.motion import record_issue

    turn_id = int(cmd.get("turn_id") or 0)
    # 同上：没有序列就不登记 pending（stop 这类一次性指令没有"终态"可等）。
    if cmd.get("sequence"):
        record_issue(turn_id, len(cmd["sequence"]), str(cmd.get("source") or "mcp"))
    if (rejected := await wait_rejection(turn_id)):
        return web.json_response({"ok": False, "reason": "rejected",
                                  "error": rejected, "command": cmd}, status=409)
    payload: dict = {"ok": True, "turn_id": turn_id, "command": cmd}
    if result.get("notes"):
        payload["notes"] = result["notes"]
    seconds = result.get("wait")
    if seconds:
        feedback = await wait_terminal(turn_id, float(seconds))
        payload["settled"] = feedback is not None
        if feedback:
            payload["feedback"] = feedback
        else:
            payload["reason"] = "timeout"
            payload["waited_s"] = round(float(seconds), 1)
    return web.json_response(payload)
