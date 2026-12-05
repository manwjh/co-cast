#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""音频 E2E 场景执行器。

  python3 tools/audio_e2e.py --list
  python3 tools/audio_e2e.py                          # mock，跑全部场景
  python3 tools/audio_e2e.py --case clean_stream
  python3 tools/audio_e2e.py --engine real --case clean_stream   # 需 rtc.json

L1（mock）不联网、可进 CI；real 用 .private/rtc.json 的凭据，会产生云端会话。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.e2e.runner import ARTIFACTS, cases_for, load_cases, run_all  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="音频 E2E 场景执行器")
    ap.add_argument("--list", action="store_true", help="列出场景")
    ap.add_argument("--case", action="append", default=[], help="只跑指定 id（可多次）")
    ap.add_argument("--engine", choices=("mock", "real", "cassette"), default="mock")
    ap.add_argument("--preflight", action="store_true",
                    help="开播前检查：真实引擎 + real_clean（需先生成 TTS 语料）")
    ap.add_argument("--keep", action="store_true", help="保留临时沙盒")
    ap.add_argument("--out", default=str(ARTIFACTS), help="artifacts 根目录")
    a = ap.parse_args()

    if a.preflight:
        a.engine = "real"
        a.case = a.case or ["real_clean"]
        print("开播前音频检查：真实引擎 · real_clean")
    cases = load_cases()
    if a.list:
        for c in cases:
            print("%-18s %s" % (c["id"], c.get("title", "")))
        return 0
    if a.case:
        want = set(a.case)
        cases = [c for c in cases if c["id"] in want]
        missing = want - {c["id"] for c in cases}
        if missing:
            print("未知场景：%s" % ", ".join(sorted(missing)), file=sys.stderr)
            return 2
    cases = cases_for(cases, a.engine)
    if not cases:
        print("没有匹配 %s 的场景" % a.engine, file=sys.stderr)
        return 2
    return asyncio.run(run_all(cases, engine=a.engine, keep=a.keep,
                               out_root=Path(a.out)))


if __name__ == "__main__":
    raise SystemExit(main())
