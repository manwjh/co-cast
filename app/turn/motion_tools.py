# -*- coding: utf-8 -*-
"""统一运动系统的 MCP 定义面：把舞台 cue 暴露成工具。

工具定义是数据（name / description / inputSchema），任何 MCP 客户端直接读；
call_tool 只做校验、返回要下发给前端的指令，不碰 IO —— 真正的下发在
app/http/stage.py 的 /__motion（进程内总线）与 mcp/motion_server.py（stdio 服务）。

只有三个工具：avatar_cue / avatar_status / avatar_stop。作者语言只有
go / act / wait / stop。

单位约定：`arc` / `along` 都是【米】，是沿墙走道的弧长，不是角度。
把度数传进来不会报错，只会被夹到端点，看起来像"指令没生效"——所以 schema 里
把单位、上限、钳位后果都写死，call_tool 再把钳位报进 notes。
"""

from __future__ import annotations

from app.turn.capabilities import ARC_S_LIMIT, CUE_LIMITS

POSTURES = ("bow", "salute")  # 作者语言只有原地姿态；走用 go、转身用 face
GESTURES = ("point", "wave", "open")
MOODS = ("warm", "neutral", "serious", "excited", "curious", "empathetic")
HEADS = ("nod", "shake", "tilt", "neutral")

MAX_STEPS = CUE_LIMITS["max_steps"]
MAX_MOVE_M = CUE_LIMITS["max_move_m"]
DEFAULT_WAIT_S = 20.0   # avatar_cue 的 wait: true 默认等多久
MAX_WAIT_S = 30.0       # 上限：再长就别让一次工具调用挂着


def _arc_doc() -> str:
    return (
        "走道弧长 s，单位【米】，不是角度。s=0 在正后方大屏正中，+s 向画面右侧；"
        "|s| 超过 %.2f 米会被夹到端点（原地不动）。" % ARC_S_LIMIT
    )


def _along_doc() -> str:
    return (
        "相对当前站位的弧长增量，单位【米】：正数向右、负数向左；"
        "±%d 米封顶。人已经在走道尽头时继续往外推不会移动。" % MAX_MOVE_M
    )


