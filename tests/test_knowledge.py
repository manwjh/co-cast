#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本轮知识库自测：先查库、按相关度排序、查到的存回本地、重复不重存。

  python3 tests/test_knowledge.py
"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SANDBOX = tempfile.mkdtemp(prefix="knowledge-")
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
        "started_at": "2026-12-05T12:00:00", "title": "知识库单测",
    }), "utf-8")
    (sessions / sid / "meta.json").write_text(json.dumps({
        "id": sid, "no": 1, "started": time.time(), "title": "知识库单测",
    }), "utf-8")

    from show import knowledge, research

    print("空库")
    print("-" * 54)
    case("没材料不拼块", knowledge.block("上证指数现在多少") == "")
    case("没材料查不到", knowledge.best("上证指数") is None)
    case("条数为 0", knowledge.size() == 0)

    print("先查库 / 相关度排序")
    print("-" * 54)
    research.append("查询深圳天气", "深圳未来三天晴，18-25℃", elapsed=12.3)
    research.append("查询上证指数", "上证 3636.71，跌 0.4%", elapsed=22.5)
    research.append("本场主推什么", "主推复盘：三个指数各讲一支", elapsed=9.0)

    b = knowledge.block("现在上证指数多少")
    case("块里有知识库抬头", "本轮知识库" in b and "先查这里" in b)
    case("相关的排第一", b.index("上证 3636.71") < b.index("深圳未来三天晴"),
         b.splitlines()[2][:40] if len(b.splitlines()) > 2 else "")
    case("标了时间", "分钟前" in b or "刚刚" in b)
    case("提示先库后搜", "才去搜" in b)

    case("size 数得对", knowledge.size() == 3, str(knowledge.size()))
    case("best 命中天气", "深圳未来三天晴" in ((knowledge.best("深圳天气怎么样") or {}).get("text") or ""))
    case("best 命中指数（问句长也认）",
         "上证 3636.71" in ((knowledge.best("现在上证指数多少") or {}).get("text") or ""))
    case("best 不乱配", knowledge.best("量子计算原理") is None)

    print("存回本地 / 去重")
    print("-" * 54)
    case("新结论写进去", knowledge.remember("查询美元汇率", "美元兑人民币 7.12") is True)
    case("条数 +1", knowledge.size() == 4, str(knowledge.size()))
    case("同样的答案不重存",
         knowledge.remember("查询美元汇率", "美元兑人民币 7.12") is False)
    case("只多了空白的也不重存",
         knowledge.remember("美元汇率", " 美元兑人民币 7.12 ") is False)
    case("空答案不存", knowledge.remember("查询汇率", "   ") is False)

    hit = knowledge.recent("查询上证指数")
    case("同问可复用", bool(hit) and "3636.71" in hit["text"],
         "age=%.0fs" % (hit["age"] if hit else -1))
    case("不同问题不复用", knowledge.recent("查询黄金价格") is None)
    case("窗口外不复用", knowledge.recent("查询上证指数", within=0) is None)
    case("条数没变", knowledge.size() == 4, str(knowledge.size()))

    rs = research.rows(limit=10)
    case("落盘是 research.jsonl", (sessions / sid / "research.jsonl").exists())
    case("研究行数是 4", len(rs) == 4, "%d 条" % len(rs))

    # 跨场次：上一场的答案不能混进这一场
    other = "0002"
    (sessions / other).mkdir(parents=True, exist_ok=True)
    (sessions / other / "research.jsonl").write_text(json.dumps({
        "type": "research", "sid": other, "task": "上一场",
        "result": "上一场的答案", "t": 1.0,
    }) + "\n", "utf-8")
    case("别场结论不混入", "上一场的答案" not in knowledge.block("上一场答案", sid=sid))
    case("按 sid 能读别场", "上一场的答案" in knowledge.block("上一场答案", sid=other))

    print("简报 / 准备 / 笔记也进库")
    print("-" * 54)
    (sessions / sid / "brief.md").write_text(
        "## 本场主线\n复盘今天三个指数\n", "utf-8")
    # prep.append 写的是 epoch（不是相对场次的秒数），两种都要能还原成「多久前」
    (sessions / sid / "prep.jsonl").write_text(
        json.dumps({"t": time.time() - 600, "who": "王哥",
                    "text": "重点讲成交量", "kind": "text"}, ensure_ascii=False) + "\n"
        + json.dumps({"t": time.time() - 600, "who": "导演",
                      "text": "导演的展开建议ABC", "kind": "text"},
                     ensure_ascii=False) + "\n", "utf-8")
    b2 = knowledge.block("这场的重点是什么")
    case("简报进库", "复盘今天三个指数" in b2)
    case("准备记录进库", "重点讲成交量" in b2)
    case("导演建议不当材料", "导演的展开建议ABC" not in b2)
    case("来源标了", "[简报·" in b2 and "[准备·" in b2)
    case("准备时间按墙钟算", "10 分钟前" in b2)

    # 笔记是「听到的」，来源可能不确定：可以进库当线索，但不能被当成结论引用
    (sessions / sid / "notes.jsonl").write_text(json.dumps({
        "t": 6.0, "who": None, "text": "有人提过一嘴：周五可能休市",
        "kind": "transcript", "known": False,
    }) + "\n", "utf-8")
    b3 = knowledge.block("周五休市吗")
    case("笔记进库当线索", "周五可能休市" in b3)
    case("笔记标明来源存疑", "[笔记·来源存疑" in b3)
    case("本地兜底不拿笔记当答案", knowledge.best("周五休市吗") is None)

    # 可引用答案不能被高分准备/笔记挤出候选：best 先筛类型，再截前 3
    crowd = "珠三角低空经济试点城市名单"
    with (sessions / sid / "prep.jsonl").open("a", encoding="utf-8") as f:
        for _ in range(4):
            f.write(json.dumps({"t": time.time(), "who": "王哥",
                                "text": crowd, "kind": "text"},
                               ensure_ascii=False) + "\n")
    research.append("低空经济试点", "深圳、广州、珠海入选低空经济试点")
    hit = knowledge.best(crowd)
    case("准备条目挤不掉可引用答案",
         bool(hit) and hit.get("kind") == "查" and "深圳" in (hit.get("text") or ""),
         str(hit and hit.get("kind")))

    print("拼进导演 prompt")
    print("-" * 54)
    from show import director
    import app.brain as brain

    seen = {}

    async def fake_ask(prompt, *, purpose="ask", brief=None):
        seen["prompt"] = prompt
        return "上证 3636.71，跌 0.4%"

    real = brain.ask
    brain.ask = fake_ask
    try:
        kb = knowledge.block("现在上证指数多少")
        out = asyncio.run(director.answer("现在上证指数多少", "本场上下文", kb=kb))
    finally:
        brain.ask = real
    p = seen.get("prompt", "")
    case("导演拿到知识库", "上证 3636.71" in p and "本轮知识库" in p)
    case("任务也在 prompt 里", "现在上证指数多少" in p)
    case("规则是先库后搜", "先查本轮知识库" in p or "先用库里的内容回答" in p)
    case("原样回导演结论", out.startswith("上证 3636.71"), out[:20])

    shutil.rmtree(SANDBOX, ignore_errors=True)
    print("-" * 54)
    print("%d 通过，%d 失败" % (len(OK), OK.count(False)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
