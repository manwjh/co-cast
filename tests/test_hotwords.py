#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本场包自测（show/pack.py）：热词 schema / variants / 权重 / 冻结清单。

  python3 tests/test_hotwords.py
"""

import json
import sys
import time
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from show import pack, prepared, publish  # noqa: E402

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


def _row(path, obj):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


PREP = """## 热词
AIDF｜AI Delivery Fellowship, AiDF｜课程｜5
XKnot｜xknot, X-not｜产品｜4
半双工｜半双攻｜术语｜3
"""


def main():
    tmp = Path(tempfile.mkdtemp(prefix="pack-"))
    s1 = tmp / "s1"
    s1.mkdir()
    _row(s1 / "prep.jsonl", {"who": "王哥", "text": PREP, "kind": "text"})

    print("热词 schema")
    print("-" * 54)
    entries = pack.extract_entries("s1", tmp)
    by = {e["canonical"]: e for e in entries}
    case("显式热词入表", "AIDF" in by and "XKnot" in by and "半双工" in by, str(list(by)))
    case("带 variants", "AiDF" in by["AIDF"]["variants"])
    case("带类别", by["XKnot"]["kind"] == "产品")
    case("带权重", by["AIDF"]["weight"] == 5.0)
    case("权重排序", [e["canonical"] for e in entries][:3] == ["AIDF", "XKnot", "半双工"],
         str([e["canonical"] for e in entries]))

    saved = pack.save_entries("s1", tmp)
    case("落盘为对象 schema", isinstance(saved[0], dict) and (s1 / "hotwords.json").exists())
    loaded = pack.load_entries("s1", tmp)
    case("读回一致", [e["canonical"] for e in loaded] == [e["canonical"] for e in entries])
    case("canonical 列表", pack.canonical_terms(loaded)[0] == "AIDF")

    print("归一")
    print("-" * 54)
    fixed = pack.apply_fixes("xknot 和 X-not 和 aidf", None, tmp, sid="s1")
    case("英文 variants 归一", "xknot" not in fixed and "X-not" not in fixed
         and "aidf" not in fixed, fixed)
    case("中文显式误听归一", pack.apply_fixes("半双攻", None, tmp, sid="s1") == "半双工")
    case("中文不做模糊匹配", pack.apply_fixes("半双功", ["半双工"], tmp)[:3] == "半双功")

    print("兼容旧格式")
    print("-" * 54)
    (s1 / "hotwords.json").write_text('["AIDF", "RAG"]', "utf-8")
    legacy = pack.load_entries("s1", tmp)
    case("list[str] 能读", [e["canonical"] for e in legacy] == ["AIDF", "RAG"])

    print("简报编译")
    print("-" * 54)
    # 预研样本的 as_of 必须落在当下：写死日期 + TTL 6h，过了那天这条用例就自然腐烂。
    as_of = time.strftime("%Y-%m-%dT%H:%M", time.localtime())
    src = """## 本场主线
