#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SessionView（show/view.py）自测：摘要上限 / 切片 / 换场清空。

  python3 tests/test_view.py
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

SANDBOX = tempfile.mkdtemp(prefix="view-")
os.environ["LIVE_SESSIONS_DIR"] = os.path.join(SANDBOX, "sessions")
os.environ["LIVE_STATE_FILE"] = os.path.join(SANDBOX, "state.json")
os.environ["LIVE_IN_PROCESS"] = "1"

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


def _session(sid, title="测试场"):
    sessions = Path(os.environ["LIVE_SESSIONS_DIR"])
    (sessions / sid).mkdir(parents=True, exist_ok=True)
    (sessions / ".current.json").write_text(json.dumps({
        "id": sid, "no": int(sid), "started": time.time() - 60,
        "started_at": "2026-12-07T12:00:00", "title": title,
    }), "utf-8")


def main():
    _session("0001")
    from show import view

    print("记录")
    print("-" * 54)
    for i in range(10):
        view.note("王哥", "第 %d 句" % i)
    snap = view.snapshot()
    case("只留最近 8 句", len(snap["recent"]) == 8, str(len(snap["recent"])))
    case("留的是最新的", snap["recent"][-1]["text"] == "第 9 句")
    case("空句不进", (view.note("王哥", "   ") or True) and
         len(view.snapshot()["recent"]) == 8)

    view.set_slide(1, "单价这把尺子")
    view.open_question("DeepSeek 最近有什么新闻")
    s = view.slice_for()
    case("切片带现场位置", "第 2 张" in s and "单价这把尺子" in s, s[:40])
    case("切片带最近对白", "第 9 句" in s)
    case("切片带悬空问题", "DeepSeek" in s)
    case("切片有长度上限", len(view.slice_for(limit=80)) <= 80)
    case("问题去重", (view.open_question("DeepSeek 最近有什么新闻") or True) and
         view.snapshot()["questions"].count("DeepSeek 最近有什么新闻") == 1)

    view.resolve_question("DeepSeek 最近有什么新闻")
    case("答上就摘掉", "DeepSeek" not in view.slice_for())

    print("换场")
    print("-" * 54)
    _session("0002", "另一场")
    view.set_slide(0, "新场第一张")
    snap = view.snapshot()
    case("换场后旧对白清空", len(snap["recent"]) == 0, str(len(snap["recent"])))
    case("换场后序号重置到当前", snap["slide"] == 0)
    case("换场后 sid 跟着换", snap["sid"] == "0002")

    view.reset()
    snap = view.snapshot()
    case("reset 清空", snap["recent"] == [] and snap["slide"] == -1 and
         view.slice_for() == "", str(snap["recent"]))

    print("-" * 56)
    print("%d/%d 通过" % (sum(OK), len(OK)))
    shutil.rmtree(SANDBOX, ignore_errors=True)
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
