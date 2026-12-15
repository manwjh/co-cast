#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动翻图（show/cues.py）自测：命中 / 只前进 / 停留 / 人工接管 / 换场。

  python3 tests/test_cues.py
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

SANDBOX = tempfile.mkdtemp(prefix="cues-")
os.environ["LIVE_SESSIONS_DIR"] = os.path.join(SANDBOX, "sessions")
os.environ["LIVE_STATE_FILE"] = os.path.join(SANDBOX, "state.json")
os.environ["LIVE_IN_PROCESS"] = "1"
os.environ["LIVE_AUTOCUE"] = "1"
os.environ["LIVE_AUTOCUE_DWELL"] = "0"
os.environ["LIVE_AUTOCUE_COOLDOWN"] = "0"
os.environ["LIVE_AUTOCUE_HOLD"] = "30"

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


SLIDES = {
    "show": "测试场",
    "slides": [
        {"layout": "statement", "title": "开场", "cues": ["上次选模型", "榜单", "账单"]},
        {"layout": "bars", "title": "单价", "cues": ["单价", "3 美元", "Neon"]},
        {"layout": "ratio", "title": "参数", "cues": ["参数", "660 亿", "激活"]},
    ],
}


def _setup(sid="0003"):
    sessions = Path(os.environ["LIVE_SESSIONS_DIR"])
    d = sessions / sid
    d.mkdir(parents=True, exist_ok=True)
    (sessions / ".current.json").write_text(json.dumps({
        "id": sid, "no": int(sid), "started": time.time() - 60,
        "started_at": "2026-12-07T12:00:00", "title": "测试场",
    }), "utf-8")
    (d / "slides.json").write_text(json.dumps(SLIDES, ensure_ascii=False),
                                   "utf-8")
    return sid


def test_prepare():
    print("开播配图编译")
    print("-" * 54)
    from app import state as _st
    from show import cues, slides

    sid = "0004"
    sessions = Path(os.environ["LIVE_SESSIONS_DIR"])
    d = sessions / sid
    d.mkdir(parents=True, exist_ok=True)
    (sessions / ".current.json").write_text(json.dumps({
        "id": sid, "no": 4, "started": time.time(),
        "started_at": "2026-12-08T18:00:00", "title": "配图场",
    }), "utf-8")
    (d / "meta.json").write_text(json.dumps({"title": "配图场", "subtitle": "闭环"}), "utf-8")
    (d / "outline.json").write_text(json.dumps([
        {"title": "英伟达：谁来签字", "goal": "内控缺陷", "material": "NVIDIA 与 PwC"},
        {"title": "国产模型上国产卡", "goal": "跑通不说替代", "material": "MiniMax M4 上昇腾"},
    ], ensure_ascii=False), "utf-8")
    (d / "cards.json").write_text(json.dumps([
        {"kicker": "01", "title": "英伟达：谁来签字", "body": "内控缺陷"},
        {"kicker": "02", "title": "国产模型上国产卡", "body": "跑通不说替代"},
    ], ensure_ascii=False), "utf-8")
    (d / "hotwords.json").write_text(json.dumps([
        {"canonical": "NVIDIA", "variants": ["英伟达"]},
        {"canonical": "MiniMax M4", "variants": ["M4"]},
    ], ensure_ascii=False), "utf-8")

    def fake_render(render_sid, spec):
        files = []
        for i, slide in enumerate(spec["slides"], 1):
            p = Path(SANDBOX) / ("%s-%02d.png" % (render_sid, i))
            p.write_bytes(b"png")
            files.append(p)
        return files

    result = slides.prepare(sid, renderer=fake_render)
    spec = json.loads((d / "slides.json").read_text("utf-8"))
    case("生成两张幻灯片", result["count"] == 2 and len(spec["slides"]) == 2)
    case("幻灯片使用完整 outline 材料",
         spec["slides"][0]["body"] == "内控缺陷 · NVIDIA 与 PwC")
    case("从 outline 和热词生成 cues",
         "谁来签字" in spec["slides"][0]["cues"]
         and "NVIDIA" in spec["slides"][0]["cues"]
         and "MiniMax M4" in spec["slides"][1]["cues"])
    case("PNG 注册进素材带且不抢画面",
         len(_st.read().get("rundown") or []) == 2
         and _st.read().get("rundownIndex") == -1
         and _st.read().get("scene") != "media")

    _st.update(phase="live")
    cues.reset()
    case("生成后可被 ASR cue 自动翻图",
         cues.feed("先看 NVIDIA 谁来签字", True, "王哥", True) is True)
    case("自动上的是刚生成的 PNG",
         (_st.read().get("media") or {}).get("url") ==
         "/media/slides/0004-01-simple.png")

    from show import render_slides
    old_chrome = render_slides.CHROME
    try:
        render_slides.CHROME = "/definitely/missing/chrome"
        try:
            render_slides._shot(Path(SANDBOX) / "x.html", Path(SANDBOX) / "x.png")
            caught = None
        except BaseException as e:
            caught = e
        case("Chrome 缺失抛普通异常而不是退出进程",
             isinstance(caught, Exception) and not isinstance(caught, SystemExit))
    finally:
        render_slides.CHROME = old_chrome


