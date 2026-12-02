#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
co-cast · 单进程服务

一个 aiohttp 进程、一个端口，同时是舞台 + 耳朵 + 嘴。
状态在同一个进程里，没有跨进程同步，也没有代理层。

用法：python3 server.py [端口]     默认 8765
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import time

from aiohttp import web

import audio_server as A          # 复用它的 handler 和全局状态（ACT/SHOW/ENGINE…）
from show import recorder
from show.config import cfg
# 版面 / 侧重 / 素材的合法值和校验，只有一个出处（show.state），这里不另抄。
from show.state import SCENES, PHASES, STUDIOS, FLOORS, TRANSLATE_DIRS, clean_media

HERE = A.HERE
PORT = cfg.stage_port

# 舞台直接收的素材（拖进来 / 粘贴）。放在 .private，不污染仓库，也不进版本控制。
MEDIA_DIR = HERE / ".private" / "media"
MEDIA_MAX = 80 * 1024 * 1024
MEDIA_VIDEO_EXT = (".mp4", ".webm", ".mov", ".m4v")
MEDIA_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif")

# 进程内标志：state._touch 看到它就不再自 POST（会堵自己），靠下面的 watcher 推。
os.environ["LIVE_IN_PROCESS"] = "1"

# ---------------------------------------------------------------- 舞台状态
# 页面渲染状态（scene/card/ai/camVisible…），和 show.state（phase/muted/work）是两回事。
STATE = {"rev": int(time.time()) % 100000000, "cid": "", "state": {}, "ts": 0.0}
REC = recorder.get("stage", "serve")
PREV = {"state": None}


def record(state):
    """每次状态变更落一条。只记变化，不记重复 POST。"""
    prev = PREV["state"]
    PREV["state"] = state
    if prev is None:
        REC.emit("show.start", scene=state.get("scene"))
        return
    if state.get("scene") != prev.get("scene"):
        REC.emit("scene", to=state.get("scene"), prev=prev.get("scene"))
    if state.get("cardIndex") != prev.get("cardIndex"):
        REC.emit("card", index=state.get("cardIndex"))
    new_ai = state.get("ai") or {}
    old_ai = prev.get("ai") or {}
    if new_ai.get("status") != old_ai.get("status"):
        if old_ai.get("status") == "thinking" and old_ai.get("since"):
            REC.emit("ai.think", ms=max(0, int(time.time() * 1000 - old_ai["since"])))
        REC.emit("ai.status", to=new_ai.get("status"))
    if (new_ai.get("text") or "") != (old_ai.get("text") or ""):
        REC.emit("ai.text", text=new_ai.get("text") or "", status=new_ai.get("status"))
    if (state.get("media") or {}) != (prev.get("media") or {}):
        m = state.get("media") or {}
        REC.emit("media", kind=m.get("kind"), url=m.get("url"), title=m.get("title"))
    if (state.get("rundown") or []) != (prev.get("rundown") or []):
        REC.emit("rundown", count=len(state.get("rundown") or []),
                 index=state.get("rundownIndex"))


# ---------------------------------------------------------------- 推送总线
SUBSCRIBERS: list[asyncio.Queue] = []
_WATCH = {"rev": -1, "prep": -1}


def _prep_rows():
    try:
        from show import prep as _pp
        return _pp.read()
    except Exception:
        return []


def _snapshot() -> dict:
    from show import state as _st
    body = dict(STATE["state"])
    try:
        ss = _st.read()
        # phase/muted/work/title 是"场次级"状态；scene/media 是"版面级"，
        # 现在都只有 show.state 一个真源，这里统一覆盖，重启也不丢。
        for k in ("phase", "muted", "work", "title", "subtitle", "scene",
                  "studio", "translate", "translateDir", "subtitle_ext", "floor",
                  "voice", "rate", "director", "agc",
                  "media", "rundown", "rundownIndex", "live_at"):
            if k in ss:
                body[k] = ss[k]
        rev = max(int(STATE["rev"]), int(ss.get("rev") or 0))
    except Exception:
        rev = int(STATE["rev"])
    try:
        nprep = len(_prep_rows())
    except Exception:
        nprep = 0
    body["rev"] = rev
    body["prep_count"] = nprep
    body["hold"] = bool(A.ACT.get("hold_once"))
    try:
        from show.version import VERSION
        body["version"] = VERSION
    except Exception:
        pass
    return body


async def _publish(ev: str, payload: dict) -> None:
    dead = []
    for q in list(SUBSCRIBERS):
        try:
            q.put_nowait((ev, payload))
        except asyncio.QueueFull:
            try:
                q.get_nowait()                  # 落后的丢一帧，别阻塞
                q.put_nowait((ev, payload))
            except Exception:
                dead.append(q)
        except Exception:
            dead.append(q)
    for q in dead:
        try:
            SUBSCRIBERS.remove(q)
        except Exception:
            pass


