#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同问复用端到端：两轮相同的委托，第二轮直接吃知识库，不再走 DSH。

  python3 tests/test_reuse_e2e.py

mock 引擎在每轮里发同一个 assist.request（task 固定），所以第二轮必然
与第一轮逐字相同；断言日志出现「同问复用」，且两次都正常回传。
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

OK = []


def check(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + str(extra)) if extra else ""))


async def main():
    out = Path(tempfile.mkdtemp(prefix="reuse-e2e-"))
    case = {"id": "reuse_e2e", "title": "同问复用", "subtitle": "e2e",
            "mock_env": {"MOCK_ASSIST": "1"}}
    svc = Services(case, out, engine="mock")
    client = None
    try:
        svc.start()
        await svc.start_session(case["title"], case["subtitle"])
        client = StageClient(svc.srv_port)
        await client.connect()
        await svc.wait_stream(timeout=20.0)
        audio = make_audio({"kind": "speech"})

        for i in (1, 2):
            done = len([e for e in client.events if e.get("type") == "ai_done"])
            await client.stream(audio, tail_ms=900)
            ok = await client.wait_for(
                lambda ev, d=done: len([e for e in ev if e.get("type") == "ai_done"]) > d,
                20.0)
            check("第 %d 轮完成" % i, ok)
    finally:
        if client is not None:
            await client.close()
        log = svc.log_text()
        await svc.stop()
        shutil.rmtree(out, ignore_errors=True)

    check("第一轮走了委托", "导演查得" in log or "DSH[delegate]" in log, "")
    check("第二轮命中同问复用", "同问复用" in log,
          [l for l in log.splitlines() if "同问" in l][:2])

    print("-" * 54)
    print("%d/%d 通过" % (sum(OK), len(OK)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
