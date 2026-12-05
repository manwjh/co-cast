#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""speech_text 观察开关：configure 默认关 + 开启后逐段回声 + 下行只记日志。

   python3 tests/test_speech_text.py
"""
import asyncio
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
MOCK_PORT = 8885
OK, BAD = [], []


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


def wait_port(port, timeout=12):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.3):
                return True
        except OSError:
            time.sleep(0.2)
    return False


async def main():
    mock = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(MOCK_PORT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(ROOT))
    if not wait_port(MOCK_PORT):
        bad("模拟引擎起来了")
        mock.terminate()
        return 1
    ok("模拟引擎起来了", ":%d" % MOCK_PORT)

    sandbox = tempfile.mkdtemp(prefix="speech-text-")
    os.environ["LIVE_STATE_FILE"] = os.path.join(sandbox, "state.json")

    eng = None
    try:
        from agentic_rtc.adapters.xknot_rtc import XknotRTC
        from agentic_rtc.ports import AudioChunk, Mode, TurnRequest

        uri = "ws://127.0.0.1:%d/v1/tools/rtc" % MOCK_PORT

        # 默认关：configure 里不出现 speech_text 字段（原行为不变）。
        off = XknotRTC(uri, "test", language="zh")
        (ok if "speech_text" not in off._cfg_base()
         else bad)("默认不发送 speech_text")

        eng = XknotRTC(uri, "test", language="zh", speech_text=True)
        (ok if eng._cfg_base().get("speech_text") is True
         else bad)("显式开启后携带 speech_text:true")

        audio = b""
        async for ev in eng.turn(TurnRequest(mode=Mode.TTS, text="第一句。第二句。")):
            if isinstance(ev, AudioChunk):
                audio += ev.pcm

        (ok if len(audio) > 1000 else bad)("TTS 有音频", "%dB" % len(audio))

        logf = Path(sandbox) / "agentic-rtc.log"
        txt = logf.read_text("utf-8", errors="replace") if logf.exists() else ""
        (ok if "speech.text segment_id=0" in txt and "第一句。" in txt else bad)(
            "下行 speech.text 记进日志", repr(txt[-160:]))
        (ok if "speech.text segment_id=0" in txt and "speech.text segment_id=1" in txt
         else bad)("逐段回声（0/1 两段）")

        # 观测台按 kind 分类：kind=话 才会归到「语音」页签（否则落「其它」）。
        kls = [ln.split()[3] for ln in txt.splitlines() if "speech.text" in ln]
        (ok if kls and all(k == "话" for k in kls) else bad)(
            "归入语音类别（kind=话）", "kinds=%s" % kls)
    finally:
        if eng is not None:
            try:
                await eng.close()
            except Exception:
                pass
        mock.terminate()
        time.sleep(0.3)
        shutil.rmtree(sandbox, ignore_errors=True)

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
