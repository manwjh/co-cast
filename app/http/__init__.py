# -*- coding: utf-8 -*-
"""HTTP 路由层：舞台状态/素材/场次/上传 + 语音控制端点。"""

import asyncio
import json

from aiohttp import web

JSON_BODY_ERROR = {"ok": False, "why": "请求体必须是 JSON 对象"}

# /__phase、/__newshow、/__restart 都会改场次/阶段；同进程共享一把锁，
# 避免开播提炼期间被并发建新场，或重复请求把提炼/过渡页跑两遍。
PHASE_LOCK = asyncio.Lock()


@web.middleware
async def json_object_middleware(request, handler):
    """JSON 请求体在校验层统一拦成 400，不让非对象/坏 JSON 冒成 500。"""
    ctype = request.content_type or ""
    if request.method not in ("POST", "PUT", "PATCH") or not (
            ctype == "application/json" or ctype.endswith("+json")):
        return await handler(request)
    raw = await request.read()
    if not raw.strip():
        return await handler(request)
    try:
        data = json.loads(raw)
    except Exception:
        return web.json_response(JSON_BODY_ERROR, status=400)
    if not isinstance(data, dict):
        return web.json_response(JSON_BODY_ERROR, status=400)
    return await handler(request)


@web.middleware
async def phase_gate_middleware(request, handler):
    """场次/阶段入口串行化：提炼、建场、重开不能互相穿插。"""
    if request.path in ("/__phase", "/__newshow", "/__restart"):
        async with PHASE_LOCK:
            return await handler(request)
    return await handler(request)
