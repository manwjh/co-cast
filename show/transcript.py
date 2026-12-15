#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把一场直播的两条流合成一份人能读的记录。
  python3 -m show.transcript [--id 0003 | --list]
输出的 transcript.md 就是切片原料：带时间戳、谁说的、说了多久、哪里被打断。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .recorder import SESSIONS, current_session

SCENE_CN = {
    "intro": "开场", "solo": "独讲", "dual": "同台",
    "ai": "AI 独白", "card": "卡片", "blank": "黑场", "media": "素材",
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
            row = json.loads(line)
        except json.JSONDecodeError:
            continue          # 断电丢了半行，跳过就好
        if isinstance(row, dict):
            rows.append(row)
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
        return "%s  回声余量 **%.1f dB**" % (mmss(t), r.get("erle") or 0)
    return None


def build(sid: str) -> Path:
    d = SESSIONS / sid
    rows = load(d / "stage.jsonl") + load(d / "audio.jsonl")
    rows.sort(key=lambda r: r.get("t", 0))
    meta = {}
    try:
        meta = json.loads((d / "meta.json").read_text("utf-8"))
    except Exception:
        # 本场没有 meta 时只认「指针正好指向这一场」，别拿当前场的标题冒充历史场。
        try:
            cur = json.loads((SESSIONS / ".current.json").read_text("utf-8"))
            if cur.get("id") == sid:
                meta = cur
        except Exception:
            pass
    n_user = sum(1 for r in rows if r.get("type") == "user.said")
    n_turn = sum(1 for r in rows if r.get("type") == "ai.said")
    n_barge = sum(1 for r in rows if r.get("type") == "barge")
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
        from . import cues as _cues, view as _view
        from .recorder import peek_current, start_session
        from app import state as _st
        prev = peek_current(); meta = start_session(args.new)
        _st.update(phase="prep", scene="intro", muted=False, title=args.new,
                   subtitle=meta.get("subtitle") or "", media=_st.clean_media({}),
                   work={"label": "", "started": 0.0, "steps": []},
                   rundown=[], rundownIndex=-1, live_at=0.0, studio="talk",
                   translate=True, floor="auto")
        if (prev or {}).get("id"):
            try:
                from .memory import write_memory_file; write_memory_file(prev_id=prev["id"])
            except Exception as e:
                print("  ! 上一场记忆归档失败：%s" % e)
        _view.reset(); _cues.reset()
        print("新场次：%s  《%s》" % (meta["id"], args.new))
        return 0

    sid = args.id or current_session()["id"]
    if not sid:
        print('还没有当前场次（先 python3 live.py start "标题" "副标题"）')
        return 1
    if not (SESSIONS / sid).is_dir():
        print("没有这一场：%s" % sid)
        return 1
    p = build(sid)
    print(p)
    print(p.read_text("utf-8")[:1200])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
