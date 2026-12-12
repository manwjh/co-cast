# -*- coding: utf-8 -*-
"""开播配图编译：outline/cards → slides.json + PNG → rundown。"""

from __future__ import annotations

import json
import re

from .pack import load_entries
from .recorder import SESSIONS


def _json(path, default):
    try:
        return json.loads(path.read_text("utf-8"))
    except Exception:
        return default


def _segment_cues(seg: dict, entries: list[dict]) -> list[str]:
    title = (seg.get("title") or "").strip()
    combined = " ".join((seg.get(k) or "") for k in ("title", "goal", "material"))
    cues = []

    def add(value: str) -> None:
        value = (value or "").strip()
        if 2 <= len(value) <= 40 and value not in cues:
            cues.append(value)

    for part in re.split(r"[：:｜|]", title):
        add(part)
    for ent in entries:
        canonical = (ent.get("canonical") or "").strip()
        names = [canonical] + list(ent.get("variants") or [])
        if canonical and any(name and name in combined for name in names):
            add(canonical)
        if len(cues) >= 6:
            break
    return cues[:6]


def spec_from_cards(sid: str, sessions=None) -> dict:
    d = (sessions or SESSIONS) / sid
    outline = _json(d / "outline.json", [])
    cards = _json(d / "cards.json", [])
    meta = _json(d / "meta.json", {})
    entries = load_entries(sid, sessions)
    slides = []
    for i, card in enumerate(cards):
        if not isinstance(card, dict) or not card.get("title"):
            continue
        seg = outline[i] if i < len(outline) and isinstance(outline[i], dict) else {}
        body = " · ".join(x for x in (seg.get("goal"), seg.get("material"))
                           if x and x not in ("无", "暂无")) or card.get("body") or ""
        slides.append({
            "layout": "simple",
            "kicker": card.get("kicker") or "%02d / 本场" % (i + 1),
            "title": card.get("title") or seg.get("title") or "",
            "body": body,
            "cues": _segment_cues(seg, entries),
        })
    return {
        "generated": True,
        "show": " · ".join(x for x in (meta.get("title"), meta.get("subtitle")) if x) or sid,
        "slides": slides,
    }


def prepare(sid: str, sessions=None, renderer=None) -> dict:
    d = (sessions or SESSIONS) / sid
    path = d / "slides.json"
    created = not path.exists()
    previous = None if created else path.read_text("utf-8")
    spec = _json(path, {}) if not created else {}
    automatic = created or spec.get("generated") is True
    if automatic:
        spec = spec_from_cards(sid, sessions)
    slides = spec.get("slides") or []
    if not slides:
        return {"ok": True, "count": 0, "registered": 0}
    if automatic:
        path.write_text(json.dumps(spec, ensure_ascii=False, indent=2), "utf-8")
    try:
        if renderer is None:
            from .render_slides import render
            renderer = render
        files = renderer(sid, spec)
        if len(files) != len(slides) or any(not p.is_file() or p.stat().st_size == 0 for p in files):
            raise OSError("PNG 数量或文件不完整")
    except Exception:
        if created:
            path.unlink(missing_ok=True)
        elif automatic and previous is not None:
            path.write_text(previous, "utf-8")
        raise

    items = []
    for i, slide in enumerate(slides, 1):
        layout = slide.get("layout") or "simple"
        items.append({
            "kind": "image",
            "url": slide.get("src") or "/media/slides/%s-%02d-%s.png" % (sid, i, layout),
            "title": slide.get("title") or "",
            "sound": False,
            "mute_ai": True,
        })

    from app import state as _st
    current = _st.read()
    old = list(current.get("rundown") or [])
    urls = {item["url"] for item in items}
    merged = items + [item for item in old if (item.get("url") or "") not in urls]
    old_index = int(current.get("rundownIndex", -1))
    old_url = ""
    if 0 <= old_index < len(old):
        old_url = old[old_index].get("url") or ""
    new_index = next((i for i, item in enumerate(merged) if item.get("url") == old_url), -1)
    _st.update(rundown=merged, rundownIndex=new_index)

    from . import cues
    cues.reset(sync=True)
    return {"ok": True, "count": len(slides), "registered": len(items)}
