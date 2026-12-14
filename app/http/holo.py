# -*- coding: utf-8 -*-
"""内层全息世界 · 自动导出的 GLB + 作者世界（AI 写的参数世界）。

  GET  /__holo/glb             清单（前端启动时拉一次，合并进「内层世界」选项）
  POST /__holo/export          催一次扫描；带 {"stem": "xxx"} 则把那个工程重导一遍
  GET  /models/holo/auto/{name}  自动导出的 GLB（开发时 Vite 也直接托管同一目录）
  GET  /__holo/worlds          作者世界列表
  POST /__holo/world           {action: list|create|update|delete|apply, ...}

队列与导出在 app/holo_export.py；作者世界的校验与存档在 app/holo_worlds.py。
"""

from __future__ import annotations

from aiohttp import web

from app import holo_export, holo_worlds


def _resp(body: dict, status: int = 200):
    resp = web.json_response(body, status=status)
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def get_holo_worlds(request):
    body = holo_worlds.snapshot()
    body["ok"] = True
    return _resp(body)


async def post_holo_world(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    try:
        return _resp(holo_worlds.dispatch(data))
    except KeyError as e:
        return _resp({"ok": False, "why": str(e).strip("'")}, status=404)
    except ValueError as e:
        return _resp({"ok": False, "why": str(e)}, status=400)


async def get_holo_glb(request):
    resp = web.json_response(holo_export.snapshot())
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def post_holo_export(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    stem = str((data or {}).get("stem") or "").strip() or None
    ok, why = holo_export.request_export(stem)
    holo_export.wake()
    body = holo_export.snapshot()
    body["ok"] = ok
    body["why"] = why
    resp = web.json_response(body, status=200 if ok else 404)
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def holo_model_file(request):
    path = holo_export.model_path(request.match_info["name"])
    if path is None:
        raise web.HTTPNotFound()
    resp = web.FileResponse(path)
    # 重导之后同名文件内容会变：不让浏览器拿旧的那份。
    resp.headers["Cache-Control"] = "no-store"
    return resp