async def _watch_loop() -> None:
    """唯一的轮询。文件变了才推。0.05s —— 进程内状态变更靠它兜底。"""
    while True:
        try:
            snap = _snapshot()
            if snap["rev"] != _WATCH["rev"]:
                _WATCH["rev"] = snap["rev"]
                await _publish("state", snap)
            if snap["prep_count"] != _WATCH["prep"]:
                _WATCH["prep"] = snap["prep_count"]
                await _publish("prep", {"count": snap["prep_count"]})
        except Exception:
            pass
        await asyncio.sleep(0.05)


# ---------------------------------------------------------------- 舞台路由
def _nocache(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def stage_index(request):
    return _nocache(web.FileResponse(HERE / "index.html"))


async def console_page(request):
    return _nocache(web.FileResponse(HERE / "console.html"))


async def get_state(request):
    from show import state as _st
    since = 0
    if "since" in request.query:
        try:
            since = int(request.query["since"])
        except ValueError:
            since = 0
    body = {"rev": STATE["rev"], "cid": STATE["cid"],
            "state": dict(STATE["state"]), "ts": STATE["ts"]}
    try:
        ss = _st.read()
        body["rev"] = max(int(body["rev"]), int(ss.get("rev") or 0))
        if not body.get("ts"):
            body["ts"] = ss.get("ts") or 0.0
    except Exception:
        pass
    try:
        ss = _st.read()
        body["state"]["phase"] = ss["phase"]
        body["state"]["scene"] = ss.get("scene") or "intro"
        body["state"]["media"] = ss.get("media") or clean_media({})
        body["state"]["rundown"] = ss.get("rundown") or []
        body["state"]["rundownIndex"] = ss.get("rundownIndex", -1)
        body["state"]["live_at"] = ss.get("live_at") or 0
        body["state"]["hold"] = bool(A.ACT.get("hold_once"))
        body["state"]["studio"] = ss.get("studio") or "talk"
        body["state"]["translate"] = bool(ss.get("translate", True))
        body["state"]["translateDir"] = ss.get("translateDir") or "en2zh"
        body["state"]["subtitle_ext"] = bool(ss.get("subtitle_ext", True))
        body["state"]["floor"] = ss.get("floor") or "auto"
        body["state"]["voice"] = ss.get("voice") or ""
        body["state"]["rate"] = float(ss.get("rate") or 1.0)
        body["state"]["director"] = bool(ss.get("director", False))
        body["state"]["agc"] = bool(ss.get("agc", True))
        body["state"]["muted"] = ss["muted"]
        body["state"]["work"] = ss["work"]
        body["state"]["title"] = ss["title"]
        body["state"]["subtitle"] = ss["subtitle"]
        from show.version import VERSION
        body["state"]["version"] = VERSION
    except Exception:
        pass
    if body["rev"] <= since:
        return web.Response(status=204)
    return web.json_response(body)


async def post_state(request):
    from show import state as _st
    data = await request.json()
    body_state = data.get("state", {}) if isinstance(data, dict) else {}
    # 白名单校验：只认 show.state 定义的值。坏值 400，别把状态写坏。
    scene = body_state.get("scene")
    if scene is not None and scene not in SCENES:
        return web.json_response({"ok": False, "why": "未知版面：%s" % scene}, status=400)
    phase = body_state.get("phase")
    if phase is not None and phase not in PHASES:
        return web.json_response({"ok": False, "why": "未知阶段：%s" % phase}, status=400)
    studio = body_state.get("studio")
    if studio is not None and studio not in STUDIOS:
        return web.json_response({"ok": False, "why": "未知工作状态：%s" % studio}, status=400)
    fl = body_state.get("floor")
    if fl is not None and fl not in FLOORS:
        return web.json_response({"ok": False, "why": "未知话语权：%s" % fl}, status=400)
    voice = body_state.get("voice")
    if voice is not None:
        voice = str(voice).strip()
        if len(voice) > 64 or (voice and not re.fullmatch(r"[A-Za-z0-9_.:-]+", voice)):
            return web.json_response({"ok": False, "why": "音色 ID 不合法"}, status=400)
    rate = body_state.get("rate")
    if rate is not None:
        try:
            rate = float(rate)
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "why": "语速不合法"}, status=400)
    tdir = body_state.get("translateDir")
    if tdir is not None and tdir not in TRANSLATE_DIRS:
        return web.json_response({"ok": False, "why": "未知翻译方向：%s" % tdir}, status=400)
    media = None
    if "media" in body_state:
        try:
            media = clean_media(body_state["media"])
        except ValueError as e:
            return web.json_response({"ok": False, "why": str(e)}, status=400)
    try:
        if phase:
            _st.set_phase(phase, scene)
        # 版面也落 show.state：scene 走上面的 set_phase，media 这里补。
        # 只有带 phase 的整包（live.py）才会同时带 scene，别重复写 scene。
        persist = {}
        if not phase and scene is not None:
            persist["scene"] = scene
        if studio is not None:
            persist["studio"] = studio
        if fl is not None:
            persist["floor"] = fl
        if "translate" in body_state:
            persist["translate"] = bool(body_state["translate"])
        if voice is not None:
            persist["voice"] = voice
        if rate is not None:
            persist["rate"] = max(0.75, min(1.4, rate))
        if tdir is not None:
            persist["translateDir"] = tdir
        if media is not None:
            persist["media"] = media
        if "rundown" in body_state:
            persist["rundown"] = list(body_state["rundown"] or [])
        if "rundownIndex" in body_state:
            _ri = body_state["rundownIndex"]
            persist["rundownIndex"] = int(_ri) if isinstance(_ri, (int, float)) else -1
        if persist:
            _st.update(**persist)
    except Exception:
        pass
    STATE["rev"] += 1
    STATE["cid"] = data.get("cid", "")
    # 合并而不是替换：页面只回推自己管的那几个字段，
    # 整份替换会把别的页面刚写进来的 scene/media 冲掉。
    STATE["state"].update(body_state)
    STATE["ts"] = time.time()
    try:
        record(STATE["state"])
    except Exception:
        pass
    return web.json_response({"rev": STATE["rev"]})


