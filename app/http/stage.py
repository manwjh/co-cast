# -*- coding: utf-8 -*-
"""
舞台状态 / 素材 / 场次 / 上传 / 链接 / SSE / 静态托管。

依赖方向：http → turn → (audio, director)；这里不 import server / live。
"""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import time
import urllib.parse
import urllib.request

from aiohttp import web

from app.bus import SUBSCRIBERS, publish
from app.config import cfg
from app.director.orchestrate import dispatch
from app.state import (DEFAULT_AVATAR, FLOORS, PHASES, SCENES, STUDIOS,
                       TRANSLATE_DIRS, clean_avatar, clean_media)
from app.turn.core import ACT, HERE, KIND_ALERT, KIND_SESSION, current_phase, log
from app.turn.rtc import reset_context, yield_floor

_LAST_PERSIST_WARN = [0.0]


def _warn_persist(what: str, e: Exception) -> None:
    """状态落盘失败要让人知道：页面显示已保存、重启后却没了的坑在这里。"""
    now = time.time()
    if now - _LAST_PERSIST_WARN[0] < 30.0:
        return
    _LAST_PERSIST_WARN[0] = now
    log("状态落盘失败（%s）：%s —— 控制台/版面改动重启后会丢", what, e,
        kind=KIND_ALERT, warn=True)
from app.turn.ws import preview_voice
from show import recorder

# Vue 构建产物目录（frontend 下 `npm run build` 生成）。唯一页面源。
DIST = HERE / "frontend" / "dist"

# 舞台直接收的素材（拖进来 / 粘贴）。放在 state 目录（默认 .private），不进版本控制。
MEDIA_DIR = cfg.state_file.parent / "media"
MEDIA_MAX = 80 * 1024 * 1024
MEDIA_VIDEO_EXT = (".mp4", ".webm", ".mov", ".m4v")
MEDIA_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif")

# 文件名没带扩展名时按 Content-Type 补。只认白名单里的格式：
# 存成任意扩展名会被同源静态托管当 HTML/SVG 执行。
_MEDIA_CTYPE_EXT = {
    "video/mp4": ".mp4", "video/webm": ".webm", "video/quicktime": ".mov",
    "image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif",
    "image/webp": ".webp", "image/avif": ".avif",
}

# 场次号只允许这些字符：挡住 `../` 之类的路径穿越。
_SID_RE = re.compile(r"[0-9A-Za-z_-]{1,64}")

# 静态兜底只放行这些扩展名，别把 .py/.json 源码当静态文件泄出去（.bin=烘焙动画片段）。
_STATIC_EXT = (".html", ".js", ".css", ".svg", ".ico", ".png", ".jpg", ".jpeg",
               ".gif", ".webp", ".avif", ".woff", ".woff2", ".ttf", ".map",
               ".mp4", ".webm", ".mov", ".m4v", ".wav", ".mp3", ".webmanifest", ".glb", ".gltf", ".fbx", ".bin")  # .bin=烘焙动画片段

RUNDOWN_ACTIONS = ("add", "next", "prev", "close", "clear")

# ---------------------------------------------------------------- 舞台状态
# 页面渲染状态（scene/card/ai/camVisible…），和 show.state（phase/muted/work）是两回事。
STATE = {"rev": int(time.time()) % 100000000, "cid": "", "state": {}, "ts": 0.0}
REC = recorder.get("stage", "stage")
PREV = {"state": None}


def record(state):
    """每次状态变更落一条。只记变化，不记重复 POST。"""
    prev = PREV["state"]
    PREV["state"] = copy.deepcopy(state)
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
# SUBSCRIBERS / publish 已抽到 app.bus；这里只留 watcher 的本地游标。
_WATCH = {"rev": -1, "prep": -1}; _PREP_CACHE = {"key": None, "rows": []}


def _prep_rows():
    try:
        from show import prep as _pp
        p = _pp.path()
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
        if _PREP_CACHE["key"] != key:
            _PREP_CACHE.update(key=key, rows=_pp.read())
        return _PREP_CACHE["rows"]
    except Exception:
        return []


def _snapshot() -> dict:
    from app import state as _st
    body = dict(STATE["state"])
    try:
        ss = _st.read()
        # phase/muted/work/title 是"场次级"状态；scene/media 是"版面级"，
        # 都以 show.state 为真源，这里统一覆盖，重启也不丢。
        for k in ("phase", "muted", "work", "title", "subtitle", "scene",
                  "studio", "translate", "translateDir", "subtitle_ext", "floor",
                  "voice", "rate", "agc", "micDevice", "avatar",
                  "studioPreset", "media", "rundown", "rundownIndex", "live_at"):
            if k in ss:
                body[k] = ss[k]
        rev = int(STATE["rev"]) + int(ss.get("rev") or 0)
    except Exception:
        rev = int(STATE["rev"])
    # 演播室预设（全局库 + 场次选中的那套）跟着 state 事件一起推：两页面同一份，
    # 改一处两处一起变。字段名不能叫 studio —— 那是「对话 / 聆听」的工作状态。
    try:
        from app import studio_presets as _sp
        presets = _sp.snapshot()
        body["studioPresets"] = presets
        rev += int(presets.get("rev") or 0)
    except Exception:
        pass
    nprep = len(_prep_rows())
    body["rev"] = rev
    body["prep_count"] = nprep
    body["hold"] = bool(ACT.get("hold_once"))
    try:
        from show.version import VERSION
        body["version"] = VERSION
    except Exception:
        pass
    return body


