# /// script
# requires-python = ">=3.10"
# dependencies = ["cactus-compute>=4.3.1", "aiohttp>=3.8"]
# ///
# -*- coding: utf-8 -*-
"""
本地视觉感知微服务（Cactus Mirage）。

前端抓「主播摄像头原始帧」（人类主播本人），经 Live 的 /__vision 端点
转发到这里；这里只做一件事：吃图片字节 → Cactus 推理 → 回结构化 JSON。

独立进程的原因：Cactus 是同步推理（冷加载 ~1.5s、热推理 ~70ms），
必须和 co-cast 的 asyncio 事件循环（20ms 音频帧）隔开 —— 推理堵在
主进程里会把麦克风/下行音频卡成结巴。

用法：
    uv run tools/vision_worker.py [端口]       # 默认 127.0.0.1:8766

端点：
    GET  /health       → {"ok": true, "loaded": bool}
    POST /describe     → 收 {"image_b64": "..."}
                         回 {"ok": true, "result": {...}}（mask 数组已剥掉）
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import sys
import time

from aiohttp import web


class MirageEngine:
    """懒加载 + 串行推理的 Cactus Mirage 封装。

    Cactus 模型加载要 ~1.5s，且推理是否线程安全没有保证，
    所以用一个锁把 describe 串行化，推理丢进线程池，绝不堵事件循环。
    """

    def __init__(self) -> None:
        self._model = None
        self._lock = asyncio.Lock()
        self._loaded_at: float | None = None

    def _ensure(self):
        if self._model is None:
            import cactus  # 惰性 import：没装也不影响 worker 起 health
            self._model = cactus.Mirage()
            self._loaded_at = time.monotonic()
        return self._model

    def _strip_masks(self, obj):
        """mask 是逐点轮廓数组，动辄几 KB，回传前端/日志都用不上，剥掉。"""
        if isinstance(obj, dict):
            return {k: (self._strip_masks(v) if k != "mask" else None)
                    for k, v in obj.items() if k != "mask"}
        if isinstance(obj, list):
            return [self._strip_masks(v) for v in obj]
        return obj

    async def describe(self, image_b64: str) -> dict:
        try:
            raw = base64.b64decode(image_b64)
        except (binascii.Error, ValueError) as e:
            raise ValueError("image_b64 不是合法 base64：%s" % e)
        if len(raw) > 20 * 1024 * 1024:
            raise ValueError("图片太大（>20MB）")

        async with self._lock:
            loop = asyncio.get_running_loop()

            def _run():
                model = self._ensure()
                return model.describe(raw)

            result = await loop.run_in_executor(None, _run)
        return self._strip_masks(result)


ENGINE = MirageEngine()


async def health(request):
    return web.json_response({
        "ok": True,
        "loaded": ENGINE._model is not None,
        "loaded_s": (round(time.monotonic() - ENGINE._loaded_at, 1)
                     if ENGINE._loaded_at else None),
    })


async def describe(request):
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False, "why": "需要 JSON body"}, status=400)
    image_b64 = (data or {}).get("image_b64") or ""
    if not image_b64:
        return web.json_response({"ok": False, "why": "缺 image_b64"}, status=400)
    t0 = time.monotonic()
    try:
        result = await ENGINE.describe(image_b64)
    except ValueError as e:
        return web.json_response({"ok": False, "why": str(e)}, status=400)
    except Exception as e:
        return web.json_response(
            {"ok": False, "why": "推理失败：%s" % e}, status=500)
    return web.json_response({
        "ok": True,
        "ms": int((time.monotonic() - t0) * 1000),
        "result": result,
    })


def make_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/health", health)
    app.router.add_post("/describe", describe)
    return app


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8766
    web.run_app(make_app(), host="127.0.0.1", port=port,
                print=None, access_log=None)


if __name__ == "__main__":
    main()
