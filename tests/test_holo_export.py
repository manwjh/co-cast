#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""内层全息世界的 GLB 自动导出自测（app/holo_export.py）。

  python3 tests/test_holo_export.py

用假的 Blender（按 --out 写个文件）跑队列：只验证排队、状态、清单与安全口径，
不真的启动 Blender（那要几十秒，且依赖本机装没装）。
"""

from __future__ import annotations

import asyncio
import atexit
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 世界库的 STORE/LOCK 在 import 时按 state_file 定死，必须先挪到临时目录。
_TMP = Path(tempfile.mkdtemp(prefix="holo-export-"))
os.environ["LIVE_STATE_FILE"] = str(_TMP / "state.json")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)

from app import holo_export as h  # noqa: E402
from app import holo_worlds as hw  # noqa: E402

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


FAKE_BLENDER = r"""#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[sys.argv.index("--") + 1:]
out = argv[argv.index("--out") + 1]
log = os.environ.get("FAKE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps(sys.argv[1:], ensure_ascii=False) + "\n")
if os.environ.get("FAKE_FAIL"):
    sys.stderr.write("找不到集合：没有这个\n")
    sys.exit(1)
with open(out, "wb") as f:
    f.write(b"glTF" + b"\0" * 32)
"""


def setup(tmp: Path):
    """把模块的目录指到临时目录，并装上假 Blender。"""
    h.SRC_DIR = tmp / "src"
    h.OUT_DIR = tmp / "out"
    h.STATE_DIR = tmp / "state"
    h.SRC_DIR.mkdir(parents=True, exist_ok=True)
    fake = tmp / "fake-blender"
    fake.write_text(FAKE_BLENDER, "utf-8")
    fake.chmod(0o755)
    h.find_blender = lambda: str(fake)
    h._is_live = lambda: False
    h._JOBS.clear()
    h._WARNED.clear()
    return fake


def touch(name: str, body: str = "blend", mtime: float | None = None) -> Path:
    p = h.SRC_DIR / name
    p.write_text(body, "utf-8")
    if mtime is not None:
        os.utime(p, (mtime, mtime))
    return p


def calls(log: Path) -> list:
    if not log.is_file():
        return []
    return [json.loads(line) for line in log.read_text("utf-8").splitlines() if line.strip()]


def state_of(stem: str) -> str:
    for item in h.scan():
        if item["stem"] == stem:
            return item["state"]
    return "没有这一项"


def entry_of(stem: str):
    for item in h.scan():
        if item["stem"] == stem:
            return item["entry"]
    return None


def main():
    tmp = _TMP
    log = tmp / "calls.jsonl"
    os.environ["FAKE_LOG"] = str(log)
    setup(tmp)

    print("排队与导出")
    case("世界库跟着 state_file 落在临时目录",
         hw.STORE == tmp / "holo-worlds.json", str(hw.STORE))
    case("源目录是空的：没有条目", h.scan() == [] and h.snapshot()["entries"] == [])
    touch("a.blend")
    case("新放进来的 .blend 排队", state_of("a") == "pending")
    asyncio.run(h._tick())
    case("导出成功变就绪", state_of("a") == "ready" and (h.OUT_DIR / "a.glb").is_file())
    case("清单项按约定生成", entry_of("a") == {
        "id": "glb:auto-a", "name": "a", "hint": "由 holo-src/a.blend 自动导出",
        "url": "/models/holo/auto/a.glb"})
    case("就绪的条目进清单", [e["id"] for e in h.snapshot()["entries"]] == ["glb:auto-a"])
    case("只导了一次", len(calls(log)) == 1)

    asyncio.run(h._tick())
    case("源文件没变不重导", len(calls(log)) == 1 and state_of("a") == "ready")

    touch("a.blend", "blend-改过了")
    case("源文件改了重新排队", state_of("a") == "pending")
    asyncio.run(h._tick())
    case("改完重导一次", len(calls(log)) == 2 and state_of("a") == "ready")

    print("安全口径")
    argv = calls(log)[-1]
    case("带 --disable-autoexec（工程里的脚本不执行）", "--disable-autoexec" in argv)
    case("带 --factory-startup，且排在工程文件之前",
         "--factory-startup" in argv and argv.index("--factory-startup") < argv.index("-b"))
    case("只读打开：没有保存工程的参数", not any("save" in a.lower() for a in argv))
    case("失败时退出码算错误", "--python-exit-code" in argv)

    print("失败与重试")
    os.environ["FAKE_FAIL"] = "1"
    touch("b.blend")
    asyncio.run(h._tick())
    item = [i for i in h.scan() if i["stem"] == "b"][0]
    case("导出失败带原因", item["state"] == "failed" and "找不到集合" in item["error"], item["error"])
    case("失败不留下半成品", not (h.OUT_DIR / "b.glb").exists()
         and not any(p.name.startswith(".") for p in h.OUT_DIR.iterdir()))
    case("失败的条目不进清单", [e["id"] for e in h.snapshot()["entries"]] == ["glb:auto-a"])
    before = len(calls(log))
    asyncio.run(h._tick())
    case("源文件没变不反复重试", len(calls(log)) == before)
    case("手动重导：清掉印记重新排队", h.request_export("b")[0] and state_of("b") == "pending")
    os.environ.pop("FAKE_FAIL")
    asyncio.run(h._tick())
    case("重试成功", state_of("b") == "ready" and (h.OUT_DIR / "b.glb").is_file())
    case("重导不存在的工程被拒", h.request_export("nope") == (False, "holo-src 里没有 nope.blend"))
    case("不带名字只是催一次扫描", h.request_export() == (True, ""))

    print("配置")
    touch("c.blend")
    (h.SRC_DIR / "c.json").write_text(json.dumps({
        "name": " 圆明园 · 远瀛观 ", "hint": "长春园西洋楼", "place": "right",
        "edge": "#ffd9a0", "maxHeight": 3, "clips": ["spin"],
        "collection": ["远瀛观与大水法"], "frames": "1-120", "apply": False,
    }, ensure_ascii=False), "utf-8")
    asyncio.run(h._tick())
    entry = entry_of("c")
    case("配置里的清单项字段带过去",
         entry and entry["name"] == "圆明园 · 远瀛观" and entry["hint"] == "长春园西洋楼"
         and entry["place"] == "right" and entry["edge"] == "#ffd9a0"
         and entry["maxHeight"] == 3.0 and entry["clips"] == ["spin"])
    argv = calls(log)[-1]
    case("配置里的导出参数转成命令行",
         "--collection" in argv and "远瀛观与大水法" in argv and "--frames" in argv
         and "1-120" in argv and "--no-apply" in argv)

    touch("d.blend")
    (h.SRC_DIR / "d.json").write_text('{"place": "up"}', "utf-8")
    before = len(calls(log))
    asyncio.run(h._tick())
    case("配置写错：不导出、给出原因",
         state_of("d") == "failed" and len(calls(log)) == before
         and "place" in [i for i in h.scan() if i["stem"] == "d"][0]["error"])
    touch("e.blend")
    (h.SRC_DIR / "e.json").write_text("{不是 json", "utf-8")
    asyncio.run(h._tick())
    case("配置读不了：不导出、给出原因", state_of("e") == "failed")

    touch("圆明园.blend")
    before = len(calls(log))
    asyncio.run(h._tick())
    case("文件名不合规：不导出、给出原因", state_of("圆明园") == "failed" and len(calls(log)) == before)
    (h.SRC_DIR / "readme.txt").write_text("x", "utf-8")
    case("只认 .blend", all(i["stem"] != "readme" for i in h.scan()))

    print("直播与缺 Blender")
    touch("f.blend")
    h._is_live = lambda: True
    before = len(calls(log))
    asyncio.run(h._tick())
    case("直播中不开新的导出", len(calls(log)) == before and state_of("f") == "pending")
    h._is_live = lambda: False
    h.find_blender = lambda: None
    asyncio.run(h._tick())
    case("没装 Blender：不导出也不抛", state_of("f") == "pending" and h.snapshot()["blender"] is False)
    h.find_blender = lambda: str(tmp / "fake-blender")
    asyncio.run(h._tick())
    case("装上之后照常导出", state_of("f") == "ready")

    print("模型文件")
    case("就绪的 GLB 给路径", h.model_path("a.glb") == (h.OUT_DIR / "a.glb").resolve())
    case("路径穿越不给", h.model_path("../src/a.blend") is None and h.model_path("..%2Fa.glb") is None)
    case("不是 .glb 不给", h.model_path("a.blend") is None and h.model_path("a.glb.txt") is None)
    case("隐藏文件不给", h.model_path(".a.123.glb") is None)
    case("不存在的文件不给", h.model_path("nope.glb") is None)
    case("带斜杠的不给", h.model_path("sub/a.glb") is None)

    urls = sorted(str((w.get("params") or {}).get("url") or "")
                  for w in hw.list_worlds() if w.get("kind") == "glb")
    case("导出登记进临时世界库", urls == [
        "/models/holo/auto/a.glb", "/models/holo/auto/b.glb",
        "/models/holo/auto/c.glb", "/models/holo/auto/f.glb"], str(urls))

    print("-" * 46)
    print("%d/%d 通过" % (sum(OK), len(OK)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    sys.exit(main())
