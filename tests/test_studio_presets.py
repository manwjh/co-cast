#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""演播室预设库自测（app/studio_presets.py + app/http/studio.py）。

  python3 tests/test_studio_presets.py

预设库是全局的、场次只记「选了哪一套」；直播中的限制在服务端强制。
这里把状态文件和预设库都指到临时目录，不碰正在跑的那一场。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="studio-presets-"))
os.environ["LIVE_STATE_FILE"] = str(TMP / "state.json")
sys.path.insert(0, str(ROOT))

from app import state as st  # noqa: E402
from app import studio_presets as sp  # noqa: E402
from app.http import studio as http  # noqa: E402

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


class FakeRequest:
    """只给处理器用到的 .json()；坏请求体用 bad=True 模拟。"""

    def __init__(self, body=None, bad=False):
        self._body = body
        self._bad = bad

    async def json(self):
        if self._bad:
            raise ValueError("不是 JSON")
        return self._body


def call(coro):
    return asyncio.run(coro)


def body_of(resp):
    return json.loads(resp.body.decode("utf-8"))


def raises(fn, exc):
    try:
        fn()
    except exc:
        return True
    except Exception:
        return False
    return False


print("默认快照")
snap = sp.snapshot()
case("库里默认只有一套", len(snap["presets"]) == 1)
case("默认 id 是 preset-default", snap["presets"][0]["id"] == sp.DEFAULT_ID)
case("场次默认选中的就是它", snap["selected"] == sp.DEFAULT_ID)
case("没直播", snap["live"] is False)
case("字段齐全", set(snap["presets"][0]) == {"id", "name", "light", "wall", "holo", "shots", "art"})
case("出厂状态", sp._default_preset()["light"] == "neutral" and sp._default_preset()["holo"] is None)

print("新建 / 复制")
base = sp.create("暖场", base=sp.DEFAULT_ID)
case("新建返回新 id", base["id"] != sp.DEFAULT_ID and base["id"].startswith("preset-"))
case("名字按给的来", base["name"] == "暖场")
case("库里变两套", len(sp.list_presets()) == 2)
case("长名字截到 24", len(sp.create("名" * 40)["name"]) == 24)
case("空名字被拦", raises(lambda: sp.create("   "), ValueError))
case("复制不存在的底本被拦", raises(lambda: sp.create("x", base="nope"), KeyError))

print("改内容")
rev0 = sp.snapshot()["rev"]
shot = {"id": "custom-1", "name": "特写", "view": {"position": [0, 1, 2], "target": [0, 1, 0], "fov": 40}}
updated = sp.update(base["id"], {
    "light": "warm",
    "wall": {"id": "dusk", "yaw": 0.25},
    "holo": "world:city",
    "shots": [shot],
    "art": {"art.portrait": "/media/a.png"},
})
case("五类字段都写进去了", updated["light"] == "warm" and updated["wall"]["yaw"] == 0.25
     and updated["holo"] == "world:city" and len(updated["shots"]) == 1
     and updated["art"]["art.portrait"] == "/media/a.png")
case("改了之后 rev 往前走", sp.snapshot()["rev"] != rev0)
case("视角被规范化成浮点", isinstance(updated["shots"][0]["view"]["fov"], float))
long_id = "custom-" + "0123456789abcdef" * 2 + "-abcd"
case("页面生成的 custom-<uuid> 长 id 能存", sp.update(base["id"], {"shots": [dict(shot, id=long_id)]})["shots"][0]["id"] == long_id)
case("画框 id 允许点号", "art.portrait" in sp.list_presets()[1]["art"])
case("内层世界只能是世界库 id:", sp.clean_patch({"holo": "world:neon-rain"})["holo"] == "world:neon-rain")
case("内层世界可以关", sp.update(base["id"], {"holo": None})["holo"] is None)
case("墙面自定义图收站内地址",
     sp.update(base["id"], {"wall": {"id": "custom", "yaw": 0, "url": "/media/w.jpg"}})["wall"]["url"] == "/media/w.jpg")
case("不认识的字段被丢掉", sp.update(base["id"], {"light": "cool", "haha": 1})["light"] == "cool")

print("坏值一律拦下")
bads = [
    ("灯光带空格", {"light": "x y"}),
    ("墙面旋转越界", {"wall": {"id": "dusk", "yaw": 3}}),
    ("墙面旋转不是数", {"wall": {"id": "dusk", "yaw": "0.5"}}),
    ("内层世界大写", {"holo": "GLB!"}),
    ("机位视角少一维", {"shots": [{"id": "c1", "name": "x", "view": {"position": [0, 0], "target": [0, 0, 0], "fov": 40}}]}),
    ("机位视场角越界", {"shots": [{"id": "c1", "name": "x", "view": {"position": [0, 0, 0], "target": [0, 0, 0], "fov": 400}}]}),
    ("机位 id 重复", {"shots": [shot, dict(shot)]}),
    ("机位 id 带空格", {"shots": [dict(shot, id="a b")]}),
    ("机位 id 超长", {"shots": [dict(shot, id="c" * 65)]}),
    ("机位表不是数组", {"shots": "x"}),
    ("画框地址是脚本", {"art": {"a": "javascript:alert(1)"}}),
    ("画框 id 带斜杠", {"art": {"a/b": "/media/a.png"}}),
    ("墙面图地址是脚本", {"wall": {"id": "custom", "yaw": 0, "url": "javascript:alert(1)"}}),
    ("patch 不是对象", "x"),
]
for name, bad in bads:
    case(name, raises(lambda b=bad: sp.update(base["id"], b), ValueError))
