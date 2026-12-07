# -*- coding: utf-8 -*-
"""按 cue 自动翻图：端侧规则，毫秒级；DSH 不参与。

规则（宁可停，不可乱跳）：

  · 只认王哥、只认定稿（部分转写会抖，暂不用）；
  · 只看"下一张"的 cue —— 提前提到后面的内容不会跳；
  · 只前进，不自动回退；回退永远是人按；
  · 每张至少停 LIVE_AUTOCUE_DWELL 秒；
  · 任何手动切图/切版面都 hold 一段时间，人接管优先；
  · 强 cue（≥4 字或含数字）一个就翻；弱 cue 要两个。

cue 从 `sessions/<id>/slides.json` 的每张 `cues` 读；图地址按生成约定
推：`/media/slides/<sid>-NN-<layout>.png`，也可在 spec 里显式给 `src`。
"""

from __future__ import annotations

import json
import re
import threading
import time

from app import state as _st
from app.config import cfg

from . import view
from .recorder import SESSIONS, current_id

_PUNCT = re.compile(r"[^\w\u4e00-\u9fff]+")

_LOCK = threading.Lock()
_S = {
    "sid": "",
    "slides": [],
    "mtime": 0.0,
    "idx": -1,          # 已经上过的图（0 起）；-1 = 还没
    "last_at": 0.0,
    "hold_until": 0.0,
}


def _norm(s: str) -> str:
    """去空白和标点，只留字词和数字。ASR 断句位置随机，不能按空格匹配。"""
    return _PUNCT.sub("", (s or "").lower())


def _log(msg: str) -> None:
    try:
        from show.logging_setup import get
        get("agentic-rtc").info(msg, extra={"kind": "导"})
    except Exception:
        pass


def _path(sid: str):
    return SESSIONS / sid / "slides.json"


def _slides() -> list[dict]:
    """读本场 slides.json，带 mtime 缓存。没有就返回空表（自动翻图静默）。"""
    sid = current_id()
    if not sid:
        return []
    p = _path(sid)
    try:
        mt = p.stat().st_mtime
    except OSError:
        mt = 0.0
    with _LOCK:
        if sid == _S["sid"] and mt == _S["mtime"]:
            return list(_S["slides"])
    out = []
    if mt:
        try:
            spec = json.loads(p.read_text("utf-8"))
        except Exception:
            spec = {}
        for i, s in enumerate(spec.get("slides") or []):
            if not isinstance(s, dict):
                continue
            layout = s.get("layout") or "simple"
            src = (s.get("src") or
                   "/media/slides/%s-%02d-%s.png" % (sid, i + 1, layout))
            out.append({"i": i, "title": s.get("title") or s.get("kicker") or "",
                        "cues": [c for c in (s.get("cues") or []) if _norm(c)],
                        "src": src})
    with _LOCK:
        _S.update({"sid": sid, "slides": out, "mtime": mt})
        if out and _S["idx"] >= len(out):
            _S["idx"] = len(out) - 1
    return list(out)


def _enabled() -> bool:
    try:
        return bool(cfg.auto_cue) and _st.phase() == "live"
    except Exception:
        return False


