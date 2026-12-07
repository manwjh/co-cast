# -*- coding: utf-8 -*-
"""ASR 热词表（兼容门面）。

实现搬到 show/pack.py：schema、解析、归一都归「本场包」。
这里保留旧名字，调用方不用改；SESSIONS 也保留，测试会替换它。
"""

from __future__ import annotations

from . import pack as _pack
from .recorder import SESSIONS

MAX_TERMS = _pack.MAX_TERMS


def extract(sid: str | None = None) -> list[str]:
    return _pack.canonical_terms(_pack.extract_entries(sid, SESSIONS))


def save(sid: str | None = None) -> list[str]:
    return _pack.canonical_terms(_pack.save_entries(sid, SESSIONS))


def load(sid: str | None = None) -> list[str]:
    return _pack.canonical_terms(_pack.load_entries(sid, SESSIONS))


def prompt_block(limit: int = 40) -> str:
    return _pack.prompt_block(limit, SESSIONS)


def apply_fixes(text: str, terms=None, sid: str | None = None) -> str:
    return _pack.apply_fixes(text, terms, SESSIONS, sid)
