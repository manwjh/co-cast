# -*- coding: utf-8 -*-
"""数字人身体与场景能力：给 DSH 的可执行契约，不是自然语言背景。

站位、视线目标坐标必须与 frontend/src/lib/studio-capabilities.ts 保持一致：
前端按同一份几何摆人、算朝向，两边漂移就会出现「人站在画外做手势」。
"""

from __future__ import annotations

import json, math, os

with open(os.path.join(os.path.dirname(__file__), "..", "..", "shared", "capabilities.json"), encoding="utf-8") as _fh:
    _CAPS = json.load(_fh)

ROOM_RADIUS = _CAPS["roomRadius"]
SCREEN_SCALE = _CAPS["screenScale"]
SCREEN_CENTER_Y = _CAPS["screenCenterY"]
SCREEN_ZONE_BASE_HEIGHT = _CAPS["screenZoneBaseHeight"]
SCREEN_ZONE_HEIGHT = SCREEN_ZONE_BASE_HEIGHT * SCREEN_SCALE
SCREEN_ZONE_GAP = _CAPS["screenZoneGap"]
SCREEN_WALL_INSET = _CAPS["screenWallInset"]
SCREEN_WALL_RADIUS = ROOM_RADIUS - SCREEN_WALL_INSET
_SCREEN_ZONE_ASPECT = {"left": 4 / 3, "center": 16 / 9, "right": 4 / 3}
_SCREEN_ZONE_WIDTH = {k: SCREEN_ZONE_HEIGHT * a for k, a in _SCREEN_ZONE_ASPECT.items()}
_SCREEN_WALL_SPAN = (
    _SCREEN_ZONE_WIDTH["left"] + _SCREEN_ZONE_WIDTH["center"] + _SCREEN_ZONE_WIDTH["right"]
    + SCREEN_ZONE_GAP * 2
)


def _arc_point(arc: float, y: float = SCREEN_CENTER_Y, radius: float = SCREEN_WALL_RADIUS) -> dict:
    """沿墙弧长（相对大屏中心，米）→ 大屏圆柱面上的世界坐标，与前端 screenPoint 对齐。"""
    angle = arc / radius
    return {"x": math.sin(angle) * radius, "y": y, "z": -math.cos(angle) * radius}


def _left_center() -> dict:
    """左区（人物视频 4:3）中心的世界坐标。"""
    arc = -_SCREEN_WALL_SPAN / 2 + _SCREEN_ZONE_WIDTH["left"] / 2
    return _arc_point(arc)


# ===== 沿墙走道 =====
# 半径 10 m：离大屏墙面 1.65 m、离挂画 1.9 m。s = 0 在正后方大屏中心，
# +s = 画面右侧/东侧，单位米；开口两侧各留 0.2 m 余量。
# 与 frontend/src/lib/studio-capabilities.ts 的 ARC_LANE_RADIUS / ARC_S_LIMIT 对齐。
ARC_LANE_RADIUS = _CAPS["arcLaneRadius"]
WALL_OPENING_ARC = math.radians(_CAPS["wallOpeningDeg"])
ARC_S_LIMIT = ARC_LANE_RADIUS * (math.pi - WALL_OPENING_ARC / 2) - _CAPS["laneMargin"]
CUE_LIMITS = {"max_steps": _CAPS["cue"]["maxSteps"], "max_move_m": _CAPS["cue"]["maxMove"], "max_wait_s": _CAPS["cue"]["maxWait"]}


def arc_lane_point(s: float, y: float = -0.23) -> dict:
    """沿墙弧长（米）→ 走道世界坐标，与前端 arcPoint 对齐。"""
    angle = s / ARC_LANE_RADIUS
    return {
        "x": math.sin(angle) * ARC_LANE_RADIUS,
        "y": y,
        "z": -math.cos(angle) * ARC_LANE_RADIUS,
    }


def arc_s(point: dict) -> float:
    """世界坐标 → 走道弧长（只取方位角，半径归一化到走道）。"""
    return ARC_LANE_RADIUS * math.atan2(float(point.get("x", 0.0)), -float(point.get("z", 0.0)))


CAPABILITIES = {
    "targets": {
        "audience": {"x": 0, "y": 1.65, "z": 5.33},
        "camera": {"x": 0, "y": 1.65, "z": 5.33},
        "human": _left_center(),
        "content": {"x": 0, "y": SCREEN_CENTER_Y, "z": -SCREEN_WALL_RADIUS},
    },
    # ===== 作者语言：位置 + 4 种 cue =====
    # center = 主持位；arc(s) = 沿墙走道（s 米，+s 画面右侧）；
    # focus(id) 只给点击/外部客户端，DSH 不依赖它。
    "places": {
        "center": {"x": 0.03, "y": -0.23, "z": -3.33, "role": "中心/主持位"},
        "arc": {
            "radius_m": ARC_LANE_RADIUS,
            "s_range": [-round(ARC_S_LIMIT, 2), round(ARC_S_LIMIT, 2)],
            "positive": "画面右侧/东侧",
            "note": "s=0 在正后方大屏中心；s 是沿走道米数",
        },
        "focus": {"approach": "墙面物件取同方位角走道点；点击是端侧行为，不进 DSH 主路径"},
    },
    "cues": {
        "go": {
            "to": "center / {arc: s} / {along: 米} / {focus: id}",
            "face": "audience / camera / {object: id}（可选，默认 audience）",
            "camera": "wide / ai / orbit / keep（可选，默认 keep）",
            "speed": "可选 0.6~2.0 m/s",
        },
        "act": {"posture": "bow / salute", "gesture": "point / wave / open", "emotion": "可选"},
        "wait": {"seconds": "0.2~10"},
        "stop": {},
    },
    "constraints": {
        "max_actions": 8,
        "walk_speed_mps": 1.25,
        "max_wait_seconds": 10,
        "rules": [
            "优先用 cues：cue 最多 8 步；一段 go 2~6 米；最多两个 go，中间要有 face/wait/act",
            "沿墙走必须配 camera: orbit；走之前切机位，到位后再 face",
            "focus 只给点击/外部工具，DSH 用 center / arc / along，不用 focus",
            "没有内容理由不要走；大多数回合 cue 为空",
            "不要连续重复同一动作；无法判断时回 center，保持 wide 与 neutral",
        ],
    },
}


def capabilities_json() -> str:
    return json.dumps(CAPABILITIES, ensure_ascii=False)
