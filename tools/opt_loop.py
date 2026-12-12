#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""优化 loop 的自动裁判：基线 / 候选评估 / 质量门。

  python3 tools/opt_loop.py baseline --tier full
  # 人工或 agent 应用候选改动后：
  python3 tools/opt_loop.py evaluate --name state-cache --tier fast
  python3 tools/opt_loop.py gates --tier full

判定规则（写在 docs/loop-methodology.md）：
  · 门禁分层：fast（每轮必跑）/ full（接受前必跑）；
  · 质量门不过 → 否决；
  · 主指标改善必须超过**噪声地板**：gain ≥ max(min-gain, 2×spread)；
  · 只有「质量门全过 + 指标显著变好」才接受。

清单是唯一真源：CI 与本文档都从 GATES_FAST / GATES_FULL 对齐，
由 tests/test_loop_manifest.py 守住漂移。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".private" / "opt-loop"

# ------------------------------------------------------------------ 门禁清单

GATES_FAST = {
    "audit": [sys.executable, "audit.py"],
    "manifest": [sys.executable, "tests/test_loop_manifest.py"],
    "flow": [sys.executable, "tests/test_flow.py"],
    "state_cache": [sys.executable, "tests/test_state_cache.py"],
    "mic": [sys.executable, "tests/test_mic.py"],
    "recorder": [sys.executable, "tests/test_recorder.py"],
    "lint": [sys.executable, "tools/lint_gate.py"],
    "watchdog": [sys.executable, "tests/test_watchdog.py"],
    "turnstate": [sys.executable, "tests/test_turnstate.py"],
    "knowledge": [sys.executable, "tests/test_knowledge.py"],
    "jsonl_tail": [sys.executable, "tests/test_jsonl_tail.py"],
    "busy_stop": [sys.executable, "tests/test_busy.py"],
    "cassette_selftest": [sys.executable, "tests/test_cassette.py"],
    "view": [sys.executable, "tests/test_view.py"],
    "cues": [sys.executable, "tests/test_cues.py"],
    "jobs": [sys.executable, "tests/test_jobs.py"],
    "motion": [sys.executable, "tests/test_motion.py"],
}

GATES_FULL = {
    **GATES_FAST,
    "audio_l1": [sys.executable, "tools/audio_e2e.py", "--engine", "mock"],
    "audio_cassette": [sys.executable, "tools/audio_e2e.py", "--engine", "cassette"],
    "multi_client": [sys.executable, "tests/test_multi_client.py"],
    "clock_protocol": [sys.executable, "tests/test_clock_protocol.py"],
    "audio_clock": [sys.executable, "tests/test_audio_clock.py"],
    "assist_pull": [sys.executable, "tests/test_assist_pull.py"],
    "reconnect": [sys.executable, "tests/test_reconnect_watchdog.py"],
    "identity": [sys.executable, "tests/test_identity.py"],
    "reuse_e2e": [sys.executable, "tests/test_reuse_e2e.py"],
    # 需要 libopus；没装时用例自己跳过编解码部分，仍验 PCM 降级。
    "opus_rtc": [sys.executable, "tests/test_opus_rtc.py"],
    "mode_rtc": [sys.executable, "tests/test_mode_rtc.py"],
}

TIERS = {"fast": GATES_FAST, "full": GATES_FULL}

# 本机实测：wall 7 次 spread 8.9%（见 docs/loop-methodology.md §3）。
# 5 次样本估不准噪声，取 5% 作下限：低于 2×噪声的“改善”只是机器抖动。
NOISE_FACTOR = 3.0


