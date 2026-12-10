# -*- coding: utf-8 -*-
"""数字人身体与场景能力：给 DSH 的可执行契约，不是自然语言背景。

站位、视线目标、展品坐标必须与 frontend/src/lib/studio-capabilities.ts 保持一致：
前端按同一份几何摆人、算朝向，两边漂移就会出现「人站在画外做手势」。
"""

from __future__ import annotations

import json
import math

# 直径已缩小到原 2/3（ROOM_RADIUS 18 → 12），与 frontend/src/lib/studio-capabilities.ts 保持一致。
ROOM_RADIUS = 12


def _wall_target(x: float, inset: float = 0.35) -> dict:
    radius = ROOM_RADIUS - inset
    return {"x": x, "y": 3.3, "z": -math.sqrt(radius * radius - x * x)}


def _exhibit_object() -> dict:
    """壁挂内容展板的中心（gaze 目标）。展板挂在展板墙上，组高 2.2 + 展板中心 0.69。

    与 studio-capabilities.ts 的 EXHIBIT_OBJECT 同一套推导。
    """
    radius = ROOM_RADIUS - 0.65
    return {
        "x": 7.87,
        "y": round(2.2 + 0.69, 2),
        "z": round(-math.sqrt(radius * radius - 7.87 * 7.87), 2),
    }


def _obstacles() -> list[dict]:
    """走位避障：桌子已移除，地面无障碍物。"""
    return []


CAPABILITIES = {
    # shot = 站位到位后允许用的机位。人只有站在配对机位的画内，指向手势才成立。
    # 正面墙已一体化成一块大弧屏（主画面/人物/技术三个显示分区），
    # 各分区仍落在原位置，故以下站位/目标坐标保持不变。
    "positions": {
        "host": {"x": 0.03, "y": -0.23, "z": -3.33, "role": "主持位", "shot": ["wide", "ai"]},
        "exhibit": {"x": 6.03, "y": -0.23, "z": -8.31, "role": "展示位", "shot": ["exhibit"]},
        "human": {"x": -3.15, "y": -0.23, "z": -9.87, "role": "真人交流位", "shot": ["dialogue"]},
        "tech": {"x": 3.15, "y": -0.23, "z": -9.87, "role": "技术屏位", "shot": ["telemetry"]},
    },
    "targets": {
        "audience": {"x": 0, "y": 1.65, "z": 5.33},
        "camera": {"x": 0, "y": 1.65, "z": 5.33},
        "human": _wall_target(-4.8),
        "tech": _wall_target(4.8),
        "content": {"x": 0, "y": 3.35, "z": -11.65},
        "exhibit": _exhibit_object(),
    },
    "actions": {
        "walk_to": {"target": "host / exhibit / human / tech"},
        "return_home": {},
        "face": {"target": "audience / human / content / tech / camera / exhibit"},
        "gaze": {"target": "human / content / tech / camera / exhibit", "duration": "0.2~10 秒"},
        "gesture": {"name": "point / wave / open / neutral", "target": "可选内容目标", "duration": "0.2~10 秒"},
        "emotion": {"mood": "warm / neutral / serious / excited / curious / empathetic",
                    "head": "nod / shake / tilt / neutral", "arms": "0~1", "smile": "0~1", "brows": "0~1"},
        "wait": {"duration": "0.2~10 秒"},
        "camera": {"target": "wide / human / ai / content / dialogue / telemetry / exhibit"},
        "idle": {},
    },
    "constraints": {
        "max_actions": 8,
        "walk_speed_mps": 1.25,
        "max_wait_seconds": 10,
        "obstacles": _obstacles(),
        "rules": [
            "站位与机位必须配对：walk_to 之后紧跟一个 camera，target 取该站位的 shot",
            "指向手势的 target 必须是当前机位画内的主体（配对机位对应的屏或壁挂展板）",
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
