#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""委托结果库自测（show/delegation.py）：落库 / 切片 / 过期 / 取消 / 补报。

  python3 tests/test_delegation.py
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

SANDBOX = tempfile.mkdtemp(prefix="delegation-")
os.environ["LIVE_SESSIONS_DIR"] = os.path.join(SANDBOX, "sessions")
os.environ["LIVE_STATE_FILE"] = os.path.join(SANDBOX, "state.json")

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


CONTENT = "明天北京晴，18~26℃，北风 2 级。后天转多云。"


def main():
    sessions = Path(os.environ["LIVE_SESSIONS_DIR"])
    sid = "0001"
    (sessions / sid).mkdir(parents=True, exist_ok=True)
    (sessions / ".current.json").write_text(json.dumps({
        "id": sid, "no": 1, "started": time.time() - 300,
        "started_at": "2026-12-05T12:00:00", "title": "委托库单测",
    }), "utf-8")

    from show import delegation

    print("落库")
    print("-" * 54)
    did = "tc-abc123"
    row = delegation.put(did, task="查一下北京天气", status="ok",
                         content=CONTENT, conversation_id="conv-1")
    case("写了返回行", isinstance(row, dict))
    case("正文大小对", row and row["size_bytes"] == len(CONTENT.encode()), str(row and row["size_bytes"]))
    case("摘要默认取正文", row and "北京晴" in row["summary"])
    case("有效期 24h", row and abs(row["expires_at"] - row["created_at"] - delegation.TTL) < 2)
    p = sessions / sid / "delegations.jsonl"
    case("落成独立索引", p.exists())
    fp = sessions / sid / row["path"]
    case("正文单独落文件", fp.exists())
    case("正文权限 0600", (fp.stat().st_mode & 0o777) == 0o600,
         oct(fp.stat().st_mode & 0o777))
    case("get 拿得到", (delegation.get(did) or {}).get("id") == did)
    case("非法 id 不写", delegation.put("../x", content="x") is None)
    case("空 id 不写", delegation.put("", content="x") is None)

    print("切片（fetch 语义）")
    print("-" * 54)
    r = delegation.read(did, 0, 8)
    case("按上限切", r.get("ok") and len(r["content"].encode()) <= 8, repr(r.get("content")))
    case("截断标记", r.get("truncated") is True and isinstance(r.get("next_offset"), int))
    r2 = delegation.read(did, r["next_offset"], 1000)
    case("接着切能拼回", r["content"] + r2["content"] == CONTENT,
         repr(r["content"] + r2["content"]))
    case("到尾不截断", r2.get("truncated") is False and r2.get("next_offset") is None)
    case("total_bytes 是全量", r2.get("total_bytes") == len(CONTENT.encode()))
    big = "中文" * 100
    delegation.put("tc-big", content=big)
    rb = delegation.read("tc-big", 0, 5)          # 5 字节会被多字节字符吃掉
    case("不切坏多字节字符", rb.get("ok") and "�" not in rb["content"], repr(rb.get("content")))
    case("缺 id", delegation.read("nope").get("reason") == "not_found")

    print("摘要")
    print("-" * 54)
    long_text = "第一句话。" + "后面还有很长的内容。" * 40
    s = delegation.summary_of(long_text)
    case("摘要不超过 200 字", len(s) <= 200, "%d 字" % len(s))
    case("尽量断在句末", s.endswith("。"), repr(s[-6:]))

    print("取消 / 过期")
    print("-" * 54)
    got = delegation.cancel(did)
    case("取消返回新行", got is not None and got["status"] == "canceled")
    case("revision 变大", got and got["revision"] >= 2, str(got and got["revision"]))
    case("取消后 get 不到", delegation.get(did) is None)
    case("取消后正文删掉", not (sessions / sid / row["path"]).exists())
    case("取消后 fetch 回 not_found", delegation.read(did).get("reason") == "not_found")
    case("cancel 不存在的 id", delegation.cancel("nope") is None)

    delegation.put("tc-exp", content="会过期", ttl=1)
    time.sleep(1.2)
    case("过期后 get 不到（真过期）", delegation.get("tc-exp") is None)
    case("过期后 fetch 回 expired", delegation.read("tc-exp").get("reason") == "expired")
    n = delegation.sweep(now=time.time() + 10)
    case("清扫过期正文", n >= 1, "%d 个" % n)

    print("重连补报")
    print("-" * 54)
    delegation.put("tc-new", content="新的", conversation_id="conv-1")
    delegation.put("tc-old", content="旧的", conversation_id="conv-1")
    # 把 tc-old 的 created_at 改成 20 分钟前（模拟窗口外）
    idx = sessions / sid / "delegations.jsonl"
    rows = [json.loads(x) for x in idx.read_text("utf-8").splitlines() if x.strip()]
    with open(idx, "w", encoding="utf-8") as f:
        for r3 in rows:
            if r3["id"] == "tc-old":
                r3["created_at"] -= 1200
            f.write(json.dumps(r3, ensure_ascii=False) + "\n")
    ids = [x["id"] for x in delegation.recent(600, conversation_id="conv-1")]
    case("只补窗口内的", ids == ["tc-new"], str(ids))
    case("换 conversation 不补",
         delegation.recent(600, conversation_id="conv-2") == [])
    ids2 = [x["id"] for x in delegation.recent(600)]
    case("同一 id 只出一条", len(ids2) == len(set(ids2)), str(ids2))
    # 被 fetch 过的不再补报（契约 §5.3.5）
    case("标记已取回", delegation.touch_fetched("tc-new") is True)
    case("取回后不再补报",
         "tc-new" not in [x["id"] for x in delegation.recent(600)],
         str([x["id"] for x in delegation.recent(600)]))
    case("取回后仍可 fetch", delegation.get("tc-new") is not None)

    shutil.rmtree(SANDBOX, ignore_errors=True)
    print("-" * 54)
    print("%d 通过，%d 失败" % (len(OK), OK.count(False)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
