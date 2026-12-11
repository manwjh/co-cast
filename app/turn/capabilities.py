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
# 大屏整体缩放系数：与 frontend/src/lib/studio-capabilities.ts 的 SCREEN_SCALE 保持一致，需同步修改。
SCREEN_SCALE = 1.38
SCREEN_CENTER_Y = 3.35
SCREEN_ZONE_BASE_HEIGHT = 2.81
SCREEN_ZONE_HEIGHT = SCREEN_ZONE_BASE_HEIGHT * SCREEN_SCALE
SCREEN_ZONE_GAP = 0.1
SCREEN_WALL_INSET = 0.35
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


# 真人交流位相对左区左沿的弧长间隔、离墙内缩量，与前端 HUMAN_STAND_GAP_ARC / HUMAN_STAND_WALL_INSET 对齐。
HUMAN_STAND_GAP_ARC = 0.9
HUMAN_STAND_WALL_INSET = 1.3


def _human_stand() -> dict:
    """真人交流位：左区左沿沿墙弧长再往左 HUMAN_STAND_GAP_ARC、离墙 HUMAN_STAND_WALL_INSET。

    角度按墙半径归一化（与前端 humanStandAngle 一致），位置落在离墙 1.3 m 的圆上。
    """
    arc = -_SCREEN_WALL_SPAN / 2 - HUMAN_STAND_GAP_ARC
    angle = arc / SCREEN_WALL_RADIUS
    radius = SCREEN_WALL_RADIUS - HUMAN_STAND_WALL_INSET
    return {"x": math.sin(angle) * radius, "y": -0.23, "z": -math.cos(angle) * radius}


def _obstacles() -> list[dict]:
    """走位避障：桌子已移除，地面无障碍物。"""
    return []


# ===== 沿墙走道（新的位置模型）=====
# 半径 10 m：离大屏墙面 1.65 m、离挂画 1.9 m。s = 0 在正后方大屏中心，
# +s = 画面右侧/东侧，单位米；开口两侧各留 0.2 m 余量。
# 与 frontend/src/lib/studio-capabilities.ts 的 ARC_LANE_RADIUS / ARC_S_LIMIT 对齐。
ARC_LANE_RADIUS = 10.0
WALL_OPENING_ARC = math.radians(60)
ARC_S_LIMIT = ARC_LANE_RADIUS * (math.pi - WALL_OPENING_ARC / 2) - 0.2
FOCUS_STANDOFF = 1.9
CUE_LIMITS = {"max_steps": 8, "max_move_m": 10, "max_wait_s": 10}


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


def clamp_arc_s(s: float) -> float:
    return max(-ARC_S_LIMIT, min(ARC_S_LIMIT, s))


def focus_approach(anchor: dict) -> dict:
    """点物件时站到哪：墙面物件 = 同方位角走道点；其他沿半径向内退 1.9 m。"""
    x = float(anchor.get("x", 0.0))
    z = float(anchor.get("z", 0.0))
    radius = math.hypot(x, z)
    if radius >= ARC_LANE_RADIUS:
        return arc_lane_point(arc_s({"x": x, "z": z}), -0.23)
    if radius < 1e-6:
        inward = {"x": 0.0, "z": 1.0}
    else:
        inward = {"x": -x / radius, "z": -z / radius}
    return {
        "x": x + inward["x"] * FOCUS_STANDOFF,
        "y": -0.23,
        "z": z + inward["z"] * FOCUS_STANDOFF,
    }


CAPABILITIES = {
    # shot = 站位到位后允许用的机位。人只有站在配对机位的画内，指向手势才成立。
    # 正面墙是一整块弧面大屏，固定三个显示分区（左 4:3 人物视频 / 中 16:9 主画面 / 右 4:3 应用窗口）。
    # human 站位在左区左侧外沿，不遮挡分区画面；分区尺寸与位置固定，不再有布局切换。
    "positions": {
        "host": {"x": 0.03, "y": -0.23, "z": -3.33, "role": "主持位", "shot": ["wide", "ai"]},
        "human": {**_human_stand(), "role": "真人交流位", "shot": ["wide"]},
    },
    "targets": {
        "audience": {"x": 0, "y": 1.65, "z": 5.33},
        "camera": {"x": 0, "y": 1.65, "z": 5.33},
        "human": _left_center(),
        "content": {"x": 0, "y": SCREEN_CENTER_Y, "z": -SCREEN_WALL_RADIUS},
    },
    # ===== 新的作者语言：位置 + 4 种 cue =====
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
            "speed": "可选 1.0~1.5 m/s",
        },
        "act": {"posture": "bow / salute", "gesture": "point / wave / open", "emotion": "可选"},
        "wait": {"seconds": "0.2~10"},
        "stop": {},
    },
    "actions": {
        "walk_to": {"target": "host / human"},
        "return_home": {},
        "arc_walk": {"mode": "absolute / along", "s": "米", "delta": "米"},
        "walk_focus": {"focus": "物件 id"},
        "face": {"target": "audience / human / content / camera / object:<id>"},
        "gaze": {"target": "human / content / camera", "duration": "0.2~10 秒"},
        "gesture": {"name": "point / wave / open / neutral", "target": "可选内容目标", "duration": "0.2~10 秒"},
        "emotion": {"mood": "warm / neutral / serious / excited / curious / empathetic",
                    "head": "nod / shake / tilt / neutral", "arms": "0~1", "smile": "0~1", "brows": "0~1"},
        "semantic": {"name": "stand / walk / turn / bow / salute", "duration": "可选 0.2~10 秒"},
        "wait": {"duration": "0.2~10 秒"},
        "camera": {"target": "wide / ai"},
        "idle": {},
    },
    "constraints": {
        "max_actions": 8,
        "walk_speed_mps": 1.25,
        "max_wait_seconds": 10,
        "obstacles": _obstacles(),
        "rules": [
            "站位与机位必须配对：walk_to 之后紧跟一个 camera，target 取该站位的 shot",
            "指向手势的 target 必须是当前机位画内的主体（wide 看全屏，ai 只拍主播）",
            "先 gaze 看向目标，再 walk_to 走过去",
            "到达后先 face audience，再做讲解手势",
            "不要连续重复同一动作",
            "无法判断时返回 host，保持 wide 与 neutral",
        ],
    },
}


def capabilities_json() -> str:
    return json.dumps(CAPABILITIES, ensure_ascii=False)
