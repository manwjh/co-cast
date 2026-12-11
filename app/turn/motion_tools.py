# -*- coding: utf-8 -*-
"""统一运动系统的 MCP 定义面：把语义动作与表演序列暴露成工具。

工具定义是数据（name / description / inputSchema），任何 MCP 客户端直接读；
call_tool 只做校验、返回要下发给前端的指令，不碰 IO —— 真正的下发在
app/http/stage.py 的 /__motion（进程内总线）与 mcp/motion_server.py（stdio 服务）。

语义名与前端 studio-semantics.ts 的 MotionSemantic 一一对应：
站 / 走 / 转身 / 弯腰 / 行礼。弯腰与行礼是一次性动作，播完自动回到上一个语义。
"""

from __future__ import annotations

SEMANTICS = ("stand", "walk", "turn", "bow", "salute")

ACTIONS = ("walk_to", "return_home", "face", "gaze", "gesture", "emotion",
           "semantic", "wait", "camera", "idle")

TOOLS = [
    {
        "name": "avatar_semantic",
        "description": "让数字人做一个语义动作：stand 站立 / walk 行走 / turn 转身 / "
                       "bow 弯腰 / salute 行礼。弯腰与行礼播完自动回到站立。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "enum": list(SEMANTICS),
                         "description": "语义名"},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "avatar_perform",
        "description": "下发一段表演序列：走位 / 朝向 / 视线 / 手势 / 情绪 / 语义 / 等待 / 机位。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sequence": {
                    "type": "array",
                    "maxItems": 8,
                    "items": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string", "enum": list(ACTIONS)},
                            "target": {"type": "string"},
                            "name": {"type": "string"},
                            "semantic": {"type": "string", "enum": list(SEMANTICS)},
                            "duration": {"type": "number"},
                            "mood": {"type": "string"},
                            "head": {"type": "string"},
                            "arms": {"type": "number"},
                            "smile": {"type": "number"},
                            "brows": {"type": "number"},
                        },
                        "required": ["action"],
                    },
                },
            },
            "required": ["sequence"],
        },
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


def _fail(message: str) -> dict:
    return {"ok": False, "command": None, "error": message}


def call_tool(name: str, arguments: dict | None) -> dict:
    """校验一次工具调用，返回 {"ok": bool, "command": {...} | None, "error": str}。

    command 是要推给前端 SSE `motion` 事件的载荷（不含 session_id / turn_id，
    那两个由下发端补）。不合法的调用一律 ok=False 并说明原因，不抛异常 ——
    MCP 客户端拿到的是可读的错误文本，而不是一个 500。
    """
    if not isinstance(arguments, dict):
        arguments = {}
    if name == "avatar_semantic":
        semantic = str(arguments.get("name") or "")
        if semantic not in SEMANTICS:
            return _fail("未知语义：%s（可选：%s）" % (semantic, " / ".join(SEMANTICS)))
        return {"ok": True, "command": {"semantic": semantic}, "error": ""}
    if name == "avatar_perform":
        from app.turn.motion import _parse_sequence
        sequence = _parse_sequence(arguments.get("sequence"))
        if not sequence:
            return _fail("序列里没有一个合法动作")
        return {"ok": True, "command": {"sequence": sequence}, "error": ""}
    if name == "avatar_stop":
        return {"ok": True, "command": {"stop": True}, "error": ""}
    return _fail("未知工具：%s" % name)
