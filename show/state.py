# -*- coding: utf-8 -*-
"""
一场直播的全部状态，只在一个地方。

为什么要这个文件：之前"现在是什么状态"散在四处——
  serve.py 的 STATE（phase / scene）
  audio_server 的 Session.mode
  audio_server 的全局 MUTED
  serve.py 的全局 WORK

结果就是今晚那一堆 bug：rev 跨重启不连续、准备页藏起来、
切阶段还有 2 秒缓存、静音挂在连接上一断就丢。
它们不是四个 bug，是同一个 bug 的四个症状。

现在只有一个真源：`.private/state.json`
  谁都可以读（无锁，读到旧值最多差 5ms）
  写必须拿锁（跨进程，用 fcntl）

字段：
  rev       单调递增；跨重启不回退（从上次的值继续）
  phase     prep / live / pause / end —— 单向：prep → live ⇄ pause → end
  scene     画面布局（intro / solo / dual / ai / card / outro / blank）
  muted     台上是否闭嘴
  work      后台在干什么（label / started / steps），空表示没在干
  title     本场主标题
  subtitle  本场副标题
"""

from __future__ import annotations

import fcntl
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 测试要能跑在别处：不然一测就把正在直播的那场状态改了。
STORE = Path(os.environ.get("LIVE_STATE_FILE")
             or (ROOT / ".private" / "state.json"))
LOCK = ROOT / ".private" / "state.lock"

PHASES = ("prep", "live", "pause", "end")

# 阶段和场景必须匹配：live 就该是同台，不是开场卡。
PHASE_SCENE = {"prep": "blank", "live": "dual", "pause": None, "end": "outro"}

DEFAULT = {
    "rev": 0,
    "phase": "prep",
    "scene": "intro",
    "muted": False,
    "work": {"label": "", "started": 0.0, "steps": []},
    "title": "",
    "subtitle": "",
    "cam": True,
    "panel": True,
    "card": 1,
    "ts": 0.0,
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
        if not isinstance(out.get("work"), dict):
            out["work"] = {"label": "", "started": 0.0, "steps": []}
        return out
    except Exception:
        out = dict(DEFAULT)
        out["ts"] = time.time()
        return out


def _touch() -> None:
    """写完敲一下舞台服务，让它立刻把新状态推给页面。

    同步做，最多等 80ms —— 曾经用线程 fire-and-forget，
    结果 `live.py` 这种短命进程还没把请求发出去就退出了，通知永远丢。
    失败不管：watcher 还在兜底。
    """
    try:
        import urllib.request
        port = os.environ.get("LIVE_STAGE_PORT", "8765")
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
            return _write_unlocked(d)
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


# ---- 便捷读取 ----

def phase() -> str:
    return read().get("phase") or "prep"


def scene() -> str:
    return read().get("scene") or "intro"


def muted() -> bool:
    return bool(read().get("muted"))


def work() -> dict:
    return read().get("work") or {"label": "", "started": 0.0, "steps": []}


# ---- 便捷写入 ----

def set_phase(ph: str, scene: str | None = None) -> dict:
    if ph not in PHASES:
        raise ValueError("未知阶段：%s" % ph)
    return update(phase=ph, scene=scene)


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
