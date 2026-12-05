#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
视觉模块自测：observe / render / lines / delta / VisionState（去抖）。

不需要麦克风、不需要浏览器、不联网。fixtures/lena.jpg 是标准测试图，
用于验证有脸路径。用法：python3 tests/test_vision.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import importlib.util

if importlib.util.find_spec("cv2") is None:
    print("  - 未安装 opencv（可选依赖），跳过视觉测试")
    raise SystemExit(0)

import cv2
import numpy as np

import vision

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


def _obs():
    """造一个结构化的观察 dict（有 1 张脸）。"""
    o = {
        "ok": True, "faces": 1, "focus": 0,
        "scene": {"caption": None, "motion": None, "people": 1},
        "persons": [{
            "box": [0.5, 0.5, 0.2, 0.2], "hx": "center", "vy": "center",
            "dist": "far", "facing": "toward", "gaze": "unknown",
            "expression": {"label": None, "conf": 0.0},
        }],
        "desc": "画面里有一个人",
    }
    return o


def test_render():
    print("render 中文渲染")
    print("-" * 54)
    o = _obs()
    case("一句话含位置+距离+正对", "在画面" in vision.render(o) and "离镜头" in vision.render(o))
    # center+center 收敛成「中间」，不允许「中中」
    o["persons"][0]["hx"] = "center"; o["persons"][0]["vy"] = "center"
    case("中中收敛成中间", "中中" not in vision.render(o) and "在画面中间" in vision.render(o))
    # 左 + 上
    o["persons"][0]["hx"] = "left"; o["persons"][0]["vy"] = "top"
    case("左上拼写", "在画面左上" in vision.render(o))
    # 无脸
    case("无脸渲染", vision.render({"ok": True, "faces": 0, "persons": []}) == "画面里没有看到人脸")


def test_lines():
    print("lines 给 LLM 的分点行")
    print("-" * 54)
    o = _obs()
    ls = vision.lines(o)
    case("有人时给出 3 行", len(ls) == 3, "实际 %d 行" % len(ls))
    case("首行含人数", "人脸 1 张" in ls[0])
    case("无脸行", vision.lines({"ok": True, "faces": 0, "persons": []}) == ["画面里没有人"])
    # 环境 caption 占位生效
    o2 = _obs(); o2["scene"]["caption"] = "室内，暖光"
    case("环境占位会拼进 lines", any("环境" in s for s in vision.lines(o2)))


def test_render_delta():
    print("render_delta 结构化 diff → 中文")
    print("-" * 54)
    case("进入", vision.render_delta({"kind": "entered"}) == "有人回到画面里了")
    case("离开", vision.render_delta({"kind": "left"}) == "人离开了画面")
    case("距离变近", vision.render_delta({"kind": "dist", "from": "far", "to": "near"}) == "离镜头比刚才近了")
    case("距离变远", vision.render_delta({"kind": "dist", "from": "near", "to": "far"}) == "离镜头比刚才远了")
    case("转开", vision.render_delta({"kind": "facing", "from": "toward", "to": "away"}) == "刚才把头转开了")
    case("转回", vision.render_delta({"kind": "facing", "from": "away", "to": "toward"}) == "刚才把头转回来了")
    case("空 diff", vision.render_delta(None) == "")


def test_delta():
    print("delta 即时 diff（无迟滞）")
    print("-" * 54)
    a = _obs(); b = _obs()
    case("稳定无变化 -> None", vision.delta(a, b) is None)
    b["persons"][0]["dist"] = "near"
    case("距离变化", vision.delta(a, b) == {"kind": "dist", "from": "far", "to": "near"})
    a2 = _obs(); b2 = _obs()
    b2["persons"][0]["facing"] = "away"
    case("转开", vision.delta(a2, b2) == {"kind": "facing", "from": "toward", "to": "away"})
    # 进入 / 离开
    empty = {"ok": True, "faces": 0, "focus": None, "persons": []}
    case("进入", vision.delta(empty, _obs()) == {"kind": "entered"})
    case("离开", vision.delta(_obs(), empty) == {"kind": "left"})


