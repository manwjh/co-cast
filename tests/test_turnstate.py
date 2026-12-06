#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TurnState 回归：开轮/收轮/重新计时的不变量。

  python3 tests/test_turnstate.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.turn.turnstate import TurnState  # noqa: E402

OK = []


def check(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + str(extra)) if extra else ""))


def main():
    t = TurnState()
    check("初始没有回合", t.id == 0 and not t.answering)

    tid = t.begin(100.0)
    check("开轮得到新 id", tid == 1 and t.id == 1 and t.seq == 1)
    check("开轮置 answering", t.answering is True)
    check("开轮记录 t0", t.t0 == 100.0)
    check("开轮清出声/等委托", t.first_audio == 0.0 and t.awaiting is False)

    t.first_audio = 101.0
    t.last_delta = 100.5
    t.awaiting = True
    t.reset()
    check("收轮清 answering/id", t.answering is False and t.id == 0)
    check("收轮清时钟", t.t0 == 0.0 and t.first_audio == 0.0)
    check("收轮清 awaiting", t.awaiting is False)
    check("收轮不回退回合号", t.seq == 1)

    t.begin(200.0)
    check("再次开轮 id 递增", t.id == 2 and t.seq == 2)

    t.first_audio = 201.0
    t.rearm(210.0)
    check("重新计时：t0 更新", t.t0 == 210.0)
    check("重新计时：出声归零", t.first_audio == 0.0)
    check("重新计时：进入 awaiting", t.awaiting is True)
    check("重新计时：回合号不变", t.id == 2 and t.answering is True)

    print("-" * 54)
    print("%d/%d 通过" % (sum(OK), len(OK)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
