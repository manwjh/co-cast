#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cassette 代理自测：record → replay，离线复现一轮真实协议。

  python3 tests/test_cassette.py
"""

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentic_rtc.adapters.xknot_rtc import XknotRTC  # noqa: E402

OK, BAD = [], []


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


def free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def wait_port(port, timeout=12):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.25):
                return True
        except OSError:
            time.sleep(0.1)
    return False


async def one_round(uri, token="x"):
    """连一条流，注入一句，收到 response.done 就返回事件名列表。"""
    eng = XknotRTC(uri, token, language="auto",
                   conversation_id="cassette-" + os.urandom(4).hex())
    names = []
    try:
        await eng.open_stream(prompt="你是测试助手，只回一句话。", output="audio+text")
        await eng._send({"event": "session.inject", "text": "请说一句：卡带测试成功。"})
        t0 = time.monotonic()
        while time.monotonic() - t0 < 12:
            ev = await eng.recv_event(2.0)
            if ev is None:
                break
            n = ev.get("event") if isinstance(ev, dict) else type(ev).__name__
            names.append(n)
            if n in ("response.done", "finish"):
                break
    finally:
        try:
            await eng.close()
        except Exception:
            pass
    return names


def main():
    mock_port, rec_port, rep_port = free_port(), free_port(), free_port()
    tmp = Path(tempfile.mkdtemp(prefix="cassette-"))
    cassette = tmp / "rtc.jsonl"
    mock = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(mock_port)],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not wait_port(mock_port):
        bad("mock 引擎起来了")
        mock.terminate()
        return 1
    ok("mock 引擎起来了", ":%d" % mock_port)

    rec = subprocess.Popen(
        [sys.executable, "tools/rtc_cassette.py", "record",
         "--listen-port", str(rec_port),
         "--upstream", "ws://127.0.0.1:%d/v1/tools/rtc?token=x" % mock_port,
         "--out", str(cassette)],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not wait_port(rec_port):
            bad("record 代理起来了")
            return 1
        ok("record 代理起来了", ":%d" % rec_port)
        names = asyncio.run(one_round("ws://127.0.0.1:%d/v1/tools/rtc" % rec_port))
        ok("录制轮次完成", ",".join(names[-4:]))
        names2 = asyncio.run(one_round("ws://127.0.0.1:%d/v1/tools/rtc" % rec_port))
        ok("重连录制轮次完成", ",".join(names2[-4:]))
    finally:
        rec.terminate()
        try:
            rec.wait(timeout=5)
        except Exception:
            rec.kill()
        time.sleep(0.3)

    if not cassette.exists():
        bad("cassette 已落盘")
        mock.terminate()
        shutil.rmtree(tmp, ignore_errors=True)
        return 1
    lines = cassette.read_text("utf-8").splitlines()
    ok("cassette 已落盘", "%d 行 / %d 字节" % (len(lines), cassette.stat().st_size))
    meta = json.loads(lines[0])
    (ok if "token" not in json.dumps(meta) else bad)(
        "cassette 不带 token", str("token" not in json.dumps(meta)))
    creates = sum('session.created' in line for line in lines)
    (ok if creates >= 2 else bad)(
        "重连录制不截断 cassette", "session.created × %d" % creates)

    rep = subprocess.Popen(
        [sys.executable, "tools/rtc_cassette.py", "replay",
         "--listen-port", str(rep_port), "--cassette", str(cassette)],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not wait_port(rep_port):
            bad("replay 代理起来了")
            return 1
        ok("replay 代理起来了", ":%d" % rep_port)
        names2 = asyncio.run(one_round("ws://127.0.0.1:%d/v1/tools/rtc" % rep_port))
        (ok if "response.created" in names2 else bad)(
            "回放收到 response.created", ",".join(names2[-5:]))
        (ok if "response.done" in names2 else bad)(
            "回放收到 response.done", ",".join(names2[-5:]))
    finally:
        rep.terminate()
        try:
            rep.wait(timeout=5)
        except Exception:
            rep.kill()

    # 故障注入：回放中途发 finish{replaced}
    fault = tmp / "fault.json"
    fault.write_text(json.dumps([
        {"at": 0.1, "action": "finish", "code": "replaced", "close_code": 4001}
    ]), "utf-8")
    rep2_port = free_port()
    rep2 = subprocess.Popen(
        [sys.executable, "tools/rtc_cassette.py", "replay",
         "--listen-port", str(rep2_port), "--cassette", str(cassette),
         "--fault", str(fault)],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not wait_port(rep2_port):
            bad("fault replay 起来了")
        else:
            ok("fault replay 起来了", ":%d" % rep2_port)
            got = ""
            try:
                asyncio.run(one_round("ws://127.0.0.1:%d/v1/tools/rtc" % rep2_port))
            except Exception as e:
                got = getattr(e, "finish_code", "") or str(e)
            (ok if got == "replaced" else bad)("注入 replaced 后停止", got)
    finally:
        rep2.terminate()
        try:
            rep2.wait(timeout=5)
        except Exception:
            rep2.kill()
        mock.terminate()
        try:
            mock.wait(timeout=5)
        except Exception:
            mock.kill()
        shutil.rmtree(tmp, ignore_errors=True)

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(main())
