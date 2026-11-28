#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把一场直播的两条流合成一份人能读的记录。

  python3 -m show.transcript            # 当前场次
  python3 -m show.transcript --id 20261128-1115
  python3 -m show.transcript --list     # 列出所有场次

输出的 transcript.md 就是切片的原料：带时间戳，谁说的、说了多久、
哪里被打断、哪里想了几秒，全在里面。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .recorder import SESSIONS, current_session

SR_TAG = {
    "show.start": "开播",
    "scene": "场景",
    "ai.status": "状态",
    "ai.text": "它说",
    "card": "卡片",
    "user.segment": "你说",
    "ai.say": "出声",
    "ai.think": "思考",
    "barge": "打断",
    "erle": "回声",
}

SCENE_CN = {
    "intro": "开场", "solo": "独讲", "dual": "同台",
    "ai": "AI 独白", "card": "卡片", "blank": "黑场",
}


def mmss(t: float) -> str:
    s = int(max(0, t))
    return "%02d:%02d" % (s // 60, s % 60)


def load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue          # 断电丢了半行，跳过就好
    return rows


def render_line(r: dict) -> str | None:
    t, typ = r.get("t", 0), r.get("type", "")
    if typ == "show.start":
        return "%s  **开播**（%s）" % (mmss(t), SCENE_CN.get(r.get("scene"), r.get("scene")))
    if typ == "scene":
        return "%s  **场景 → %s**" % (mmss(t), SCENE_CN.get(r.get("to"), r.get("to")))
    if typ == "card":
        return "%s  **卡片 %d**" % (mmss(t), (r.get("index") or 0) + 1)
    if typ == "user.segment":
        return "%s  **你** 说了 %.1f 秒（rms %.2f）" % (mmss(t), (r.get("ms") or 0) / 1000, r.get("rms") or 0)
    if typ == "ai.think":
        return "%s  *它在想 %.1f 秒*" % (mmss(t), (r.get("ms") or 0) / 1000)
    if typ == "barge":
        return "%s  ⚡ **被打断**（麦克风/播放 = %.2f）" % (mmss(t), r.get("ratio") or 0)
    if typ == "ai.say":
        return "%s  **它说**（%s）" % (mmss(t), r.get("engine") or "?")
    if typ == "user.said":
        return "%s  **你**：%s" % (mmss(t), (r.get("text") or "").strip())
    if typ == "ai.error":
        return "%s  ⚠ **没接上**（%s）" % (mmss(t), (r.get("reason") or "")[:40])
    if typ == "ai.said":
        return "%s  **半拍**：%s" % (mmss(t), (r.get("text") or "").strip())
    if typ == "ai.text":
        text = (r.get("text") or "").strip()
        if not text:
            return None
        return "        > " + text.replace("\n", "\n        > ")
    if typ == "erle":
        return "%s  回声余量实测 **%.1f dB**" % (mmss(t), r.get("erle") or 0)
    return None


def build(sid: str) -> Path:
    d = SESSIONS / sid
    rows = load(d / "stage.jsonl") + load(d / "audio.jsonl")
    rows.sort(key=lambda r: r.get("t", 0))

    meta = {}
    try:
        meta = json.loads((SESSIONS / ".current.json").read_text("utf-8"))
    except Exception:
        pass

    n_user = sum(1 for r in rows if r.get("type") == "user.said")
    n_turn = sum(1 for r in rows if r.get("type") == "ai.said")
    n_barge = sum(1 for r in rows if r.get("type") == "barge")
    n_say = sum(1 for r in rows if r.get("type") == "ai.say")
    dur = rows[-1].get("t", 0) if rows else 0

    out = []
    out.append("# 直播记录 · %s" % sid)
    out.append("")
    out.append("时长 %s · 你说 %d 次 · 它答 %d 次 · 被打断 %d 次"
               % (mmss(dur), n_user, n_turn, n_barge))
    if meta.get("title"):
        out.append("")
        out.append("> " + meta["title"])
    out.append("")
    out.append("---")
    out.append("")

    for r in rows:
        line = render_line(r)
        if line:
            out.append(line)

    path = d / "transcript.md"
    path.write_text("\n".join(out) + "\n", "utf-8")
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", default=None)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--new", metavar="标题", default=None,
                    help="强制开新一场（直播开始时用）")
    args = ap.parse_args()

    if args.list:
        if not SESSIONS.exists():
            print("还没有任何场次")
            return 0
        for d in sorted(SESSIONS.iterdir()):
            if d.is_dir():
                n = len(list(d.glob("*.jsonl")))
                print("%s   %d 条流" % (d.name, n))
        return 0

    if args.new:
        import time as _t
        from .recorder import POINTER
        meta = {"id": __import__("datetime").datetime.now().strftime("%Y%m%d-%H%M"),
                "started": _t.time(),
                "started_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                "title": args.new}
        (SESSIONS / meta["id"]).mkdir(parents=True, exist_ok=True)
        POINTER.write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
        print("新场次：%s  《%s》" % (meta["id"], args.new))
        return 0

    sid = args.id or current_session()["id"]
    p = build(sid)
    print(p)
    print(p.read_text("utf-8")[:1200])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
