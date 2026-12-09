# -*- coding: utf-8 -*-
"""数字人身体与场景能力：给 DSH 的可执行契约，不是自然语言背景。"""

from __future__ import annotations

import json
import math


def _wall_target(x: float, inset: float = 0.35) -> dict:
    radius = 18 - inset
    return {"x": x, "y": 3.3, "z": -math.sqrt(radius * radius - x * x)}


CAPABILITIES = {
    "positions": {
        "host": {"x": 0.05, "y": -0.23, "z": -5, "role": "主持位"},
        "exhibit": {"x": 10.2, "y": -0.23, "z": -10.5, "role": "展示位"},
        "human": {"x": -6, "y": -0.23, "z": -12.7, "role": "真人交流位"},
        "tech": {"x": 6, "y": -0.23, "z": -12.7, "role": "技术屏位"},
    },
    "targets": {
        "audience": {"x": 0, "y": 1.65, "z": 8},
        "camera": {"x": 0, "y": 1.65, "z": 8},
        "human": _wall_target(-7.2),
        "tech": _wall_target(7.2),
        "content": {"x": 0, "y": 3.35, "z": -17.65},
        "exhibit": {**_wall_target(11.8, 0.65), "y": 1.55},
    },
    "actions": {
        "walk_to": {"target": "host / exhibit / human / tech"},
        "return_home": {},
        "face": {"target": "audience / human / content / tech / camera"},
        "gaze": {"target": "human / content / tech / camera", "duration": "0.2~10 秒"},
        "gesture": {"name": "point / wave / open / neutral", "target": "可选内容目标", "duration": "0.2~10 秒"},
        "emotion": {"mood": "warm / neutral / serious / excited / curious / empathetic",
                    "head": "nod / shake / tilt / neutral", "arms": "0~1", "smile": "0~1", "brows": "0~1"},
        "wait": {"duration": "0.2~10 秒"},
        "camera": {"target": "wide / human / ai / content / dialogue / telemetry / exhibit"},
        "idle": {},
    },
    "constraints": {
        "max_actions": 8,
        "walk_speed_mps": 0.8,
        "max_wait_seconds": 10,
        "rules": [
            "先 gaze 看向目标，再 walk_to 走过去",
            "到达后先 face audience，再做讲解手势",
            "不要连续重复同一动作",
            "技术屏只处理真正的技术事件，不为了炫技切过去",
            "无法判断时返回 host，保持 wide 与 neutral",
        ],
    },
}


def capabilities_json() -> str:
    return json.dumps(CAPABILITIES, ensure_ascii=False)