讲模型。
## 分段
开场｜划界｜一句话｜3
模型｜讲原理｜对比表｜8
## 观点库
参数越大越强｜规模不换任务｜小模型反例｜够用就行
迷信顶级模型｜不负责想清楚｜模糊需求反例｜先问清
## 要聊的点
- 只讲模型层
## 观众可能问
- 开源免费吗 → 权重免费，显卡不免费
## 不要碰
- 融资
## 预研
OpenAI 最近新闻｜截至今天上午，OpenAI 没有重大发布｜OpenAI｜__AS_OF__｜6｜https://example.com
## 取舍
- 保留：模型层
- 丢弃：提示词 / RAG（后续收窄）
""".replace("__AS_OF__", as_of)
    brief, outline, claims = pack.split_brief(src)
    case("剥掉分段/观点库", "## 分段" not in brief and "## 观点库" not in brief)
    case("保留主线", "## 本场主线" in brief)
    case("outline 解析", len(outline) == 2 and outline[1]["minutes"] == 8.0)
    case("claims 解析", len(claims) == 2 and claims[0]["counter"] == "小模型反例")
    cards = pack.cards_from_outline(outline)
    case("卡片来自分段", len(cards) == 2 and cards[0]["title"] == "开场", str(cards))

    brief2, outline2, claims2, pre, trade = pack.split_all(src)
    case("预研拆出", len(pre) == 1 and "OpenAI" in pre[0]["entities"], str(pre))
    case("取舍拆出", any("丢弃" in x for x in trade), str(trade))
    case("brief 不含预研/取舍", "## 预研" not in brief2 and "## 取舍" not in brief2)
    prepared.save(pre, "s3", tmp)
    hit = prepared.find("OpenAI 最近有什么新闻", "s3", tmp)
    case("预研命中", bool(hit) and "OpenAI" in hit.get("entities", []), str(hit))
    case("预研 block", "【预研" in prepared.block(3, "s3", tmp))
    case("不同角度不硬答", prepared.find("OpenAI 创始人最近怎么了", "s3", tmp) is None)
    old = dict(pre[0])
    old["expires_at"] = 0
    prepared.save([old], "s4", tmp)
    case("过期预研不命中", prepared.find("OpenAI 新闻", "s4", tmp) is None)
    prepared.save([{"question": "AI 新闻", "answer": "x", "entities": ["AI"],
                    "expires_at": time.time() + 3600}], "s5", tmp)
    case("实体按词边界", prepared.find("said something", "s5", tmp) is None)
    case("实体正常命中", prepared.find("AI 最近新闻", "s5", tmp) is not None)

    s3 = tmp / "s3"
    s3.mkdir(exist_ok=True)
    (s3 / "meta.json").write_text(json.dumps({
        "id": "s3", "title": "编译场", "subtitle": "副标题",
        "started_at": "2026-12-07T10:00:00",
    }, ensure_ascii=False), "utf-8")
    b, cs = pack.compile_brief("s3", src, None, tmp)
    case("brief 身份行", b.startswith("本场：") and (s3 / "brief.md").exists())
    case("outline 落盘", len(json.loads((s3 / "outline.json").read_text("utf-8"))) == 2)
    case("claims 落盘", len((s3 / "claims.jsonl").read_text("utf-8").splitlines()) == 2)
    case("cards 落盘", len(json.loads((s3 / "cards.json").read_text("utf-8"))) == 2)
    case("预研落盘", (s3 / "prepared.jsonl").exists())
    case("取舍落盘", (s3 / "tradeoffs.json").exists())
    r3 = pack.compile_pack("s3", tmp)
    case("manifest 计入预研", r3["prepared"] == 1 and r3["outline"] == 2 and r3["claims"] == 2, str(r3))
    publish.snapshot("s3", tmp)
    (s3 / "brief.md").write_text("坏", "utf-8")
    publish.restore("s3", tmp)
    case("发布回退", (s3 / "brief.md").read_text("utf-8").startswith("本场："))

    print("渲染截断")
    print("-" * 54)
    from show import distill
    rows = [{"who": "王哥", "text": "旧" * 4000},
            {"who": "王哥", "text": "最新一句"}]
    case("render 保留最新", "最新一句" in distill.render(rows))

    print("手动增删")
    print("-" * 54)
    pack.add_manual("XKnot", ["x-not"], "产品", sid="s1", sessions=tmp)
    case("手动加在最前", pack.load_entries("s1", tmp)[0]["canonical"] == "XKnot")
    case("手动加带 variants", any(v.lower() == "x-not" for v in pack.load_entries("s1", tmp)[0]["variants"]))
    pack.remove_manual("XKnot", sid="s1", sessions=tmp)
    case("手动删掉", "XKnot" not in pack.canonical_terms(pack.load_entries("s1", tmp)))
    pack.save_entries("s1", tmp)
    case("自动抽取不复活", "XKnot" not in pack.canonical_terms(pack.load_entries("s1", tmp)))
    pack.add_manual("XKnot", sid="s1", sessions=tmp)
    case("再加回来", "XKnot" in pack.canonical_terms(pack.load_entries("s1", tmp)))
    case("edits 落盘", (s1 / "hotwords.edits.json").exists())

    print("开播冻结")
    print("-" * 54)
    (s1 / "meta.json").write_text(json.dumps({
        "id": "s1", "title": "测试场", "subtitle": "副标题", "topics": ["AI"],
        "started_at": "2026-12-07T10:00:00",
    }, ensure_ascii=False), "utf-8")
    (s1 / "brief.md").write_text("## 本场主线\n讲一件事。\n", "utf-8")
    (s1 / "cards.json").write_text('[{"title": "a"}]', "utf-8")
    pack.save_entries("s1", tmp)
    r = pack.compile_pack("s1", tmp)
    manifest = json.loads((s1 / "pack.json").read_text("utf-8"))
    case("manifest 落盘", (s1 / "pack.json").exists() and manifest["version"] == 1)
    case("manifest 字段", manifest["hotwords"] == 3 and manifest["cards"] == 1,
         str(manifest))
    case("身份行进简报", (s1 / "brief.md").read_text("utf-8").startswith("本场："))
    case("无身份警告", not any("缺标题" in w for w in manifest["warnings"]),
         str(manifest["warnings"]))
    case("无主线警告", not any("本场主线" in w for w in manifest["warnings"]))

    s2 = tmp / "s2"
    s2.mkdir()
    (s2 / "meta.json").write_text(json.dumps({"id": "s2", "title": "空场",
                                              "subtitle": "没准备",
                                              "started_at": "2026-12-07T10:00:00"}), "utf-8")
    r2 = pack.compile_pack("s2", tmp)
    case("空简报有警告", any("简报为空" in w for w in r2["warnings"]),
         str(r2["warnings"]))

    print("-" * 54)
    print("%d 通过，%d 失败" % (len(OK), sum(1 for x in OK if not x)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
