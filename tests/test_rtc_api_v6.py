#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Live ↔ /rtc protocol v6：结构化握手与 client_event_id 回归。"""

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentic_rtc.adapters.xknot_rtc import XknotRTC  # noqa: E402
from agentic_rtc.ports import EngineError  # noqa: E402
from agentic_rtc.protocol import (  # noqa: E402
    EV_SESSION_CONFIGURE,
    EV_SESSION_INJECT,
    EV_SESSION_READY,
)

OK = 0


def ok(name):
    global OK
    OK += 1
    print("  ✓ " + name)


def created(*, version=6):
    return {
        "event": "session.created",
        "session_id": "s-v6",
        "session_request_id": "r-v6",
        "conversation_id": "show-v6",
        "protocol_version": version,
        "configure_required": True,
        "seq": 1,
        "capabilities": {
            "assist": {"enabled": True, "pull": True},
            "clock": {"enabled": True, "hold": True, "barge_always": False},
            "control": {"client_event_id": True},
            "errors": {"version": 2},
            "audio": {
                "uplink": {"codec": "pcm", "sample_rate": 16000, "channels": 1},
                "downlink": {"codec": "pcm", "sample_rate": 24000, "channels": 1},
            },
        },
        "rejected_features": {"hold": "requires:clock"},
        "limits": {"max_text_chars": 10000},
    }


def engine():
    return XknotRTC(
        "ws://127.0.0.1:8099/v1/tools/rtc?codec=pcm&output_codec=pcm",
        "test",
    )


class FakeWS:
    def __init__(self):
        self.sent = []
        self.ready_mismatch = False

    async def send(self, raw):
        payload = json.loads(raw)
        self.sent.append(payload)

    async def recv(self):
        command = self.sent[-1]
        return json.dumps({
            "event": EV_SESSION_READY,
            "ready": True,
            "applied": {},
            "unsupported": [],
            "invalid_fields": [],
            "effective_at": "now",
            "seq": 2,
            "request_id": "r-v6",
            "client_event_id": (
                "wrong" if self.ready_mismatch else command["client_event_id"]
            ),
        })


async def commands():
    eng = engine()
    eng._accept_created(created())
    assert eng.features == {"assist", "assist.pull", "clock", "hold"}
    assert eng.rejected_features == {"hold": "requires:clock"}
    assert eng.limits["max_text_chars"] == 10000
    ok("v6 capabilities / rejected_features / limits")

    ws = FakeWS()
    eng._ws = ws
    await eng._send({"event": EV_SESSION_CONFIGURE, "prompt": "test"})
    await eng.session_inject("说一句", "inject-explicit")
    await eng.cancel(reason="client_cancel")
    assert all("client_event_id" in item for item in ws.sent)
    assert ws.sent[1]["client_event_id"] == "inject-explicit"
    assert ws.sent[1]["event"] == EV_SESSION_INJECT
    assert len({item["client_event_id"] for item in ws.sent}) == 3
    ok("控制命令自动生成并保留 client_event_id")

    await eng._configure("test", {})
    assert eng.configured is True
    ok("session.ready 回执关联匹配")

    ws.ready_mismatch = True
    try:
        await eng._configure("test", {})
        raise AssertionError("不匹配的回执没有被拒绝")
    except EngineError:
        ok("session.ready 回执不匹配会报错")


async def main():
    await commands()
    old = engine()
    try:
        old._accept_created(created(version=5))
        raise AssertionError("v5 没有被拒绝")
    except EngineError:
        ok("非 v6 握手被明确拒绝")
    print("%d 通过，0 失败" % OK)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