async def _watch_loop() -> None:
    """唯一的轮询。文件变了才推。0.05s —— 进程内状态变更靠它兜底。"""
    while True:
        try:
            snap = _snapshot()
            if snap["rev"] != _WATCH["rev"]:
                _WATCH["rev"] = snap["rev"]
                await publish("state", snap)
            if snap["prep_count"] != _WATCH["prep"]:
                _WATCH["prep"] = snap["prep_count"]
                await publish("prep", {"count": snap["prep_count"]})
        except Exception:
            pass
        await asyncio.sleep(0.05)


# ---------------------------------------------------------------- 舞台路由
def _nocache(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _page(name: str):
    """页面文件：只托管 Vue 构建产物（frontend/dist）。"""
    f = DIST / name
    if not f.is_file():
        raise web.HTTPNotFound(
            text="页面未构建：请先 `cd frontend && npm run build`")
    return _nocache(web.FileResponse(f))


async def stage_index(request):
    """默认直播前台：3D 空间演播室。"""
    return _page("studio.html")


async def console_page(request):
    return _page("console.html")


async def observe_page(request):
    """观测台：只读，看数据流和控制信号，不碰任何写接口。"""
    return _page("observe.html")


async def studio_page(request):
    """3D 空间演播室：独立页面，复用 /__state 和 /__events 的信号。"""
    return _page("studio.html")


async def get_state(request):
    from app import state as _st
    since = 0
    if "since" in request.query:
        try:
            since = int(request.query["since"])
        except ValueError:
            since = 0
    body = {"rev": STATE["rev"], "cid": STATE["cid"],
            "state": dict(STATE["state"]), "ts": STATE["ts"]}
    try:
        from show import clock as _clock
        body["clock"] = _clock.info()      # 全场时钟：t0 / 已经过的毫秒 / live 起点
    except Exception:
        pass
    try:
        ss = _st.read()
        body["rev"] = int(body["rev"]) + int(ss.get("rev") or 0)
        if not body.get("ts"):
            body["ts"] = ss.get("ts") or 0.0
        body["state"].update({
            "phase": ss["phase"],
            "scene": ss.get("scene") or "intro",
            "media": ss.get("media") or clean_media({}),
            "rundown": ss.get("rundown") or [],
            "rundownIndex": ss.get("rundownIndex", -1),
            "live_at": ss.get("live_at") or 0,
            "hold": bool(ACT.get("hold_once")),
            "studio": ss.get("studio") or "talk",
            "translate": bool(ss.get("translate", True)),
            "translateDir": ss.get("translateDir") or "en2zh",
            "subtitle_ext": bool(ss.get("subtitle_ext", True)),
            "floor": ss.get("floor") or "auto",
            "voice": ss.get("voice") or "",
            "rate": float(ss.get("rate") or 1.0),
            "agc": bool(ss.get("agc", True)),
            # 导演台点名的音源：舞台页刷新后先按它开麦，别被自动挑法换掉。
            "micDevice": ss.get("micDevice") or "",
            "avatar": ss.get("avatar") or dict(DEFAULT_AVATAR),
            "studioPreset": ss.get("studioPreset") or "preset-default",
            "muted": ss["muted"],
            "work": ss["work"],
            "title": ss["title"],
            "subtitle": ss["subtitle"],
        })
        from show.version import VERSION
        body["state"]["version"] = VERSION
    except Exception:
        pass
    # 演播室预设：和 SSE 那条路同一份快照（见 _snapshot）。
    try:
        from app import studio_presets as _sp
        presets = _sp.snapshot()
        body["state"]["studioPresets"] = presets
        body["rev"] = int(body["rev"]) + int(presets.get("rev") or 0)
    except Exception:
        pass
    if body["rev"] <= since:
        return web.Response(status=204)
    return web.json_response(body)


async def post_state(request):
    from app import state as _st
    data = await request.json()
    if not isinstance(data, dict):
        return web.json_response({"ok": False, "why": "请求体必须是对象"}, status=400)
    body_state = data.get("state") or {}
    if not isinstance(body_state, dict):
        body_state = {}
    # 白名单校验：只认 show.state 定义的值。坏值 400，别把状态写坏。
    scene = body_state.get("scene")
    if scene is not None and scene not in SCENES:
        return web.json_response({"ok": False, "why": "未知版面：%s" % scene}, status=400)
    phase = body_state.get("phase")
    if phase is not None:
        # 阶段只能走 /__phase：那边才是唯一编排点（身份校验、开播提炼、引擎预连、
        # cues/view 复位、过渡页）。经 /__state 直写会跳过这些副作用，且 CLI 与页面
        # 并发时互相覆盖。这里明确拒绝，给出可执行的出口。
        if phase not in PHASES:
            return web.json_response({"ok": False, "why": "未知阶段：%s" % phase}, status=400)
        return web.json_response(
            {"ok": False, "why": "阶段切换请用 POST /__phase",
             "fix": "python3 live.py phase %s" % phase},
            status=409)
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
    avatar = None
    if "avatar" in body_state:
        try:
            avatar = clean_avatar(body_state["avatar"])
        except ValueError as e:
            return web.json_response({"ok": False, "why": str(e)}, status=400)
        body_state["avatar"] = avatar
    try:
        # 版面直接落 show.state（阶段已在上方 409 拦截，这里不可能带 phase）。
        persist = {}
        if scene is not None:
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
        if avatar is not None:
            persist["avatar"] = avatar
        if "rundown" in body_state:
            persist["rundown"] = list(body_state["rundown"] or [])
        if "rundownIndex" in body_state:
            _ri = body_state["rundownIndex"]
            persist["rundownIndex"] = int(_ri) if isinstance(_ri, (int, float)) else -1
        if persist:
            _st.update(**persist)
    except Exception as e:
        # 落盘失败只影响重启后的恢复；页面状态照常生效，但必须留痕，
        # 否则「改了没生效」会被当成前端 bug 查半天。
        log("状态落盘失败：%s", e, kind=KIND_ALERT, warn=True)
    STATE["rev"] += 1
    STATE["cid"] = data.get("cid", "")
    # 合并而不是替换：页面只回推自己管的那几个字段，
    # 整份替换会把别的页面刚写进来的 scene/media 冲掉。
    STATE["state"].update(body_state)
    STATE["ts"] = time.time()
    try:
        record(STATE["state"])
    except Exception as e:
        _warn_persist("页面状态", e)
    return web.json_response({"rev": STATE["rev"]})


async def post_stage(request):
    """导演台切版面 / 侧重 / 主画面素材。只改传入的字段，其余不动。"""
    from app import state as _st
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
        if "avatar" in data:
            s["avatar"] = clean_avatar(data.get("avatar"))
            persist["avatar"] = s["avatar"]
        for k in ("camVisible", "aiVisible", "mirror", "guides"):
            if k in data:
                s[k] = bool(data[k])
    except ValueError as e:
        return web.json_response({"ok": False, "why": str(e)}, status=400)
    if persist:
        try:
            _st.update(**persist)   # 一次写落盘，重启后版面/素材不丢
        except Exception as e:
            _warn_persist("版面/素材", e)
    STATE["state"] = s
    STATE["rev"] += 1
    STATE["ts"] = time.time()
    try:
        record(s)
    except Exception as e:
        _warn_persist("页面状态", e)
    await publish("state", _snapshot())
    # 手动切版面/换主画面也算接管：别让自动翻图立刻把人的动作盖掉。
    if "scene" in data or "media" in data:
        try:
            from show import cues as _cues
            _cues.hold()
        except Exception:
            pass
    return web.json_response({"ok": True, "state": s, "rev": STATE["rev"]})


def _apply_persona_binding(persona: str) -> dict:
    """把这张人设卡绑定的音色/语速/形象落到本场状态。

    整张覆盖，不做「有就改、没有就留着」：留旧值等于老耿的声音跟着小闹
    上场，这种错位比没声音更难查。换场 / 换人设 / 重开都走这里。
    """
    from app import state as _st
    from show.compose import persona_binding
    b = persona_binding(persona)
    bound = dict(b.get("avatar") or {})
    # 形象模型（换一个人）跟人设卡解耦：卡上写了 model 就用卡上的，
    # 没写就沿用当前舞台上的这个。否则在导演台挑好的人，一开新场/一换人设
    # 就被打回默认，没法一边挑一边看。
    current = (_st.read().get("avatar") or {}).get("model")
    avatar = {**DEFAULT_AVATAR, **bound}
    avatar["model"] = bound.get("model") or current or DEFAULT_AVATAR["model"]
    patch = {
        "voice": b.get("voice", ""),
        "rate": float(b.get("rate", 1.0)),
        "avatar": avatar,
    }
    _st.update(**patch)
    return patch


async def post_newshow(request):
    """开新的一场：建场次、写标题/副标题、状态归零，留在准备阶段。

    直播 / 暂停中不许开新场 —— 那会把正在播的这场直接掐掉。
    """
    from app import state as _st
    from show.recorder import start_session, set_identity
    from show.schema import PLACEHOLDER_TITLES
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    title = (data.get("title") or "").strip()
    subtitle = (data.get("subtitle") or "").strip()
    persona = (data.get("persona") or "").strip()
    if title in PLACEHOLDER_TITLES:
        return web.json_response({"ok": False, "why": "标题不能为空或占位词"}, status=400)
    if not subtitle:
        return web.json_response({"ok": False, "why": "副标题要填：一句话说明这期聊什么"}, status=400)
    if persona and not re.fullmatch(r"[A-Za-z0-9_-]+", persona):
        return web.json_response({"ok": False, "why": "AI 主播 id 不合法"}, status=400)
    from show.compose import list_personas as _lp
    if persona and not any(p["id"] == persona for p in _lp()):
        return web.json_response({"ok": False, "why": "未知 AI 主播：%s" % persona}, status=400)
    if current_phase() in ("live", "pause"):
        return web.json_response({"ok": False, "why": "正在直播/暂停，先结束这一场再开新场"}, status=409)
    from show.recorder import current_session as _cur
    old_id = (_cur() or {}).get("id")
    try:
        meta = start_session(title, persona)
        meta = set_identity(title, subtitle, persona)
    except Exception as e:
        return web.json_response({"ok": False, "why": "建场失败：%s" % e}, status=500)
    # 新的一场：日志清空 + 一行分界。
    try:
        from show.logging_setup import clear as _clear_log
        _clear_log("agentic-rtc")
    except Exception:
        pass
    log("=== 新场次 %s（%s）· 新开 ===", meta.get("id"), title, kind=KIND_SESSION)
    # 兜底：如果上一场没走 end 的归档，这里补上
    if old_id and old_id != meta.get("id"):
        try:
            from show.memory import write_memory_file
            write_memory_file(prev_id=old_id)
        except Exception as e:
            log("上一场记忆归档失败：%s", e, kind=KIND_ALERT, warn=True)
    _st.update(phase="prep", scene="intro", muted=False,
               work={"label": "", "started": 0.0, "steps": []},
               rundown=[], rundownIndex=-1, live_at=0.0,
               studio="talk", translate=True, floor="auto",
               title=title, subtitle=subtitle, media=clean_media({}))
    try:
        _apply_persona_binding(persona)
    except Exception as e:
        log("人设卡绑定落盘失败：%s" % e, kind=KIND_ALERT, warn=True)
    try:
        from show import view as _view, cues as _cues
        _view.reset()
        _cues.reset()
    except Exception:
        pass
    try:
        await reset_context()
    except Exception as e:
        log("新场清上下文失败：%s", e, kind=KIND_ALERT, warn=True)
    STATE["state"] = {}
    STATE["rev"] += 1
    STATE["ts"] = time.time()
    await publish("state", _snapshot())
    await publish("prep", {"count": 0})
    return web.json_response({"ok": True, "id": meta.get("id"), "title": title,
                              "subtitle": subtitle, "phase": "prep"})


async def post_identity(request):
    """准备阶段就地改本场的标题 / 副标题 / 人设（不重开一场）。

    为什么只允许准备阶段：直播中改标题会让台上标题和场次 meta 对不上；
    换人设更会让正在跑的话轮 prompt 和已建立的 /rtc 会话错位。收播后再改
    也来不及了 —— 这一场已经归档。
    """
    from app import state as _st
    from show.recorder import current_session, set_identity
    from show.schema import PLACEHOLDER_TITLES
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    ph = current_phase()
    if ph != "prep":
        return web.json_response(
            {"ok": False, "why": "只有准备阶段能改标题/副标题/人设（当前：%s）" % ph},
            status=409)
    meta = current_session()
    if not (meta.get("id") or "").strip():
        return web.json_response(
            {"ok": False, "why": "还没有场次：先在导演台「新开一场」"}, status=409)

    title = (data.get("title") if data.get("title") is not None
             else meta.get("title") or "").strip()
    subtitle = (data.get("subtitle") if data.get("subtitle") is not None
                else meta.get("subtitle") or "").strip()
    if not title or title in PLACEHOLDER_TITLES:
        return web.json_response({"ok": False, "why": "标题要填：这一场叫什么"}, status=400)
    if not subtitle:
        return web.json_response(
            {"ok": False, "why": "副标题要填：一句话说明这期聊什么"}, status=400)
    if len(title) > 200 or len(subtitle) > 200:
        return web.json_response({"ok": False, "why": "标题/副标题太长（上限 200 字）"},
                                 status=400)

    persona = data.get("persona")
    if persona is not None:
        persona = str(persona).strip()
        if persona and not re.fullmatch(r"[A-Za-z0-9_-]+", persona):
            return web.json_response({"ok": False, "why": "AI 主播 id 不合法"}, status=400)
        from show.compose import list_personas as _lp
        if persona and not any(p["id"] == persona for p in _lp()):
            return web.json_response({"ok": False, "why": "未知 AI 主播：%s" % persona},
                                     status=400)

    try:
        meta = set_identity(title, subtitle, persona)
    except Exception as e:
        return web.json_response({"ok": False, "why": "改不了：%s" % e}, status=500)
    try:
        _st.update(title=title, subtitle=subtitle)
    except Exception as e:
        # 页面上的标题照常生效；落盘失败只影响重启后的恢复，但必须留痕。
        log("标题落盘失败：%s", e, kind=KIND_ALERT, warn=True)
    # 人设一换，音色/形象跟着换。准备阶段引擎还没起，音色下一场开播就会用上。
    if persona is not None:
        try:
            _apply_persona_binding(persona)
        except Exception as e:
            log("人设卡绑定落盘失败：%s" % e, kind=KIND_ALERT, warn=True)
    STATE["state"].update({"title": title, "subtitle": subtitle})
    STATE["rev"] += 1
    STATE["ts"] = time.time()
    log("=== 场次 %s · 准备阶段改标题：%s / %s（人设 %s）===",
        meta.get("id"), title, subtitle, persona or "默认",
        kind=KIND_SESSION)
    await publish("state", _snapshot())
    return web.json_response({"ok": True, "title": title, "subtitle": subtitle,
                              "persona": meta.get("persona", "")})


def _copy_session_reuse(src, dst) -> None:
    """把上一场可复用的准备件复制到新场次（阻塞 IO，调用方放线程里跑）。"""
    for name in ("prep.jsonl", "brief.md", "cards.json", "hotwords.json",
                 "hotwords.edits.json"):
        if (src / name).exists():
            shutil.copy2(src / name, dst / name)
    if (src / "files").is_dir():
        shutil.copytree(src / "files", dst / "files", dirs_exist_ok=True)


def _rollback_restart(meta, prev_pointer) -> None:
    try:
        cur = (meta or {}).get("id") or (recorder.peek_current() or {}).get("id")
        if cur and cur != (prev_pointer or {}).get("id"):
            shutil.rmtree(recorder.SESSIONS / cur, ignore_errors=True)
        if meta is None: recorder.prune_empty(keep=(prev_pointer or {}).get("id") or "")
        if prev_pointer is None: recorder.POINTER.unlink()
        else: recorder._write_json(recorder.POINTER, prev_pointer)
    except Exception:
        return


async def post_restart(request):
    """重开直播：复用指定场次（默认当前场）的准备/文件/简报，新建场次直接开播。
    直播中也能按：场次一换旧常开流会退出，supervisor 用新场次重建流；日志换场。"""
    from app import state as _st
    from show.recorder import SESSIONS, current_session, start_session, set_identity, peek_current
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    from_sid = (data.get("from") or "").strip()
    if from_sid:
        if not _SID_RE.fullmatch(from_sid):
            return web.json_response({"ok": False, "why": "场次号不合法"}, status=400)
        src = SESSIONS / from_sid
        try:
            m = json.loads((src / "meta.json").read_text("utf-8"))
            title, subtitle = m.get("title", ""), m.get("subtitle", "")
            persona = m.get("persona", "")
        except Exception as e:
            return web.json_response({"ok": False, "why": "找不到这一场：%s" % e}, status=404)
    else:
        old = current_session()
        from_sid = (old.get("id") or "").strip()
        if not from_sid:
            return web.json_response({"ok": False, "why": "没有当前场次"}, status=400)
        src = SESSIONS / from_sid
        title, subtitle = old.get("title", ""), old.get("subtitle", "")
        persona = old.get("persona", "")
    was_live = current_phase() in ("live", "pause")
    # 和「开始直播」走同一张过渡页：重开也是一次开播，不能一秒硬切。
    from app.turn.core import _broadcast; _open_steps = ["确认本场身份", "接入上一场的准备", "连接引擎"]
    async def _say_open(step: int, note: str = "") -> None:
        await _broadcast({"type": "busy", "on": True, "text": "即将开始",
                          "mode": "open", "steps": _open_steps,
                          "step": step, "note": note})
    prev_pointer = peek_current()
    meta = None
    try:
        await _say_open(0)
        await asyncio.sleep(0.5)
        try:
            meta = start_session(title or "重开", persona); meta = set_identity(title, subtitle, persona)
            nid, dst = meta["id"], SESSIONS / meta["id"]
            # 复用准备：brief.md 直接带走。不现场重新提炼 —— 那是 10–60s 的慢活。
            await asyncio.to_thread(_copy_session_reuse, src, dst)
        except Exception as e:
            _rollback_restart(meta, prev_pointer)
            return web.json_response({"ok": False, "why": "重开失败：%s" % e}, status=500)
        try:
            _apply_persona_binding(persona)
        except Exception as e:
            log("人设卡绑定落盘失败：%s" % e, kind=KIND_ALERT, warn=True)
        try:
            from show.logging_setup import clear as _clear_log
            _clear_log("agentic-rtc")
        except Exception:
            pass
        log("=== 新场次 %s（%s）· 重开%s ===", nid, title or "未命名", "（直播中换场）" if was_live else "", kind=KIND_SESSION)
        if not (dst / "brief.md").exists():
            log("重开：没有可复用的 brief.md，这一场的 prompt 不带简报", kind=KIND_SESSION, warn=True)
        await _say_open(1, "准备已带过来")
        await asyncio.sleep(0.5)
        _st.update(phase="live", scene="dual", muted=False,
                   work={"label": "", "started": 0.0, "steps": []},
                   rundown=[], rundownIndex=-1, live_at=time.time(),
                   studio="talk", translate=True, floor="auto",
                   title=title, subtitle=subtitle,
                   media=clean_media({}))
        try:
            from show import view as _view, cues as _cues
            _view.reset()
            _cues.reset(sync=True)
        except Exception:
            pass
        try:
            await reset_context()
        except Exception as e:
            log("重开清上下文失败：%s", e, kind=KIND_ALERT, warn=True)
        STATE["state"] = {}; STATE["rev"] += 1; STATE["ts"] = time.time()
        await publish("state", _snapshot()); await publish("prep", {"count": 0})
        # 页面这一刻开麦建流；过渡页压住丢帧窗口再退场。
        await _say_open(2, "正在接通声音"); await asyncio.sleep(2.4)
        return web.json_response({"ok": True, "id": nid, "phase": "live", "title": title})
    finally:
        await _broadcast({"type": "busy", "on": False})


async def post_rundown(request):
    """素材带：开播前排好，直播中一键下一个。"""
    from app import state as _st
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
    except Exception as e:
        _warn_persist("页面状态", e)
    await publish("state", _snapshot())
    # 手动翻素材带 = 人接管：自动翻图暂停一段，序号对齐到当前主画面。
    try:
        from show import cues as _cues
        _cues.hold()
        _cues.sync_from_state()
    except Exception:
        pass
    return web.json_response({"ok": True, "rundown": lst, "index": idx,
                              "media": media, "scene": scene})


async def get_work(request):
    from app import state as _st
    return web.json_response(dict(_st.work(), now=time.time()))


async def get_jobs(request):
    """后台任务账本：按 kind 的 p50/p95 + 最近几单。"""
    from show import jobs
    return web.json_response(jobs.stats())


async def post_slide(request):
    """手动翻图：`{index}` 或 `{action: next|prev|off}`。

    和自动翻图走同一条上屏路（`state.show_media`）；手动之后自动 hold 一段，
    人接管优先。
    """
    from show import cues
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    act = str(data.get("action") or "").strip()
    try:
        if act == "off":
            return web.json_response({"ok": True, **cues.off()})
        if act == "next":
            r = cues.show_next()
        elif act == "prev":
            r = cues.show_prev()
        else:
            r = cues.show(int(data.get("index")))
    except (TypeError, ValueError):
        return web.json_response({"ok": False, "why": "序号不合法"}, status=400)
    if r is None:
        return web.json_response({"ok": False, "why": "没有这一张（先出图）"},
                                 status=404)
    return web.json_response({"ok": True, **r})


async def post_work(request):
    from app import state as _st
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
            dispatch()
        except Exception as e:
            log("prep 后导演没起来：%s", e, kind=KIND_ALERT, warn=True)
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
                    "id": m.get("id", ""),
                    "topics": m.get("topics") or [], "category": m.get("category", ""),
                    "persona": m.get("persona", "")})
    except Exception:
        pass
    return web.json_response(out)


