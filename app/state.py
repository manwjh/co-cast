# -*- coding: utf-8 -*-
"""一场直播的持久状态，只在一个地方。

唯一真源：`.private/state.json`（可用 `LIVE_STATE_FILE` 重定向）。
  读：无锁；读到旧值最多差一个 watcher 周期（50ms）。
  写：必须拿 fcntl 跨进程锁。

字段：
  rev       单调递增；跨重启不回退
  phase     prep / live / pause / end
  scene     画面布局（intro / solo / dual / ai / card / blank / media / outro）
  muted     台上是否闭嘴
  work      后台在干什么（label / started / steps）
  title     本场主标题
  subtitle  本场副标题

`scene` 与 `phase` 分开：phase 决定收不收音频、出不出声，scene 决定画面归谁。
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 测试要能跑在别处：否则一测就改到正在直播的那场状态。
from .config import cfg

STORE = cfg.state_file
LOCK = STORE.parent / "state.lock"

PHASES = ("prep", "live", "pause", "end")

# 版面 = 画面归谁。所有写入方（HTTP / CLI / 阶段切换）共用这一份白名单。
SCENES = ("intro", "solo", "dual", "ai", "card", "blank", "media", "outro")
MEDIA_KINDS = ("none", "video", "image", "embed")
STUDIOS = ("talk", "listen")
FLOORS = ("auto", "human")
TRANSLATE_DIRS = ("en2zh", "zh2en")

# 3D 主播形象。只认 model 一个槽位（id 而非自由文本）：体型/肤色/服装的差异
# 已经由 119 个模型本身覆盖，不再单独程序化改。跟音色一样属于「人设卡」的属性，
# 但落在这里 —— 舞台页只读场次状态。
AVATAR_KEYS = ("model",)  # model=换一个数字人
DEFAULT_AVATAR = {"model": "default"}

DEFAULT = {
    "rev": 0,
    "phase": "prep",
    "scene": "intro",
    "muted": False,
    "work": {"label": "", "started": 0.0, "steps": []},
    "title": "",
    "subtitle": "",
    # media 与 rundown 落盘：服务重启后版面不丢。
    "media": {"kind": "none", "url": "", "title": "", "sound": False, "mute_ai": True},
    # 素材带：开播前排好，直播中一键下一个。index=-1 表示还没开始放。
    "rundown": [],
    "rundownIndex": -1,
    # 工作状态：对话 / 聆听（暂停走 phase）。
    "studio": "talk",
    "translate": True,
    "translateDir": "en2zh",
    # 字幕口径：True = 含外部音源，False = 仅对话
    "subtitle_ext": True,
    # 话语权：自动 / 人
    "floor": "auto",
    # 声音：音色 ID（空 = 服务默认）+ 语速
    "voice": "",
    "rate": 1.0,
    # 3D 主播形象：model 槽位（id 与 frontend/src/lib/avatar-presets.ts 对齐）。
    # 和音色一样属于「人设卡」，但落在这里：舞台页只认场次状态，不读预设文件。
    "avatar": dict(DEFAULT_AVATAR),
    # 演播室预设：这一场选了预设库里的哪一套（灯光 / 墙面 / 内层世界 / 机位表 / 画框）。
    # 预设库本身是全局的（app/studio_presets.py），场次只记这个 id。
    "studioPreset": "preset-default",
    # 上行软件 AGC。真正的处理在 app/audio/enhance.py：
    # VAD 先判原始信号，再 AGC，底噪不会被放大成「有人在说话」。
    "agc": True,
    # 三个硬件开关互相独立：关一个只关它自己。
    "mic": True,      # 上行：浏览器是否停发音频
    "speaker": True,  # 下行：是否静音（引擎仍在推音频）
    "cam": True,      # 摄像头采集
    # 导演台点名的音源（设备 label，空 = 没点名，由页面自动挑）。
    # 必须落盘：刷新舞台页时 deviceWant 会丢，只有服务端记着，
    # 重开麦才会按导演台选的那台走，而不是被「USB 优先」换掉。
    "micDevice": "",
    "live_at": 0.0,
    "ts": 0.0,
}


def clean_media(m) -> dict:
    """校验并归一化主画面素材。空 URL 合法（占位）。

    这是 media 的唯一入口：HTTP 与 CLI 都走这里，规则不会漂。
    mute_ai 缺省 True —— 主画面是主角时，AI 默认只看不说。
    """
    cur = dict(m or {})
    kind = str(cur.get("kind") or "none").lower()
    if kind not in MEDIA_KINDS:
        raise ValueError("未知素材类型：%s" % kind)
    url = str(cur.get("url") or "").strip()
    if url and not (re.match(r"^https?://", url, re.I)
                    or (url.startswith("/") and not url.startswith("//"))):
        raise ValueError("只接受 http(s) 链接或站内路径")
    if len(url) > 2048:
        raise ValueError("链接太长")
    if kind == "none":
        url = ""
    return {
        "kind": kind,
        "url": url,
        "title": str(cur.get("title") or "")[:200],
        "sound": bool(cur.get("sound")),
        "mute_ai": bool(cur.get("mute_ai", True)),
    }


def clean_avatar(a) -> dict:
    """校验并归一化 3D 主播形象。只认 model 槽位，非法字符拒收。

    这是 avatar 的唯一入口：HTTP / CLI / 人设绑定都走这里。
    旧的 body/skin/outfit 直接丢弃（不回退、不报错），兼容旧 state.json / 旧 _bindings.json。
    不白名单具体 id（那会把前后端版本绑死），只挡字符形状：
    前端拿到不认识的 id 会如实报错（resolveAvatarModel 返回 null、页面提示「模型不认识」），
    不静默回落默认。
    """
    cur = dict(a or {})
    out = dict(DEFAULT_AVATAR)
    for k in AVATAR_KEYS:
        v = str(cur.get(k) or "").strip()
        if not v:
            continue
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", v):
            raise ValueError("形象参数不合法：%s" % k)
        out[k] = v
    return out


def _ensure() -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)


# 热路径缓存：rtc_loop 每块音频都会问 muted/watching，
# 每次都 read() = 每秒上百次 JSON 解析。100ms 足够跟手，
# 本进程写状态会立刻 invalidate；外部 CLI 写最多晚 100ms。
_CACHE = {"t": 0.0, "d": None}
CACHE_TTL = 0.1


def invalidate() -> None:
    _CACHE["t"] = 0.0
    _CACHE["d"] = None


def cached(ttl: float = CACHE_TTL) -> dict:
    """只读缓存。返回的对象不要就地修改。"""
    now = time.monotonic()
    if _CACHE["d"] is not None and now - _CACHE["t"] < ttl:
        return dict(_CACHE["d"])
    d = read()
    _CACHE["d"] = d
    _CACHE["t"] = now
    return dict(d)


def read() -> dict:
    """读全量状态。文件不在或坏了就返回默认值，绝不抛。"""
    try:
        raw = STORE.read_text("utf-8")
        d = json.loads(raw)
        out = dict(DEFAULT)
        out.update(d or {})
        # 兼容旧状态文件里已废弃的字段。
        out.pop("aiMode", None)
        out.pop("focus", None)
        if not isinstance(out.get("work"), dict):
            out["work"] = {"label": "", "started": 0.0, "steps": []}
        return out
    except Exception:
        out = dict(DEFAULT)
        out["ts"] = time.time()
        return out


def _touch() -> None:
    """写完敲一下舞台服务，让它立刻把新状态推给页面。

    同步做，最多等 80ms。fire-and-forget 线程会让 `live.py` 这种
    短命进程还没把请求发出去就退出，通知永远丢。
    服务进程自己写时跳过（watcher 50ms 内会推），避免自 POST 堵事件循环。
    """
    if os.environ.get("LIVE_IN_PROCESS"):
        return
    try:
        import urllib.request
        port = str(cfg.stage_port)
        req = urllib.request.Request("http://127.0.0.1:%s/__touch" % port,
                                     data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=0.08).read()
    except Exception:
        pass


def _write_unlocked(d: dict) -> dict:
    d["rev"] = max(int(d.get("rev", 0)) + 1, int(time.time() * 1000) % 10**9)
    d["ts"] = time.time()
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, STORE)
    _touch()
    return d


def update(**kw) -> dict:
    """改字段并落盘。

    rev 取「上一版 +1」与「毫秒时间戳」的较大值：文件被删、进程重启后
    编号也不回退，页面据此判断新旧。值为 None 的字段不写。
    """
    _ensure()
    with open(LOCK, "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            d = read()
            d.update({k: v for k, v in kw.items() if v is not None})
            out = _write_unlocked(d)
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)
    invalidate()
    # 归属判定带 TTL 缓存：状态一变就失效，下一句话按新归属走。
    try:
        from show import attribution as _at
        _at.invalidate()
    except Exception:
        pass
    return out


# ---- 便捷读取 ----

def phase() -> str:
    return read().get("phase") or "prep"


def work() -> dict:
    return read().get("work") or {"label": "", "started": 0.0, "steps": []}


# ---- 便捷写入 ----

def set_phase(ph: str, scene: str | None = None) -> dict:
    if ph not in PHASES:
        raise ValueError("未知阶段：%s" % ph)
    kw = {"phase": ph, "scene": scene}
    if ph == "live" and not read().get("live_at"):
        kw["live_at"] = time.time()   # 第一次开播；暂停/恢复不重置
    return update(**kw)


def set_muted(on: bool) -> dict:
    return update(muted=bool(on))


def show_media(item: dict, index: int | None = None) -> dict:
    """把一张图/一段视频推上主画面。

    自动翻图（show/cues.py）和控制台共用这一条路：素材校验、scene 切换、
    rundown 对齐都在这里，规则不会两处漂。
    """
    m = clean_media(item)
    kw = {"media": m,
          "scene": "media" if m.get("kind") != "none" else "dual"}
    if index is not None:
        kw["rundownIndex"] = int(index)
    return update(**kw)


def set_work(label: str = "", step: str = "") -> dict:
    d = read()
    w = d.get("work") or {"label": "", "started": 0.0, "steps": []}
    if not label and not step:
        return update(work={"label": "", "started": 0.0, "steps": []})
    if label:
        if w.get("label") != label:
            w = {"label": label, "started": time.time(), "steps": []}
        else:
            w["label"] = label
    if step:
        w["steps"] = (list(w.get("steps") or []) + [step])[-6:]
    return update(work=w)
