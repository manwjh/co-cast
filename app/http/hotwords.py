# -*- coding: utf-8 -*-
"""热词表接口：准备阶段实时刷新 + 手动增删。

GET  /__hotwords           读当前表
GET  /__hotwords?refresh=1 先从准备记录重抽，再读（自动更新）
POST /__hotwords           {action:"add"|"remove", canonical, variants?, kind?}

手动增删落在 sessions/<id>/hotwords.edits.json：
  added    手动加的词（优先级最高，自动抽取不会冲掉）
  removed  手动删的词（墓碑，自动抽取不会带回来）
"""

from __future__ import annotations

import re

from aiohttp import web

from show import pack


async def get_hotwords(request):
    if request.query.get("refresh") == "1":
        pack.save_entries()
    terms = pack.load_entries()
    return web.json_response({"ok": True, "terms": terms, "max": pack.MAX_TERMS})


async def post_hotwords(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    action = (data.get("action") or "").strip()
    canonical = (data.get("canonical") or "").strip()
    if action not in ("add", "remove"):
        return web.json_response({"ok": False, "why": "未知 action"}, status=400)
    if not canonical:
        return web.json_response({"ok": False, "why": "热词不能为空"}, status=400)
    if len(canonical) > 32:
        return web.json_response({"ok": False, "why": "热词太长（最多 32 字）"},
                                 status=400)

    if action == "add":
        variants = data.get("variants") or []
        if isinstance(variants, str):
            variants = [x for x in re.split(r"[,，、/；;]", variants) if x.strip()]
        terms = pack.add_manual(canonical, variants, data.get("kind") or "")
    else:
        terms = pack.remove_manual(canonical)
    return web.json_response({"ok": True, "terms": terms})