# ---------------------------------------------------------------- 人设预设
async def get_personas(request):
    """人设预设列表 + 本场当前选中的 id（给导演台「新的一场」下拉 + 编辑器）。"""
    from show.compose import list_personas
    from show.recorder import current_session
    try:
        cur = (current_session().get("persona") or "").strip()
    except Exception:
        cur = ""
    return web.json_response({"personas": list_personas(), "current": cur})


async def post_persona(request):
    """保存/新建一个人设预设。{id, content, voice?, rate?, avatar?}

    正文和绑定一起提交：导演台一张卡存一次，不拆成两个请求 —— 拆了就会出现
    「正文存了、音色没存」的半张卡。没带绑定字段 = 只改正文，不动旧绑定。
    """
    from show.compose import save_persona
    try:
        data = await request.json()
    except Exception:
        data = {}
    pid = (data.get("id") or "").strip()
    content = data.get("content") or ""
    binding = None
    if any(k in data for k in ("voice", "rate", "avatar")):
        binding = {k: data[k] for k in ("voice", "rate", "avatar") if k in data}
    try:
        pid = save_persona(pid, content, binding)
    except ValueError as e:
        return web.json_response({"ok": False, "why": str(e)}, status=400)
    return web.json_response({"ok": True, "id": pid})


async def delete_persona(request):
    """删除一个人设预设（默认「半拍」不许删）。"""
    from show.compose import delete_persona
    try:
        data = await request.json()
    except Exception:
        data = {}
    pid = (data.get("id") or "").strip()
    if not delete_persona(pid):
        return web.json_response({"ok": False, "why": "不能删这个人设"}, status=400)
    return web.json_response({"ok": True})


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
    try:
        from show.recorder import SESSIONS
        total = sum(1 for d in SESSIONS.iterdir()
                    if d.is_dir() and d.name.isdigit())
    except Exception:
        total = len(rows)
    return web.json_response({"current": cur, "sessions": rows,
                              "total": total})


