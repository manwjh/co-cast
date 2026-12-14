#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""features=clock,hold 的**真网关**全链路回归（Live 端到端）。

和 `tests/test_clock_protocol.py` 的区别：那个对着 mock 只验帧；
这个起一套沙盒 Live 服务、接真 `/rtc`，验「本地 VAD 段 → clock.hello/ack →
audio.meta → 真 ASR 转写 → 回答」整条链。

  RUN_ENGINE=1 CLOCK_WAV=/tmp/clock-probe.wav python3 tests/test_clock_live_real.py

没有 RUN_ENGINE=1 时只做静态检查（CI 不跑真网关）。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OK, BAD = [], []


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


def load_wav(path: Path) -> np.ndarray | None:
    try:
        w = wave.open(str(path))
        if w.getnchannels() != 1 or w.getframerate() != 16000 \
                or w.getsampwidth() != 2:
            return None
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    except Exception:
        return None


def static() -> None:
    print("静态（不连网关）")
    print("-" * 56)
    proto = (ROOT / "agentic_rtc/protocol.py").read_text("utf-8")
    loop = (ROOT / "app/turn/rtc.py").read_text("utf-8")
    # 音频泵在 Phase 1 抽成了 app/turn/pump.py（audio.meta 的收发在那里）。
    pump = (ROOT / "app/turn/pump.py").read_text("utf-8")
    feats = (ROOT / "app/config.py").read_text("utf-8")
    (ok if 'FEATURE_CLOCK = "clock"' in proto and 'FEATURE_HOLD = "hold"' in proto
     else bad)("协议真源登记 clock/hold")
    (ok if "clock.hello" in proto and "audio.meta" in proto else bad)(
        "协议真源登记 clock.hello/audio.meta")
    (ok if "clock.hello" in loop or "clock_hello" in loop else bad)(
        "rtc_loop 发 clock.hello")
    (ok if "audio_meta_start" in pump and "audio_meta_end" in pump else bad)(
        "音频泵发 audio.meta start/end")
    (ok if "assist,assist.pull,clock" in feats and "features_remove" in feats
     and "VOICE_FEATURES_REMOVE" in feats else bad)(
        "默认协商 clock（hold 已移除，features_remove 兜底）")


async def main() -> int:
    static()
    if os.environ.get("RUN_ENGINE") != "1":
        print("  · 未设 RUN_ENGINE=1：跳过真网关")
        return 0 if not BAD else 1

    wav = Path(os.environ.get("CLOCK_WAV") or "/tmp/clock-probe.wav")
    pcm = load_wav(wav)
    if pcm is None:
        print("  · 没有 16k/mono/s16le 测试语音（%s），跳过" % wav)
        return 0 if not BAD else 1

    print("\n真网关全链路")
    print("-" * 56)
    from tests.e2e.client import StageClient
    from tests.e2e.support import Services

    sandbox = Path(tempfile.mkdtemp(prefix="clock-real-"))
    svc = Services({"id": "clock-real"}, sandbox, engine="real")
    c = None
    try:
        svc.start()
        # 常开流由舞台页触发：先连页，再切 live，最后等 stream。
        c = StageClient(svc.srv_port, mic_ver=2)
        await c.connect()
        await svc.start_session("时钟真链路", "clock/hold")
        health = await svc.wait_stream(timeout=30)
        feats = (health.get("engine_protocol") or {}).get("features") or []
        (ok if "clock" in feats else bad)("真网关回显 clock", str(feats))
        (ok if "hold" not in feats else bad)("真网关不再回显 hold（已移除）", str(feats))

        await c.stream(pcm, tail_ms=800)
        got = await c.wait_for(
            lambda evs: any(e.get("type") == "asr" and e.get("final")
                            and (e.get("text") or "").strip() for e in evs),
            timeout=25)
        said = ""
        for e in c.events:
            if e.get("type") == "asr" and e.get("final"):
                said = e.get("text") or ""
        (ok if got else bad)("真 ASR 定稿", said)
        (ok if "天气" in said else bad)("转写内容对得上", said)

        await c.wait_for(
            lambda evs: any(e.get("type") == "ai_text" for e in evs), timeout=30)
        (ok if c.text().strip() else bad)("收到回答正文", c.text()[:40])

        log = svc.log_text()
        (ok if "时钟已对齐" in log else bad)("日志：clock.ack 已处理", "")
        (ok if "语音段" in log else bad)("日志：VAD 段落已落", "")

        root = svc.sandbox
        cur = json.loads((root / "sessions" / ".current.json").read_text("utf-8"))
        sid = cur["id"]
        speech = root / "sessions" / sid / "speech.jsonl"
        rows = [json.loads(x) for x in speech.read_text("utf-8").splitlines()
                if x.strip()] if speech.exists() else []
        seg = [r for r in rows if r.get("type") == "speech"]
        (ok if seg else bad)("speech.jsonl 有段", "%d" % len(seg))
        if seg:
            (ok if int(seg[-1].get("t1_ms", 0)) > int(seg[-1].get("t0_ms", 0))
             else bad)("段落 t1 > t0", str({k: seg[-1].get(k)
                                            for k in ("t0_ms", "t1_ms", "frames")}))
    except Exception as e:
        bad("真链路", "%s: %s" % (type(e).__name__, e))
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
    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
