#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""看门狗判定回归：什么时候该收尾，什么时候是「设计内的静音」。

  python3 tests/test_watchdog.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.turn.watchdog import stall_reason  # noqa: E402

OK = []
NOW = 1000.0


def check(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + str(extra)) if extra else ""))


def call(**kw):
    base = dict(now=NOW, turn_t0=NOW - 10, first_audio=NOW - 5,
                last_delta=NOW - 3, last_audio=NOW - 2, last_user_speech=0.0,
                assist_pending=False, awaiting_engine=False,
                turn_stall=6.0, turn_timeout=20.0)
    base.update(kw)
    return stall_reason(**base)


def main():
    check("正常出声不判卡", call() is None)
    check("音频停 10s 判卡", call(last_audio=NOW - 10) == "音频停了 10.0s",
          call(last_audio=NOW - 10))
    check("用户刚开口 → 不判卡", call(last_audio=NOW - 10, last_user_speech=NOW - 1) is None)
    check("用户说完 8s 后仍停 → 判卡",
          call(last_audio=NOW - 10, last_user_speech=NOW - 8) == "音频停了 8.0s")
    check("等委托时不判卡", call(last_audio=NOW - 30, assist_pending=True) is None)
    check("等引擎写结果不判卡", call(last_audio=NOW - 30, awaiting_engine=True) is None)
    check("还没出声但 delta 刚来 → 不判卡",
          call(first_audio=0, turn_t0=NOW - 30, last_delta=NOW - 2) is None)
    check("还没出声且 delta 也停了 → 判卡",
          call(first_audio=0, turn_t0=NOW - 40, last_delta=NOW - 25) == "没有出声")
    check("阈值边界（正好 6s）不判卡", call(last_audio=NOW - 6) is None)
    check("last_audio 为 0 时回退到 first_audio",
          call(last_audio=0.0, first_audio=NOW - 20) == "音频停了 20.0s")

    print("-" * 54)
    print("%d/%d 通过" % (sum(OK), len(OK)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