def test_vstate():
    print("VisionState 去抖（连续 3 帧确认）")
    print("-" * 54)
    def face(dist="far", facing="toward"):
        o = _obs()
        o["persons"][0]["dist"] = dist
        o["persons"][0]["facing"] = facing
        return o

    empty = {"ok": True, "faces": 0, "focus": None, "persons": []}

    # 首次设锚点，不报
    vs = vision.VisionState(n=3)
    case("首帧设锚点 -> None", vs.update(face("far", "toward")) is None)
    # 单帧抖动被吞
    case("第1帧候选 -> None", vs.update(face("near", "toward")) is None)
    case("抖回锚点 -> None", vs.update(face("far", "toward")) is None)
    # 连续 3 帧才确认
    vs.update(face("near", "toward"))
    vs.update(face("near", "toward"))
    case("连续3帧确认距离", vs.update(face("near", "toward")) == {"kind": "dist", "from": "far", "to": "near"})
    case("确认后稳定 -> None", vs.update(face("near", "toward")) is None)

    # facing 双向
    vs2 = vision.VisionState(n=3)
    vs2.update(face("near", "away"))
    vs2.update(face("near", "toward"))
    vs2.update(face("near", "toward"))
    case("转回需3帧确认", vs2.update(face("near", "toward")) == {"kind": "facing", "from": "away", "to": "toward"})

    # 进出画面走 3 帧
    vs3 = vision.VisionState(n=3)
    vs3.update(empty)
    vs3.update(face("far", "toward"))
    vs3.update(face("far", "toward"))
    case("进入需3帧确认", vs3.update(face("far", "toward")) == {"kind": "entered"})

    # 无效帧不更新状态机
    vs4 = vision.VisionState(n=3)
    vs4.update(face("far", "toward"))
    case("无效帧 -> None", vs4.update({"ok": False}) is None)

    # 非对称去抖：判「离开」比「进入」更保守（Haar 远距漏检多）
    vs5 = vision.VisionState(n=3, n_leave=5)
    vs5.update(face("far", "toward"))
    for _ in range(4):
        case("离开 4 帧仍不确认", vs5.update(empty) is None)
    case("离开第 5 帧确认", vs5.update(empty) == {"kind": "left"})


def test_observe():
    print("observe 真实解码")
    print("-" * 54)
    # 空/坏数据
    bad = vision.observe(b"not-a-jpeg")
    case("坏数据 -> ok=False", bad.get("ok") is False)

    # 无脸：纯色图
    img = np.zeros((480, 640, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    o = vision.observe(buf.tobytes())
    case("纯色图无脸", o.get("ok") is True and o.get("faces") == 0)
    case("无脸 desc", o.get("desc") == "画面里没有看到人脸")

    # 有脸：lena fixture
    lena = ROOT / "tests" / "fixtures" / "lena.jpg"
    if not lena.exists():
        print("  – lena 测试图缺失，跳过有脸路径")
        return
    img = cv2.imread(str(lena))
    ok, buf = cv2.imencode(".jpg", img)
    o = vision.observe(buf.tobytes())
    case("lena 检测到 1 张脸", o.get("faces") == 1, "faces=%s" % o.get("faces"))
    case("结构化字段齐全", all(k in o for k in ("persons", "focus", "scene", "ts")))
    p = o["persons"][0]
    case("person 字段齐全", all(k in p for k in ("box", "hx", "vy", "dist", "facing", "gaze", "expression")))
    case("枚举用英文", p["dist"] in ("far", "mid", "near", "very_near")
         and p["facing"] in ("toward", "away"))
    case("focus 指向主脸", o["focus"] == 0)
    case("desc 无中中", "中中" not in o["desc"])


def main():
    test_render()
    test_lines()
    test_render_delta()
    test_delta()
    test_vstate()
    test_observe()
    print("-" * 54)
    print(f"{sum(OK)}/{len(OK)} 通过")
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
