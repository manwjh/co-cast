# -*- coding: utf-8 -*-
"""动作导演（DSH 子 agent）：由交互语音驱动数字人半拍的动作。

回合收尾后，把「王哥说的 + 半拍回的」交给 DSH 生成动作指令，再推给 SSE
`motion` 事件。全部 fire-and-forget：慢、可失败，绝不影响对话主流程。

依赖方向：app.turn.motion → show.director / app.bus / app.turn.core（基层）。
"""

from __future__ import annotations

import asyncio
import json
import time

from app.turn.core import KIND_ALERT, log
from app.turn.motion_tools import SEMANTICS

# 字段默认值：DSH 返回缺字段 / 非法 JSON 时的兜底。
_DEFAULT = {"mood": "neutral", "head": "neutral", "arms": 0.3,
            "smile": 0.2, "brows": 0.05, "reason": ""}

_MOODS = frozenset({"warm", "neutral", "serious", "excited", "curious", "empathetic"})
_HEADS = frozenset({"nod", "shake", "tilt", "neutral"})

# 防重入：DSH 单次调用秒级~几十秒，连续回合快速收尾不能并发烧 token。
# 同一时刻最多跑一个 motion；再来就静默丢弃（动作是尽力而为的增强，不排队）。
_RUNNING = False
_MIN_INTERVAL = 2.0          # 两次触发的最小间隔（秒）
_LAST_SPAWN = 0.0
_LAST_FEEDBACK: dict = {}


def _int(value, default=0) -> int:
    try:
        return int(value or default)
    except (TypeError, ValueError):
        return default


def record_feedback(payload: dict) -> None:
    """保存前端执行结果，供下一次 DSH 导演计划参考。"""
    global _LAST_FEEDBACK
    _LAST_FEEDBACK = {
        "session_id": str(payload.get("session_id") or ""),
        "turn_id": _int(payload.get("turn_id"), 0),
        "status": str(payload.get("status") or ""),
        "action": str(payload.get("action") or ""),
        "index": _int(payload.get("index"), 0),
        "position": payload.get("position") or {},
        "reason": str(payload.get("reason") or "")[:120],
        "ts": time.time(),
    }


def _num(obj: dict, key: str, default: float) -> float:
    try:
        v = float(obj.get(key, default))
    except Exception:
        return default
    return max(0.0, min(1.0, v))


def _seconds(value, default=1.0) -> float:
    try:
        v = float(value)
    except Exception:
        v = default
    return max(0.2, min(10.0, v))


def _parse_sequence(value) -> list[dict]:
    if not isinstance(value, list):
        return []
    positions = {"host", "human"}
    gazes = {"audience", "human", "content", "camera"}
    cameras = {"wide", "human", "ai", "content"}
    gestures = {"point", "wave", "open", "neutral"}
    actions = {"walk_to", "return_home", "face", "gaze", "gesture",
               "emotion", "semantic", "wait", "camera", "idle"}
    steps = []
    for item in value[:8]:
        if not isinstance(item, dict):
            continue
        action = str(item.get("action") or "")
        if action not in actions:
            continue
        step = {"action": action}
        target = str(item.get("target") or "")
        if action == "walk_to":
            if target not in positions:
                continue
            step["target"] = target
        elif action in ("face", "gaze"):
            if target not in gazes:
                continue
            step["target"] = target
        elif action == "camera":
            if target not in cameras:
                continue
            step["target"] = target
        if action == "gesture":
            name = str(item.get("name") or "open")
            step["name"] = name if name in gestures else "open"
            if target:
                step["target"] = target
        if action == "semantic":
            # 语义动作：名字不认识就整步丢掉（不猜），时长可选。
            semantic = str(item.get("semantic") or item.get("name") or "")
            if semantic not in SEMANTICS:
                continue
            step["semantic"] = semantic
            if item.get("duration") is not None:
                step["duration"] = _seconds(item.get("duration"), 2.0)
        if action in ("gaze", "gesture", "emotion", "wait"):
            step["duration"] = _seconds(item.get("duration"), 1.0)
        if action == "emotion":
            mood = str(item.get("mood") or "neutral")
            head = str(item.get("head") or "neutral")
            step.update({
                "mood": mood if mood in _MOODS else "neutral",
                "head": head if head in _HEADS else "neutral",
                "arms": _num(item, "arms", 0.3),
                "smile": _num(item, "smile", 0.2),
                "brows": _num(item, "brows", 0.05),
            })
        steps.append(step)
    return steps


def _parse(text: str) -> dict | None:
    """从 DSH 返回里抠出合法动作指令；失败返回 None（静默降级）。"""
    if not text:
        return None
    start = text.find("{")
    if start < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[start:])
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    mood = str(obj.get("mood") or "neutral")
    head = str(obj.get("head") or "neutral")
    if mood not in _MOODS:
        mood = "neutral"
    if head not in _HEADS:
        head = "neutral"
    cmd = {
        "mood": mood,
        "head": head,
        "arms": _num(obj, "arms", 0.3),
        "smile": _num(obj, "smile", 0.2),
        "brows": _num(obj, "brows", 0.05),
        "reason": str(obj.get("reason") or "")[:40],
    }
    sequence = _parse_sequence(obj.get("sequence"))
    if sequence:
        cmd["sequence"] = sequence
    # 顶层语义：导演只想让她「鞠个躬」时不必包一层序列。
    semantic = str(obj.get("semantic") or "")
    if semantic in SEMANTICS:
        cmd["semantic"] = semantic
    return cmd


async def _emit_motion(said: str, ai: str, session_id: str, turn_id: int) -> None:
    """跑一次动作导演，结果推给 SSE `motion`。失败只记日志，不抛。"""
    global _RUNNING
    if _RUNNING:
        return
    _RUNNING = True
    try:
        from show import director as _dir
        raw = await _dir.motion(said, ai, _LAST_FEEDBACK)
        cmd = _parse(raw)
        if not cmd:
            return
        cmd.update({"session_id": session_id, "turn_id": turn_id,
                    "issued_at": time.time()})
        from app.bus import publish
        await publish("motion", cmd)
    except Exception as e:
        log("动作导演失败：%s", e, kind=KIND_ALERT, warn=True)
    finally:
        _RUNNING = False


def spawn(said: str, ai: str, turn_id: int = 0) -> None:
    """回合收尾后 fire-and-forget 触发一次动作导演。"""
    global _LAST_SPAWN
    said = (said or "").strip()
    ai = (ai or "").strip()
    if not said and not ai:
        return
    now = time.monotonic()
    if now - _LAST_SPAWN < _MIN_INTERVAL:
        return
    _LAST_SPAWN = now
    try:
        from show.recorder import current_session
        session_id = str(current_session().get("id") or "")
    except Exception:
        session_id = ""
    if turn_id <= 0:
        turn_id = int(time.time() * 1000)
    try:
        asyncio.get_running_loop().create_task(_emit_motion(said, ai, session_id, turn_id))
    except Exception:
        pass