async def post_stage(request):
    """导演台切版面 / 侧重 / 主画面素材。只改传入的字段，其余不动。"""
    from show import state as _st
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    s = dict(STATE["state"])
    persist = {}
    try:
        if "scene" in data:
            scene = str(data.get("scene") or "")
            if scene not in SCENES:
                raise ValueError("未知版面：%s" % scene)
            s["scene"] = scene
            persist["scene"] = scene
        if "studio" in data:
            studio = str(data.get("studio") or "talk")
            if studio not in STUDIOS:
                raise ValueError("未知工作状态：%s" % studio)
            s["studio"] = studio
            persist["studio"] = studio
        if "floor" in data:
            fl = str(data.get("floor") or "auto")
            if fl not in FLOORS:
                raise ValueError("未知话语权：%s" % fl)
            s["floor"] = fl
            persist["floor"] = fl
        if "translate" in data:
            s["translate"] = bool(data["translate"])
            persist["translate"] = s["translate"]
        if "voice" in data:
            voice = str(data.get("voice") or "").strip()
            if len(voice) > 64 or (voice and not re.fullmatch(r"[A-Za-z0-9_.:-]+", voice)):
                raise ValueError("音色 ID 不合法")
            s["voice"] = voice
            persist["voice"] = voice
        if "rate" in data:
            try:
                rate = float(data["rate"])
            except (TypeError, ValueError):
                raise ValueError("语速不合法")
            rate = max(0.75, min(1.4, rate))
            s["rate"] = rate
            persist["rate"] = rate
        if "director" in data:
            s["director"] = bool(data["director"])
            persist["director"] = s["director"]
        if "agc" in data:
            s["agc"] = bool(data["agc"])
            persist["agc"] = s["agc"]
        if "translateDir" in data:
            tdir = str(data.get("translateDir") or "en2zh")
            if tdir not in TRANSLATE_DIRS:
                raise ValueError("未知翻译方向：%s" % tdir)
            s["translateDir"] = tdir
            persist["translateDir"] = tdir
        if "media" in data:
            s["media"] = clean_media(data.get("media"))
            persist["media"] = s["media"]
        for k in ("camVisible", "aiVisible", "mirror", "guides"):
            if k in data:
                s[k] = bool(data[k])
    except ValueError as e:
        return web.json_response({"ok": False, "why": str(e)}, status=400)
    if persist:
        try:
            _st.update(**persist)   # 一次写落盘，重启后版面/素材不丢
        except Exception:
            pass
    STATE["state"] = s
    STATE["rev"] += 1
    STATE["ts"] = time.time()
    try:
        record(s)
    except Exception:
        pass
    await _publish("state", _snapshot())
    return web.json_response({"ok": True, "state": s, "rev": STATE["rev"]})


async def post_newshow(request):
    """开新的一场：建场次、写标题/副标题、状态归零，留在准备阶段。

    直播 / 暂停中不许开新场 —— 那会把正在播的这场直接掐掉。
    """
    from show import state as _st
    from show.recorder import start_session, set_identity
    from show.schema import PLACEHOLDER_TITLES
    try:
        data = await request.json()
    except Exception:
        data = {}
    title = (data.get("title") or "").strip()
    subtitle = (data.get("subtitle") or "").strip()
    if title in PLACEHOLDER_TITLES:
        return web.json_response({"ok": False, "why": "标题不能为空或占位词"}, status=400)
    if not subtitle:
        return web.json_response({"ok": False, "why": "副标题要填：一句话说明这期聊什么"}, status=400)
    if A.current_phase() in ("live", "pause"):
        return web.json_response({"ok": False, "why": "正在直播/暂停，先结束这一场再开新场"}, status=409)
    from show.recorder import current_session as _cur
    old_id = (_cur() or {}).get("id")
    try:
        meta = start_session(title)
        meta = set_identity(title, subtitle)
    except Exception as e:
        return web.json_response({"ok": False, "why": "建场失败：%s" % e}, status=500)
    # 兜底：如果上一场没走 end 的归档，这里补上
    if old_id and old_id != meta.get("id"):
        try:
            from show.memory import write_memory_file
            write_memory_file(prev_id=old_id)
        except Exception as e:
            A.log("上一场记忆归档失败：%s", e)
    _st.update(phase="prep", scene="intro", muted=False,
               work={"label": "", "started": 0.0, "steps": []},
               rundown=[], rundownIndex=-1, live_at=0.0,
               studio="talk", translate=True, floor="auto",
               title=title, subtitle=subtitle, media=clean_media({}))
    try:
        await A.reset_context()
    except Exception as e:
        A.log("新场清上下文失败：%s", e)
    STATE["state"] = {}
    STATE["rev"] += 1
    STATE["ts"] = time.time()
    await _publish("state", _snapshot())
    await _publish("prep", {"count": 0})
    return web.json_response({"ok": True, "id": meta.get("id"), "title": title,
                              "subtitle": subtitle, "phase": "prep"})


