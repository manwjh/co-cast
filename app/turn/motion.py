# -*- coding: utf-8 -*-
"""动作导演（DSH 子 agent）：由交互语音驱动数字人半拍的动作。

回合收尾后，把「王哥说的 + 半拍回的」交给 DSH 生成动作指令，再推给 SSE
`motion` 事件。全部 fire-and-forget：慢、可失败，绝不影响对话主流程。

依赖方向：app.turn.motion → show.director / app.bus / app.turn.core（基层）。
"""

from __future__ import annotations

from app.runtime import spawn as _runtime_spawn

import json
import re
import time

from app.turn.core import KIND_ALERT, log
from app.turn.capabilities import ARC_S_LIMIT, CUE_LIMITS
from app.turn.motion_tools import POSTURES

_MOODS = frozenset({"warm", "neutral", "serious", "excited", "curious", "empathetic"})
_HEADS = frozenset({"nod", "shake", "tilt", "neutral"})

# 防重入：DSH 单次调用秒级~几十秒，连续回合快速收尾不能并发烧 token。
# 同一时刻最多跑一个 motion；再来就静默丢弃（动作是尽力而为的增强，不排队）。
_RUNNING = False
_MIN_INTERVAL = 2.0          # 两次触发的最小间隔（秒）
_LAST_SPAWN = 0.0
_LAST_FEEDBACK: dict = {}
# 最近一次「下发」的指令（不是终态）。前端只在终态回报，所以光看 feedback
# 分不清「还在跑」和「被后来的指令覆盖了」——pending 补的就是这个缺口。
_LAST_ISSUE: dict = {}
_TERMINAL = frozenset({"done", "stopped", "failed", "rejected"})


def _int(value, default=0) -> int:
    try:
        return int(value or default)
    except (TypeError, ValueError):
        return default


def status_snapshot() -> dict:
    """外部 agent / 排练读取执行状态。只读，不触发任何动作。

    feedback：最近一次终态（前端 done/stopped/failed 或门禁 rejected）。
    pending：本进程最近一次下发的指令 + age_s + settled。settled=False 表示
    这条还没回报终态 —— 可能还在跑，也可能已被后来的指令覆盖（覆盖时旧序列
    的终态永远不会到达）。没有 pending 说明本进程还没下发过动作。
    """
    return {"running": _RUNNING, "feedback": dict(_LAST_FEEDBACK),
            "pending": _issue_snapshot()}


def record_issue(turn_id: int, steps: int = 0, source: str = "") -> None:
    """登记一次「已下发」，供 avatar_status 判断上一条做完没有。"""
    global _LAST_ISSUE
    _LAST_ISSUE = {
        "turn_id": _int(turn_id, 0),
        "steps": _int(steps, 0),
        "source": str(source or ""),
        "ts": time.time(),
    }


def _issue_snapshot() -> dict:
    if not _LAST_ISSUE:
        return {}
    settled = (_LAST_FEEDBACK.get("turn_id") == _LAST_ISSUE["turn_id"]
               and _LAST_FEEDBACK.get("status") in _TERMINAL)
    return {**_LAST_ISSUE, "age_s": round(time.time() - _LAST_ISSUE["ts"], 1),
            "settled": settled}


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