def main():
    sid = _setup()
    from app import state as _st
    from show import cues, view

    _st.update(phase="live", scene="dual")
    cues.reset()

    print("命中与推进")
    print("-" * 54)
    case("非王哥不触发", cues.feed("上次选模型", True, "半拍", True) is False)
    case("未知归属不触发", cues.feed("上次选模型", True, None, False) is False)
    case("部分转写不触发", cues.feed("上次选模型", False, "王哥", True) is False)
    case("强 cue 翻第一张", cues.feed("我先说上次选模型的事", True, "王哥", True) is True)
    case("主画面上了第一张",
         (_st.read().get("media") or {}).get("url") ==
         "/media/slides/0003-01-statement.png")
    case("序号同步到视图", view.snapshot()["slide"] == 0)

    case("弱 cue 单个不翻", cues.feed("单价", True, "王哥", True) is False)
    case("弱+强一起翻第二张", cues.feed("看单价，3 美元", True, "王哥", True) is True)
    case("第二张上屏",
         (_st.read().get("media") or {}).get("url") ==
         "/media/slides/0003-02-bars.png")

    case("旧段 cue 不回头", cues.feed("榜单", True, "王哥", True) is False)
    case("第三张命中", cues.feed("参数是 660 亿激活", True, "王哥", True) is True)
    case("翻到头不再动", cues.feed("单价", True, "王哥", True) is False)

    print("人工接管")
    print("-" * 54)
    cues.reset()
    cues.hold(30)
    case("接管期间不翻", cues.feed("上次选模型", True, "王哥", True) is False)
    cues.hold(0)
    case("接管结束恢复", cues.feed("上次选模型", True, "王哥", True) is True)

    print("手动翻图")
    print("-" * 54)
    cues.reset()
    case("直接上第 1 张", (cues.show(0) or {}).get("index") == 0)
    case("上屏是第一张",
         (_st.read().get("media") or {}).get("url") ==
         "/media/slides/0003-01-statement.png")
    case("手动后自动 hold", cues.feed("看单价，3 美元", True, "王哥", True) is False)
    case("下一张", (cues.show_next() or {}).get("index") == 1)
    case("越界返回 None", cues.show(99) is None)
    r = cues.off()
    case("收图回同台", r.get("off") is True and _st.read().get("scene") == "dual")
    case("收图后主画面为空",
         (_st.read().get("media") or {}).get("kind") == "none")

    print("边界")
    print("-" * 54)
    case("空文本不炸", cues.feed("", True, "王哥", True) is False)
    case("标点/空格不影响", cues._norm("3 美元，重试！") == "3美元重试")
    case("状态可读", cues.status()["slides"] == 3)

    _st.update(phase="prep")
    case("准备阶段不翻", cues.feed("参数 660 亿", True, "王哥", True) is False)

    test_prepare()

    print("-" * 56)
    print("%d/%d 通过" % (sum(OK), len(OK)))
    shutil.rmtree(SANDBOX, ignore_errors=True)
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