RUNDOWN_ACTIONS = ("add", "next", "prev", "close", "clear")


async def post_restart(request):
    """重开直播：复用指定场次（默认当前场）的准备/文件/简报，新建场次直接开播。"""
    import shutil
    from show import state as _st
    from show.recorder import SESSIONS, current_session, start_session, set_identity
    try:
        data = await request.json()
    except Exception:
        data = {}
    if A.current_phase() in ("live", "pause"):
        return web.json_response({"ok": False, "why": "正在直播/暂停，先结束这一场再重开"}, status=409)
    from_sid = (data.get("from") or "").strip()
    if from_sid:
        try:
            src = SESSIONS / from_sid
            m = json.loads((src / "meta.json").read_text("utf-8"))
            title, subtitle = m.get("title", ""), m.get("subtitle", "")
        except Exception as e:
            return web.json_response({"ok": False, "why": "找不到这一场：%s" % e}, status=404)
    else:
        try:
            old = current_session()
        except Exception as e:
            return web.json_response({"ok": False, "why": "没有当前场次：%s" % e}, status=400)
        from_sid = old["id"]
        title, subtitle = old.get("title", ""), old.get("subtitle", "")
    try:
        meta = start_session(title or "重开")
        meta = set_identity(title, subtitle)
        nid = meta["id"]
        dst = SESSIONS / nid
        for name in ("prep.jsonl", "brief.md", "cards.json", "hotwords.json"):
            if (src / name).exists():
                shutil.copy2(src / name, dst / name)
        if (src / "files").is_dir():
            shutil.copytree(src / "files", dst / "files", dirs_exist_ok=True)
        # 这是一场完整的新场次：把复用的准备压成它自己的简报/卡片
        try:
            from show.distill import distill
            await distill(nid)
        except Exception as e:
            A.log("重开时提炼简报失败（继续开播）：%s", e)
    except Exception as e:
        return web.json_response({"ok": False, "why": "重开失败：%s" % e}, status=500)
    _st.update(phase="live", scene="dual", muted=False,
               work={"label": "", "started": 0.0, "steps": []},
               rundown=[], rundownIndex=-1, live_at=time.time(),
               studio="talk", translate=True, floor="auto",
               title=title, subtitle=subtitle,
               media=clean_media({}))
    try:
        await A.reset_context()
    except Exception as e:
        A.log("重开清上下文失败：%s", e)
    STATE["state"] = {}
    STATE["rev"] += 1
    STATE["ts"] = time.time()
    await _publish("state", _snapshot())
    await _publish("prep", {"count": 0})
    return web.json_response({"ok": True, "id": nid, "phase": "live", "title": title})


async def post_rundown(request):
    """素材带：开播前排好，直播中一键下一个。"""
    from show import state as _st
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    action = str(data.get("action") or "")
    if action not in RUNDOWN_ACTIONS:
        return web.json_response({"ok": False, "why": "未知操作：%s" % action}, status=400)
    ss = _st.read()
    lst = list(ss.get("rundown") or [])
    raw_idx = ss.get("rundownIndex", -1)
    idx = int(raw_idx) if isinstance(raw_idx, (int, float)) else -1   # 0 是合法下标
    media = dict(ss.get("media") or {})
    scene = ss.get("scene") or "dual"
    try:
        if action == "add":
            item = clean_media(data.get("media"))
            if item.get("kind") == "none" or not item.get("url"):
                raise ValueError("没有素材")
            lst.append(item)
            if data.get("show", True):
                idx = len(lst) - 1
                media, scene = item, "media"
        elif action == "next":
            if not lst:
                raise ValueError("素材带是空的")
            idx = (idx + 1) % len(lst) if idx >= 0 else 0
            media, scene = lst[idx], "media"
        elif action == "prev":
            if not lst:
                raise ValueError("素材带是空的")
            idx = (idx - 1) % len(lst) if idx >= 0 else len(lst) - 1
            media, scene = lst[idx], "media"
        elif action == "close":
            media, scene = clean_media({"kind": "none"}), "dual"
        else:  # clear
            lst, idx = [], -1
            media, scene = clean_media({"kind": "none"}), "dual"
    except ValueError as e:
        return web.json_response({"ok": False, "why": str(e)}, status=400)
    _st.update(rundown=lst, rundownIndex=idx, media=media, scene=scene)
    s = dict(STATE["state"])
    s.update({"rundown": lst, "rundownIndex": idx, "media": media, "scene": scene})
    STATE["state"] = s
    STATE["rev"] += 1
    STATE["ts"] = time.time()
    try:
        record(s)
    except Exception:
        pass
    await _publish("state", _snapshot())
    return web.json_response({"ok": True, "rundown": lst, "index": idx,
                              "media": media, "scene": scene})


