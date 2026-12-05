#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全场时钟自测（show/clock.py）：原点 / 单调 / 帧时刻对齐 / 无场次。

  python3 tests/test_clock.py
"""

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SANDBOX = tempfile.mkdtemp(prefix="clock-")
os.environ["LIVE_SESSIONS_DIR"] = os.path.join(SANDBOX, "sessions")
os.environ["LIVE_STATE_FILE"] = os.path.join(SANDBOX, "state.json")

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


def main():
    sessions = Path(os.environ["LIVE_SESSIONS_DIR"])
    sid = "0001"
    started = time.time() - 120.0
    (sessions / sid).mkdir(parents=True, exist_ok=True)
    (sessions / ".current.json").write_text(json.dumps({
        "id": sid, "no": 1, "started": started,
        "started_at": "2026-12-05T12:00:00", "title": "时钟单测",
    }), "utf-8")

    from show import clock

    print("原点与推进")
    print("-" * 54)
    case("有场次", clock.available())
    case("原点 = 场次开播", abs(clock.t0() - started) < 0.001, "%.3f" % (clock.t0() - started))
    t1 = clock.t_ms()
    case("已经过得对（约 2 分钟）", 118000 <= t1 <= 123000, "%d ms" % t1)
    time.sleep(0.05)
    t2 = clock.t_ms()
    case("单调不减", t2 >= t1, "%d → %d" % (t1, t2))
    case("时间戳可换算", abs(clock.t_ms(started + 60) - 60000) <= 1,
         "%d" % clock.t_ms(started + 60))

    print("人读格式")
    print("-" * 54)
    case("rel 是 MM:SS.mmm", clock.rel(123456) == "02:03.456", clock.rel(123456))
    case("rel 超一小时带小时", clock.rel(3723004) == "1:02:03.004", clock.rel(3723004))
    case("stamp 是 HH:MM:SS.mmm", len(clock.stamp()) == 12 and clock.stamp()[2] == ":",
         clock.stamp())

    print("帧时刻（客户端采集时间优先）")
    print("-" * 54)

    class Sess:
        pass

    s = Sess()
    a = clock.audio_ms(None, s)
    case("没有采集时刻 → 收到时刻", abs(a - clock.t_ms()) < 50, "%d" % a)
    cap = 5000                       # 页面 monotonic 毫秒
    b = clock.audio_ms(cap, s)
    case("首帧对齐到场上时刻", abs(b - clock.t_ms()) < 50, "%d" % b)
    case("偏移固定在同一连接", abs(clock.audio_ms(cap + 20, s) - (b + 20)) <= 1)
    s2 = Sess()
    c = clock.audio_ms(cap + 20, s2)
    case("换页重新对齐", abs(c - clock.t_ms()) < 60, "%d" % c)

    # 同一页里换了一场：时间原点变了，旧偏移必须作废
    sid2 = "0002"
    (sessions / sid2).mkdir(parents=True, exist_ok=True)
    (sessions / ".current.json").write_text(json.dumps({
        "id": sid2, "no": 2, "started": time.time(), "title": "第二场",
    }), "utf-8")
    clock._sync(force=True)
    d = clock.audio_ms(cap + 40, s)
    case("换场后重算偏移", abs(d - clock.t_ms()) < 200, "%d vs %d" % (d, clock.t_ms()))
    case("换场后 t_ms 从 0 起", clock.t_ms() < 5000, "%d ms" % clock.t_ms())

    print("info / 没场次")
    print("-" * 54)
    i = clock.info()
    case("info 带四条口径", set(i) >= {"t0", "t_ms", "live_ms", "now", "at"}, str(sorted(i)))
    case("没有 live 时 live_ms = 0", i["live_ms"] == 0)

    (sessions / ".current.json").write_text(json.dumps({"id": "", "no": 0}), "utf-8")
    clock._sync(force=True)
    case("没场次 t_ms = 0", clock.t_ms() == 0)
    case("没场次不可用", not clock.available())

    shutil.rmtree(SANDBOX, ignore_errors=True)
    print("-" * 54)
    print("%d 通过，%d 失败" % (len(OK), OK.count(False)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
