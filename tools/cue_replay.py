#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线回放：把一串台词喂给自动翻图，看它会在哪句翻到哪张。

  python3 tools/cue_replay.py --session 0009 "先看单价，3 美元" "参数是 660 亿"
  python3 tools/cue_replay.py --session 0009 --file script.txt

跑在临时沙盒里（复制本场 slides.json，state 指到临时文件），
不改真实场次、不改正在播的状态。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OK = "✓"
NO = "·"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", "-s", default="0009")
    ap.add_argument("--file", "-f", default="")
    ap.add_argument("--dwell", type=float, default=0.0,
                    help="两张之间至少隔几秒（回放默认 0，只看命中）")
    ap.add_argument("lines", nargs="*")
    a = ap.parse_args()

    src = ROOT / "sessions" / a.session
    if not (src / "slides.json").exists():
        print("没有 %s/slides.json" % src)
        return 2
    lines = list(a.lines)
    if a.file:
        lines += [x.strip() for x in Path(a.file).read_text("utf-8").splitlines()
                  if x.strip()]

    tmp = Path(tempfile.mkdtemp(prefix="cue-replay-"))
    try:
        dst = tmp / "sessions" / a.session
        dst.mkdir(parents=True)
        shutil.copy2(src / "slides.json", dst / "slides.json")
        (tmp / "sessions" / ".current.json").write_text(json.dumps({
            "id": a.session, "no": int(a.session), "started": 0,
            "started_at": "2026-12-07T00:00:00", "title": "回放",
        }), "utf-8")
        os.environ["LIVE_SESSIONS_DIR"] = str(tmp / "sessions")
        os.environ["LIVE_STATE_FILE"] = str(tmp / "state.json")
        os.environ["LIVE_IN_PROCESS"] = "1"
        os.environ["LIVE_AUTOCUE_DWELL"] = str(a.dwell)
        os.environ["LIVE_AUTOCUE_COOLDOWN"] = "0"

        from app import state as _st
        from show import cues

        _st.update(phase="live", scene="dual")
        cues.reset()
        spec = json.loads((dst / "slides.json").read_text("utf-8"))
        total = len(spec.get("slides") or [])
        print("回放 %s · %d 张图" % (a.session, total))
        print("-" * 60)
        for line in lines:
            before = cues.status()["index"]
            hit = cues.feed(line, True, "王哥", True)
            idx = cues.status()["index"]
            mark = OK if hit else NO
            tail = ""
            if hit:
                tail = "  →  第 %d 张：%s" % (
                    idx + 1,
                    spec["slides"][idx].get("title") or spec["slides"][idx].get("kicker", ""))
            print("%s %s%s" % (mark, line[:52], tail))
        print("-" * 60)
        print("最终：第 %d / %d 张" % (cues.status()["index"] + 1, total))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