def _run(cmd: list[str], timeout: int = 300) -> tuple[int, str]:
    env = dict(os.environ)
    env.setdefault("PYTHONPYCACHEPREFIX", "/tmp/live-opt-pyc")
    p = subprocess.run(cmd, cwd=str(ROOT), env=env, text=True,
                       capture_output=True, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


# ------------------------------------------------------------------ 基准

def bench_once() -> dict:
    rc, out = _run([sys.executable, "tools/bench_hotpath.py",
                    "--seconds", "30", "--json"], timeout=120)
    if rc != 0:
        raise RuntimeError("bench 失败：%s" % out[-300:])
    line = [l for l in out.splitlines() if l.startswith("{")][-1]
    return json.loads(line)


def _spread(values: list[float]) -> float:
    mid = statistics.median(values)
    if not mid:
        return 0.0
    return (max(values) - min(values)) / mid


def _sigma(values: list[float]) -> float:
    """稳健标准差（MAD）：单次抖动不该定义噪声地板。"""
    mid = statistics.median(values)
    if not mid:
        return 0.0
    mad = statistics.median([abs(v - mid) for v in values])
    return 1.4826 * mad / mid


def bench(n: int = 5) -> dict:
    rows = [bench_once() for _ in range(n)]
    wall = [r["wall_s"] for r in rows]
    reads = [float(r["reads_per_s"]) for r in rows]
    return {
        "wall_s": statistics.median(wall),
        "reads": statistics.median([r["reads"] for r in rows]),
        "reads_per_s": statistics.median(reads),
        "rtf": statistics.median([r["rtf"] for r in rows]),
        "frame_ms": statistics.median([r["frame_ms"] for r in rows]),
        "samples": n,
        "wall_spread": round(_spread(wall), 4),
        "wall_sigma": round(_sigma(wall), 4),
        "reads_spread": round(_spread(reads), 4),
        "wall_min": min(wall),
        "wall_max": max(wall),
        "wall_runs": [round(w, 4) for w in wall],
    }


def machine() -> dict:
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        load = []
    return {"platform": platform.platform(), "python": platform.python_version(),
            "cpus": os.cpu_count(), "load": load}


# ------------------------------------------------------------------ 门禁

def gates(tier: str = "fast") -> dict:
    cmds = TIERS[tier]
    out = {}
    for name, cmd in cmds.items():
        t0 = time.time()
        rc, log = _run(cmd, timeout=600)
        out[name] = {"ok": rc == 0, "seconds": round(time.time() - t0, 1),
                     "tail": log.strip().splitlines()[-1] if log.strip() else ""}
    return out


def _load(path: Path) -> dict:
    return json.loads(path.read_text("utf-8"))


def cmd_baseline(force: bool, tier: str, samples: int) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / "baseline.json"
    if p.exists() and not force:
        print("baseline 已存在；加 --force 覆盖")
        return 1
    print("质量门（%s）…" % tier)
    g = gates(tier)
    print("基准（%d 次中位数）…" % samples)
    b = bench(samples)
    data = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "tier": tier,
            "bench": b, "gates": g, "machine": machine()}
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    _show("baseline", b, g)
    print("  spread: wall %.1f%% / reads %.1f%%" % (
        b["wall_spread"] * 100, b["reads_spread"] * 100))
    return 0 if all(v["ok"] for v in g.values()) else 1


def _show(name: str, b: dict, g: dict) -> None:
    print("%-12s wall=%.4fs reads=%d/s rtf=%.4f" % (
        name, b["wall_s"], b["reads_per_s"], b["rtf"]))
    print("  gates: " + " ".join(
        "%s=%s" % (k, "ok" if v["ok"] else "FAIL") for k, v in g.items()))


