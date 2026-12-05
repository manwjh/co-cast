# -*- coding: utf-8 -*-
"""音频 E2E 场景执行器。

用法见 tools/audio_e2e.py：
  python tools/audio_e2e.py --list
  python tools/audio_e2e.py --case clean_stream
  python tools/audio_e2e.py --engine real --case clean_stream   # 需 rtc.json
"""

from __future__ import annotations

import asyncio
import json
import shutil
import time
from pathlib import Path

from .audio import make_audio, write_wav
from .client import StageClient
from .oracles import check
from .support import ROOT, Services

SCENARIOS = Path(__file__).resolve().parent / "scenarios"
ARTIFACTS = ROOT / ".private" / "audio-e2e"


def cases_for(cases: list[dict], engine: str) -> list[dict]:
    """按引擎选 tier：mock→l1，real→real，cassette→cassette。"""
    want = {"mock": "l1", "real": "real", "cassette": "cassette"}[engine]
    return [c for c in cases if c.get("tier", "l1") == want]


def load_cases() -> list[dict]:
    out = []
    for f in sorted(SCENARIOS.glob("*.json")):
        try:
            d = json.loads(f.read_text("utf-8"))
            d.setdefault("id", f.stem)
            out.append(d)
        except Exception as e:
            print("[warn] 场景读不了 %s：%s" % (f.name, e))
    return out


def _dump_events(path: Path, events: list[dict]) -> None:
    t0 = events[0]["_t"] if events else time.monotonic()
    with open(path, "w", encoding="utf-8") as f:
        for e in events:
            row = {k: v for k, v in e.items() if k != "_t"}
            row["t"] = round(e.get("_t", t0) - t0, 3)
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


async def run_case(case: dict, *, engine: str = "mock", keep: bool = False,
                   out_root: Path | None = None) -> dict:
    cid = case.get("id") or "case"
    outdir = (out_root or ARTIFACTS) / cid
    if outdir.exists():
        shutil.rmtree(outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    svc = Services(case, outdir, engine=engine)
    client = None
    checks: list[dict] = []
    error = ""
    audio = None
    before: dict = {}
    after: dict = {}
    try:
        audio = make_audio(case.get("audio") or {"kind": "speech"})
        svc.start()
        await svc.start_session(case.get("title", "音频回归"),
                                case.get("subtitle", "自动化场景"))
        ccfg = case.get("client") or {}
        exp = case.get("expect") or {}
        client = StageClient(
            svc.srv_port,
            framed=bool(ccfg.get("framed", True)),
            play_reports=bool(ccfg.get("play_reports", True)),
            drop_every=int(ccfg.get("drop_every", 0)),
            dup_every=int(ccfg.get("dup_every", 0)))
        await client.connect()
        if exp.get("no_stream"):
            await asyncio.sleep(float(case.get("settle_ms", 2000)) / 1000.0)
            before = await svc.health()
        else:
            before = await svc.wait_stream(timeout=45.0 if engine == "real" else 20.0)

        if case.get("mute"):
            await svc.post("/__mute", {"on": True})

        await client.stream(audio, tail_ms=int(case.get("tail_ms", 900)))

        timeout = float(case.get("timeout", 15))
        waited = True
        if exp.get("decide"):
            waited = await client.wait_for(
                lambda ev: any(e.get("type") == "decide" for e in ev), timeout)
        elif exp.get("canceled") or exp.get("interrupted"):
            waited = await client.wait_for(
                lambda ev: any(e.get("type") in ("interrupted", "ai_done") for e in ev),
                timeout)
        elif int(exp.get("turns", 0)) > 0 or exp.get("turn_min") or exp.get("ai_done_min"):
            need = int(exp.get("ai_done_min", 1))
            waited = await client.wait_for(
                lambda ev: len([e for e in ev if e.get("type") == "ai_done"]) >= need,
                timeout)
        else:
            await asyncio.sleep(float(case.get("settle_ms", 1500)) / 1000.0)
        if not waited:
            checks.append({"name": "等待预期事件", "ok": False,
                           "detail": "%.0fs 超时" % timeout})

        after = await svc.health()
    except Exception as e:
        error = "%s: %s" % (type(e).__name__, e)
    finally:
        if client is not None:
            try:
                await client.close()
            except Exception:
                pass
        log = svc.log_text()
        srv_out = svc.server_out()
        if client is not None:
            _dump_events(outdir / "events.jsonl", client.events)
            write_wav(outdir / "sent.wav", bytes(client.sent), 16000)
            write_wav(outdir / "recv.wav", bytes(client.down), 48000)
        if audio is not None:
            write_wav(outdir / "input.wav", audio, 16000)
        svc.write_json("health-before.json", before)
        svc.write_json("health-after.json", after)
        svc.write_json("scenario.json", case)
        svc.write_text("agentic-rtc.log", log)
        svc.write_text("server.out", srv_out)
        if not error:
            checks.extend(check(case, client, before, after, log))
        await svc.stop()
        if not keep:
            shutil.rmtree(svc.sandbox, ignore_errors=True)

    passed = not error and all(c["ok"] for c in checks)
    report = {
        "id": cid, "engine": engine, "pass": passed, "error": error,
        "checks": checks,
        "metrics": {
            "events": len(client.events) if client else 0,
            "turns": client.count("turn", state="start") if client else 0,
            "ai_done": client.count("ai_done") if client else 0,
            "down_bytes": len(client.down) if client else 0,
            "sent_bytes": len(client.sent) if client else 0,
        },
    }
    (outdir / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    return report


async def run_all(cases: list[dict], *, engine: str = "mock", keep: bool = False,
                  out_root: Path | None = None) -> int:
    failed = 0
    for case in cases:
        try:
            r = await run_case(case, engine=engine, keep=keep, out_root=out_root)
        except Exception as e:
            failed += 1
            print("✗ %-18s 执行异常：%s: %s" % (case.get("id"), type(e).__name__, e))
            continue
        mark = "✓" if r["pass"] else "✗"
        print("%s %-18s turns=%-2d audio=%-6d %s" % (
            mark, r["id"], r["metrics"]["turns"], r["metrics"]["down_bytes"],
            r["error"] or ""))
        for c in r["checks"]:
            if not c["ok"]:
                print("    ✗ %s  %s" % (c["name"], c["detail"]))
        failed += 0 if r["pass"] else 1
    print("-" * 60)
    print("%d/%d 通过（artifacts: %s）" % (
        len(cases) - failed, len(cases), out_root or ARTIFACTS))
    return 0 if not failed else 1
