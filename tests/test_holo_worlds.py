#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""内层世界「作者世界」自测（app/holo_worlds.py + app/http/holo.py + MCP 定义面）。

  python3 tests/test_holo_worlds.py

AI 即兴写的世界要经得起三件事：参数被校验（不能把数字人埋了）、落盘后能读回、
删掉之后引用它的预设会回落成关闭。这里把状态目录指到临时目录，不碰正在跑的那一场。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="holo-worlds-"))
os.environ["LIVE_STATE_FILE"] = str(TMP / "state.json")
sys.path.insert(0, str(ROOT))

from app import holo_worlds as hw  # noqa: E402
from app import state as st  # noqa: E402
from app import studio_presets as sp  # noqa: E402
from app.http import holo as http  # noqa: E402
from app.turn import holo_tools  # noqa: E402

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


class FakeRequest:
    def __init__(self, body=None, bad=False):
        self._body = body
        self._bad = bad

    async def json(self):
        if self._bad:
            raise ValueError("坏 JSON")
        return self._body


def body_of(resp) -> dict:
    return json.loads(resp.body.decode("utf-8"))


def city(**over) -> dict:
    world = {"name": "霓虹雨夜", "hint": "高密度天际线", "kind": "city",
             "params": {"seed": 42, "maxHeight": 4.6, "pitch": 1.1},
             "palette": {"base": "#101a2a", "edge": "#5ee7ff", "window": "#ffe9c7"}}
    world.update(over)
    return world


