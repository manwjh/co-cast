#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""几何契约：shared/capabilities.json ↔ 前端 studio-capabilities.ts 不许漂移。

为什么需要它：大屏中心、房间半径、走道半径这些数字有两个真源——
后端/DSH 读 `shared/capabilities.json`，前端渲染读 `frontend/src/lib/studio-capabilities.ts`
（人工镜像）。2026-12 把大屏底边从 1.69m 降到 0.8m 时，前端改成 2.46，
JSON 还留着 3.35，DSH 于是按高了 0.89m 的坐标指挥人看屏——画面与指令对不上。

这个测试就是那个「会报警的同步器」：任何一边改了数字，另一边没跟上，直接失败。
纯静态，不联网、不启服务。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JSON_PATH = ROOT / "shared" / "capabilities.json"
TS_PATH = ROOT / "frontend" / "src" / "lib" / "studio-capabilities.ts"

OK, BAD = [], []


def ok(msg: str) -> None:
    OK.append(msg)
    print("  ✓ " + msg)


def bad(msg: str, extra: str = "") -> None:
    BAD.append(msg)
    print("  ✗ " + msg + (("  " + extra) if extra else ""))


def ts_number(src: str, name: str) -> float | None:
    """从 TS 源码取 `name = <数字>`（允许 export / const）。"""
    m = re.search(rf"\b{re.escape(name)}\s*=\s*(-?\d+(?:\.\d+)?)\b", src)
    return float(m.group(1)) if m else None


def main() -> int:
    print("几何契约：shared/capabilities.json ↔ studio-capabilities.ts")
    print("-" * 56)

    if not JSON_PATH.is_file() or not TS_PATH.is_file():
        bad("文件缺失", f"{JSON_PATH} / {TS_PATH}")
        return 1

    caps = json.loads(JSON_PATH.read_text("utf-8"))
    ts = TS_PATH.read_text("utf-8")

    # JSON 键 → TS 常量名。1:1 对应，直接比数值。
    pairs = {
        "roomRadius": "ROOM_RADIUS",
        "screenCenterY": "SCREEN_CENTER_Y",
        "screenScale": "SCREEN_SCALE",
        "screenZoneBaseHeight": "SCREEN_ZONE_BASE_HEIGHT",
        "screenZoneGap": "SCREEN_ZONE_GAP",
        "screenWallInset": "SCREEN_WALL_INSET",
        "arcLaneRadius": "ARC_LANE_RADIUS",
    }
    for jkey, tname in pairs.items():
        jv = float(caps[jkey])
        tv = ts_number(ts, tname)
        if tv is None:
            bad(f"TS 缺常量 {tname}", f"JSON {jkey}={jv}")
            continue
        if abs(jv - tv) > 1e-9:
            bad(f"{tname} 漂移", f"JSON({jkey})={jv}  前端={tv}")
        else:
            ok(f"{tname} = {tv}")

    # 开口角度：JSON 是度数，TS 写成 (60 * Math.PI) / 180。
    m = re.search(r"WALL_OPENING_ARC\s*=\s*\(\s*(\d+(?:\.\d+)?)\s*\*\s*Math\.PI\s*\)", ts)
    if not m:
        bad("TS 缺 WALL_OPENING_ARC 度数", "无法解析")
    else:
        deg = float(m.group(1))
        if abs(deg - float(caps["wallOpeningDeg"])) > 1e-9:
            bad("wallOpeningDeg 漂移", f"JSON={caps['wallOpeningDeg']}  前端={deg}")
        else:
            ok(f"wallOpeningDeg = {deg}")

    # 走道余量：TS 是 ARC_S_LIMIT 末尾减掉的数字。
    m = re.search(r"ARC_S_LIMIT\s*=.*?-\s*(\d+(?:\.\d+)?)\s*$", ts, re.M)
    if not m:
        bad("TS 缺 ARC_S_LIMIT 余量", "无法解析")
    else:
        margin = float(m.group(1))
        if abs(margin - float(caps["laneMargin"])) > 1e-9:
            bad("laneMargin 漂移", f"JSON={caps['laneMargin']}  前端={margin}")
        else:
            ok(f"laneMargin = {margin}")

    # cue 上限：TS 里是 CUE_LIMITS 对象字面量。
    for jkey, tname in (("maxSteps", "maxSteps"), ("maxMove", "maxMove"), ("maxWait", "maxWait")):
        jv = float(caps["cue"][jkey])
        m = re.search(rf"CUE_LIMITS\s*=\s*\{{[^}}]*\b{tname}:\s*(\d+(?:\.\d+)?)", ts, re.S)
        if not m:
            bad(f"TS 缺 CUE_LIMITS.{tname}", "")
        elif abs(jv - float(m.group(1))) > 1e-9:
            bad(f"CUE_LIMITS.{tname} 漂移", f"JSON={jv}  前端={m.group(1)}")
        else:
            ok(f"CUE_LIMITS.{tname} = {jv}")

    print("\n" + "=" * 56)
    print("%d 项通过，%d 项失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    sys.exit(main())
