#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""assist.pull 端到端：摘要 / fetch / 早到 fetch / 显式取消。

一条真链路：mock 引擎发带 result_mode="pull" 的委托 → 服务端执行并落库 →
只回 assist.done 摘要 → /rtc 要正文时发 assist.fetch → 回有界切片。

  python3 tests/test_assist_pull.py
"""

import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.e2e.audio import make_audio          # noqa: E402
from tests.e2e.client import StageClient        # noqa: E402
from tests.e2e.support import Services          # noqa: E402

OK, BAD = [], []


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


async def run_case(name, mock_env, check):
    print("== " + name)
    sandbox = Path(tempfile.mkdtemp(prefix="pull-"))
    scen = {
        "id": name,
        "env": {"VOICE_FEATURES": "assist,assist.pull"},
        "mock_env": dict(mock_env, MOCK_ASSIST="1", MOCK_ASSIST_PULL="1"),
    }
    svc = Services(scen, sandbox, engine="mock")
    c = None
    try:
        svc.start()
        await svc.start_session(title=name, subtitle="pull")
        c = StageClient(svc.srv_port)
        await c.connect()
        await svc.wait_stream(timeout=20)
        await c.stream(make_audio({"kind": "speech", "seconds": 0.8}),
                       tail_ms=800)
        try:
            await c.wait_for(
                lambda ev: any(e.get("type") == "ai_done" for e in ev), 20)
        except Exception:
            pass
        await asyncio.sleep(0.5)
        out = ""
        p = svc.sandbox / "mock.out"
        if p.exists():
            out = p.read_text("utf-8", errors="replace")
        health = await svc.health()
        feats = (health.get("engine_protocol") or {}).get("features") or []
        if "assist.pull" in feats:
            ok("%s：协商到 assist.pull" % name)
        else:
            bad("%s：协商到 assist.pull" % name, str(feats))
        check(name, c.text(), out, svc)
    except Exception as e:
        bad("%s：链路" % name, "%s: %s" % (type(e).__name__, e))
    finally:
        if c is not None:
            try:
                await c.close()
            except Exception:
                pass
        try:
            await svc.stop()
        except Exception:
            pass
        shutil.rmtree(sandbox, ignore_errors=True)


def _deleg_rows(svc):
    try:
        cur = json.loads((svc.sandbox / "sessions" / ".current.json")
                         .read_text("utf-8"))
        p = svc.sandbox / "sessions" / cur["id"] / "delegations.jsonl"
        if not p.exists():
            return []
        return [json.loads(x) for x in p.read_text("utf-8").splitlines()
                if x.strip()]
    except Exception:
        return []


def check_summary(name, text, out, svc):
    if "MOCK_SUMMARY_ONLY" in out:
        ok("%s：摘要够 → 不发 fetch" % name)
    else:
        bad("%s：摘要够 → 不发 fetch" % name, out[-200:])
    if "MOCK_CONTENT" not in out:
        ok("%s：没有多余的取正文" % name)
    else:
        bad("%s：没有多余的取正文" % name)
    if "替身资料" in text:
        ok("%s：摘要被当成回答" % name, repr(text[-24:]))
    else:
        bad("%s：摘要被当成回答" % name, repr(text[:60]))
    rows = _deleg_rows(svc)
    if rows and rows[-1].get("status") == "ok" and rows[-1].get("size_bytes", 0) > 0:
        ok("%s：结果已落库" % name, "%d 字节" % rows[-1]["size_bytes"])
    else:
        bad("%s：结果已落库" % name, str(rows[-1:])[:120])
    if rows and "替身资料" in (rows[-1].get("summary") or ""):
        ok("%s：摘要入索引" % name)
    else:
        bad("%s：摘要入索引" % name, str(rows[-1:])[:120])


def check_fetch(name, text, out, svc):
    if "MOCK_CONTENT" in out:
        ok("%s：/rtc 发 fetch 拿到了正文" % name)
    else:
        bad("%s：/rtc 发 fetch 拿到了正文" % name, out[-200:])
    if "替身资料" in text:
        ok("%s：正文进了回答" % name, repr(text[-24:]))
    else:
        bad("%s：正文进了回答" % name, repr(text[:60]))


def check_early(name, text, out, svc):
    if "MOCK_EARLY_FETCH not_ready" in out:
        ok("%s：done 之前的 fetch 回 not_ready" % name)
    else:
        bad("%s：done 之前的 fetch 回 not_ready" % name, out[-200:])


def check_cancel(name, text, out, svc):
    if "MOCK_CANCELED canceled" in out:
        ok("%s：显式取消停了任务并回 done(canceled)" % name)
    else:
        bad("%s：显式取消停了任务并回 done(canceled)" % name, out[-200:])


async def check_assist_turn_guard():
    """回执 await 期间换了回合：只改当前回合的计时/awaiting。"""
    from app.turn.assist import AssistManager
    from app.turn.session import Session
    from app.turn.turnstate import TurnState

    class SlowEng:
        def __init__(self):
            self.sent = asyncio.Event()
            self.release = asyncio.Event()

        async def assist_done(self, *a, **k):
            self.sent.set()
            await self.release.wait()
            return True

        async def assist_result(self, *a, **k):
            self.sent.set()
            await self.release.wait()
            return True

    async def one(name, make, stale):
        eng = SlowEng()
        turn = TurnState()
        mgr = AssistManager(eng, turn, Session(), refresh_prompt=lambda: None)
        turn.begin(1.0)
        expected = turn.id
        task = asyncio.create_task(make(mgr, expected))
        await asyncio.wait_for(eng.sent.wait(), 1.0)
        if stale:
            turn.reset()
            turn.begin(2.0)
            turn.t0 = 123.0
            turn.first_audio = 7.0
            turn.awaiting = False
            new_id = turn.id
        eng.release.set()
        await asyncio.wait_for(task, 1.0)
        if stale:
            good = (turn.id == new_id and turn.t0 == 123.0 and turn.first_audio == 7.0
                    and not turn.awaiting)
            (ok if good else bad)(name, "id=%s t0=%s first=%s awaiting=%s" % (
                turn.id, turn.t0, turn.first_audio, turn.awaiting))
        else:
            good = turn.answering and turn.awaiting and turn.first_audio == 0.0
            (ok if good else bad)(name, "awaiting=%s" % turn.awaiting)

    await one("assist.done 过期不写新回合",
              lambda m, tid: m.send_done("c1", status="ok", summary="",
                                         has_content=False, reset_turn=True,
                                         expected_turn=tid), True)
    await one("assist.result 过期不写新回合",
              lambda m, tid: m.send_assist("c1", "内容", 0.0, expected_turn=tid), True)
    await one("assist.done 当前回合仍重置计时",
              lambda m, tid: m.send_done("c1", status="ok", summary="",
                                         has_content=False, reset_turn=True,
                                         expected_turn=tid), False)


async def main():
    await check_assist_turn_guard()
    await run_case("摘要", {"MOCK_ASSIST_FETCH": "0"}, check_summary)
    await run_case("取正文", {"MOCK_ASSIST_FETCH": "1"}, check_fetch)
    await run_case("早到fetch", {"MOCK_ASSIST_EARLY_FETCH": "1"}, check_early)
    await run_case("取消", {"MOCK_ASSIST_CANCEL_MS": "300"}, check_cancel)
    print("-" * 54)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
