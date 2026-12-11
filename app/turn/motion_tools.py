# -*- coding: utf-8 -*-
"""统一运动系统的 MCP 定义面：把舞台 cue 暴露成工具。

工具定义是数据（name / description / inputSchema），任何 MCP 客户端直接读；
call_tool 只做校验、返回要下发给前端的指令，不碰 IO —— 真正的下发在
app/http/stage.py 的 /__motion（进程内总线）与 mcp/motion_server.py（stdio 服务）。

只有三个工具：avatar_cue / avatar_status / avatar_stop。旧的分步语义动作
（avatar_semantic）与自由表演序列（avatar_perform）已删除，作者语言只剩
go / act / wait / stop。
"""

from __future__ import annotations

POSTURES = ("bow", "salute")  # 作者语言只有原地姿态；走用 go、转身用 face

TOOLS = [
    {
        "name": "avatar_cue",
        "description": "下发一段舞台 cue：go（center / arc(s) / along(米) / focus(id)）、act（鞠躬/行礼/手势/表情）、wait、stop。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "emotion": {
                    "type": "object",
                    "properties": {
                        "mood": {"type": "string"},
                        "head": {"type": "string"},
                        "arms": {"type": "number"},
                        "smile": {"type": "number"},
                        "brows": {"type": "number"},
                    },
                },
                "cue": {
                    "type": "array",
                    "maxItems": 8,
                    "items": {
                        "type": "object",
                        "properties": {
                            "go": {
                                "type": "object",
                                "properties": {
                                    "to": {
                                        "oneOf": [
                                            {"type": "string", "enum": ["center"]},
                                            {"type": "object", "properties": {"arc": {"type": "number"}}},
                                            {"type": "object", "properties": {"along": {"type": "number"}}},
                                            {"type": "object", "properties": {"focus": {"type": "string"}}},
                                        ],
                                    },
                                    "face": {},
                                    "camera": {"type": "string", "enum": ["wide", "ai", "orbit", "keep"]},
                                    "speed": {"type": "number"},
                                },
                            },
                            "act": {
                                "type": "object",
                                "properties": {
                                    "posture": {"type": "string", "enum": ["bow", "salute"]},
                                    "gesture": {"type": "string", "enum": ["point", "wave", "open"]},
                                    "emotion": {"type": "object"},
                                    "duration": {"type": "number"},
                                },
                            },
                            "wait": {"type": "object", "properties": {"seconds": {"type": "number"}}},
                            "stop": {"type": "object"},
                        },
                    },
                },
            },
            "required": ["cue"],
            "additionalProperties": False,
        },
    },
    {
        "name": "avatar_status",
        "description": "读最近一次动作执行的终态（位置 / 状态 / 步骤），用于外部 agent 或排练等待。",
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
    if name == "avatar_cue":
        from app.turn.motion import normalize_cue
        sequence, stop = normalize_cue(arguments.get("cue"))
        if not sequence and not stop:
            return _fail("cue 里没有一个可执行步骤")
        command: dict = {"sequence": sequence}
        if stop:
            command["stop"] = True
        emotion = arguments.get("emotion")
        if isinstance(emotion, dict):
            command.update({k: emotion[k] for k in ("mood", "head", "arms", "smile", "brows") if k in emotion})
        return {"ok": True, "command": command, "error": ""}
    if name == "avatar_status":
        return _fail("avatar_status 走 GET /__motion/status，不通过 /__motion 下发")
    if name == "avatar_stop":
        return {"ok": True, "command": {"stop": True}, "error": ""}
    return _fail("未知工具：%s" % name)
