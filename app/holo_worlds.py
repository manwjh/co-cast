# -*- coding: utf-8 -*-
"""内层世界库：**唯一的一套**。没有内置世界、没有系统预置、没有隐藏表。

每个世界就是一条记录：kind = city（程序化天际线）/ desert（程序化沙丘）/ glb（模型），
参数 + 配色存在记录里。AI 写一段 JSON，这里校验、落盘、分配 `world:<slug>` 的 id；
前端只有这一份列表，删掉就是没有；前端据 kind 重建场景
（city/desert 喂 `cityLayout` / `duneSample`，glb 加载 params.url）。

文件：.private/holo-worlds.json（跟 state_file 同目录，测试沙盒自动隔离）。

刻意不让 AI 碰的东西：
  * `clear`（禁建区）：站位与镜头走廊的清空区由前端按几何算，AI 写了也不收，
    否则一句「楼再密一点」就能把数字人埋起来；
  * radius 上限：房间半径 12，内层世界最多到 11.4，再大就穿出墙了。

调用方：app/http/holo.py（/__holo/worlds、/__holo/world）、MCP 的 avatar_holo。
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import time

from .config import ROOT, cfg

STORE = cfg.state_file.parent / "holo-worlds.json"
LOCK = cfg.state_file.parent / "holo-worlds.lock"

MAX_WORLDS = 16
MAX_NAME = 40
MAX_HINT = 40

# 房间半径 12；内层世界外沿最多 11.4（和前端 HoloWorldSpec.radius 一致）。
MAX_RADIUS = 11.4
MIN_RADIUS = 4.0

_ID_RE = re.compile(r"world:[A-Za-z0-9_-]{1,48}")
_HEX_RE = re.compile(r"#[0-9a-fA-F]{6}")

KINDS = ("city", "desert", "glb")
# 每种世界能写哪些参数；clear 不在名单里，是故意的（见模块说明）。
PARAMS = {
    "city": ("radius", "pitch", "street", "minHeight", "maxHeight",
             "lowRise", "downtown", "seed"),
    "desert": ("radius", "maxHeight", "windAngle", "wavelength",
               "mesas", "lowRise", "seed"),
    "glb": ("url", "place", "clips", "maxHeight", "scale", "x", "z", "lift", "yaw"),
}
PALETTE = {
    "city": ("base", "edge", "window"),
    "desert": ("base", "edge", "sun"),
    "glb": ("edge",),
}
PLACES = ("center", "left", "right")

_CACHE: dict = {"key": None, "d": None}


# ---------------------------------------------------------------- 校验

def _num(v, lo: float, hi: float, what: str, *, integer: bool = False) -> float | int:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError("%s 要是一个数" % what)
    if integer:
        v = int(v)
    else:
        v = float(v)
    if not lo <= v <= hi:
        raise ValueError("%s 要在 %g ~ %g 之间" % (what, lo, hi))
    return v


def _clean_name(v) -> str:
    s = str(v or "").strip()
    if not s:
        raise ValueError("名字不能为空")
    return s[:MAX_NAME]


def _clean_hint(v) -> str:
    return str(v or "").strip()[:MAX_HINT]


def _clean_palette(v, kind: str) -> dict:
    if not isinstance(v, dict):
        raise ValueError("palette 要是对象")
    allowed = PALETTE[kind]
    out: dict = {}
    for key, value in v.items():
        if key not in allowed:
            raise ValueError("palette.%s 不是%s世界的颜色（可用：%s）"
                             % (key, "城市" if kind == "city" else "沙漠", "、".join(allowed)))
        s = str(value or "").strip()
        if not _HEX_RE.fullmatch(s):
            raise ValueError("palette.%s 要是 #rrggbb 颜色" % key)
        out[key] = s.lower()
    return out


def _clean_low_rise(v) -> dict:
    if not isinstance(v, dict):
        raise ValueError("lowRise 要是对象")
    return {
        "halfAngle": _num(v.get("halfAngle"), 0.0, 1.4, "lowRise.halfAngle"),
        "maxHeight": _num(v.get("maxHeight"), 0.1, 2.0, "lowRise.maxHeight"),
    }


def _clean_city(params: dict) -> dict:
    out: dict = {}
    if "radius" in params:
        out["radius"] = _num(params["radius"], MIN_RADIUS, MAX_RADIUS, "radius")
    if "pitch" in params:
        out["pitch"] = _num(params["pitch"], 0.8, 4.0, "pitch")
    if "street" in params:
        out["street"] = _num(params["street"], 0.2, 1.2, "street")
    if "maxHeight" in params:
        out["maxHeight"] = _num(params["maxHeight"], 0.5, 6.0, "maxHeight")
    if "minHeight" in params:
        lo = out.get("maxHeight", 6.0)
        out["minHeight"] = _num(params["minHeight"], 0.1, min(3.0, lo), "minHeight")
    if "lowRise" in params:
        out["lowRise"] = _clean_low_rise(params["lowRise"])
    if "downtown" in params:
        rows = params["downtown"]
        if not isinstance(rows, list) or len(rows) > 4:
            raise ValueError("downtown 是最多 4 个 {x, z, reach} 的数组")
        out["downtown"] = [{
            "x": _num(row.get("x"), -10.0, 10.0, "downtown.x"),
            "z": _num(row.get("z"), -10.0, 10.0, "downtown.z"),
            "reach": _num(row.get("reach"), 1.0, 12.0, "downtown.reach"),
        } for row in rows if isinstance(row, dict)]
    if "seed" in params:
        out["seed"] = _num(params["seed"], 0, 2 ** 31 - 1, "seed", integer=True)
    return out


def _clean_desert(params: dict) -> dict:
    out: dict = {}
    if "radius" in params:
        out["radius"] = _num(params["radius"], MIN_RADIUS, MAX_RADIUS, "radius")
    if "maxHeight" in params:
        out["maxHeight"] = _num(params["maxHeight"], 0.2, 3.0, "maxHeight")
    if "windAngle" in params:
        out["windAngle"] = _num(params["windAngle"], -3.15, 3.15, "windAngle")
    if "wavelength" in params:
        out["wavelength"] = _num(params["wavelength"], 1.0, 8.0, "wavelength")
    if "mesas" in params:
        rows = params["mesas"]
        if not isinstance(rows, list) or len(rows) > 6:
            raise ValueError("mesas 是最多 6 个 {x, z, radius, height} 的数组")
        out["mesas"] = [{
            "x": _num(row.get("x"), -10.0, 10.0, "mesas.x"),
            "z": _num(row.get("z"), -10.0, 10.0, "mesas.z"),
            "radius": _num(row.get("radius"), 0.4, 4.0, "mesas.radius"),
            "height": _num(row.get("height"), 0.2, 3.0, "mesas.height"),
        } for row in rows if isinstance(row, dict)]
    if "lowRise" in params:
        out["lowRise"] = _clean_low_rise(params["lowRise"])
    if "seed" in params:
        out["seed"] = _num(params["seed"], 0, 2 ** 31 - 1, "seed", integer=True)
    return out


def _clean_glb(params: dict) -> dict:
    """GLB 世界：只要一个模型地址 + 摆放方式（模型文件本身由别的流程产出）。"""
    url = str(params.get("url") or "").strip()
    if not url:
        raise ValueError("glb 世界要给 params.url")
    if len(url) > 2048 or ".." in url or not (url.startswith("/models/") and url.endswith(".glb")):
        raise ValueError("params.url 要是 /models/ 下的 .glb 地址")
    out: dict = {"url": url}
    if "place" in params:
        place = str(params.get("place") or "").strip()
        if place not in PLACES:
            raise ValueError("params.place 只能是 center / left / right")
        out["place"] = place
    if "clips" in params:
        clips = params.get("clips")
        if not isinstance(clips, list) or len(clips) > 8:
            raise ValueError("params.clips 是最多 8 个片段名的数组")
        out["clips"] = [str(c)[:64] for c in clips]
    if "maxHeight" in params:
        out["maxHeight"] = _num(params["maxHeight"], 0.5, 12.0, "maxHeight")
    if "scale" in params:
        # 贴合之后的整体倍率：0.3 缩到三分之一，2 放大一倍。想「小一点」就写它。
        out["scale"] = _num(params["scale"], 0.3, 2.0, "scale")
    # 摆放位置：世界坐标（米），不写就用 place 选的默认点；lift 是离地高度，yaw 是绕竖轴旋转（度）。
    if "x" in params:
        out["x"] = _num(params["x"], -10.0, 10.0, "x")
    if "z" in params:
        out["z"] = _num(params["z"], -10.0, 10.0, "z")
    if "lift" in params:
        out["lift"] = _num(params["lift"], 0.0, 4.0, "lift")
    if "yaw" in params:
        out["yaw"] = _num(params["yaw"], -180.0, 180.0, "yaw")
    return out


def clean_world(spec) -> dict:
    """把 AI 写的一段世界规格洗成能落盘的样子；多余字段直接拒收（防笔误）。"""
    if not isinstance(spec, dict):
        raise ValueError("world 要是对象")
    kind = str(spec.get("kind") or "").strip()
    if kind not in KINDS:
        raise ValueError("kind 只能是 city / desert / glb")
    params = spec.get("params") or {}
    if not isinstance(params, dict):
        raise ValueError("params 要是对象")
    unknown = sorted(set(params) - set(PARAMS[kind]))
    if unknown:
        raise ValueError("%s 世界没有这些参数：%s（可用：%s）"
                         % (kind, "、".join(unknown), "、".join(PARAMS[kind])))
    clean = {
        "name": _clean_name(spec.get("name")),
        "hint": _clean_hint(spec.get("hint")),
        "kind": kind,
        "params": (_clean_city(params) if kind == "city"
                   else _clean_desert(params) if kind == "desert"
                   else _clean_glb(params)),
    }
    if spec.get("palette") is not None:
        clean["palette"] = _clean_palette(spec["palette"], kind)
    return clean


# ---------------------------------------------------------------- 存取

def _default_data() -> dict:
    return {"rev": 0, "worlds": [], "suppressed": []}


def _read_raw() -> dict:
    try:
        data = json.loads(STORE.read_text("utf-8"))
    except Exception:
        return _default_data()
    if not isinstance(data, dict) or not isinstance(data.get("worlds"), list):
        return _default_data()
    data.setdefault("rev", 0)
    data.setdefault("suppressed", [])
    if not isinstance(data["suppressed"], list):
        data["suppressed"] = []
    return data


def _read_cached() -> dict:
    try:
        st = STORE.stat()
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        key = None
    if _CACHE["d"] is not None and _CACHE["key"] == key:
        return _CACHE["d"]
    data = _read_raw()
    _CACHE["key"] = key
    _CACHE["d"] = data
    return data


def _write_raw(data: dict) -> dict:
    data["rev"] = max(int(data.get("rev") or 0) + 1, int(time.time() * 1000) % 10**9)
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, STORE)
    _CACHE["key"] = None
    _CACHE["d"] = None
    return data


def _locked(fn):
    STORE.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            data = _read_raw()
            out = fn(data)
            _write_raw(data)
            return out
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


def _find(worlds: list, wid) -> dict:
    key = str(wid or "").strip()
    for world in worlds:
        if world.get("id") == key:
            return world
    raise KeyError("没有这个世界：%s" % (key or "（空）"))


def is_world_id(v) -> bool:
    """是不是一个作者世界 id（world:<slug>）。"""
    return bool(_ID_RE.fullmatch(str(v or "").strip()))


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32]
    return slug or ("w%s" % os.urandom(3).hex())


def _new_id(worlds: list, name: str) -> str:
    taken = {str(w.get("id")) for w in worlds}
    base = _slug(name)
    for i in range(50):
        wid = "world:%s" % (base if i == 0 else "%s-%d" % (base, i))
        if wid not in taken and _ID_RE.fullmatch(wid):
            return wid
    raise ValueError("生成不出新的世界 id")


# ---------------------------------------------------------------- 对外

def rev() -> int:
    return int(_read_cached().get("rev") or 0)


def list_worlds() -> list:
    return json.loads(json.dumps(_read_cached()["worlds"]))


def list_suppressed() -> list:
    """被删掉、不再被自动导出重新登记回来的 GLB 地址。"""
    return [str(u) for u in (_read_cached().get("suppressed") or [])]


def is_suppressed(url) -> bool:
    return str(url or "") in set(list_suppressed())


def _suppress(data: dict, url: str) -> None:
    if url and url not in data["suppressed"]:
        data["suppressed"].append(url)


def _unsuppress(data: dict, url: str) -> None:
    if url:
        data["suppressed"] = [u for u in data["suppressed"] if u != url]


def snapshot() -> dict:
    """给快照用：世界列表 + 正在生效的删除墓碑 + rev。"""
    return {"rev": rev(), "worlds": list_worlds(), "suppressed": list_suppressed()}


def _glb_file(url: str):
    """/models/ 地址在磁盘上的实际文件；自动导出的走 holo_export 的输出目录。"""
    if url.startswith("/models/holo/auto/"):
        from . import holo_export
        path = holo_export.OUT_DIR / url.rsplit("/", 1)[-1]
        return path if path.is_file() else None
    for base in (ROOT / "frontend" / "dist", ROOT / "frontend" / "public"):
        cand = (base / url.lstrip("/")).resolve()
        if base.resolve() in cand.parents and cand.is_file():
            return cand
    return None


def _require_glb(url: str) -> int:
    """验证模型文件真实存在，返回字节数；不存在就拒绝，别造一个加载不出来的悬空世界。"""
    path = _glb_file(url)
    if path is None:
        raise ValueError("找不到模型文件：%s（应放在 /models/ 下，或放进 holo-src/ 等自动导出）" % url)
    try:
        return path.stat().st_size
    except OSError:
        return 0


BIG_GLB_BYTES = 80 * 1024 * 1024


def _glb_notes(url: str) -> list:
    path = _glb_file(url)
    if path is None:
        return []
    try:
        size = path.stat().st_size
    except OSError:
        return []
    if size <= BIG_GLB_BYTES:
        return []
    return ["模型 %s 有 %.0f MB，浏览器加载会比较慢；考虑减面或只导出需要的集合" % (url, size / 1048576)]


def get(wid) -> dict:
    return json.loads(json.dumps(_find(_read_cached()["worlds"], wid)))


def create(spec) -> dict:
    clean = clean_world(spec)

    def fn(data):
        if len(data["worlds"]) >= MAX_WORLDS:
            raise ValueError("内层世界最多 %d 个" % MAX_WORLDS)
        now = int(time.time())
        world = {"id": _new_id(data["worlds"], clean["name"]),
                 "createdAt": now, "updatedAt": now, **clean}
        data["worlds"].append(world)
        if clean.get("kind") == "glb":
            _unsuppress(data, str((clean.get("params") or {}).get("url") or ""))
        return world
    return _locked(fn)


def update(wid, patch) -> dict:
    """改名字 / 提示 / 参数 / 配色；kind 不能改（换引擎等于换一个世界）。"""
    if not isinstance(patch, dict):
        raise ValueError("patch 要是对象")
    current = get(wid)
    if "kind" in patch and str(patch["kind"]).strip() != current["kind"]:
        raise ValueError("kind 不能改；要换引擎就新建一个世界")
    merged = {
        "name": patch.get("name", current["name"]),
        "hint": patch.get("hint", current["hint"]),
        "kind": current["kind"],
        "params": {**current.get("params", {}), **(patch.get("params") or {})},
    }
    if "palette" in patch:
        # 和 params 一样按 key 合并：只改 edge 不该把 base/sun 弄丢。
        merged["palette"] = {**(current.get("palette") or {}), **(patch.get("palette") or {})}
    elif "palette" in current:
        merged["palette"] = current["palette"]
    clean = clean_world(merged)

    def fn(data):
        world = _find(data["worlds"], wid)
        world.update(clean)
        world["updatedAt"] = int(time.time())
        if clean.get("kind") == "glb":
            _unsuppress(data, str((clean.get("params") or {}).get("url") or ""))
        return world
    return _locked(fn)


def delete(wid) -> dict:
    """从世界库里删掉。只有这一套：没有内置项、没有隐藏表，删了就是没有。"""
    key = str(wid or "").strip()
    if not key:
        raise KeyError("没有这个世界：（空）")

    def fn(data):
        target = _find(data["worlds"], key)
        data["worlds"] = [w for w in data["worlds"] if w.get("id") != key]
        return target
    def fn_with_tombstone(data):
        target = _find(data["worlds"], key)
        data["worlds"] = [w for w in data["worlds"] if w.get("id") != key]
        if target.get("kind") == "glb":
            _suppress(data, str((target.get("params") or {}).get("url") or ""))
        return target

    gone = _locked(fn_with_tombstone)
    # 引用它的预设回落成「关闭」，别让这一场挂着一个不存在的 id。
    try:
        from . import studio_presets as sp
        for preset in sp.list_presets():
            if str(preset.get("holo") or "") == key:
                sp.update(preset["id"], {"holo": None})
    except Exception:
        pass
    return gone


def apply(wid) -> dict:
    """把世界摆到台上：改「正在用的那套预设」的 holo 字段（直播中也放行）。"""
    from . import studio_presets as sp
    if wid in (None, ""):
        sp.update(sp.selected_id(), {"holo": None})
        return {"holo": None}
    key = str(wid).strip()
    get(key)   # 不存在就 KeyError
    sp.update(sp.selected_id(), {"holo": key})
    return {"holo": key}


def _with_notes(world: dict, out: dict) -> dict:
    if world.get("kind") == "glb":
        notes = _glb_notes(str((world.get("params") or {}).get("url") or ""))
        if notes:
            out["notes"] = notes
    return out


def dispatch(payload: dict) -> dict:
    """HTTP 与 MCP 共用的动作分发；返回 {ok, ...}，错误抛出由调用方转中文。"""
    if not isinstance(payload, dict):
        raise ValueError("请求体要是对象")
    action = str(payload.get("action") or "").strip()
    if action == "list":
        return {"ok": True, **snapshot()}
    if action == "create":
        spec = payload.get("world")
        if isinstance(spec, dict) and str(spec.get("kind") or "") == "glb":
            _require_glb(str((spec.get("params") or {}).get("url") or ""))
        world = create(spec)
        applied = None
        if payload.get("apply"):
            applied = apply(world["id"])["holo"]
        return _with_notes(world, {"ok": True, "world": world, "applied": applied, **snapshot()})
    if action == "update":
        patch = payload.get("patch") or payload.get("world") or {}
        current = get(payload.get("id")) if isinstance(patch, dict) else None
        if isinstance(current, dict) and current.get("kind") == "glb":
            url = ((patch.get("params") or {}) if isinstance(patch, dict) else {}).get("url") \
                or (current.get("params") or {}).get("url") or ""
            _require_glb(str(url))
        world = update(payload.get("id"), patch)
        applied = None
        if payload.get("apply"):
            applied = apply(world["id"])["holo"]
        return _with_notes(world, {"ok": True, "world": world, "applied": applied, **snapshot()})
    if action == "delete":
        gone = delete(payload.get("id"))
        return {"ok": True, "deleted": gone, **snapshot()}
    if action == "apply":
        out = apply(payload.get("id"))
        return {"ok": True, **out, **snapshot()}
    raise ValueError("未知操作：%s" % (action or "（空）"))
