# -*- coding: utf-8 -*-
"""数字人身体与场景能力：给 DSH 的可执行契约，不是自然语言背景。

站位、视线目标坐标必须与 frontend/src/lib/studio-capabilities.ts 保持一致：
前端按同一份几何摆人、算朝向，两边漂移就会出现「人站在画外做手势」。
"""

from __future__ import annotations

import json
import math

# 直径已缩小到原 2/3（ROOM_RADIUS 18 → 12），与 frontend/src/lib/studio-capabilities.ts 保持一致。
ROOM_RADIUS = 12


def _wall_target(x: float, inset: float = 0.35) -> dict:
    radius = ROOM_RADIUS - inset
    return {"x": x, "y": 3.35, "z": -math.sqrt(radius * radius - x * x)}


def _obstacles() -> list[dict]:
    """走位避障：桌子已移除，地面无障碍物。"""
    return []


CAPABILITIES = {
    # shot = 站位到位后允许用的机位。人只有站在配对机位的画内，指向手势才成立。
    # 正面墙是一整块弧面大屏，固定三个显示分区（左 4:3 人物视频 / 中 16:9 主画面 / 右 4:3 预留）。
    # human 站位在左区左侧外沿，不遮挡分区画面；分区尺寸与位置固定，不再有布局切换。
    "positions": {
        "host": {"x": 0.03, "y": -0.23, "z": -3.33, "role": "主持位", "shot": ["wide", "ai"]},
        "human": {"x": -6.03, "y": -0.23, "z": -8.4, "role": "真人交流位", "shot": ["dialogue"]},
    },
    "targets": {
        "audience": {"x": 0, "y": 1.65, "z": 5.33},
        "camera": {"x": 0, "y": 1.65, "z": 5.33},
        "human": _wall_target(-4.36),
        "content": {"x": 0, "y": 3.35, "z": -11.65},
    },
    "actions": {
        "walk_to": {"target": "host / human"},
        "return_home": {},
        "face": {"target": "audience / human / content / camera"},
        "gaze": {"target": "human / content / camera", "duration": "0.2~10 秒"},
        "gesture": {"name": "point / wave / open / neutral", "target": "可选内容目标", "duration": "0.2~10 秒"},
        "emotion": {"mood": "warm / neutral / serious / excited / curious / empathetic",
                    "head": "nod / shake / tilt / neutral", "arms": "0~1", "smile": "0~1", "brows": "0~1"},
        "wait": {"duration": "0.2~10 秒"},
        "camera": {"target": "wide / human / ai / content / dialogue"},
        "idle": {},
    },
    "constraints": {
        "max_actions": 8,
        "walk_speed_mps": 1.25,
        "max_wait_seconds": 10,
        "obstacles": _obstacles(),
        "rules": [
            "站位与机位必须配对：walk_to 之后紧跟一个 camera，target 取该站位的 shot",
            "指向手势的 target 必须是当前机位画内的主体（dialogue → 左区，content → 中区）",
            "先 gaze 看向目标，再 walk_to 走过去",
            "到达后先 face audience，再做讲解手势",
            "不要连续重复同一动作",
            "无法判断时返回 host，保持 wide 与 neutral",
        ],
    },
}


def capabilities_json() -> str:
    return json.dumps(CAPABILITIES, ensure_ascii=False)
