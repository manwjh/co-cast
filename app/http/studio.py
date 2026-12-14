# -*- coding: utf-8 -*-
"""演播室预设接口（导演台 L1 与演播室页 L2 共用）。

  GET  /__studio          预设库 + 场次选中的那套 + 是否直播中
  POST /__studio/preset   {action: create|update|rename|delete, ...}
  POST /__studio/select   {id}  场次改选一套

直播中的限制在服务端强制（见 app/studio_presets.py 顶部）。
"""

from __future__ import annotations

from aiohttp import web

from app import studio_presets as sp


def _resp(body: dict, status: int = 200):
    resp = web.json_response(body, status=status)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _fail(why: str, status: int = 400):
    return _resp({"ok": False, "why": why}, status=status)


async def get_studio(request):
    return _resp({"ok": True, **sp.snapshot()})


async def post_studio_preset(request):
    try:
        data = await request.json()
    except Exception:
        return _fail("请求体必须是对象")
    if not isinstance(data, dict):
        return _fail("请求体必须是对象")
    action = str(data.get("action") or "").strip()
    live = sp.live()
    try:
        if action == "create":
            out = sp.create(data.get("name"), data.get("from"))
        elif action == "update":
            pid = str(data.get("id") or "")
            patch = data.get("patch")
            if live and pid == sp.selected_id():
                keys = set(patch.keys()) if isinstance(patch, dict) else set()
                if not keys or not keys.issubset(sp.LIVE_SAFE_KEYS):
                    return _fail("直播中这套预设只能改：%s" % "、".join(sp.LIVE_SAFE_KEYS), 409)
            out = sp.update(pid, patch)
        elif action == "rename":
            out = sp.rename(data.get("id"), data.get("name"))
        elif action == "delete":
            pid = str(data.get("id") or "")
            if live and pid == sp.selected_id():
                return _fail("直播中不能删正在用的这套预设", 409)
            out = sp.delete(pid)
        else:
            return _fail("未知操作：%s" % (action or "（空）"))
    except KeyError as e:
        return _fail(str(e.args[0] if e.args else e), 404)
    except ValueError as e:
        return _fail(str(e))
    return _resp({"ok": True, "preset": out, **sp.snapshot()})


async def post_studio_select(request):
    try:
        data = await request.json()
    except Exception:
        return _fail("请求体必须是对象")
    if sp.live():
        return _fail("直播中不能换预设", 409)
    try:
        out = sp.select((data or {}).get("id"))
    except KeyError as e:
        return _fail(str(e.args[0] if e.args else e), 404)
    except ValueError as e:
        return _fail(str(e))
    return _resp({"ok": True, "preset": out, **sp.snapshot()})