async def post_session_delete(request):
    """删掉一场历史记录（当前场不许删）。目录连内容一起删，不可恢复。"""
    try:
        data = await request.json()
    except Exception:
        data = {}
    sid = str((data or {}).get("sid") or "").strip()
    try:
        gone = recorder.delete_session(sid)
    except ValueError as e:              # 当前场：指针还指着它，别删
        return web.json_response({"ok": False, "why": str(e)}, status=409)
    except Exception as e:
        return web.json_response({"ok": False, "why": "删不了：%s" % e}, status=500)
    if not gone:
        return web.json_response(
            {"ok": False, "why": "没有这一场：%s" % (sid or "空编号")}, status=404)
    log("=== 场次 %s · 已删除（历史清理，不可恢复）===", sid, kind=KIND_SESSION)
    return web.json_response({"ok": True, "id": sid})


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
        if not _SID_RE.fullmatch(sid):
            return web.json_response({"ok": False, "why": "场次号不合法"}, status=400)
        from show.recorder import SESSIONS
        f = SESSIONS / sid / "summary.md"
        mf = SESSIONS / sid / "meta.json"
        try:
            meta = json.loads(mf.read_text("utf-8"))
        except Exception:
            meta = {"id": sid}
        return web.json_response({"sid": sid, "meta": meta,
                                  "summary": f.read_text("utf-8") if f.exists() else ""})
    return web.json_response(await asyncio.to_thread(_summary))


