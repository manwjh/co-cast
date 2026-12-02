# -*- coding: utf-8 -*-
"""
一场直播的全部状态，只在一个地方。

唯一真源：`.private/state.json`。阶段、画面、静音、后台进度都只写这里，
不散到各个进程的全局变量里。
  谁都可以读（无锁，读到旧值最多差 5ms）
  写必须拿锁（跨进程，用 fcntl）

字段：
  rev       单调递增；跨重启不回退（从上次的值继续）
  phase     prep / live / pause / end —— 单向：prep → live ⇄ pause → end
  scene     画面布局 = 画面归谁（intro / solo 看人 / dual 同台 / ai 看她 / card / media / blank）
  muted     台上是否闭嘴
  work      后台在干什么（label / started / steps），空表示没在干
  title     本场主标题
  subtitle  本场副标题
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 测试要能跑在别处：不然一测就把正在直播的那场状态改了。
from .config import cfg
STORE = cfg.state_file
LOCK = ROOT / ".private" / "state.lock"

PHASES = ("prep", "live", "pause", "end")

# 版面 / 主画面素材的合法值。server 和 live.py 都从这里读，不再各自抄一份。
# 版面只有一条轴：画面归谁。老的「侧重」（focus）已经并进版面，不再单独存在。
SCENES = ("intro", "solo", "dual", "ai", "card", "blank", "media")
MEDIA_KINDS = ("none", "video", "image", "embed")
STUDIOS = ("talk", "listen")
FLOORS = ("auto", "human")
TRANSLATE_DIRS = ("en2zh", "zh2en")

DEFAULT = {
    "rev": 0,
    "phase": "prep",
    "scene": "intro",
    "muted": False,
    "work": {"label": "", "started": 0.0, "steps": []},
    "title": "",
    "subtitle": "",
    # 版面：scene 之外，media 也在这里，服务重启后不丢。
    "media": {"kind": "none", "url": "", "title": "", "sound": False, "mute_ai": True},
    # 素材带：开播前排好，直播中一键下一个。index=-1 表示还没开始放。
    "rundown": [],
    "rundownIndex": -1,
    # 工作状态：对话 / 聆听（暂停走 phase）
    "studio": "talk",
    # 聆听时的翻译开关；方向默认英→中
    "translate": True,
    "translateDir": "en2zh",
    # 字幕口径：True = 含外部音源，False = 仅对话
    "subtitle_ext": True,
    # 话语权：自动 / 人
    "floor": "auto",
    # 声音：音色 ID（空 = 服务默认）+ 语速
    "voice": "",
    "rate": 1.0,
    # 导演自主化：冷场/跑题时让 DSH 决定是否带外递话。
    # env LIVE_DIRECTOR 只作初始默认值，控制台开关切的是这个字段（唯一真源）。
    "director": cfg.director,
    # 上行自动增益（AGC）：把说话音量拉到 -20 dBFS。关掉 = 原样送。
    # 现在在服务端 voice/enhance.py 里做，放在 silero VAD 之后 ——
    # VAD 先判原始信号再 gate 增益，底噪不会被放大成「有人在说话」（幽灵）。
    "agc": True,
    # 三个硬件硬开关（不联动）：关一个只关它自己，绝不影响另外两个。
    # 用于观察「关掉某个硬件后系统怎么反应」—— 所以必须各自独立。
    "mic": True,      # 上行：麦克风采集（False = 浏览器停发音频）
    "speaker": True,  # 下行：喇叭输出（False = 静音，但引擎仍在推音频）
    "cam": True,      # 摄像头采集（False = 停视频流，不再送 vision 帧）
    "live_at": 0.0,
    "ts": 0.0,
}


def clean_media(m) -> dict:
    """校验并归一化主画面素材。空 URL 合法（占位）。

    这是 media 字段的唯一入口：server 和 live.py 都走这里，规则不会漂。
    mute_ai 缺省为 True —— 主画面是主角时，AI 默认只看不说。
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


def _ensure() -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)


def read() -> dict:
    """读全量状态。文件不在或坏了就返回默认值，绝不抛。"""
    try:
        raw = STORE.read_text("utf-8")
        d = json.loads(raw)
        out = dict(DEFAULT)
        out.update(d or {})
        out.pop("aiMode", None)   # v0.13 起用 studio / translate / floor
        out.pop("focus", None)    # v0.22 起并进 scene，老状态文件里还留着，读时丢掉
        if not isinstance(out.get("work"), dict):
            out["work"] = {"label": "", "started": 0.0, "steps": []}
        return out
    except Exception:
        out = dict(DEFAULT)
        out["ts"] = time.time()
        return out


def _touch() -> None:
    """写完敲一下舞台服务，让它立刻把新状态推给页面。

    同步做，最多等 80ms —— 用线程 fire-and-forget 的话，
    结果 `live.py` 这种短命进程还没把请求发出去就退出了，通知永远丢。
    失败不管：watcher 还在兜底。
    """
    if os.environ.get("LIVE_IN_PROCESS"):
        return          # 服务进程自己写：watcher 50ms 内会推，别自 POST 堵住事件循环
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
    _touch()          # 写完就敲门：页面立刻拿到，不等 watcher 那一轮
    return d


def update(**kw) -> dict:
    """
    改字段并落盘。

    rev 用"上一版 +1"和"时间戳"里较大的那个：
    即使文件被删、进程重启，编号也不会往回退 —— 页面据此判断新旧。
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
    # 归属判定的缓存随状态失效：切模式的下一句话就按新归属走，
    # 不用等 0.25 秒的 TTL 过期。
    try:
        from show import attribution as _at
        _at.invalidate()
    except Exception:
        pass
    return out


# ---- 便捷读取 ----

def phase() -> str:
    return read().get("phase") or "prep"


def scene() -> str:
    return read().get("scene") or "intro"


def muted() -> bool:
    return bool(read().get("muted"))


def media() -> dict:
    m = read().get("media")
    return m if isinstance(m, dict) else dict(DEFAULT["media"])


def work() -> dict:
    return read().get("work") or {"label": "", "started": 0.0, "steps": []}


# ---- 便捷写入 ----

def set_phase(ph: str, scene: str | None = None) -> dict:
    if ph not in PHASES:
        raise ValueError("未知阶段：%s" % ph)
    kw = {"phase": ph, "scene": scene}
    if ph == "live" and not read().get("live_at"):
        kw["live_at"] = time.time()   # 第一次开播的时间；暂停/恢复不重置
    return update(**kw)


def set_muted(on: bool) -> dict:
    return update(muted=bool(on))


def set_work(label: str = "", step: str = ""):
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
