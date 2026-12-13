# -*- coding: utf-8 -*-
"""Cactus Mirage worker 的客户端 + 结构化结果转半拍可读的文本。

worker 是独立进程（tools/vision_worker.py），这里只发 HTTP、收 JSON。
输出整体保持英文 —— Cactus 是 open-vocabulary，标签无法穷举翻译；
半拍是中文 LLM，读英文无压力。这里只做结构化拼接 + 高置信度过滤。
"""

from __future__ import annotations

import aiohttp

from app.config import cfg


async def describe_async(image_b64: str) -> dict:
    """POST 到 worker，返回结构化结果。调用方负责 try/except。"""
    payload = {"image_b64": image_b64}
    async with aiohttp.ClientSession() as session:
        async with session.post(
                cfg.vision_worker + "/describe", json=payload,
                timeout=aiohttp.ClientTimeout(total=30)) as resp:
            body = await resp.json()
            if resp.status != 200:
                raise VisionError(body.get("why") or "worker %s" % resp.status)
            return body


class VisionError(RuntimeError):
    pass


def to_text(result: dict) -> str:
    """把 Cactus 结构化结果拼成一段英文视觉观察。

    只做结构化拼接，不做翻译：
    - 框架词（scene / seeing / relations / events / at）固定英文；
    - 标签/位置/关系谓词保留 Cactus 原始英文，半拍自己理解。
    只取高置信度主体（score >= 0.5），细节物体漂移就漂移，别拿来误导。
    """
    parts: list[str] = []

    # object/region id → 原始名。relations/events 里引用的是 id，不是名字。
    id_name: dict[str, str] = {}
    for o in result.get("objects") or []:
        if isinstance(o, dict) and o.get("id") is not None:
            id_name[str(o["id"])] = str(o.get("name") or "")
    for o in result.get("regions") or []:
        if isinstance(o, dict) and o.get("id") is not None:
            id_name[str(o["id"])] = str(o.get("name") or "")

    def _phrase(v) -> str:
        """description 值是逗号复合短语（如 "brown jacket, black cap"），按逗号拆开拼回。"""
        return ", ".join(seg.strip() for seg in str(v).split(",") if seg.strip())

    scene = result.get("scene") or {}
    if isinstance(scene, dict) and scene:
        bits = [str(v) for v in scene.values() if v]
        if bits:
            parts.append("scene: " + ", ".join(bits))

    objs = []
    for o in result.get("objects") or []:
        if not isinstance(o, dict):
            continue
        if float(o.get("score") or 0) < 0.5:
            continue          # 低置信度物体不算，避免「隔音棉被叫成书架」
        name = str(o.get("name") or "")
        pos = str(o.get("position") or "")
        desc = o.get("description") or {}
        attrs = []
        if isinstance(desc, dict):
            for v in desc.values():
                if v:
                    attrs.append(_phrase(v))
        label = name
        if attrs:
            label += " (" + ", ".join(attrs) + ")"
        if pos:
            label += " at " + pos
        objs.append(label)
    if objs:
        parts.append("seeing: " + "; ".join(objs))

    def _ref(v) -> str:
        """把 subject/object/actor 的 id 解析成名字；解析不出就原样。"""
        return id_name.get(str(v), str(v))

    rels = []
    _seen = set()
    for r in result.get("relations") or []:
        if not isinstance(r, dict):
            continue
        s, p, o = r.get("subject"), r.get("predicate"), r.get("object")
        if s is None or p is None or o is None:
            continue
        rel = "%s %s %s" % (_ref(s), str(p), _ref(o))
        if rel in _seen:
            continue
        _seen.add(rel)
        rels.append(rel)
    if rels:
        parts.append("relations: " + ", ".join(rels))

    evs = []
    for e in result.get("events") or []:
        if not isinstance(e, dict):
            continue
        actor, action = e.get("actor"), e.get("action")
        if actor is None or action is None:
            continue
        evs.append("%s %s" % (_ref(actor), str(action)))
    if evs:
        parts.append("events: " + ", ".join(evs))

    return "; ".join(parts) if parts else "nothing detected"
