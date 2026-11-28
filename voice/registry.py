# -*- coding: utf-8 -*-
"""
引擎注册表：**唯一**决定"用哪个模型"的地方。

应用代码里不该出现 "xknot" 这个词。换模型只改配置：

    VOICE_ENGINE=xknot
    VOICE_URI=ws://39.106.162.120:8090/v1/tools/rtc
    VOICE_TOKEN=sk-...
    VOICE_LANGUAGE=zh
    VOICE_VOICE=vivian

或者一行字：

    VOICE_ENGINE=xknot://ws://39.106.162.120:8090/v1/tools/rtc?token=sk-...

新增一个模型 = 在 _FACTORIES 里加一行，其它什么都不用动。
"""

from __future__ import annotations

import os
from typing import Callable
from urllib.parse import parse_qs, urlparse

from .ports import EngineError, VoiceEngine


def _from_env() -> VoiceEngine:
    from .adapters.xknot_rtc import XknotRTC
    uri = os.environ.get("VOICE_URI", "")
    token = os.environ.get("VOICE_TOKEN", "")
    if not uri or not token:
        raise EngineError("需要 VOICE_URI 和 VOICE_TOKEN")
    return XknotRTC(
        uri, token,
        language=os.environ.get("VOICE_LANGUAGE", "zh"),
        prompt=os.environ.get("VOICE_PROMPT") or None,
        voice=os.environ.get("VOICE_VOICE") or None,
    )


def _from_url(spec: str) -> VoiceEngine:
    """spec 形如  xknot://ws://host:port/v1/tools/rtc?token=xxx"""
    body = spec.split("://", 1)[1]                     # ws://host...?token=
    q = urlparse("http://" + body.split("://", 1)[1])  # 只为取 query
    token = (parse_qs(q.query).get("token") or [""])[0]
    uri = body.split("?", 1)[0]
    from .adapters.xknot_rtc import XknotRTC
    # 这里原来只传了 uri/token，把它的人设丢了 —— 于是半拍谁都不认识。
    return XknotRTC(
        uri, token or os.environ.get("VOICE_TOKEN", ""),
        language=os.environ.get("VOICE_LANGUAGE", "zh"),
        prompt=os.environ.get("VOICE_PROMPT") or None,
        voice=os.environ.get("VOICE_VOICE") or None,
    )


def _local(_: str | None = None) -> VoiceEngine:
    from .adapters.local_say import LocalSay
    return LocalSay()


_FACTORIES: dict[str, Callable[[str | None], VoiceEngine]] = {
    "xknot": lambda spec: _from_url(spec) if spec else _from_env(),
    "local": _local,
}


def build(spec: str | None = None) -> VoiceEngine:
    """
    spec 为空时读环境变量 VOICE_ENGINE（默认 local）。
    """
    spec = spec or os.environ.get("VOICE_ENGINE") or "local"
    name = spec.split("://", 1)[0].split(":", 1)[0]
    factory = _FACTORIES.get(name)
    if factory is None:
        raise EngineError(
            f"未知引擎 {name!r}；已注册：{', '.join(_FACTORIES)}")
    return factory(spec if "://" in spec else None)