def _transcript():
    """当前场次的完整对话历史（不截断、不摘要）：user.said → 王哥，ai.said → 半拍。

    前端玻璃对话屏打开时用它恢复历史：刷新页面 / 断线重连后，内存里的 liveLog
    丢了，但落盘的 audio.jsonl 还在，这里按时间序重放出来。
    """
    from show.recorder import current_session
    sid = current_session()["id"]
    if not sid:
        return {"lines": []}
    f = recorder.SESSIONS / sid / "audio.jsonl"
    rows = []
    if f.exists():
        for line in f.read_text("utf-8", errors="replace").splitlines():
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    lines = []
    for r in rows:
        typ = r.get("type")
        text = (r.get("text") or "").strip()
        if not text:
            continue
        if typ == "user.said":
            lines.append({"t": r.get("t") or 0, "speaker": "王哥", "text": text})
        elif typ == "ai.said":
            lines.append({"t": r.get("t") or 0, "speaker": "半拍", "text": text})
    lines.sort(key=lambda x: x["t"])
    return {"lines": lines}


async def get_transcript(request):
    """GET /__transcript —— 当前场次完整对话历史，玻璃对话屏打开时拉取。"""
    try:
        return web.json_response(await asyncio.to_thread(_transcript))
    except Exception as e:
        return web.json_response({"lines": [], "error": str(e)})


