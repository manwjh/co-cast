# -*- coding: utf-8 -*-
"""演播室预设库：全局一份，场次只记「选了哪一套」。

三层控制里的 L1 真源：
  * 预设库存演播室（全局）—— 灯光 / 墙面氛围 / 内层世界 / 机位表 / 画框；
  * 场次状态只记 studioPreset（选了哪一套），跟着场次走；
  * 演播室页与导演台读同一份快照，改一处两处一起变。

文件：.private/studio-presets.json（跟 state_file 同目录，测试沙盒自动隔离）。

直播中的口径（服务端强制，不靠页面自觉）：
  * 不换预设（select）、不删正在用的那套；
  * 正在用的那套只放行「安全项」——内层世界；灯光 / 墙面 / 机位表 / 画框一律拒绝；
  * 没在用的预设照常编辑（不影响这一场）。
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import time

from .config import cfg

STORE = cfg.state_file.parent / "studio-presets.json"
LOCK = cfg.state_file.parent / "studio-presets.lock"

MAX_PRESETS = 24
MAX_SHOTS = 32
MAX_ART = 16
DEFAULT_ID = "preset-default"

# 直播中，正在用的那套预设只放行这些字段。
LIVE_SAFE_KEYS = ("holo",)

# id 长度放到 64：页面生成的机位 id 是 custom-<uuid>（43 字符），不能被上限卡掉。
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
# 画框 id 来自场景布局（art.portrait 这种带点号的），单独放宽。
_ART_KEY_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_HOLO_RE = re.compile(r"world:[A-Za-z0-9_-]{1,48}")

_CACHE: dict = {"key": None, "d": None}


def _default_preset() -> dict:
    return {
        "id": DEFAULT_ID,
        "name": "默认",
        "light": "neutral",
        "wall": {"id": "default", "yaw": 0.0},
        "holo": None,
        "shots": [],
        "art": {},
    }


# ---------------------------------------------------------------- 校验

def _clean_name(v) -> str:
    s = str(v or "").strip()
    if not s:
        raise ValueError("名字不能为空")
    return s[:24]


def _clean_token(v, what: str) -> str:
    s = str(v or "").strip()
    if not _TOKEN_RE.fullmatch(s):
        raise ValueError("%s 不合法" % what)
    return s


def _clean_yaw(v) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError("墙面旋转要是一个数")
    f = float(v)
    if not -1.0 <= f <= 1.0:
        raise ValueError("墙面旋转要在 -1 ~ 1 之间")
    return f


def _clean_view(v) -> dict:
    if not isinstance(v, dict):
        raise ValueError("机位视角必须是对象")

    def vec(key: str) -> list:
        raw = v.get(key)
        if not isinstance(raw, (list, tuple)) or len(raw) != 3:
            raise ValueError("机位 %s 要是三个数" % key)
        out = []
        for n in raw:
            if isinstance(n, bool) or not isinstance(n, (int, float)):
                raise ValueError("机位 %s 要是三个数" % key)
            out.append(float(n))
        return out

    fov = v.get("fov")
    if isinstance(fov, bool) or not isinstance(fov, (int, float)) or not 5 <= float(fov) <= 150:
        raise ValueError("机位视场角要在 5 ~ 150 度之间")
    return {"position": vec("position"), "target": vec("target"), "fov": float(fov)}


def _clean_shots(v) -> list:
    if not isinstance(v, list):
        raise ValueError("机位表要是数组")
    if len(v) > MAX_SHOTS:
        raise ValueError("机位表最多 %d 个" % MAX_SHOTS)
    out, seen = [], set()
    for item in v:
        if not isinstance(item, dict):
            raise ValueError("机位要是对象")
        sid = _clean_token(item.get("id"), "机位 id")
        if sid in seen:
            raise ValueError("机位 id 重复：%s" % sid)
        seen.add(sid)
        out.append({"id": sid, "name": _clean_name(item.get("name")),
                    "view": _clean_view(item.get("view"))})
    return out


def _clean_art(v) -> dict:
    if not isinstance(v, dict):
        raise ValueError("画框要是对象")
    if len(v) > MAX_ART:
        raise ValueError("画框最多 %d 幅" % MAX_ART)
    out = {}
    for k, url in v.items():
        key = str(k or "").strip()
        if not _ART_KEY_RE.fullmatch(key):
            raise ValueError("画框 id 不合法")
        s = str(url or "").strip()
        if len(s) > 2048 or not (s.startswith("/media/") or s.startswith("http://")
                                 or s.startswith("https://")):
            raise ValueError("画框图片要是站内 /media/ 或 http(s) 地址")
        out[key] = s
    return out


def _clean_holo(v):
    if v in (None, ""):
        return None
    s = str(v).strip()
    if not _HOLO_RE.fullmatch(s):
        raise ValueError("内层世界 id 不合法")
    return s


def clean_patch(patch) -> dict:
    """只认这几个字段；给什么校验什么，其余原样不动。"""
    if not isinstance(patch, dict):
        raise ValueError("patch 必须是对象")
    out: dict = {}
    if "light" in patch:
        out["light"] = _clean_token(patch["light"], "灯光")
    if "wall" in patch:
        wall = patch["wall"]
        if not isinstance(wall, dict):
            raise ValueError("墙面要是对象")
        wall_out = {"id": _clean_token(wall.get("id"), "墙面"),
                    "yaw": _clean_yaw(wall.get("yaw", 0))}
        # 自定义上传的墙面图：只收站内 /media/ 或 http(s) 地址，和画框同一口径。
        if wall.get("url") is not None:
            url = str(wall.get("url") or "").strip()
            if len(url) > 2048 or not (url.startswith("/media/") or url.startswith("http://")
                                      or url.startswith("https://")):
                raise ValueError("墙面图片要是站内 /media/ 或 http(s) 地址")
            wall_out["url"] = url
        out["wall"] = wall_out
    if "holo" in patch:
        out["holo"] = _clean_holo(patch["holo"])
    if "shots" in patch:
        out["shots"] = _clean_shots(patch["shots"])
    if "art" in patch:
        out["art"] = _clean_art(patch["art"])
    return out


# ---------------------------------------------------------------- 读写

def _read_raw() -> dict:
    try:
        data = json.loads(STORE.read_text("utf-8"))
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    presets = data.get("presets")
    if not isinstance(presets, list) or not presets:
        presets = [_default_preset()]
    # 旧数据里的内置世界 id（city / desert / glb:*）已经不存在：读的时候就清掉，
    # 别让一个失效引用拖住整份预设。
    for preset in presets:
        if not isinstance(preset, dict):
            continue
        holo = preset.get("holo")
        if holo is not None and not (isinstance(holo, str) and _HOLO_RE.fullmatch(holo)):
            preset["holo"] = None
    return {"rev": int(data.get("rev") or 0), "presets": presets}


def _read_cached() -> dict:
    """watcher 每 50ms 读一次：按 mtime + 大小缓存，文件没变就不解析。"""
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
    """跨进程锁 + 「改完才写盘」：fn 抛错就什么都不落。"""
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


def _find(presets: list, pid) -> dict:
    key = str(pid or "").strip()
    for preset in presets:
        if preset.get("id") == key:
            return preset
    raise KeyError("没有这套预设：%s" % (key or "（空）"))


def _new_id(presets: list) -> str:
    taken = {str(p.get("id")) for p in presets}
    for _ in range(50):
        pid = "preset-%s" % os.urandom(4).hex()
        if pid not in taken:
            return pid
    raise ValueError("生成不出新的预设 id")


# ---------------------------------------------------------------- 对外

def live() -> bool:
    """直播中（含暂停）：这一场正在跑。"""
    try:
        from . import state as _st
        return _st.read().get("phase") in ("live", "pause")
    except Exception:
        return False


def selected_id() -> str:
    """场次选中的预设；状态里没有或已失效就回第一套（只读，不写回）。"""
    data = _read_cached()
    ids = [str(p.get("id")) for p in data["presets"]]
    try:
        from . import state as _st
        want = str(_st.read().get("studioPreset") or "")
    except Exception:
        want = ""
    return want if want in ids else (ids[0] if ids else DEFAULT_ID)


def list_presets() -> list:
    return json.loads(json.dumps(_read_cached()["presets"]))


def snapshot() -> dict:
    """给两页面的同一份快照。

    内层世界的「作者世界」（AI 写的那些参数世界）跟着这里一起下发：页面本来
    就在等这份快照，多带一个列表就不用另开轮询。rev 取两个独立计数之和 ——
    任一变化都会推高这个数，state 事件就能把新世界推到台前。
    """
    data = _read_cached()
    out = {"rev": int(data["rev"]), "presets": json.loads(json.dumps(data["presets"])),
           "selected": selected_id(), "live": live()}
    try:
        from . import holo_worlds as _hw
        worlds = _hw.snapshot()
        out["holoWorlds"] = worlds["worlds"]
        out["rev"] = out["rev"] + int(worlds["rev"])
    except Exception:
        pass
    return out


def create(name, base=None) -> dict:
    def fn(data):
        if len(data["presets"]) >= MAX_PRESETS:
            raise ValueError("预设最多 %d 套" % MAX_PRESETS)
        src = _find(data["presets"], base) if base else None
        preset = json.loads(json.dumps(src or _default_preset()))
        preset["id"] = _new_id(data["presets"])
        preset["name"] = _clean_name(name)
        data["presets"].append(preset)
        return preset
    return _locked(fn)


def update(pid, patch) -> dict:
    clean = clean_patch(patch)

    def fn(data):
        preset = _find(data["presets"], pid)
        preset.update(clean)
        return preset
    return _locked(fn)


def rename(pid, name) -> dict:
    clean = _clean_name(name)

    def fn(data):
        preset = _find(data["presets"], pid)
        preset["name"] = clean
        return preset
    return _locked(fn)


def delete(pid) -> dict:
    def fn(data):
        if len(data["presets"]) <= 1:
            raise ValueError("至少留一套预设")
        target = _find(data["presets"], pid)
        data["presets"] = [p for p in data["presets"] if p.get("id") != target["id"]]
        return target
    gone = _locked(fn)
    # 删掉的正是场次在用的那套：改选剩下的第一套，别让这一场挂空。
    try:
        from . import state as _st
        if str(_st.read().get("studioPreset") or "") == gone["id"]:
            _st.update(studioPreset=list_presets()[0]["id"])
    except Exception:
        pass
    return gone


def select(pid) -> dict:
    preset = _find(_read_cached()["presets"], pid)
    from . import state as _st
    _st.update(studioPreset=preset["id"])
    return preset