async def get_work(request):
    from show import state as _st
    return web.json_response(dict(_st.work(), now=time.time()))


async def post_work(request):
    from show import state as _st
    data = await request.json()
    label = (data.get("label") or "").strip()
    if data.get("done") or (not label and not data.get("step")):
        _st.set_work()
    else:
        _st.set_work(label=label, step=(data.get("step") or "").strip())
    return web.json_response({"ok": True})


def _prep_append(body):
    from show import prep as _pp
    n = _pp.append(body.get("who", "王哥"), body.get("text") or "",
                   body.get("kind", "text"),
                   name=body.get("name"), note=body.get("note"), done=body.get("done"))
    return {"ok": True, "count": n}


async def get_prep(request):
    from show.recorder import current_session
    try:
        _m = current_session()
        sid, title = _m["id"], _m.get("title", "")
        sub = _m.get("subtitle", "")
        tps = _m.get("topics") or []
        cat = _m.get("category") or ""
    except Exception:
        sid, title, sub, tps, cat = "", "", "", [], ""
    rows = _prep_rows()
    total = len(rows)
    since = 0.0
    if "since" in request.query:
        try:
            since = float(request.query["since"])
        except ValueError:
            since = 0.0
    if since:
        rows = [r for r in rows if float(r.get("t") or 0) > since]
    last = max([float(r.get("t") or 0) for r in _prep_rows()] or [0])
    return web.json_response({"sid": sid, "title": title, "subtitle": sub,
                              "topics": tps, "category": cat,
                              "rows": rows, "total": total, "last": last})


async def post_prep(request):
    data = await request.json()
    n = _prep_append(data)
    # 王哥发的准备，一律交给导演；导演自己写的行不重复触发
    if (data.get("who") or "王哥") == "王哥":
        try:
            import asyncio as _aio
            _aio.create_task(A._director_reply())
        except Exception as e:
            A.log("prep 后导演没起来：%s", e)
    return web.json_response(n)


async def post_reply(request):
    data = await request.json()
    return web.json_response(_prep_append({"who": "导演", "text": data.get("text", ""),
                                           "kind": data.get("kind", "text")}))


async def get_cards(request):
    try:
        from show import brief as _b
        from show.recorder import current_session
        return web.json_response({"cards": _b.cards_for(current_session()["id"])})
    except Exception:
        return web.json_response({"cards": []})


async def get_meta(request):
    from show.recorder import current_session
    out = {"ts": STATE["ts"], "rev": STATE["rev"]}
    try:
        m = current_session()
        out.update({"title": m.get("title", ""), "subtitle": m.get("subtitle", ""),
                    "topics": m.get("topics") or [], "category": m.get("category", "")})
    except Exception:
        pass
    return web.json_response(out)


async def get_sessions(request):
    from show.recorder import list_sessions, current_session
    from show import schema as _sc
    try:
        cur = current_session()["id"]
    except Exception:
        cur = ""
    rows = list_sessions(30)
    for m in rows:
        m["problems"] = _sc.problems(m)
    return web.json_response({"current": cur, "sessions": rows})


def _summary():
    try:
        from show.brief import cards_for
        from show.recorder import current_session
        sid = current_session()["id"]
        rows = []
        f = recorder.SESSIONS / sid / "audio.jsonl"
        if f.exists():
            for line in f.read_text("utf-8", errors="replace").splitlines():
                try:
                    rows.append(json.loads(line))
                except Exception:
                    continue
        lines = []
        sm = recorder.SESSIONS / sid / "summary.md"
        if sm.exists():
            for raw in sm.read_text("utf-8", errors="replace").splitlines():
                t = raw.strip()
                if not t:
                    continue
                if t.startswith("## "):
                    lines.append({"who": "○", "text": t[3:].strip(), "head": True})
                elif t.startswith("- "):
                    lines.append({"who": "·", "text": t[2:].strip()})
                else:
                    lines.append({"who": "", "text": t})
        if not lines:
            for r in rows:
                t = (r.get("text") or "").strip()
                if not t:
                    continue
                if r.get("type") == "user.said":
                    lines.append({"who": "王哥", "text": t[:60]})
                elif r.get("type") == "ai.said":
                    lines.append({"who": "半拍", "text": t[:60]})
        dur = int(rows[-1]["t"]) if rows else 0
        return {"title": current_session().get("title", ""), "minutes": dur // 60,
                "lines": lines[-40:], "cards": cards_for(sid), "summarized": sm.exists()}
    except Exception as e:
        return {"title": "", "minutes": 0, "lines": [], "cards": [], "error": str(e)}


