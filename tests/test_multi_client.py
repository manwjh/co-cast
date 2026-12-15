#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多舞台页：一个 leader 跑引擎，跟随页同步文本/阶段但不出声。

  python3 tests/test_multi_client.py
"""

import asyncio
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.e2e.audio import make_audio  # noqa: E402
from tests.e2e.client import StageClient  # noqa: E402
from tests.e2e.support import Services  # noqa: E402

OK, BAD = [], []


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


async def main():
    sandbox = Path(tempfile.mkdtemp(prefix="multi-client-"))
    svc = Services({"id": "multi", "title": "多页", "subtitle": "同步"}, sandbox, engine="mock")
    a = b = c = None
    try:
        svc.start()
        st, d = await svc.post("/__newshow", {"title": "多页", "subtitle": "同步"})
        if st != 200 or not d.get("ok"):
            bad("建场", str(d))
            return 1
        # 先连 A（leader），再连 B（跟随页）；随后再切 live。
        a = StageClient(svc.srv_port)
        await a.connect(cid="same-tab")
        b = StageClient(svc.srv_port)
        await b.connect()
        # 导演台点名音源：落 state.json（舞台页刷新后靠它重开），并广播给所有页。
        st, d = await svc.post("/__mic_device", {"label": "Built-in Mic"})
        (ok if st == 200 and d.get("ok") else bad)("切音源落盘", str(d)[:60])
        got_a = await a.wait_for(
            lambda ev: any(e.get("type") == "mic_device" for e in ev), 3)
        got_b = await b.wait_for(
            lambda ev: any(e.get("type") == "mic_device" for e in ev), 3)
        (ok if got_a else bad)("leader 收到换音源")
        (ok if got_b else bad)("跟随页收到换音源")
        st_now = await svc.get("/__state")
        h_now = await svc.health()
        (ok if (st_now.get("state") or {}).get("micDevice") == "Built-in Mic"
         else bad)("音源选择进 /__state",
                   str((st_now.get("state") or {}).get("micDevice")))
        (ok if ((h_now.get("mic") or {}).get("want") == "Built-in Mic")
         else bad)("健康检查暴露点名音源", str(h_now.get("mic")))
        st, _d = await svc.post("/__mic_device", {"label": ""})
        (ok if st == 400 else bad)("空音源被拒", str(st))
        st, d = await svc.post("/__phase", {"phase": "live"})
        (ok if st == 200 and d.get("ok") else bad)("切 live", str(d)[:60])
        await svc.wait_stream(timeout=20)

        (ok if a.count("role", leader=True) == 1 else bad)(
            "A 是 leader", str([e for e in a.events if e.get("type") == "role"]))
        (ok if b.count("role", leader=False) == 1 else bad)(
            "B 是跟随页", str([e for e in b.events if e.get("type") == "role"]))

        await a.stream(make_audio({"kind": "speech", "seconds": 1.2}),
                       tail_ms=800)
        got_a = await a.wait_for(
            lambda ev: any(e.get("type") == "ai_done" for e in ev), 12)
        got_b = await b.wait_for(
            lambda ev: "替身回答" in "".join(
                e.get("text") or "" for e in ev if e.get("type") == "ai_text"), 12)
        # ai_text 和 ai_done 是两帧：跟随页可能先拿到文本，收尾帧还在路上。
        # 这里要等，不能立即断言——慢一点的 CI 上会假失败（本机 3/3 过）。
        got_b_done = await b.wait_for(
            lambda ev: any(e.get("type") == "ai_done" for e in ev), 5)
        (ok if got_a else bad)("leader 收到 ai_done")
        (ok if got_b else bad)("跟随页收到 ai_text")
        (ok if "替身回答" in b.text() else bad)("跟随页文本一致", b.text()[:40])
        (ok if got_b_done else bad)("跟随页收到 ai_done", str(b.count("ai_done")))
        (ok if any(e.get("type") == "asr" and e.get("final") for e in b.events)
         else bad)("跟随页收到定稿转写")
        (ok if len(b.down) == 0 else bad)("跟随页不播音频", "%d 字节" % len(b.down))
        (ok if any(e.get("type") == "directive" and e.get("name") == "phase"
                   for e in b.events) else bad)("跟随页收到阶段提示")
        (ok if a.text() == b.text() else bad)("两页文本完全一致",
                                             "%r vs %r" % (a.text()[:20], b.text()[:20]))
        done_before = a.count("ai_done")
        await b._send_text({"type": "user_text", "text": "跟随页打字也进主会话。"})
        got_a = await a.wait_for(lambda ev: a.count("ai_done") > done_before, 12)
        (ok if got_a else bad)("跟随页文字进入主会话")
        got_b = await b.wait_for(lambda ev: b.count("ai_done") > done_before, 3)
        (ok if got_b else bad)("跟随页收到文字轮结果")

        # 同一标签页的新连接强制接管：旧 leader 必须收到 role:false 才会关麦。
        c = StageClient(svc.srv_port)
        await c.connect(cid="same-tab")
        got_a = await a.wait_for(
            lambda ev: any(e.get("type") == "role" and e.get("leader") is False
                           for e in ev), 3)
        (ok if got_a else bad)(
            "同 cid 接管后旧 leader 收到 role:false",
            str([e for e in a.events if e.get("type") == "role"]))
        (ok if c.count("role", leader=True) == 1 else bad)(
            "同 cid 新连接成为 leader",
            str([e for e in c.events if e.get("type") == "role"]))
    except Exception as e:
        bad("多页同步", "%s: %s" % (type(e).__name__, e))
    finally:
        for client in (a, b, c):
            if client is not None:
                try:
                    await client.close()
                except Exception:
                    pass
        await svc.stop()
        shutil.rmtree(sandbox, ignore_errors=True)

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