def _speed(value) -> float | None:
    """可选的走路速度；非法就当作没给。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return max(0.6, min(2.0, v))


def _cue_emotion(spec: dict) -> dict:
    """把 cue 的 emotion / act.emotion 清洗成执行器使用的表情字段。"""
    mood = str(spec.get("mood") or "neutral")
    head = str(spec.get("head") or "neutral")
    return {
        "mood": mood if mood in _MOODS else "neutral",
        "head": head if head in _HEADS else "neutral",
        "arms": _num(spec, "arms", 0.3),
        "smile": _num(spec, "smile", 0.2),
        "brows": _num(spec, "brows", 0.05),
    }


def normalize_cue(value) -> tuple[list[dict], bool]:
    """把作者语言 cue 翻成前端执行器的 action 列表。

    返回 (sequence, stop)。这是唯一的翻译点：DSH prompt、MCP avatar_cue、
    /__motion 都走这里，前端不需要认识 cue 的嵌套结构。
    """
    if not isinstance(value, list):
        return [], False
    steps: list[dict] = []
    for item in value[:CUE_LIMITS["max_steps"]]:
        if not isinstance(item, dict):
            continue
        if "stop" in item:
            return steps, True
        if "wait" in item:
            spec = item.get("wait") if isinstance(item.get("wait"), dict) else {}
            steps.append({"action": "wait", "duration": _seconds(spec.get("seconds", 1), 1)})
            continue
        if "go" in item:
            spec = item.get("go") if isinstance(item.get("go"), dict) else {}
            to = spec.get("to")
            walk: dict | None = None
            if to == "center":
                walk = {"action": "walk_center"}
            elif isinstance(to, dict) and "arc" in to:
                try:
                    amount = max(-ARC_S_LIMIT, min(ARC_S_LIMIT, float(to["arc"])))
                except (TypeError, ValueError):
                    continue
                walk = {"action": "arc_walk", "mode": "absolute", "s": amount}
            elif isinstance(to, dict) and "along" in to:
                try:
                    amount = float(to["along"])
                except (TypeError, ValueError):
                    continue
                amount = max(-CUE_LIMITS["max_move_m"], min(CUE_LIMITS["max_move_m"], amount))
                walk = {"action": "arc_walk", "mode": "along", "delta": amount}
            elif isinstance(to, dict) and to.get("focus"):
                focus = str(to["focus"])
                if not re.match(r"^[A-Za-z0-9._-]{1,64}$", focus):
                    continue
                walk = {"action": "walk_focus", "focus": focus}
            if not walk:
                continue
            speed = _speed(spec.get("speed"))
            if speed is not None:
                walk["speed"] = speed
            # 机位先切，走起来才跟得上；朝向等到位后再转。
            camera = spec.get("camera")
            if camera in ("wide", "ai", "orbit"):
                steps.append({"action": "camera", "target": camera})
            steps.append(walk)
            face = spec.get("face")
            if face is None:
                # 默认：走到位置后转身面向观众，不背对镜头站住。
                steps.append({"action": "face", "target": "audience"})
            elif isinstance(face, dict) and face.get("object"):
                object_id = str(face["object"])
                if re.match(r"^[A-Za-z0-9._-]{1,64}$", object_id):
                    steps.append({"action": "face", "target": "object:" + object_id})
            elif face in ("audience", "camera"):
                steps.append({"action": "face", "target": face})
            # face == "keep"：保持行进朝向，不加 face 步
            continue
        if "act" in item:
            spec = item.get("act") if isinstance(item.get("act"), dict) else {}
            posture = str(spec.get("posture") or "")
            if posture in POSTURES:
                steps.append({"action": "semantic", "semantic": posture})
                continue
            gesture = str(spec.get("gesture") or "")
            if gesture in ("point", "wave", "open"):
                step = {"action": "gesture", "name": gesture}
                if spec.get("duration") is not None:
                    step["duration"] = _seconds(spec.get("duration"), 1)
                steps.append(step)
                continue
            emotion = spec.get("emotion") if isinstance(spec.get("emotion"), dict) else spec
            if any(k in emotion for k in ("mood", "head", "arms", "smile", "brows")):
                step = {"action": "emotion", **_cue_emotion(emotion)}
                if spec.get("duration") is not None:
                    step["duration"] = _seconds(spec.get("duration"), 1)
                steps.append(step)
            continue
    return steps, False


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
    # DSH 只回一个信封：emotion 对象 + cue 列表。
    emotion_src = obj.get("emotion") if isinstance(obj.get("emotion"), dict) else obj
    mood = str(emotion_src.get("mood") or "neutral")
    head = str(emotion_src.get("head") or "neutral")
    if mood not in _MOODS:
        mood = "neutral"
    if head not in _HEADS:
        head = "neutral"
    cmd = {
        "mood": mood,
        "head": head,
        "arms": _num(emotion_src, "arms", 0.3),
        "smile": _num(emotion_src, "smile", 0.2),
        "brows": _num(emotion_src, "brows", 0.05),
        "reason": str(obj.get("reason") or "")[:40],
    }
    if isinstance(obj.get("cue"), list):
        sequence, stop = normalize_cue(obj.get("cue"))
        if stop:
            cmd["stop"] = True
        if sequence:
            cmd["sequence"] = sequence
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
        # 只有带序列的指令才会回报终态；纯情绪调整没有"做完"这回事，
        # 登记进去只会留下一条永远 settled=false 的陈旧 pending。
        if cmd.get("sequence"):
            record_issue(turn_id, len(cmd["sequence"]), "sse")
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
        _runtime_spawn(_emit_motion(said, ai, session_id, turn_id))
    except Exception:
        pass