def main():
    # 真实存在性检查要模型文件真的在：测试自备一个小夹具，别依赖仓库里某个模型资产。
    fixture = ROOT / "frontend" / "public" / "models" / "holo" / "__fixture__.glb"
    fixture.parent.mkdir(parents=True, exist_ok=True)
    fixture.write_bytes(b"glTF" + b"\x00" * 32)

    print("== 1. 校验：能写的和不能写的 ==")
    world = hw.create(city())
    case("create 分配 world:<slug>", world["id"].startswith("world:"), world["id"])
    case("参数原样存下", world["params"]["maxHeight"] == 4.6)
    case("palette 收小写", world["palette"]["base"] == "#101a2a")

    for bad, why in (
        (city(kind="space"), "kind 只能是 city"),
        (city(name=""), "名字不能为空"),
        (city(params={"nope": 1}), "没有这些参数"),
        (city(params={"maxHeight": 99}), "maxHeight 要在"),
        (city(params={"clear": []}), "没有这些参数"),
        (city(palette={"sun": "#ffffff"}), "不是城市世界的颜色"),
        (city(palette={"base": "red"}), "#rrggbb"),
    ):
        try:
            hw.create(bad)
            case("拒收：%s" % why, False)
        except ValueError as e:
            case("拒收：%s" % why, why in str(e), str(e))

    desert = hw.create({"name": "黄昏沙丘", "kind": "desert",
                        "params": {"windAngle": 1.2, "mesas": [{"x": -4, "z": -5, "radius": 1.4, "height": 2.2}]},
                        "palette": {"sun": "#ffd9a0"}})
    case("desert 也能建", desert["kind"] == "desert")
    case("mesas 存下", desert["params"]["mesas"][0]["radius"] == 1.4)

    print("== 2. 编辑与删除 ==")
    edited = hw.update(world["id"], {"name": "霓虹雨夜 II", "params": {"seed": 7}})
    case("改名生效", edited["name"] == "霓虹雨夜 II")
    case("参数增量合并（seed 改了，maxHeight 留着）",
         edited["params"]["seed"] == 7 and edited["params"]["maxHeight"] == 4.6)
    try:
        hw.update(world["id"], {"kind": "desert"})
        case("不允许改 kind", False)
    except ValueError as e:
        case("不允许改 kind", "kind 不能改" in str(e))

    case("列表里有 2 个世界", len(hw.list_worlds()) == 2)
    patched = hw.update(world["id"], {"palette": {"edge": "#ffb45e"}})
    case("palette 也是按 key 合并（base/window 不丢）",
         patched["palette"] == {"base": "#101a2a", "edge": "#ffb45e", "window": "#ffe9c7"},
         str(patched["palette"]))

    print("== 3. 摆到台上：改在用预设的 holo；删掉时回落 ==")
    if not sp.list_presets():
        sp.create("测试预设")
    selected = sp.selected_id()
    case("apply → 在用预设的 holo", hw.apply(desert["id"])["holo"] == desert["id"]
         and [p for p in sp.list_presets() if p["id"] == selected][0]["holo"] == desert["id"])
    case("预设库认 world: id", sp.clean_patch({"holo": "world:neon"})["holo"] == "world:neon")
    hw.delete(desert["id"])
    case("删掉后预设回落成关闭",
         [p for p in sp.list_presets() if p["id"] == selected][0]["holo"] is None)
    case("列表只剩 1 个", len(hw.list_worlds()) == 1)
    try:
        hw.delete("world:nope")
        case("删不存在的世界报错", False)
    except KeyError as e:
        case("删不存在的世界报错", "没有这个世界" in str(e))

    print("== 3b. 只有一套库：没有内置项 / 隐藏表 ==")
    try:
        hw.delete("desert")
        case("内置 id 不再是世界（没有系统预置）", False)
    except KeyError:
        case("内置 id 不再是世界（没有系统预置）", True)
    try:
        hw.delete("glb:demo-right")
        case("GLB 清单 id 也不再是独立来源", False)
    except KeyError:
        case("GLB 清单 id 也不再是独立来源", True)
    case("快照没有 hidden 字段", "hidden" not in sp.snapshot())
    glb = hw.create({"name": "我的模型", "kind": "glb",
                     "params": {"url": "/models/holo/__fixture__.glb", "place": "right"},
                     "palette": {"edge": "#ffd9a0"}})
    case("glb 是世界的一种 kind", glb["kind"] == "glb" and glb["params"]["url"].endswith(".glb"))
    try:
        hw.create({"name": "坏模型", "kind": "glb", "params": {"url": "http://evil/x.glb"}})
        case("glb url 只收 /models/ 下的 .glb", False)
    except ValueError as e:
        case("glb url 只收 /models/ 下的 .glb", "/models/" in str(e))
    scaled = hw.create({"name": "缩放测试", "kind": "glb",
                        "params": {"url": "/models/holo/__fixture__.glb", "scale": 0.6}})
    case("glb 世界可带 scale", scaled["params"]["scale"] == 0.6)
    try:
        hw.update(scaled["id"], {"params": {"scale": 9}})
        case("scale 超范围拒收", False)
    except ValueError as e:
        case("scale 超范围拒收", "scale" in str(e))
    hw.delete(scaled["id"])
    placed = hw.create({"name": "摆放测试", "kind": "glb",
                        "params": {"url": "/models/holo/__fixture__.glb",
                                   "x": -2.5, "z": 1.2, "lift": 0.8, "yaw": 45}})
    p = placed["params"]
    case("可写 x/z/lift/yaw", p["x"] == -2.5 and p["z"] == 1.2 and p["lift"] == 0.8 and p["yaw"] == 45)
    # 逐项越界
    for key, value in (("x", 99), ("z", -99), ("lift", 9), ("yaw", 400)):
        try:
            hw.update(placed["id"], {"params": {key: value}})
            case("摆放参数 %s 越界拒收" % key, False)
        except ValueError as e:
            case("摆放参数 %s 越界拒收" % key, key in str(e))
    hw.update(placed["id"], {"params": {"x": 3.0, "yaw": -90}})
    again = [w for w in hw.list_worlds() if w["id"] == placed["id"]][0]
    case("摆放参数可单独改", again["params"]["x"] == 3.0 and again["params"]["yaw"] == -90
         and again["params"]["z"] == 1.2)
    hw.delete(placed["id"])
    hw.delete(glb["id"])

    print("== 3c. 导出管线：导完就登记，重导不重复 ==")
    from app import holo_export as he
    he._register_world("demo-x", {"name": "导出模型", "hint": "第一次", "place": "right",
                                  "edge": "#ffd9a0", "maxHeight": 2.5})
    got = [w for w in hw.list_worlds()
           if w["kind"] == "glb" and str(w.get("params", {}).get("url", "")).endswith("demo-x.glb")]
    case("导出后库里多一条 glb 世界", len(got) == 1 and got[0]["name"] == "导出模型", str(got)[:120])
    case("导出参数进 params", got[0]["params"].get("place") == "right"
         and got[0]["params"].get("maxHeight") == 2.5)
    case("edge 进 palette", got[0].get("palette", {}).get("edge") == "#ffd9a0")
    first_id = got[0]["id"]
    he._register_world("demo-x", {"name": "导出模型 II", "hint": "第二次", "place": "left"})
    again = [w for w in hw.list_worlds()
             if w["kind"] == "glb" and str(w.get("params", {}).get("url", "")).endswith("demo-x.glb")]
    case("重导更新同一条（不新增）", len(again) == 1 and again[0]["id"] == first_id
         and again[0]["name"] == "导出模型 II", str(again)[:120])
    hw.delete(first_id)

    print("== 3d. 删除后重导不会复活（墓碑）+ 模型存在性 ==")
    from app import holo_export as he2
    ghost = hw.create({"name": "幽灵", "kind": "glb",
                       "params": {"url": "/models/holo/auto/ghost.glb"}})
    hw.delete(ghost["id"])
    case("删 GLB 世界记墓碑", hw.is_suppressed("/models/holo/auto/ghost.glb"))
    case("快照带 suppressed", "/models/holo/auto/ghost.glb" in hw.snapshot()["suppressed"])
    he2._register_world("ghost", {"name": "幽灵重来"})
    case("重导不再自动登记回来",
         not [w for w in hw.list_worlds() if (w.get("params") or {}).get("url") == "/models/holo/auto/ghost.glb"])
    again = hw.create({"name": "幽灵", "kind": "glb",
                       "params": {"url": "/models/holo/auto/ghost.glb"}})
    case("手动重建取消墓碑", not hw.is_suppressed("/models/holo/auto/ghost.glb"))
    hw.delete(again["id"])
    try:
        hw.dispatch({"action": "create", "world": {"name": "悬空", "kind": "glb",
                                                   "params": {"url": "/models/holo/nope.glb"}}})
        case("悬空模型地址拒收", False)
    except ValueError as e:
        case("悬空模型地址拒收", "找不到模型文件" in str(e), str(e))
    okw = hw.dispatch({"action": "create", "world": {"name": "存在的模型", "kind": "glb",
                                                     "params": {"url": "/models/holo/__fixture__.glb"}}})
    case("存在的模型可建", okw.get("ok") is True)
    hw.delete(okw["world"]["id"])

    print("== 4. 快照跟着 state 走（rev 会推高） ==")
    snap = sp.snapshot()
    case("快照带 holoWorlds", isinstance(snap.get("holoWorlds"), list) and len(snap["holoWorlds"]) == 1)
    before = snap["rev"]
    hw.create(city(name="第二座城", params={"seed": 5}))
    case("新建世界让快照 rev 变大", sp.snapshot()["rev"] > before)

    print("== 5. HTTP 接口 ==")
    async def run_http():
        listed = await http.get_holo_worlds(None)
        case("GET /__holo/worlds → ok + 列表",
             listed.status == 200 and body_of(listed)["ok"] and len(body_of(listed)["worlds"]) == 2)
        posted = await http.post_holo_world(FakeRequest({"action": "create",
                                                         "world": city(name="接口世界"), "apply": True}))
        body = body_of(posted)
        case("POST create → 落盘并摆上台", posted.status == 200 and body["ok"]
             and body["applied"] == body["world"]["id"])
        bad = await http.post_holo_world(FakeRequest({"action": "create", "world": city(kind="space")}))
        case("POST 非法 kind → 400 + 中文原因", bad.status == 400 and "kind" in body_of(bad)["why"])
        gone = await http.post_holo_world(FakeRequest({"action": "delete", "id": "world:nope"}))
        case("POST 删不存在 → 404", gone.status == 404)
    asyncio.run(run_http())

    print("== 6. MCP 定义面 ==")
    tools = holo_tools.list_tools()
    case("tools/list 有 holo_world", tools[0]["name"] == "holo_world")
    case("schema 覆盖五种动作", set(tools[0]["inputSchema"]["properties"]["action"]["enum"])
         == {"list", "create", "update", "delete", "apply"})
    plan = holo_tools.call_tool("holo_world", {"action": "create", "world": city(name="MCP 世界")})
    case("create 计划 → POST /__holo/world", plan["ok"] and plan["method"] == "POST"
         and plan["path"] == "/__holo/world" and plan["body"]["apply"] is False)
    plan = holo_tools.call_tool("holo_world", {"action": "list"})
    case("list 计划 → GET /__holo/worlds", plan["ok"] and plan["method"] == "GET")
    plan = holo_tools.call_tool("holo_world", {"action": "create", "world": city(params={"maxHeight": 99})})
    case("参数范围交给服务端单一校验（MCP 不重复判）", plan["ok"] is True and plan["path"] == "/__holo/world")
    bad = holo_tools.call_tool("holo_world", {"action": "update", "id": "nope", "patch": {"name": "x"}})
    case("update 缺 world: id → 拒", not bad["ok"] and "world:" in bad["error"])
    plan = holo_tools.call_tool("holo_world", {"action": "apply", "id": None})
    case("apply 传 null = 关闭", plan["ok"] and plan["body"]["id"] is None)
    bad = holo_tools.call_tool("holo_world", {"action": "dance"})
    case("未知动作 → 拒", not bad["ok"] and "action" in bad["error"])

    fixture.unlink(missing_ok=True)
    st.update(phase="idle")
    passed = sum(1 for ok in OK if ok)
    print("-" * 46)
    print("%d/%d 通过" % (passed, len(OK)))
    return 0 if passed == len(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
