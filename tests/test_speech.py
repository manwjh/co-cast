#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""语音段自测（show/speech.py）：落盘 / 读回 / 脏数据拒绝 / 无场次不假装成功。

  python3 tests/test_speech.py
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

SANDBOX = tempfile.mkdtemp(prefix="speech-")
os.environ["LIVE_SESSIONS_DIR"] = os.path.join(SANDBOX, "sessions")
os.environ["LIVE_STATE_FILE"] = os.path.join(SANDBOX, "state.json")

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


def main():
    sessions = Path(os.environ["LIVE_SESSIONS_DIR"])
    sid = "0001"
    (sessions / sid).mkdir(parents=True, exist_ok=True)
    (sessions / ".current.json").write_text(json.dumps({
        "id": sid, "no": 1, "started": time.time() - 300,
        "started_at": "2026-12-05T12:00:00", "title": "语音段单测",
    }), "utf-8")

    from show import speech

    print("落盘与读回")
    print("-" * 54)
    r = speech.append(1200, 3400, frames=110, vad_t0_ms=1250, vad_t1_ms=3400)
    case("写了返回行", isinstance(r, dict), str(r)[:60])
    case("时长算对", r and r.get("ms") == 2200, str(r and r.get("ms")))
    case("保留 VAD 边界", r and r.get("vad_t0_ms") == 1250)
    p = sessions / sid / "speech.jsonl"
    case("落成独立文件", p.exists() and p.name == "speech.jsonl")
    row = json.loads(p.read_text("utf-8").splitlines()[0])
    case("行里有 type", row.get("type") == "speech", str(row.get("type")))
    case("行里有相对开播的毫秒", row.get("t0_ms") == 1200 and row.get("t1_ms") == 3400)

    rows = speech.rows()
    case("读回来一段", len(rows) == 1, "%d 条" % len(rows))
    case("旧 → 新", rows[0].get("t0_ms") == 1200)

    print("脏数据 / 边界")
    print("-" * 54)
    case("倒序不写", speech.append(5000, 4999) is None)
    case("空值不写", speech.append(None, 100) is None)
    case("超短段照记", (speech.append(9000, 9010) or {}).get("ms") == 10)
    case("条数对", len(speech.rows()) == 2, "%d 条" % len(speech.rows()))
    case("limit 生效", len(speech.rows(limit=1)) == 1)
    # 混一行别的流进来，别把 audio.jsonl 的行当语音段
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "user.said", "text": "混进来的"}) + "\n")
    case("只认 speech 行", all(r.get("type") == "speech" for r in speech.rows(50)))

    print("没场次")
    print("-" * 54)
    (sessions / ".current.json").write_text(json.dumps({"id": "", "no": 0}), "utf-8")
    case("没场次不假装成功", speech.append(1, 2) is None)
    case("没场次读回为空", speech.rows() == [])

    shutil.rmtree(SANDBOX, ignore_errors=True)
    print("-" * 54)
    print("%d 通过，%d 失败" % (len(OK), OK.count(False)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
