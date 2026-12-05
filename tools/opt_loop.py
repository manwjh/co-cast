#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""优化 loop 的自动裁判：基线 / 候选评估 / 质量门。

  python3 tools/opt_loop.py baseline
  # 人工或 agent 应用候选改动后：
  python3 tools/opt_loop.py evaluate --name state-cache
  python3 tools/opt_loop.py gates

判定规则（写在 docs/loop-methodology.md）：
  · 质量门不过 → 否决；
  · 主指标（wall/reads）没有超过噪声阈值 → 否决；
  · 只有「质量门全过 + 指标显著变好」才接受。
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".private" / "opt-loop"


def _run(cmd: list[str], timeout: int = 180) -> tuple[int, str]:
    env = dict(__import__("os").environ)
    env.setdefault("PYTHONPYCACHEPREFIX", "/tmp/live-opt-pyc")
    p = subprocess.run(cmd, cwd=str(ROOT), env=env, text=True,
                       capture_output=True, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def bench_once() -> dict:
    rc, out = _run([sys.executable, "tools/bench_hotpath.py",
                    "--seconds", "30", "--json"], timeout=90)
    if rc != 0:
        raise RuntimeError("bench 失败：%s" % out[-300:])
    line = [l for l in out.splitlines() if l.startswith("{")][-1]
    return json.loads(line)


def bench(n: int = 3) -> dict:
    rows = [bench_once() for _ in range(n)]
    wall = statistics.median([r["wall_s"] for r in rows])
    reads = statistics.median([r["reads"] for r in rows])
    return {
        "wall_s": wall,
        "reads": reads,
        "reads_per_s": statistics.median([r["reads_per_s"] for r in rows]),
        "rtf": statistics.median([r["rtf"] for r in rows]),
        "frame_ms": statistics.median([r["frame_ms"] for r in rows]),
        "samples": len(rows),
    }


def gates() -> dict:
    cmds = {
        "audit": [sys.executable, "audit.py"],
        "flow": [sys.executable, "tests/test_flow.py"],
        "audio_l1": [sys.executable, "tools/audio_e2e.py", "--engine", "mock"],
        "audio_cassette": [sys.executable, "tools/audio_e2e.py", "--engine", "cassette"],
        "cassette_selftest": [sys.executable, "tests/test_cassette.py"],
        "state_cache": [sys.executable, "tests/test_state_cache.py"],
        "multi_client": [sys.executable, "tests/test_multi_client.py"],
        "busy_stop": [sys.executable, "tests/test_busy.py"],
        "jsonl_tail": [sys.executable, "tests/test_jsonl_tail.py"],
    }
    out = {}
    for name, cmd in cmds.items():
        t0 = time.time()
        rc, log = _run(cmd, timeout=240)
        out[name] = {"ok": rc == 0, "seconds": round(time.time() - t0, 1),
                     "tail": log.strip().splitlines()[-1] if log.strip() else ""}
    return out


def _load(path: Path) -> dict:
    return json.loads(path.read_text("utf-8"))


def cmd_baseline(force: bool) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / "baseline.json"
    if p.exists() and not force:
        print("baseline 已存在；加 --force 覆盖")
        return 1
    print("质量门…")
    g = gates()
    print("基准（3 次中位数）…")
    b = bench(3)
    data = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "bench": b, "gates": g}
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    _show("baseline", b, g)
    return 0 if all(v["ok"] for v in g.values()) else 1


def _show(name: str, b: dict, g: dict) -> None:
    print("%-12s wall=%.4fs reads=%d/s rtf=%.4f" % (
        name, b["wall_s"], b["reads_per_s"], b["rtf"]))
    print("  gates: " + " ".join(
        "%s=%s" % (k, "ok" if v["ok"] else "FAIL") for k, v in g.items()))


def cmd_evaluate(name: str, min_gain: float) -> int:
    base_p = OUT / "baseline.json"
    if not base_p.exists():
        print("先跑 baseline")
        return 2
    base = _load(base_p)
    print("质量门…")
    g = gates()
    print("候选（3 次中位数）…")
    cur = bench(3)
    _show("candidate", cur, g)

    old_wall = base["bench"]["wall_s"]
    old_reads = base["bench"]["reads_per_s"]
    wall_gain = (old_wall - cur["wall_s"]) / old_wall if old_wall else 0.0
    reads_gain = (old_reads - cur["reads_per_s"]) / old_reads if old_reads else 0.0
    gates_ok = all(v["ok"] for v in g.values())
    improved = wall_gain >= min_gain or reads_gain >= 0.30
    accept = gates_ok and improved

    report = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": name,
        "baseline": base["bench"], "candidate": cur,
        "wall_gain": round(wall_gain, 4), "reads_gain": round(reads_gain, 4),
        "gates": g, "accept": accept,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / ("%s.json" % name)).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), "utf-8")

    print("  wall_gain=%+.1f%%  reads_gain=%+.1f%%" % (
        wall_gain * 100, reads_gain * 100))
    if not gates_ok:
        print("✗ 质量门不过 → 回滚候选")
    elif not improved:
        print("✗ 指标未超过阈值（wall>=%.0f%% 或 reads>=30%%）→ 回滚候选" % (min_gain * 100))
    else:
        print("✓ 接受候选")
    return 0 if accept else 1


def cmd_gates() -> int:
    g = gates()
    _show("gates", {"wall_s": 0, "reads_per_s": 0, "rtf": 0}, g)
    return 0 if all(v["ok"] for v in g.values()) else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="优化 loop 自动裁判")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("baseline")
    b.add_argument("--force", action="store_true")
    e = sub.add_parser("evaluate")
    e.add_argument("--name", required=True)
    e.add_argument("--min-gain", type=float, default=0.05)
    sub.add_parser("gates")
    a = ap.parse_args()
    if a.cmd == "baseline":
        return cmd_baseline(a.force)
    if a.cmd == "evaluate":
        return cmd_evaluate(a.name, a.min_gain)
    return cmd_gates()


if __name__ == "__main__":
    raise SystemExit(main())
