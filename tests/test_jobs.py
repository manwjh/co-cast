#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""任务账本（show/jobs.py）自测：落行 / p50 / p95 / 坏行容错。

  python3 tests/test_jobs.py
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

SANDBOX = tempfile.mkdtemp(prefix="jobs-")
os.environ["LIVE_SESSIONS_DIR"] = os.path.join(SANDBOX, "sessions")
os.environ["LIVE_STATE_FILE"] = os.path.join(SANDBOX, "state.json")
os.environ["LIVE_IN_PROCESS"] = "1"

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


def _session(sid="0001"):
    sessions = Path(os.environ["LIVE_SESSIONS_DIR"])
    (sessions / sid).mkdir(parents=True, exist_ok=True)
    (sessions / ".current.json").write_text(json.dumps({
        "id": sid, "no": 1, "started": time.time() - 60,
        "started_at": "2026-12-07T12:00:00", "title": "账本单测",
    }), "utf-8")
    return sid


def main():
    sid = _session()
    from show import jobs

    print("落账")
    print("-" * 54)
    for ms in (100, 200, 300, 400, 500):
        jobs.record("delegate", "查一下第 %d 条" % ms, ms, "ok")
    jobs.record("prep", "展开准备", 9000, "ok")
    st = jobs.stats()
    case("总数对", st["total"] == 6, str(st["total"]))
    case("按 kind 分组", set(st["kinds"]) == {"delegate", "prep"}, str(set(st["kinds"])))
    d = st["kinds"]["delegate"]
    case("delegate n=5", d["n"] == 5)
    case("p50 取中位", d["p50"] == 300, str(d["p50"]))
    case("p95 取尾部", d["p95"] == 500, str(d["p95"]))
    case("max 对", d["max"] == 500)
    case("最近有记录", len(st["recent"]) == 6 and st["recent"][-1]["ms"] == 9000)
    case("正文只留前 200 字", len(jobs.rows()[-6]["task"]) <= 200)

    print("容错")
    print("-" * 54)
    p = Path(os.environ["LIVE_SESSIONS_DIR"]) / sid / "jobs.jsonl"
    with open(p, "a", encoding="utf-8") as f:
        f.write("这不是 json\n")
        f.write('{"kind":"delegate","ms":"bad"}\n')
    st = jobs.stats()
    case("坏行跳过不炸", st["total"] == 6, str(st["total"]))
    case("空场次不炸", jobs.stats("9999")["total"] == 0)

    print("-" * 56)
    print("%d/%d 通过" % (sum(OK), len(OK)))
    shutil.rmtree(SANDBOX, ignore_errors=True)
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