def _read_doc(name: str, raw: bytes) -> str:
    """把上传的文档抽成一段文字（阻塞；调用方放线程里跑）。"""
    import io
    low = name.lower()
    try:
        if low.endswith(".pdf"):
            import fitz
            doc = fitz.open(stream=raw, filetype="pdf")
            pages = [p.get_text() for p in doc[:20]]
            doc.close()
            text = "\n".join(pages).strip()
            return ("PDF %d 页：\n%s" % (len(pages), text[:1200])) if text else "PDF 里没提取到文字（可能是扫描件）"
        if low.endswith(".docx"):
            import docx
            d = docx.Document(io.BytesIO(raw))
            text = "\n".join(p.text for p in d.paragraphs if p.text.strip())
            return ("Word %d 段：\n%s" % (len(d.paragraphs), text[:1200])) if text else "Word 里没有正文"
        if low.endswith(".xlsx"):
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            out = []
            for ws in wb.worksheets[:3]:
                out.append("［%s］" % ws.title)
                for row in (r for _, r in zip(range(40), ws.iter_rows(values_only=True))):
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
    import time as _t
    try:
        data = await request.json()
        if not isinstance(data, dict):
            return web.json_response({"ok": False, "why": "请求体必须是对象"}, status=400)
        sid = current_session()["id"]
        if not sid:
            return web.json_response({"ok": False, "why": "先开一场再上传"}, status=400)
        d = recorder.SESSIONS / sid / "files"
        d.mkdir(parents=True, exist_ok=True)
        name = os.path.basename(
            str(data.get("name") or "file").replace("\\", "/")).strip()[:80]
        if name in ("", ".", ".."):
            name = "file"
        raw = base64.b64decode(data.get("data", "") or "")
        if len(raw) > MEDIA_MAX:
            return web.json_response({"ok": False, "why": "文件太大（上限 80MB）"}, status=413)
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
            # PDF/Word/Excel 解析是 CPU 活，别堵事件循环
            summary = await asyncio.to_thread(_read_doc, name, raw)
        _prep_append({"who": "王哥", "kind": "file", "name": name,
                      "text": summary, "note": "上传于 %s · sha:%s" % (_t.strftime("%H:%M"), sha[:12])})

        # 上传也要真的交给导演，不能只提示
        try:
            dispatch()
        except Exception as e:
            log("上传后导演没起来：%s", e, kind=KIND_ALERT, warn=True)

        return web.json_response({"ok": True, "name": name, "kind": kind, "summary": summary})
    except Exception as e:
        return web.json_response({"ok": False, "why": str(e)})


