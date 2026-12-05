#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tail_jsonl 契约：只读尾部、顺序保持、边界不炸。

  python3 tests/test_jsonl_tail.py
"""

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from show.recorder import tail_jsonl  # noqa: E402

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


def main():
    d = Path(tempfile.mkdtemp(prefix="jsonl-tail-"))
    try:
        p = d / "a.jsonl"
        p.write_text("\n".join("line%d" % i for i in range(100)) + "\n", "utf-8")
        case("读尾部 N 行", tail_jsonl(p, 10) == ["line%d" % i for i in range(90, 100)],
             str(tail_jsonl(p, 10)[:2]))
        case("顺序旧→新", tail_jsonl(p, 5)[-1] == "line99")
        case("limit 超过行数", len(tail_jsonl(p, 500)) == 100)
        case("空文件不炸", tail_jsonl(d / "e.jsonl") == [])

        u = d / "u.jsonl"
        u.write_bytes("中文：你好\n最后一行没有换行".encode("utf-8"))
        got = tail_jsonl(u, 1)
        case("UTF-8 + 无结尾换行", got == ["最后一行没有换行"], str(got))

        one = d / "one.jsonl"
        one.write_text('{"a":1}\n{"a":2}\n', "utf-8")
        case("保留原始 JSON 行", tail_jsonl(one, 1) == ['{"a":2}'])
    finally:
        shutil.rmtree(d, ignore_errors=True)

    print("-" * 56)
    print("%d/%d 通过" % (sum(OK), len(OK)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
