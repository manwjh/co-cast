#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cancel 的 played_ms 兜底：播放时钟清零后仍要有「听到了哪里」。

  python3 tests/test_played.py

背景：23:18:38 那次 client_cancel 没带 played_ms（play end 已经把时钟清零），
服务端只能按 server_sent 截断，把没播出的也算进已播。现在 Session 记住最后
一个算得出来的播放位置，cancel 一律带数。
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.turn.session import Session  # noqa: E402

OK, BAD = [], []


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


def main():
    s = Session()
    s.begin_turn()
    (ok if s.played_or_last() == 0 else bad)("新轮从 0 起", str(s.played_or_last()))

    s.mark_responding()
    s.play_start(0)
    time.sleep(0.35)
    p = s.played_or_last()
    (ok if p >= 300 else bad)("播放中按真实位置", "%dms" % p)

    s.play_end()                       # 客户端报播放结束：时钟清零
    (ok if s.played_or_last() == p else bad)(
        "play_end 后仍保留最后位置", "%s vs %s" % (s.played_or_last(), p))

    s.end_turn()
    (ok if s.played_or_last() >= 300 else bad)(
        "end_turn 后 cancel 仍有数", "%dms" % s.played_or_last())

    s.begin_turn()
    (ok if s.played_or_last() == 0 else bad)(
        "下一轮重新归零", str(s.played_or_last()))
    print("-" * 50)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(main())