async def post_yield(request):
    """人拿话权时，按「说完了」才让 AI 接。"""
    ok = await yield_floor()
    if not ok:
        return web.json_response({"ok": False, "why": "现在没有在跑的对话"}, status=409)
    return web.json_response({"ok": True})


async def post_voice_preview(request):
    """试听：用当前音色/语速合成一句，返回 wav 给控制台播放。"""
    try:
        data = await request.json()
    except Exception:
        data = {}
    text = (data.get("text") or "").strip()[:120] or "你好，我是这场直播的 AI 主播。今天想和你聊点有意思的。"
    voice = str(data.get("voice") or "").strip()[:64]
    try:
        wav = await preview_voice(text, voice)
    except Exception as e:
        return web.json_response({"ok": False, "why": str(e)}, status=503)
    return web.Response(body=wav, content_type="audio/wav",
                        headers={"Cache-Control": "no-store"})


async def post_media_file(request):
    """舞台拖进来的图片/视频：落盘，返回一个站内可播的 URL。"""
    try:
        data = await request.json()
        raw = base64.b64decode(data.get("data") or "")
        if not raw:
            return web.json_response({"ok": False, "why": "空文件"}, status=400)
        if len(raw) > MEDIA_MAX:
            return web.json_response({"ok": False, "why": "文件太大（上限 80MB）"}, status=413)
        name = str(data.get("name") or "media").strip()
        ext = os.path.splitext(name)[1].lower()
        ctype = str(data.get("type") or "").lower().split(";")[0].strip()
        if ext in MEDIA_VIDEO_EXT:
            kind = "video"
        elif ext in MEDIA_IMAGE_EXT:
            kind = "image"
        else:
            # 名字没给扩展名（或给了白名单外的扩展名）：按 Content-Type 补。
            # 白名单外一律拒收，否则 .svg/.html 会被同源托管当页面执行。
            ext = _MEDIA_CTYPE_EXT.get(ctype, "")
            if ext in MEDIA_VIDEO_EXT:
                kind = "video"
            elif ext in MEDIA_IMAGE_EXT:
                kind = "image"
            else:
                return web.json_response({"ok": False, "why": "只收图片或视频"}, status=400)
        fn = hashlib.sha1(raw).hexdigest()[:16] + ext
        MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        (MEDIA_DIR / fn).write_bytes(raw)
        return web.json_response({"ok": True, "url": "/media/" + fn, "kind": kind})
    except Exception as e:
        return web.json_response({"ok": False, "why": str(e)}, status=500)


async def media_file(request):
    """站内素材播放：只允许 MEDIA_DIR 下的文件，防目录穿越。"""
    name = request.match_info["name"]
    root = MEDIA_DIR.resolve()
    target = (root / name).resolve()
    if root not in target.parents or not target.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(target)


async def static_file(request):
    """静态资源：只托管 Vue 构建产物（frontend/dist）。

    Vite 产物里页面引用 /assets/* 绝对路径，这里一并接住。
    """
    name = request.match_info["name"]
    if not name.endswith(_STATIC_EXT):
        raise web.HTTPNotFound()
    cand = (DIST / name).resolve()
    if cand.is_file() and (cand == DIST or DIST in cand.parents):
        resp = web.FileResponse(cand)
        resp.headers["Cache-Control"] = "no-store"
        return resp
    raise web.HTTPNotFound()


