# -*- coding: utf-8 -*-
"""半拍窗口的翻译后端。

默认走 RTC 的 PLAN 文本轮（input=text, output=text）——和开播前提炼同一条路，
不另配翻译服务。实测两个 PLAN 会话可以并存，所以它能在直播里跑。

  TRANSLATE_PROVIDER=rtc     默认
  TRANSLATE_PROVIDER=url     POST {"text","source","target"} → {"text"}
  TRANSLATE_PROVIDER=ollama  本地 ollama（TRANSLATE_MODEL，默认 qwen2.5:7b）

都失败就抛错，界面显示“翻译未接”，不假装翻过。
"""

from __future__ import annotations

import asyncio
import json
import os
import urllib.request

_CACHE: dict[tuple, str] = {}
_SEM = None                          # 惰性建：模块导入时不碰事件循环（Py3.9）


class TranslateError(RuntimeError):
    pass


def _lang(target: str) -> str:
    t = (target or "en").lower()
    if t.startswith("en"):
        return "英文"
    if t.startswith("zh"):
        return "中文"
    if t.startswith("ja"):
        return "日文"
    if t.startswith("auto"):
        return "原文"
    return target


def _token() -> str:
    try:
        from live import _creds
        tok, _base = _creds()
        return tok or ""
    except Exception:
        pass
    try:
        from .config import cfg
        return cfg.token_or() or ""
    except Exception:
        return ""


async def _rtc(text: str, source: str, target: str) -> str:
    global _SEM
    if _SEM is None:
        _SEM = asyncio.Semaphore(2)      # 同时最多两条翻译会话，别把引擎打满
    from voice.adapters.xknot_rtc import XknotRTC
    from voice.ports import Mode, TextDelta, TurnRequest

    tok = _token()
    if not tok:
        raise TranslateError("没有引擎凭据，翻译不可用")
    prompt = "把下面的%s翻译成%s，只输出译文，不要解释、不要加引号：\n%s" % (
        _lang(source), _lang(target), text)
    eng = XknotRTC("wss://llmworld.net/v1/tools/rtc", tok)
    out: list[str] = []
    try:
        async with _SEM:
            async for ev in eng.turn(TurnRequest(mode=Mode.PLAN, text=prompt)):
                if isinstance(ev, TextDelta):
                    out.append(ev.text)
    finally:
        try:
            await eng.close()
        except Exception:
            pass
    res = "".join(out).strip()
    if not res:
        raise TranslateError("RTC 返回了空译文")
    return res


def _url_sync(text: str, source: str, target: str) -> str:
    url = (os.environ.get("TRANSLATE_URL") or "").strip()
    if not url:
        raise TranslateError("TRANSLATE_URL 没配")
    body = json.dumps({"text": text, "source": source, "target": target}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        raise TranslateError("翻译服务不可用：%s" % e)
    out = (d.get("text") or d.get("translation") or "").strip()
    if not out:
        raise TranslateError("翻译服务返回了空结果")
    return out


def _ollama_sync(text: str, source: str, target: str) -> str:
    model = (os.environ.get("TRANSLATE_MODEL") or "qwen2.5:7b").strip()
    prompt = "把下面的%s翻译成%s，只输出译文，不要解释：\n%s" % (
        _lang(source), _lang(target), text)
    body = json.dumps({"model": model, "prompt": prompt, "stream": False}).encode("utf-8")
    req = urllib.request.Request("http://127.0.0.1:11434/api/generate", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            d = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        raise TranslateError("本地 ollama 不可用：%s" % e)
    out = (d.get("response") or "").strip()
    if not out:
        raise TranslateError("本地 ollama 返回了空结果")
    return out


async def translate(text: str, source: str = "zh-CN", target: str = "en") -> str:
    text = (text or "").strip()
    if not text:
        return ""
    key = (text, source, target)
    if key in _CACHE:
        return _CACHE[key]
    provider = (os.environ.get("TRANSLATE_PROVIDER") or "rtc").strip().lower()
    if provider == "rtc":
        out = await _rtc(text, source, target)
    elif provider == "url":
        out = await asyncio.get_running_loop().run_in_executor(None, _url_sync, text, source, target)
    elif provider == "ollama":
        out = await asyncio.get_running_loop().run_in_executor(
            None, _ollama_sync, text, source, target)
    else:
        raise TranslateError("未知翻译后端：%s" % provider)
    _CACHE[key] = out
    if len(_CACHE) > 512:
        _CACHE.clear()
    return out
