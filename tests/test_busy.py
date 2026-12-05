#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""busy finish：同 token 已有会话时应停止自动重连。

  python3 tests/test_busy.py
"""

import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.e2e.runner import run_case  # noqa: E402

OK, BAD = [], []


def ok(m, e=""):
    OK.append(True)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(True)
    print("  ✗ " + m + (("  " + e) if e else ""))


def main():
    scenario = json.loads(
        (ROOT / "tests/e2e/scenarios/cassette_busy.json").read_text("utf-8"))
    out = Path(tempfile.mkdtemp(prefix="busy-e2e-"))
    try:
        r = asyncio.run(run_case(scenario, engine="cassette", keep=True,
                                 out_root=out))
    finally:
        shutil.rmtree(out, ignore_errors=True)
    for c in r["checks"]:
        (ok if c["ok"] else bad)(c["name"], c["detail"])
    print("-" * 56)
    print("%d 通过，%d 失败" % (sum(OK), len(BAD)))
    return 0 if r["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