def _link_host_ok(host: str) -> bool:
    """只放行解析到公网地址的主机：内网/回环/链路本地/元数据地址一律拒绝。"""
    if not host:
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if not ip.is_global:
            return False
    return True


class _GuardedRedirect(urllib.request.HTTPRedirectHandler):
    """重定向的每一跳都重新过公网校验，否则一个 302 就能打到内网。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        host = urllib.parse.urlsplit(newurl).hostname or ""
        if not _link_host_ok(host):
            raise ValueError("重定向到非公网地址，拒绝")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_link(url: str) -> str:
    """抓外链 HTML（阻塞 IO；调用方放线程里跑）。只接受公网 http(s)。"""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("不是 http(s) 链接")
    if not _link_host_ok(parts.hostname):
        raise ValueError("只允许抓公网地址")
    req = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0 (Macintosh)"})
    opener = urllib.request.build_opener(_GuardedRedirect())
    with opener.open(req, timeout=8) as r:
        return r.read(400_000).decode("utf-8", errors="replace")


async def post_link(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    url = (data.get("url") or "").strip()
    if not re.match(r"^https?://", url):
        return web.json_response({"ok": False, "why": "不是 http(s) 链接"})
    try:
        # 同步抓取会卡死整个事件循环（SSE/音频都在这个循环里），必须放线程
        html = await asyncio.to_thread(_fetch_link, url)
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
    # 链接和文件一样是王哥递的材料，入库后同样交给导演（后台跑，不堵这个请求）
    try:
        dispatch()
    except Exception as e:
        log("链接后导演没起来：%s", e, kind=KIND_ALERT, warn=True)
    return web.json_response({"ok": True, "title": title or url, "summary": summary[:600]})


async def post_performance_ack(request):
    from app.turn.motion import record_feedback
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    record_feedback(data)
    return web.json_response({"ok": True})


async def post_motion(request):
    """MCP / 外部调用方下发动作指令：按工具定义校验后推给 SSE `motion`。

    载荷：{"tool": "avatar_cue", "arguments": {"cue": [{"act": {"posture": "bow"}}]}}
    指令带 source="mcp"，前端不要求它对上「当前回合」—— 外部调用不是 DSH 的回合产物。
    """
    from app.turn.motion_tools import call_tool
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        return web.json_response({"ok": False, "error": "请求体必须是对象"}, status=400)
    result = call_tool(str(data.get("tool") or ""), data.get("arguments"))
    if not result.get("ok"):
        return web.json_response({"ok": False, "error": result.get("error") or "非法调用"},
                                 status=400)
    cmd = dict(result["command"])
    try:
        from show.recorder import current_session
        cmd["session_id"] = str(current_session().get("id") or "")
    except Exception:
        cmd["session_id"] = ""
    cmd["turn_id"] = int(time.time() * 1000)
    cmd["issued_at"] = time.time()
    cmd["source"] = "mcp"
    from app.bus import SUBSCRIBERS
    from app.http.avatar_io import AVATAR_STATE, complete_motion
    if not SUBSCRIBERS or not ACT.get("clients") or not AVATAR_STATE or AVATAR_STATE.get("ready") is False:
        return web.json_response({"ok": False, "error": "动作指令没有接收方",
                                  "reason": "no-client" if not SUBSCRIBERS or not ACT.get("clients") else "not-ready"}, status=503)
    await publish("motion", cmd)
    # 收尾（登记 issued / 等拒绝回执 / 可选等终态）在 avatar_io：本文件只许减不许长。
    return await complete_motion(cmd, result)


async def post_touch(request):
    # 状态刚被写过，立刻推 —— 不等 watcher 那一轮。
    # （live.py 等外部进程写状态时仍会 POST 到这里）
    snap = _snapshot()
    if snap["rev"] != _WATCH["rev"]:
        _WATCH["rev"] = snap["rev"]
        await publish("state", snap)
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
        # 每条连接只发自己的首帧，不推进全局 watch 游标。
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
            log("SSE 写失败：%s", e, kind=KIND_ALERT, warn=True)
    finally:
        try:
            SUBSCRIBERS.remove(q)
        except Exception:
            pass
    return resp


def _tail_lines(path, n: int) -> list:
    """取文件最后 n 行（阻塞 IO；从文件尾按块回溯，不把整个日志读进内存）。"""
    block = 64 * 1024
    data = b""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        while size > 0 and data.count(b"\n") <= n:
            step = min(block, size)
            size -= step
            f.seek(size)
            data = f.read(step) + data
    return data.decode("utf-8", errors="replace").splitlines()[-n:]


async def tail_log(request):
    """GET /__tail?n=200 —— agentic-rtc.log 尾部 N 行（观测台专用，只读）。

    日志行带毫秒时间戳 + 级别，前端按「内容」去重即可。
    不读其它服务日志，也不做任何写操作 —— 纯观测，零副作用。
    """
    try:
        n = int(request.query.get("n", "200"))
    except ValueError:
        n = 200
    n = max(1, min(2000, n))
    path = cfg.state_file.parent / "agentic-rtc.log"
    try:
        # 日志会一直长；整份读进事件循环既慢又占内存，所以只回溯尾部。
        lines = await asyncio.to_thread(_tail_lines, path, n)
    except Exception:
        return web.json_response({"lines": []})
    return web.json_response({"lines": lines})
