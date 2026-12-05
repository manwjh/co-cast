# -*- coding: utf-8 -*-
"""
引擎注册表：**唯一**决定「用哪个模型」的地方。

应用代码里不该出现厂商名。换模型只改配置：

    VOICE_ENGINE=xknot
    VOICE_URI=ws://host:8090/v1/tools/rtc
    VOICE_TOKEN=sk-...
    VOICE_LANGUAGE=zh
    VOICE_VOICE=vivian

或者一行字：

    VOICE_ENGINE=xknot://ws://host:8090/v1/tools/rtc?token=sk-...

新增一个模型 = 在 _FACTORIES 里加一行，其它什么都不用动。

本模块是装配点，允许读 app.config；ports / protocol 仍是零依赖纯接口。
"""

from __future__ import annotations

from typing import Callable
from urllib.parse import parse_qs, urlparse

from .ports import EngineError, VoiceEngine
from app.config import cfg


def _from_env() -> VoiceEngine:
    from .adapters.xknot_rtc import XknotRTC
    uri = cfg.uri
    token = cfg.token
    if not uri or not token:
        raise EngineError("需要 VOICE_URI 和 VOICE_TOKEN")
    return XknotRTC(
        uri, token,
        language=cfg.language,
        prompt=cfg.prompt,
        voice=cfg.voice,
        speech_text=cfg.speech_text,
    )


def _from_url(spec: str) -> VoiceEngine:
    """spec 形如  xknot://ws://host:port/v1/tools/rtc?token=xxx"""
    body = spec.split("://", 1)[1]                     # ws://host...?token=
    q = urlparse("http://" + body.split("://", 1)[1])  # 只为取 query
    token = (parse_qs(q.query).get("token") or [""])[0]
    uri = body.split("?", 1)[0]
    from .adapters.xknot_rtc import XknotRTC
    # 人设也要一起传：只给 uri/token 的话，半拍不认识对面那个人。
    return XknotRTC(
        uri, token or cfg.token,
        language=cfg.language,
        prompt=cfg.prompt,
        voice=cfg.voice,
        speech_text=cfg.speech_text,
    )


def _local(_: str | None = None) -> VoiceEngine:
    from .adapters.local_say import LocalSay
    return LocalSay()


_FACTORIES: dict[str, Callable[[str | None], VoiceEngine]] = {
    "xknot": lambda spec: _from_url(spec) if spec else _from_env(),
    "local": _local,
}


def build(spec: str | None = None) -> VoiceEngine:
    """spec 为空时读 VOICE_ENGINE（默认 local）。"""
    spec = spec or cfg.engine
    name = spec.split("://", 1)[0].split(":", 1)[0]
    factory = _FACTORIES.get(name)
    if factory is None:
        raise EngineError(
            f"未知引擎 {name!r}；已注册：{', '.join(_FACTORIES)}")
    return factory(spec if "://" in spec else None)