case("改不存在的预设", raises(lambda: sp.update("nope", {"light": "warm"}), KeyError))

print("场次选用")
sp.select(base["id"])
case("场次状态记下了", st.read().get("studioPreset") == base["id"])
case("快照里的选中项跟着变", sp.snapshot()["selected"] == base["id"])
case("选不存在被拦", raises(lambda: sp.select("nope"), KeyError))
case("状态里的 id 失效时回第一套（只读）",
     sp.selected_id() in [p["id"] for p in sp.list_presets()])

print("删除")
other = sp.create("备用")
gone = sp.delete(base["id"])
case("删掉的是在用的那套", gone["id"] == base["id"])
case("场次自动改选剩下的第一套", st.read().get("studioPreset") == sp.list_presets()[0]["id"])
case("快照选中项跟着回第一套", sp.snapshot()["selected"] == sp.list_presets()[0]["id"])
sp.delete(other["id"])
while len(sp.list_presets()) > 1:
    sp.delete(sp.list_presets()[-1]["id"])
case("删到只剩一套", len(sp.list_presets()) == 1)
case("至少留一套", raises(lambda: sp.delete(sp.list_presets()[0]["id"]), ValueError))

print("直播锁（服务端强制）")
target = sp.create("直播用")
sp.select(target["id"])
st.update(phase="live")
case("live() 认直播", sp.live() is True)
resp = call(http.post_studio_preset(FakeRequest({"action": "update", "id": target["id"], "patch": {"light": "warm"}})))
case("直播中改在用预设的灯光被拒", resp.status == 409, body_of(resp).get("why", ""))
resp = call(http.post_studio_preset(FakeRequest({"action": "update", "id": target["id"], "patch": {"wall": {"id": "dusk", "yaw": 0}}})))
case("直播中改在用预设的墙面被拒", resp.status == 409)
resp = call(http.post_studio_preset(FakeRequest({"action": "update", "id": target["id"], "patch": {"shots": []}})))
case("直播中改在用预设的机位表被拒", resp.status == 409)
resp = call(http.post_studio_preset(FakeRequest({"action": "update", "id": target["id"], "patch": {"holo": "world:neon-rain"}})))
case("直播中改在用预设的内层世界放行", resp.status == 200 and body_of(resp)["preset"]["holo"] == "world:neon-rain")
case("放行之后库里的值也变了", sp.list_presets()[-1]["holo"] == "world:neon-rain")
idle = sp.create("没在用")
resp = call(http.post_studio_preset(FakeRequest({"action": "update", "id": idle["id"], "patch": {"light": "cool"}})))
case("直播中改没在用的预设照常", resp.status == 200 and body_of(resp)["preset"]["light"] == "cool")
resp = call(http.post_studio_preset(FakeRequest({"action": "rename", "id": target["id"], "name": "直播用二"})))
case("直播中改名照常", resp.status == 200 and body_of(resp)["preset"]["name"] == "直播用二")
resp = call(http.post_studio_select(FakeRequest({"id": idle["id"]})))
case("直播中换预设被拒", resp.status == 409)
resp = call(http.post_studio_preset(FakeRequest({"action": "delete", "id": target["id"]})))
case("直播中删在用的预设被拒", resp.status == 409)
resp = call(http.post_studio_preset(FakeRequest({"action": "delete", "id": idle["id"]})))
case("直播中删没在用的预设照常", resp.status == 200)
st.update(phase="pause")
case("暂停也算直播中", sp.live() is True)
resp = call(http.post_studio_select(FakeRequest({"id": target["id"]})))
case("暂停中换预设同样被拒", resp.status == 409)
st.update(phase="prep")
case("回到准备就放开", sp.live() is False)

print("接口形状")
resp = call(http.get_studio(FakeRequest()))
case("GET 回整份快照", resp.status == 200 and set(body_of(resp)) >= {"ok", "rev", "presets", "selected", "live"})
resp = call(http.post_studio_select(FakeRequest({"id": target["id"]})))
case("非直播换预设成功", resp.status == 200 and body_of(resp)["selected"] == target["id"])
resp = call(http.post_studio_preset(FakeRequest({"action": "nope"})))
case("未知操作 400", resp.status == 400)
resp = call(http.post_studio_preset(FakeRequest(["x"])))
case("请求体不是对象 400", resp.status == 400)
resp = call(http.post_studio_preset(FakeRequest(bad=True)))
case("坏 JSON 400", resp.status == 400)
resp = call(http.post_studio_preset(FakeRequest({"action": "update", "id": "nope", "patch": {"light": "warm"}})))
case("改不存在的预设 404", resp.status == 404)
resp = call(http.post_studio_preset(FakeRequest({"action": "update", "id": target["id"], "patch": {"light": "x y"}})))
case("坏值 400", resp.status == 400)

print()
print("%d / %d 通过" % (sum(1 for x in OK if x), len(OK)))
sys.exit(0 if all(OK) else 1)
