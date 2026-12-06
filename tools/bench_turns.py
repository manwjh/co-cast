#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""L2（系统行为）基线：从真实场次里量「用户感知」的回合指标。

  python3 tools/bench_turns.py              # 打印 JSON
  python3 tools/bench_turns.py --write      # 写入 .private/opt-loop/l2-baseline.json

指标（只读历史，不发起会话、不碰正在直播的那场）：
  ttfb_ms   turn 起点 → 第一段 AI 音频（ai.said.ttfb_ms，含 ASR/LLM/TTS/网络）
  meta_lag  开口 → audio.meta start 发出（本地链路自己的延迟）
  interrupted / turns   被打断比例
  dropped   回答期间丢弃的上行毫秒数（日志）

为什么不做成数值门槛：这段耗时由云端 ASR/LLM/TTS 主导，本地只能守
「不回归 + 上限」，不能拿它当优化 KPI（见 docs/loop-methodology.md §3）。
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SESSIONS = ROOT / "sessions"
LOGS = [ROOT / ".private" / "agentic-rtc.log"]


def pct(xs: list[float], q: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    i = min(len(xs) - 1, int(q * len(xs)))
    return float(xs[i])


def summarize(vals: list[float]) -> dict:
    if not vals:
        return {"n": 0, "p50": 0, "p90": 0, "p99": 0, "max": 0}
    return {"n": len(vals), "p50": pct(vals, 0.50), "p90": pct(vals, 0.90),
            "p99": pct(vals, 0.99), "max": max(vals),
            "median": statistics.median(vals)}


def read_rows(path: Path) -> list[dict]:
    rows = []
    try:
        for line in path.read_text("utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except OSError:
        pass
    return rows


def scan_sessions() -> dict:
    ttfb: list[float] = []
    turns = users = cut = 0
    per = []
    for p in sorted(SESSIONS.glob("*/audio.jsonl")):
        rows = read_rows(p)
        s_ttfb = []
        s_turns = s_users = s_cut = 0
        for r in rows:
            t = r.get("type")
            if t == "user.said":
                s_users += 1
            elif t == "ai.said":
                s_turns += 1
                v = r.get("ttfb_ms")
                if isinstance(v, (int, float)):
                    s_ttfb.append(float(v))
            elif t == "ai.interrupted":
                s_cut += 1
        ttfb += s_ttfb
        turns += s_turns
        users += s_users
        cut += s_cut
        if s_turns:
            per.append({"session": p.parent.name, "turns": s_turns,
                        "user_turns": s_users, "interrupted": s_cut,
                        "ttfb_p50": round(pct(s_ttfb, 0.50), 1)})
    return {"turns": turns, "user_turns": users, "interrupted": cut,
            "ttfb": summarize(ttfb), "per_session": per}


def scan_logs() -> dict:
    lags: list[float] = []
    dropped: list[float] = []
    reconnects = 0
    for p in LOGS:
        if not p.is_file():
            continue
        for line in p.read_text("utf-8", errors="replace").splitlines():
            m = re.search(r"lag=(\d+)ms", line)
            if m:
                lags.append(float(m.group(1)))
            m = re.search(r"丢弃了 (\d+)ms 上行", line)
            if m:
                dropped.append(float(m.group(1)))
            if "重连" in line:
                reconnects += 1
    return {"meta_lag": summarize(lags), "dropped_ms": summarize(dropped),
            "reconnect_lines": reconnects}


def main() -> int:
    ap = argparse.ArgumentParser(description="L2 回合延迟基线")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()

    sess = scan_sessions()
    log = scan_logs()
    if not sess["turns"] and not log["meta_lag"]["n"]:
        print("没有可用的场次数据")
        return 2
    out = {"sessions": len(sess["per_session"]), **sess, **log}
    text = json.dumps(out, ensure_ascii=False, indent=2)
    if a.write:
        dst = ROOT / ".private" / "opt-loop" / "l2-baseline.json"
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text + "\n", "utf-8")
        print("已写 %s" % dst)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