TOOLS = [
    {
        "name": "avatar_cue",
        "description": (
            "下发一段舞台 cue：go（center / arc(s) / along(米) / focus(id)）、"
            "act（鞠躬/行礼/手势/表情）、wait、stop。"
            "【受理即返回】：ok:true 只代表指令被接收，不代表动作跑完；"
            "要等终态就传 wait:true（或 wait: 秒数），否则用 avatar_status 轮询。"
            "顺序是 go 走位 → act 表演 → wait 留白；cue 最多 %d 步，第 %d 步起丢弃。"
            % (MAX_STEPS, MAX_STEPS + 1)
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "emotion": {
                    "type": "object",
                    "description": "这一段的底色情绪；cue 里的 act.emotion 可以中途改。",
                    "properties": {
                        "mood": {"type": "string", "enum": list(MOODS)},
                        "head": {"type": "string", "enum": list(HEADS)},
                        "arms": {"type": "number", "minimum": 0, "maximum": 1},
                        "smile": {"type": "number", "minimum": 0, "maximum": 1},
                        "brows": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                    "additionalProperties": False,
                },
                "wait": {
                    "description": (
                        "true = 等这一整段跑完再返回（默认 %.0f 秒上限）；"
                        "数字 = 自定义超时秒数（上限 %.0f）。不传 = 立刻返回。"
                        % (DEFAULT_WAIT_S, MAX_WAIT_S)
                    ),
                    "oneOf": [{"type": "boolean"}, {"type": "number"}],
                },
                "cue": {
                    "type": "array",
                    "description": "按顺序执行的步骤，最多 %d 步。" % MAX_STEPS,
                    "maxItems": MAX_STEPS,
                    "items": {
                        "type": "object",
                        "properties": {
                            "go": {
                                "type": "object",
                                "properties": {
                                    "to": {
                                        "description": "走位目标：center 回主持位；arc/along 沿墙走道；focus 指定物件。",
                                        "oneOf": [
                                            {"type": "string", "enum": ["center"]},
                                            {
                                                "type": "object",
                                                "description": _arc_doc(),
                                                "properties": {
                                                    "arc": {
                                                        "type": "number",
                                                        "minimum": -ARC_S_LIMIT,
                                                        "maximum": ARC_S_LIMIT,
                                                        "description": _arc_doc(),
                                                    }
                                                },
                                                "required": ["arc"],
                                                "additionalProperties": False,
                                            },
                                            {
                                                "type": "object",
                                                "description": _along_doc(),
                                                "properties": {
                                                    "along": {
                                                        "type": "number",
                                                        "minimum": -MAX_MOVE_M,
                                                        "maximum": MAX_MOVE_M,
                                                        "description": _along_doc(),
                                                    }
                                                },
                                                "required": ["along"],
                                                "additionalProperties": False,
                                            },
                                            {
                                                "type": "object",
                                                "properties": {
                                                    "focus": {
                                                        "type": "string",
                                                        "pattern": "^[A-Za-z0-9._-]{1,64}$",
                                                        "description": "走位目标 id（道具/点位）。",
                                                    }
                                                },
                                                "required": ["focus"],
                                                "additionalProperties": False,
                                            },
                                        ],
                                    },
                                    "face": {
                                        "description": (
                                            "\"audience\" / \"camera\" 走到位后转身；"
                                            "{\"object\": id} 转向物件；\"keep\" 保持行进朝向。"
                                            "不传默认转身面向观众。"
                                        )
                                    },
                                    "camera": {
                                        "type": "string",
                                        "enum": ["wide", "ai", "orbit", "keep"],
                                        "description": "走之前先切机位；沿墙走用 orbit 跟人。",
                                    },
                                    "speed": {
                                        "type": "number",
                                        "minimum": 0.6,
                                        "maximum": 2,
                                        "description": "走路速度，单位米/秒；默认 1.0。",
                                    },
                                },
                            },
                            "act": {
                                "type": "object",
                                "properties": {
                                    "posture": {
                                        "type": "string",
                                        "enum": list(POSTURES),
                                        "description": "原地姿态，固定节奏：duration 对它无效。",
                                    },
                                    "gesture": {"type": "string", "enum": list(GESTURES)},
                                    "emotion": {
                                        "type": "object",
                                        "description": "这一步临时改情绪，字段同顶层 emotion。",
                                    },
                                    "duration": {
                                        "type": "number",
                                        "minimum": 0.2,
                                        "maximum": CUE_LIMITS["max_wait_s"],
                                        "description": (
                                            "该步时长（秒，0.2–%d）。只对 gesture / emotion 生效；"
                                            "posture 是固定节奏，传了会被忽略（会写进 notes）。"
                                            % CUE_LIMITS["max_wait_s"]
                                        ),
                                    },
                                },
                            },
                            "wait": {
                                "type": "object",
                                "properties": {
                                    "seconds": {
                                        "type": "number",
                                        "minimum": 0.2,
                                        "maximum": CUE_LIMITS["max_wait_s"],
                                        "description": "停留节拍，0.2–%d 秒。" % CUE_LIMITS["max_wait_s"],
                                    }
                                },
                                "additionalProperties": False,
                            },
                            "stop": {
                                "type": "object",
                                "description": "急停：它之前的步骤照跑，之后的步骤丢弃。",
                            },
                        },
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["cue"],
            "additionalProperties": False,
        },
    },
    {
        "name": "avatar_status",
        "description": (
            "读执行状态：feedback 是最近一次「终态」（done/stopped/failed/rejected），"
            "pending 是本进程最近一次「下发」的指令及其 age_s / settled —— "
            "settled=false 说明这条还没回报终态（在跑、或已被后来的指令覆盖）。"
            "注意 running 只表示 DSH 导演在跑，不代表数字人正在执行；"
            "看执行进度一律用 pending.settled。"
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "avatar_stop",
        "description": "停掉正在跑的表演序列，并交还语义层的控制权。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


def list_tools() -> list[dict]:
    """MCP tools/list 的结果（深拷贝一份，调用方改了也污染不到定义）。"""
    import copy
    return copy.deepcopy(TOOLS)


def wait_seconds(value) -> float | None:
    """avatar_cue 的 wait 参数 → 等待秒数；不传 / false / 0 → None（不等待）。

    true = 默认 20 秒；数字 = 自定义但夹在 (0, 30]；非法值按默认处理。
    """
    if value is None or value is False:
        return None
    if value is True:
        return DEFAULT_WAIT_S
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return DEFAULT_WAIT_S
    if seconds <= 0:
        return None
    return min(MAX_WAIT_S, seconds)


def _cue_notes(cue) -> list[str]:
    """把「指令会被静默改写」的地方说清楚：钳位、丢步、被忽略的 duration。

    钳位本身没问题（防止把人走到画面外），但必须回报，否则调用方会以为
    自己传的值生效了 —— 传 90 度当成 90 米被夹到 25.98 米就是踩过的坑。
    """
    if not isinstance(cue, list):
        return []
    notes: list[str] = []
    if len(cue) > MAX_STEPS:
        notes.append("cue 共 %d 步，超出上限 %d 步，第 %d 步起丢弃"
                     % (len(cue), MAX_STEPS, MAX_STEPS + 1))
    for index, item in enumerate(cue[:MAX_STEPS], 1):
        if not isinstance(item, dict):
            notes.append("第 %d 步不是对象，已跳过" % index)
            continue
        go = item.get("go")
        if isinstance(go, dict):
            to = go.get("to")
            if isinstance(to, dict) and "arc" in to:
                try:
                    want = float(to["arc"])
                except (TypeError, ValueError):
                    notes.append("第 %d 步 arc 不是数字，已跳过" % index)
                else:
                    if abs(want) > ARC_S_LIMIT:
                        notes.append("第 %d 步 arc=%.2f 米超出走道 ±%.2f 米，已夹到端点"
                                     % (index, want, ARC_S_LIMIT))
            elif isinstance(to, dict) and "along" in to:
                try:
                    want = float(to["along"])
                except (TypeError, ValueError):
                    notes.append("第 %d 步 along 不是数字，已跳过" % index)
                else:
                    if abs(want) > MAX_MOVE_M:  # 方向不能丢：-99 夹到 -10，不是 +10
                        notes.append("第 %d 步 along=%.2f 米超出 ±%d 米，已夹到 %d 米"
                                     % (index, want, MAX_MOVE_M,
                                        MAX_MOVE_M if want > 0 else -MAX_MOVE_M))
        act = item.get("act")
        if isinstance(act, dict) and act.get("posture") and act.get("duration") is not None:
            notes.append("第 %d 步 posture(%s) 是固定节奏，duration 被忽略"
                         % (index, act.get("posture")))
    return notes


def _clean_emotion(spec: dict) -> tuple[dict, list[str]]:
    """按契约清洗顶层 emotion：枚举认不出回落 neutral，权重夹到 0..1。

    前端 setMotion 只夹数值、不校验 mood/head，而 studio-avatar 里
    `MOTION_MOOD_PROFILES[mood].headTilt` 是直接索引 —— 非法 mood 会让渲染
    循环每帧抛 TypeError。DSH 那条路在 _parse 里已经洗过，MCP 这条路必须
    自己洗一遍，不能指望客户端守 schema。
    """
    cleaned: dict = {}
    notes: list[str] = []
    defaults = {"arms": 0.3, "smile": 0.2, "brows": 0.05}
    for key, allowed in (("mood", MOODS), ("head", HEADS)):
        if key not in spec:
            continue
        value = str(spec.get(key) or "")
        if value in allowed:
            cleaned[key] = value
        else:
            cleaned[key] = "neutral"
            notes.append("emotion.%s=%r 不在枚举里，已回落 neutral" % (key, spec.get(key)))
    for key, default in defaults.items():
        if key not in spec:
            continue
        try:
            value = float(spec.get(key))
        except (TypeError, ValueError):
            cleaned[key] = default
            notes.append("emotion.%s 不是数字，已回落 %.2f" % (key, default))
            continue
        clamped = max(0.0, min(1.0, value))
        if clamped != value:
            notes.append("emotion.%s=%g 超出 0..1，已夹到 %g" % (key, value, clamped))
        cleaned[key] = clamped
    return cleaned, notes


def _fail(message: str) -> dict:
    return {"ok": False, "command": None, "error": message}


def call_tool(name: str, arguments: dict | None) -> dict:
    """校验一次工具调用，返回 {"ok": bool, "command": {...} | None, "error": str}。

    command 是要推给前端 SSE `motion` 事件的载荷（不含 session_id / turn_id，
    那两个由下发端补）。不合法的调用一律 ok=False 并说明原因，不抛异常 ——
    MCP 客户端拿到的是可读的错误文本，而不是一个 500。

    额外的两个可选键只给调用方看，不会进 SSE：
      notes  —— 指令被钳位 / 丢弃 / 忽略的地方；
      wait   —— 下发端要等终态的秒数（见 avatar_io.complete_motion）。
    """
    if not isinstance(arguments, dict):
        arguments = {}
    if name == "avatar_cue":
        from app.turn.motion import normalize_cue
        cue = arguments.get("cue")
        sequence, stop = normalize_cue(cue)
        if not sequence and not stop:
            return _fail("cue 里没有一个可执行步骤")
        command: dict = {"sequence": sequence}
        if stop:
            command["stop"] = True
        notes = _cue_notes(cue)
        emotion = arguments.get("emotion")
        if isinstance(emotion, dict):
            cleaned, emotion_notes = _clean_emotion(emotion)
            command.update(cleaned)
            notes.extend(emotion_notes)
        result = {"ok": True, "command": command, "error": ""}
        if notes:
            result["notes"] = notes
        seconds = wait_seconds(arguments.get("wait"))
        if seconds is not None:
            result["wait"] = seconds
        return result
    if name == "avatar_status":
        return _fail("avatar_status 走 GET /__motion/status，不通过 /__motion 下发")
    if name == "avatar_stop":
        return {"ok": True, "command": {"stop": True}, "error": ""}
    return _fail("未知工具：%s" % name)
