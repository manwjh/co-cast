#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""状态缓存契约：只读副本、写入立即失效、可显式失效。

  python3 tests/test_state_cache.py
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = tempfile.mkdtemp(prefix="state-cache-")
os.environ["LIVE_STATE_FILE"] = os.path.join(TMP, "state.json")
os.environ["LIVE_IN_PROCESS"] = "1"

from app import state  # noqa: E402

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


def main():
    print("state.cached 契约")
    print("-" * 54)
    try:
        state.invalidate()
        d = state.cached()
        case("返回 dict", isinstance(d, dict))
        d["phase"] = "tampered"
        case("调用方改副本不影响缓存", state.cached().get("phase") != "tampered",
             state.cached().get("phase"))

        state.update(phase="live")
        case("本进程写后立即可见", state.cached().get("phase") == "live",
             state.cached().get("phase"))

        # 外部写（绕过 update）最多晚 TTL；ttl=0 强制重读
        state.STORE.write_text(
            '{"phase": "pause", "rev": 1, "ts": 0}', "utf-8")
        case("ttl=0 强制重读", state.cached(ttl=0).get("phase") == "pause",
             state.cached(ttl=0).get("phase"))

        state.invalidate()
        case("显式失效后重读", state.cached().get("phase") == "pause")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)

    print("-" * 54)
    print("%d/%d 通过" % (sum(OK), len(OK)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