def cmd_evaluate(name: str, min_gain: float, tier: str, samples: int) -> int:
    base_p = OUT / "baseline.json"
    if not base_p.exists():
        print("先跑 baseline")
        return 2
    base = _load(base_p)
    print("质量门（%s）…" % tier)
    g = gates(tier)
    print("候选（%d 次中位数）…" % samples)
    cur = bench(samples)
    _show("candidate", cur, g)

    old_wall = base["bench"]["wall_s"]
    old_reads = base["bench"]["reads_per_s"]
    wall_gain = (old_wall - cur["wall_s"]) / old_wall if old_wall else 0.0
    reads_gain = (old_reads - cur["reads_per_s"]) / old_reads if old_reads else 0.0

    # 噪声地板：稳健 sigma（MAD），基线与候选取大者；旧 baseline 没有 sigma 时退回 spread。
    noise = max(base["bench"].get("wall_sigma", base["bench"].get("wall_spread", 0.0)),
                cur.get("wall_sigma", 0.0))
    bar = max(min_gain, NOISE_FACTOR * noise)
    gates_ok = all(v["ok"] for v in g.values())
    # 小改善还要赢过基线最慢的一次，防止把“今天机器闲”当成优化。
    base_min = base["bench"].get("wall_min")
    beats_min = (base_min is None) or (cur["wall_s"] < base_min)
    wall_ok = wall_gain >= bar and (wall_gain >= 2 * bar or beats_min)
    improved = wall_ok or reads_gain >= 0.30
    accept = gates_ok and improved
    if not gates_ok:
        verdict = "质量门不过"
    elif accept:
        verdict = "接受"
    elif wall_gain >= bar and not beats_min:
        verdict = "改善 %.1f%% 未赢过基线最慢的一次（%.4fs），可能只是运气" % (
            wall_gain * 100, base_min or 0)
    elif wall_gain > 0:
        verdict = "改善 %.1f%% 低于噪声地板 %.1f%%（机器抖动），不算数" % (
            wall_gain * 100, bar * 100)
    else:
        verdict = "指标未改善"

    report = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": name, "tier": tier,
        "baseline": base["bench"], "candidate": cur,
        "wall_gain": round(wall_gain, 4), "reads_gain": round(reads_gain, 4),
        "noise": round(noise, 4), "bar": round(bar, 4),
        "base_wall_min": base["bench"].get("wall_min"),
        "machine": machine(), "gates": g, "accept": accept, "verdict": verdict,
    }
    (OUT / ("%s.json" % name)).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), "utf-8")

    print("  wall_gain=%+.1f%%  reads_gain=%+.1f%%  noise=%.1f%%  bar=%.1f%%" % (
        wall_gain * 100, reads_gain * 100, noise * 100, bar * 100))
    if accept:
        print("✓ 接受候选")
    else:
        print("✗ %s → 回滚候选" % verdict)
    return 0 if accept else 1


def cmd_gates(tier: str) -> int:
    g = gates(tier)
    bad = [k for k, v in g.items() if not v["ok"]]
    print("%s gates: %d/%d 通过%s" % (
        tier, len(g) - len(bad), len(g),
        "" if not bad else "；失败：" + " ".join(bad)))
    for k, v in g.items():
        print("  %-16s %-4s %5.1fs  %s" % (
            k, "ok" if v["ok"] else "FAIL", v["seconds"], v["tail"][:80]))
    return 0 if not bad else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="优化 loop 自动裁判")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("baseline")
    b.add_argument("--force", action="store_true")
    b.add_argument("--tier", choices=sorted(TIERS), default="full")
    b.add_argument("--samples", type=int, default=5)
    e = sub.add_parser("evaluate")
    e.add_argument("--name", required=True)
    e.add_argument("--min-gain", type=float, default=0.05)
    e.add_argument("--tier", choices=sorted(TIERS), default="fast")
    e.add_argument("--samples", type=int, default=5)
    g = sub.add_parser("gates")
    g.add_argument("--tier", choices=sorted(TIERS), default="fast")
    a = ap.parse_args()
    if a.cmd == "baseline":
        return cmd_baseline(a.force, a.tier, a.samples)
    if a.cmd == "evaluate":
        return cmd_evaluate(a.name, a.min_gain, a.tier, a.samples)
    return cmd_gates(a.tier)


if __name__ == "__main__":
    raise SystemExit(main())
