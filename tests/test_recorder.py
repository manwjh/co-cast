#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""记录流回归：写失败不能打断直播，但必须留痕并自动重试。

  python3 tests/test_recorder.py
"""

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from show.recorder import get, status  # noqa: E402

OK = []


def check(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + str(extra)) if extra else ""))


def _raises(exc, fn, *a) -> bool:
    try:
        fn(*a)
    except exc:
        return True
    except Exception:
        return False
    return False


def deletion_checks() -> None:
    """删一场：只认编号目录，当前场 / 路径穿越都要拦住。"""
    import shutil
    import show.recorder as R
    tmp = Path(tempfile.mkdtemp(prefix="rec-del-"))
    old = (R.SESSIONS, R.POINTER)
    R.SESSIONS = tmp
    R.POINTER = tmp / ".current.json"
    try:
        for n in ("0001", "0002"):
            d = tmp / n
            d.mkdir()
            (d / "meta.json").write_text('{"id": "%s"}' % n, "utf-8")
            (d / "audio.jsonl").write_text('{"type": "ai.said"}\n', "utf-8")
        R.POINTER.write_text('{"id": "0002"}', "utf-8")
        check("当前场不许删", _raises(ValueError, R.delete_session, "0002"))
        check("不存在的场次返回 False", R.delete_session("0003") is False)
        check("路径穿越被拒", R.delete_session("../0001") is False)
        check("删掉历史场次", R.delete_session("0001") is True
              and not (tmp / "0001").exists())
        check("当前场还在", (tmp / "0002").is_dir())
    finally:
        R.SESSIONS, R.POINTER = old
        shutil.rmtree(tmp, ignore_errors=True)


def current_session_checks() -> None:
    """指针必须比侧 meta 更可靠；写入必须是原子的。"""
    import shutil
    from unittest.mock import patch
    import show.recorder as R
    tmp = Path(tempfile.mkdtemp(prefix="rec-cur-"))
    old = (R.SESSIONS, R.POINTER)
    R.SESSIONS = tmp
    R.POINTER = tmp / ".current.json"
    try:
        d = tmp / "0001"
        d.mkdir()
        R.POINTER.write_text(json.dumps({"id": "0001", "title": "当前场"}), "utf-8")
        (d / "meta.json").write_text("{broken", "utf-8")
        got = R.current_session()
        check("侧 meta 坏 JSON 仍按指针保留当前场",
              got.get("id") == "0001" and got.get("title") == "当前场", str(got))
        check("坏 meta 下仍不能删当前场",
              _raises(ValueError, R.delete_session, "0001") and d.is_dir())
        (d / "meta.json").write_text(
            json.dumps({"title": "新标题", "subtitle": "x"}), "utf-8")
        check("侧 meta 正常时覆盖指针字段",
              R.current_session().get("title") == "新标题")

        target = tmp / "atomic.json"
        target.write_text('{"v": 1}', "utf-8")
        with patch.object(R.os, "replace", side_effect=OSError("boom")):
            try:
                R._write_json(target, {"v": 2})
                failed = False
            except OSError:
                failed = True
        check("原子写失败不破坏旧文件",
              failed and target.read_text("utf-8") == '{"v": 1}')
    finally:
        R.SESSIONS, R.POINTER = old
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="rec-"))
    r = get("audio", "test")
    r.session_id = "t1"
    r.t0 = time.time()
    r._last_check = time.time()
    r.path = tmp / "audio.jsonl"

    r.emit("x", a=1)
    check("正常写入", (tmp / "audio.jsonl").read_text("utf-8").count("\n") == 1)
    check("status 可见", (status().get("audio") or {}).get("rows") == 1, str(status()))

    r.path = tmp / "nope" / "audio.jsonl"        # 目录不存在 → 写失败
    r.emit("x", a=2)
    check("写失败不抛异常", True)
    check("写失败置 broken", r.broken is True)
    check("失败不增加行数", r.n == 1, r.n)

    r.path = tmp / "audio.jsonl"
    r._retry_at = 0.0                            # 模拟 30s 已过
    r.emit("x", a=3)
    check("重试后自愈", r.broken is False, r.broken)
    check("自愈后继续写", (tmp / "audio.jsonl").read_text("utf-8").count("\n") == 2)
    check("status 反映行数", (status().get("audio") or {}).get("rows") == 2)

    current_session_checks()
    deletion_checks()

    print("-" * 54)
    print("%d/%d 通过" % (sum(OK), len(OK)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
