#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本场监控（后台跑，不打扰直播）。

它只干一件事：把这一场的问题实时抓出来，写成 monitor.md。
我（主 agent）不能一直醒着，所以让它替我盯着，等你要报告时我一次读出来。

只看**会毁掉直播的东西**：
  空答 / 连续未答 / 服务失败 / 超长回答 / 语气词误触发 / 打断次数

  python3 monitor.py [场次id]
"""

import json
import sys
import time
from pathlib import Path

SESS = Path("sessions")
LOG = Path("/tmp/audio_srv.log")


def rows_of(sid: str) -> list[dict]:
    f = SESS / sid / "audio.jsonl"
    if not f.exists():
        return []
    out = []
    for line in f.read_text("utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def blank(s: str) -> bool:
    return len((s or "").strip(" 。.！!？?")) < 2


def analyse(sid: str) -> dict:
    rows = rows_of(sid)
    turns, fails, blanks, long_ans = 0, 0, 0, 0
    unanswered = 0
    streak = 0
    max_streak = 0
    per_turn = []

    pending_user = None
    for r in rows:
        t = r.get("type")
        if t == "user.said":
            pending_user = r
            streak += 1
            max_streak = max(max_streak, streak)
        elif t == "ai.said":
            streak = 0
            if pending_user is not None:
                turns += 1
                ans = r.get("text") or ""
                dur = (r.get("t") or 0) - (pending_user.get("t") or 0)
                per_turn.append({"wait": dur, "chars": len(ans), "blank": blank(ans)})
                if blank(ans):
                    blanks += 1
                if len(ans) > 220:
                    long_ans += 1
                pending_user = None
        elif t == "ai.error":
            fails += 1
            streak = 0

    unanswered = max_streak
    waits = sorted(x["wait"] for x in per_turn)
    return {
        "turns": turns, "fails": fails, "blanks": blanks, "long": long_ans,
        "max_streak": max_streak,
        "wait_p50": waits[len(waits) // 2] if waits else 0,
        "wait_max": waits[-1] if waits else 0,
        "chars_avg": (sum(x["chars"] for x in per_turn) // len(per_turn)) if per_turn else 0,
        "recent": per_turn[-5:],
    }


def log_counts() -> dict:
    if not LOG.exists():
        return {}
    raw = LOG.read_bytes().replace(b"\x00", b"").decode("utf-8", "replace")
    tail = raw[-20000:]
    return {
        "语气词": tail.count("语气词"),
        "打断": tail.count("已取消引擎"),
        "递话": tail.count("递话 "),
        "失败": tail.count("对话失败") + tail.count("打字回合失败"),
        "常开流异常": tail.count("常开流异常"),
        "重连": tail.count("接管引擎"),
    }


def render(sid: str) -> str:
    s = analyse(sid)
    c = log_counts()
    lines = []
    lines.append("# 本场监控  %s" % time.strftime("%H:%M:%S"))
    lines.append("")
    lines.append("| 指标 | 值 | 判断 |")
    lines.append("|---|---|---|")
    lines.append("| 已完成轮次 | %d | |" % s["turns"])
    lines.append("| 服务失败 | %d | %s |" % (s["fails"], "⚠ 要看" if s["fails"] else "✓"))
    lines.append("| 空答 | %d | %s |" % (s["blanks"], "⚠ 要看" if s["blanks"] else "✓"))
    lines.append("| 连续未答最长 | %d | %s |" % (s["max_streak"], "⚠ 要看" if s["max_streak"] >= 2 else "✓"))
    lines.append("| 超长回答(>220字) | %d | %s |" % (s["long"], "注意节奏" if s["long"] else "✓"))
    lines.append("| 应答延迟 p50 | %.1fs | |" % s["wait_p50"])
    lines.append("| 应答延迟 最坏 | %.1fs | %s |" % (s["wait_max"], "⚠" if s["wait_max"] > 8 else "✓"))
    lines.append("| 平均回答字数 | %d | |" % s["chars_avg"])
    lines.append("")
    lines.append("日志计数：" + " · ".join("%s %d" % (k, v) for k, v in c.items()))
    if s["recent"]:
        lines.append("")
        lines.append("最近 5 轮：" + "　".join(
            "%.1fs/%d字%s" % (x["wait"], x["chars"], "空" if x["blank"] else "")
            for x in s["recent"]))
    return "\n".join(lines)


def main():
    sid = sys.argv[1] if len(sys.argv) > 1 else None
    if not sid:
        try:
            sid = json.loads((SESS / ".current.json").read_text("utf-8"))["id"]
        except Exception:
            print("没有当前场次"); return 1
    out = SESS / sid / "monitor.md"
    print("监控 %s → %s（每 5 秒刷新，Ctrl-C 停）" % (sid, out))
    try:
        while True:
            out.write_text(render(sid), "utf-8")
            time.sleep(5)
    except KeyboardInterrupt:
        print("停止")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