def feed(text: str, final: bool = True, who: str | None = None,
         known: bool = False) -> bool:
    """喂一句转写。翻页返回 True。

    调用方在 ASR 定稿处接；这里不 await、不联网、不写长文件，几十微秒。
    """
    if not final or not text:
        return False
    if not known or who != "王哥":
        return False
    if not _enabled():
        return False

    slides = _slides()
    if not slides:
        return False

    now = time.monotonic()
    with _LOCK:
        if now < _S["hold_until"]:
            return False
        if now - _S["last_at"] < cfg.auto_cue_dwell:
            return False
        nxt = _S["idx"] + 1

    if nxt >= len(slides):
        return False
    ent = slides[nxt]
    body = _norm(text)
    if len(body) < 2:
        return False

    strong, weak = [], []
    for c in ent["cues"]:
        nc = _norm(c)
        if nc and nc in body:
            if len(nc) >= 4 or any(ch.isdigit() for ch in nc):
                strong.append(c)
            else:
                weak.append(c)
    if not strong and len(weak) < 2:
        return False

    hits = strong + weak
    media = _st.clean_media({"kind": "image", "url": ent["src"],
                             "title": ent.get("title") or "",
                             "sound": False, "mute_ai": True})
    idx = None
    try:
        for j, it in enumerate((_st.read().get("rundown") or [])):
            if (it.get("url") or "") == ent["src"]:
                idx = j
                break
    except Exception:
        pass
    _st.show_media(media, idx)

    with _LOCK:
        _S["idx"] = nxt
        _S["last_at"] = now
        _S["hold_until"] = now + cfg.auto_cue_cooldown
    view.set_slide(nxt, ent.get("title") or "")
    _log("自动翻图 %02d/%02d · 命中 %s · 原文 %s"
         % (nxt + 1, len(slides), "、".join(hits[:3]), text[:40]))
    return True


def hold(seconds: float | None = None) -> None:
    """手动接管：暂停自动翻图一段时间。"""
    s = cfg.auto_cue_hold if seconds is None else float(seconds)
    with _LOCK:
        _S["hold_until"] = time.monotonic() + max(0.0, s)


def sync_from_state() -> None:
    """舞台上的主画面已经是一张图：把序号对齐过去。

    手动按了「下一张」、或切回某张图之后，自动翻图从这一张往后接，
    而不是从旧序号硬跳。
    """
    slides = _slides()
    if not slides:
        return
    try:
        url = ((_st.read().get("media") or {}).get("url") or "").strip()
    except Exception:
        url = ""
    if not url:
        return
    for e in slides:
        if e["src"] == url:
            with _LOCK:
                _S["idx"] = e["i"]
            view.set_slide(e["i"], e.get("title") or "")
            return


def reset(sync: bool = False) -> None:
    """换场/切阶段：清内存状态。sync=True 时按当前主画面对齐。"""
    with _LOCK:
        _S.update({"sid": "", "slides": [], "mtime": 0.0, "idx": -1,
                   "last_at": 0.0, "hold_until": 0.0})
    if sync:
        sync_from_state()


def status() -> dict:
    slides = _slides()
    with _LOCK:
        idx, hold_until = _S["idx"], _S["hold_until"]
    return {"enabled": _enabled(), "index": idx, "slides": len(slides),
            "hold_s": max(0.0, round(hold_until - time.monotonic(), 1))}

def show(index: int, hold_s: float | None = None) -> dict | None:
    """手动上某一张图（0 起）。越界返回 None。不算"自动"，但同样会 hold。"""
    slides = _slides()
    if not slides or not (0 <= int(index) < len(slides)):
        return None
    i = int(index)
    ent = slides[i]
    media = _st.clean_media({"kind": "image", "url": ent["src"],
                             "title": ent.get("title") or "",
                             "sound": False, "mute_ai": True})
    ridx = None
    try:
        for j, it in enumerate((_st.read().get("rundown") or [])):
            if (it.get("url") or "") == ent["src"]:
                ridx = j
                break
    except Exception:
        pass
    _st.show_media(media, ridx)
    now = time.monotonic()
    with _LOCK:
        _S.update({"idx": i, "last_at": now,
                   "hold_until": now + (cfg.auto_cue_hold if hold_s is None
                                        else float(hold_s))})
    view.set_slide(i, ent.get("title") or "")
    _log("手动翻图 %02d/%02d · %s" % (i + 1, len(slides), ent.get("title") or ""))
    return {"index": i, "total": len(slides), "title": ent.get("title") or "",
            "url": ent["src"]}


def show_next() -> dict | None:
    return show(status()["index"] + 1)


def show_prev() -> dict | None:
    return show(max(0, status()["index"] - 1))


def off() -> dict:
    """收掉主画面，回同台。序号保留，下次 cue 接着往后走。"""
    _st.show_media({"kind": "none"}, None)
    hold()
    _log("手动收图 · 回同台")
    return {"index": status()["index"], "off": True}