async def get_summary(request):
    sid = request.query.get("sid", "")
    if sid:
        from show.recorder import SESSIONS
        f = SESSIONS / sid / "summary.md"
        mf = SESSIONS / sid / "meta.json"
        try:
            meta = json.loads(mf.read_text("utf-8"))
        except Exception:
            meta = {"id": sid}
        return web.json_response({"sid": sid, "meta": meta,
                                  "summary": f.read_text("utf-8") if f.exists() else ""})
    return web.json_response(_summary())


def _read_doc(name: str, raw: bytes) -> str:
    low = name.lower()
    try:
        if low.endswith(".pdf"):
            import io
            import fitz
            doc = fitz.open(stream=raw, filetype="pdf")
            pages = [p.get_text() for p in doc[:20]]
            doc.close()
            text = "\n".join(pages).strip()
            return ("PDF %d 页：\n%s" % (len(pages), text[:1200])) if text else "PDF 里没提取到文字（可能是扫描件）"
        if low.endswith(".docx"):
            import io
            import docx
            d = docx.Document(io.BytesIO(raw))
            text = "\n".join(p.text for p in d.paragraphs if p.text.strip())
            return ("Word %d 段：\n%s" % (len(d.paragraphs), text[:1200])) if text else "Word 里没有正文"
        if low.endswith(".xlsx"):
            import io
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            out = []
            for ws in wb.worksheets[:3]:
                out.append("［%s］" % ws.title)
                for row in list(ws.iter_rows(values_only=True))[:40]:
                    cells = [str(c) for c in row if c is not None]
                    if cells:
                        out.append(" | ".join(cells))
            wb.close()
            text = "\n".join(out)
            return ("表格 %d 行：\n%s" % (len(out), text[:1200])) if text.strip() else "表格是空的"
        return raw.decode("utf-8", errors="replace")[:900]
    except Exception as e:
        return "这个文件读不了（%s）：%.1f KB" % (e, len(raw) / 1024.0)


