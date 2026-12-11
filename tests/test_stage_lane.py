# -*- coding: utf-8 -*-
"""沿墙走道几何：s ↔ 世界坐标、范围、与前端公式同源。

    python3 tests/test_stage_lane.py

纯逻辑，不依赖服务。前端 `arcPoint/arcS` 的契约在
tests/test_studio_geometry_contract.cjs 里逐字段对；这里守住后端自己的公式。
"""

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.turn import capabilities as c  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ✓ " + name)
    else:
        FAIL += 1
        print("  ✗ " + name + ("  " + extra if extra else ""))


def main():
    print("沿墙走道几何")
    print("-" * 46)
    check("半径 10 m", abs(c.ARC_LANE_RADIUS - 10.0) < 1e-9)
    check("s=0 在正后方", c.arc_lane_point(0) == {"x": 0.0, "y": -0.23, "z": -10.0},
          str(c.arc_lane_point(0)))

    for s in (-25.0, -12.5, 0.0, 5.26, 25.0):
        point = c.arc_lane_point(s)
        check("s=%g 在半径 10 的圆上" % s,
              abs(math.hypot(point["x"], point["z"]) - c.ARC_LANE_RADIUS) < 1e-9,
              str(point))
        check("s=%g 可反解" % s, abs(c.arc_s(point) - s) < 1e-9, str(c.arc_s(point)))

    check("开口两侧留余量", 25.0 < c.ARC_S_LIMIT < 26.2, str(c.ARC_S_LIMIT))
    check("cue 限制", c.CUE_LIMITS["max_steps"] == 8 and c.CUE_LIMITS["max_move_m"] == 10)

    print("-" * 46)
    print("%d/%d 通过" % (PASS, PASS + FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
