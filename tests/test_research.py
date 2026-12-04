#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本场资料库自测：写入 / 读取 / 拼提示块。不联网、不起服务。

  python3 tests/test_research.py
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

SANDBOX = tempfile.mkdtemp(prefix="research-")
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
        "id": sid, "no": 1, "started": time.time(),
        "started_at": "2026-12-04T12:00:00", "title": "单测",
    }), "utf-8")

    from show import research

    case("空库不拼块", research.block() == "")

    research.append("查询深圳天气", "深圳未来三天晴，18-25℃", elapsed=12.3)
    research.append("查询上证指数", "上证 3636.71，跌 0.4%", elapsed=22.5)
    research.append("空结果不记", "   ")

    rs = research.rows()
    case("两条都记下了", len(rs) == 2, "%d 条" % len(rs))
    case("旧→新排序", (rs[0].get("task") or "") == "查询深圳天气", rs[0].get("task", ""))
    case("耗时落盘", rs[1].get("elapsed") == 22.5, str(rs[1].get("elapsed")))

    b = research.block()
    case("块里有资料", "深圳未来三天晴" in b and "上证 3636.71" in b)
    case("新的在前", b.index("上证 3636.71") < b.index("深圳未来三天晴"))
    case("标明可引用", "可以当作事实引用" in b)

    p = sessions / sid / "research.jsonl"
    case("落成独立文件", p.exists() and p.name == "research.jsonl")

    shutil.rmtree(SANDBOX, ignore_errors=True)
    print("-" * 54)
    print("%d 通过，%d 失败" % (len(OK), OK.count(False)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