async def post_upload(request):
    from show.recorder import current_session
    import hashlib
    import time as _t
    try:
        data = await request.json()
        sid = current_session()["id"]
        d = recorder.SESSIONS / sid / "files"
        d.mkdir(parents=True, exist_ok=True)
        name = (data.get("name") or "file").replace("/", "_")[:80]
        raw = base64.b64decode(data.get("data", "") or "")
        sha = hashlib.sha1(raw).hexdigest()

        # 去重：内容相同的文件只记一次，避免同一份传两次出现两条
        from show import prep as _pp
        for r in _pp.read():
            if r.get("note", "").endswith("sha:" + sha[:12]):
                return web.json_response({"ok": True, "name": name, "kind": data.get("kind", "file"),
                                          "dup": True, "summary": "（这份文件已经收过，没重复记）"})

        (d / name).write_bytes(raw)
        kind = data.get("kind", "file")
        if kind == "image":
            # 主 agent 有视觉：直接把图交给它，让导演知道“这是什么”
            try:
                from show.director import describe_image
                from show import prep as _pp
                from show.distill import render
                m = current_session()
                ctx = "本场：%s（%s）\n%s" % (m.get("title", ""), m.get("subtitle", ""),
                                              render(_pp.read()))
                desc = await describe_image(str(d / name), ctx)
                summary = "图片：%s" % (desc or name)
            except Exception as e:
                summary = "图片：%s（%d KB，看图失败：%s）" % (
                    name, max(1, len(raw) // 1024), e)
        else:
            summary = _read_doc(name, raw)
        _prep_append({"who": "王哥", "kind": "file", "name": name,
                      "text": summary, "note": "上传于 %s · sha:%s" % (_t.strftime("%H:%M"), sha[:12])})

        # 上传也要真的交给导演，不能只提示
        try:
            import asyncio as _aio
            _aio.create_task(A._director_reply())
        except Exception as e:
            A.log("上传后导演没起来：%s", e)

        return web.json_response({"ok": True, "name": name, "kind": kind, "summary": summary})
    except Exception as e:
        return web.json_response({"ok": False, "why": str(e)})


async def post_yield(request):
    """人拿话权时，按「说完了」才让 AI 接。"""
    ok = await A.yield_floor()
    if not ok:
        return web.json_response({"ok": False, "why": "现在没有在跑的对话"}, status=409)
    return web.json_response({"ok": True})


async def post_voice_preview(request):
    """试听：用当前音色/语速合成一句，返回 wav 给控制台播放。"""
    try:
        data = await request.json()
    except Exception:
        data = {}
    text = (data.get("text") or "").strip()[:120] or "你好，我是半拍。今天想和你聊点有意思的。"
    voice = str(data.get("voice") or "").strip()[:64]
    try:
        wav = await A.preview_voice(text, voice)
    except Exception as e:
        return web.json_response({"ok": False, "why": str(e)}, status=503)
    return web.Response(body=wav, content_type="audio/wav",
                        headers={"Cache-Control": "no-store"})


async def post_media_file(request):
    """舞台拖进来的图片/视频：落盘，返回一个站内可播的 URL。"""
    import hashlib
    try:
        data = await request.json()
        raw = base64.b64decode(data.get("data") or "")
        if not raw:
            return web.json_response({"ok": False, "why": "空文件"}, status=400)
        if len(raw) > MEDIA_MAX:
            return web.json_response({"ok": False, "why": "文件太大（上限 80MB）"}, status=413)
        name = (data.get("name") or "media").strip()
        ext = os.path.splitext(name)[1].lower()
        ctype = (data.get("type") or "").lower()
        if ext in MEDIA_VIDEO_EXT or ctype.startswith("video/"):
            kind = "video"
        elif ext in MEDIA_IMAGE_EXT or ctype.startswith("image/"):
            kind = "image"
        else:
            return web.json_response({"ok": False, "why": "只收图片或视频"}, status=400)
        if not ext:
            ext = ".mp4" if kind == "video" else ".png"
        fn = hashlib.sha1(raw).hexdigest()[:16] + ext
        MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        (MEDIA_DIR / fn).write_bytes(raw)
        return web.json_response({"ok": True, "url": "/media/" + fn, "kind": kind})
    except Exception as e:
        return web.json_response({"ok": False, "why": str(e)}, status=500)


async def media_file(request):
    """站内素材播放：只允许 .private/media 下的文件，防目录穿越。"""
    name = request.match_info["name"]
    root = MEDIA_DIR.resolve()
    target = (root / name).resolve()
    if root not in target.parents or not target.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(target)


async def post_link(request):
    import urllib.request as _ur
    data = await request.json()
    url = (data.get("url") or "").strip()
    if not re.match(r"^https?://", url):
        return web.json_response({"ok": False, "why": "不是 http(s) 链接"})
    try:
        req = _ur.Request(url, headers={"User-Agent": "Mozilla/5.0 (Macintosh)"})
        with _ur.urlopen(req, timeout=8) as r:
            html = r.read(400_000).decode("utf-8", errors="replace")
    except Exception as e:
        return web.json_response({"ok": False, "why": "抓取失败：%s" % e})
    title = ""
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    if m:
        title = re.sub(r"\s+", " ", m.group(1)).strip()[:120]
    body_txt = re.sub(r"(?is)<(script|style|nav|footer)[^>]*>.*?</\1>", " ", html)
    body_txt = re.sub(r"(?s)<[^>]+>", " ", body_txt)
    body_txt = re.sub(r"\s+", " ", body_txt).strip()[:1200]
    summary = ("%s\n%s" % (title, body_txt)).strip()
    _prep_append({"who": "王哥", "kind": "link", "name": title or url,
                  "text": summary, "note": url})
    return web.json_response({"ok": True, "title": title or url, "summary": summary[:600]})


async def post_touch(request):
    # 状态刚被写过，立刻推 —— 不等 watcher 那一轮。
    # （live.py 等外部进程写状态时仍会 POST 到这里）
    snap = _snapshot()
    if snap["rev"] != _WATCH["rev"]:
        _WATCH["rev"] = snap["rev"]
        await _publish("state", snap)
    return web.json_response({"ok": True})


async def events(request):
    resp = web.StreamResponse(status=200, headers={
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-store",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    })
    await resp.prepare(request)
    q: asyncio.Queue = asyncio.Queue(maxsize=32)
    SUBSCRIBERS.append(q)
    try:
        snap = _snapshot()
        await resp.write(("event: state\ndata: %s\n\n"
                          % json.dumps(snap, ensure_ascii=False)).encode())
        _WATCH["rev"] = snap["rev"]
        while True:
            try:
                ev, payload = await asyncio.wait_for(q.get(), timeout=15)
                chunk = "event: %s\ndata: %s\n\n" % (ev, json.dumps(payload, ensure_ascii=False))
            except asyncio.TimeoutError:
                chunk = ": ping\n\n"
            await resp.write(chunk.encode())
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    except Exception as e:
        if "Cannot write to closing transport" not in str(e):
            A.log("SSE 写失败：%s", e)
    finally:
        try:
            SUBSCRIBERS.remove(q)
        except Exception:
            pass
    return resp


async def observe_page(request):
    """观测台：只读，看数据流和控制信号，不碰任何写接口。"""
    return _nocache(web.FileResponse(HERE / "observe.html"))


async def tail_log(request):
    """GET /__tail?n=200 —— audio.log 尾部 N 行（观测台专用，只读）。

    日志行带毫秒时间戳 + 级别，前端按「内容」去重即可。
    不读其它服务日志，也不做任何写操作 —— 纯观测，零副作用。
    """
    try:
        n = int(request.query.get("n", "200"))
    except ValueError:
        n = 200
    n = max(1, min(2000, n))
    path = cfg.state_file.parent / "audio.log"
    try:
        data = path.read_text("utf-8", errors="replace")
    except Exception:
        return web.json_response({"lines": []})
    lines = data.splitlines()[-n:]
    return web.json_response({"lines": lines})


def make_app():
    # aiohttp 默认只收 1MB 请求体；媒体上传是 base64，放宽到上限 + 余量。
    app = web.Application(client_max_size=MEDIA_MAX + 1024 * 1024)

    # 舞台页面
    app.router.add_get("/", stage_index)
    app.router.add_get("/console", console_page)
    app.router.add_get("/console/", console_page)
    app.router.add_get("/observe", observe_page)
    app.router.add_get("/observe/", observe_page)

    # 语音通道（来自 audio_server）
    app.router.add_get("/__session", A.session_info)
    app.router.add_post("/__busy", A.busy_endpoint)
    app.router.add_get("/__health", A.health_endpoint)
    app.router.add_get("/__mic.wav", A.mic_wav_endpoint)
    app.router.add_post("/__interrupt", A.interrupt_endpoint)
    app.router.add_post("/__phase", A.phase_endpoint)
    app.router.add_post("/__nudge", A.nudge_endpoint)
    app.router.add_post("/__mute", A.mute_endpoint)
    app.router.add_post("/__hold", A.hold_endpoint)
    app.router.add_post("/__subtitle", A.subtitle_endpoint)
    app.router.add_post("/__mic", A.mic_endpoint)
    app.router.add_get("/ws", A.ws_handler)

    # 舞台状态 / 数据
    app.router.add_get("/__state", get_state)
    app.router.add_post("/__state", post_state)
    app.router.add_post("/__stage", post_stage)
    app.router.add_post("/__newshow", post_newshow)
    app.router.add_post("/__restart", post_restart)
    app.router.add_post("/__rundown", post_rundown)
    app.router.add_get("/__work", get_work)
    app.router.add_post("/__work", post_work)
    app.router.add_get("/__prep", get_prep)
    app.router.add_post("/__prep", post_prep)
    app.router.add_post("/__reply", post_reply)
    app.router.add_get("/__summary", get_summary)
    app.router.add_get("/__cards", get_cards)
    app.router.add_get("/__meta", get_meta)
    app.router.add_get("/__sessions", get_sessions)
    app.router.add_post("/__upload", post_upload)
    app.router.add_post("/__media", post_media_file)
    app.router.add_post("/__voice/preview", post_voice_preview)
    app.router.add_post("/__yield", post_yield)
    app.router.add_get("/media/{name:.*}", media_file)
    app.router.add_post("/__link", post_link)
    app.router.add_post("/__touch", post_touch)
    app.router.add_get("/__events", events)
    app.router.add_get("/__tail", tail_log)

    # 静态文件兜底
    app.router.add_get("/{name:.*}", A.static_file)
    return app


def _selfcheck():
    need = ("stage_index", "console_page", "get_state", "post_state", "get_work",
            "post_work", "get_prep", "post_prep", "post_reply", "get_cards",
            "get_meta", "get_sessions", "post_upload", "post_link", "post_touch",
            "post_media_file", "media_file", "post_rundown", "post_newshow", "post_restart",
            "post_yield",
            "post_voice_preview",
            "events", "_publish", "_watch_loop", "_snapshot")
    missing = [n for n in need if n not in globals()]
    if missing:
        print("✗ 服务自检失败，缺：%s" % ", ".join(missing))
        raise SystemExit(1)


async def main():
    _selfcheck()
    A._selfcheck()
    global _TTS_LOCK
    A._TTS_LOCK = asyncio.Lock()

    asyncio.create_task(_watch_loop())

    # 带外凭据（live.py tell/hush 用）
    # 路径跟 state_file 走：沙盒测试指到临时目录时，凭据也一并隔离，
    # 不会再把真实 .private/rtc.json 的 base 覆盖成 mock 引擎地址。
    try:
        tok = cfg.token_or()
        base = ""
        if A.ENGINE and getattr(A.ENGINE, "uri", ""):
            base = A.ENGINE.uri.replace("wss://", "https://").replace("ws://", "http://")
        if tok and base:
            priv = cfg.state_file.parent
            priv.mkdir(exist_ok=True)
            f = priv / "rtc.json"
            f.write_text(json.dumps({"base": base, "token": tok}), "utf-8")
            os.chmod(f, 0o600)
    except Exception as e:
        print("[warn] 写不了带外凭据：%s" % e, flush=True)

    asyncio.create_task(A.idle_watch())
    if A.ENGINE is not None:
        async def _eager():
            try:
                await A.ENGINE.open()
                print("    引擎会话：%s" % (getattr(A.ENGINE, "session_id", "") or "?"), flush=True)
            except Exception as e:
                print("    [warn] 引擎预连失败：%s" % e, flush=True)
        asyncio.create_task(_eager())

    runner = web.AppRunner(make_app(), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", PORT).start()

    line = "─" * 56
    from show.version import VERSION
    print(line)
    print("  co-cast v%s · 已启动（单机）" % VERSION)
    print(line)
    print("  舞台    http://localhost:%d/" % PORT)
    print("  控制台  http://localhost:%d/console" % PORT)
    print("  语音引擎：%s" % (A.ENGINE.name if A.ENGINE else "本地 say"))
    _sid = recorder.current_id()
    print("  本场记录：%s" % (("sessions/" + _sid) if _sid else "（还没有场次，live.py start 开一场）"))
    print(line, flush=True)

    await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n已停止")
