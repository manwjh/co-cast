#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全场时钟 + 语音段落的端到端回归。

一条真链路：舞台页推 v2 帧（带采集时刻）→ 服务端按全场时钟换算 →
VAD 判出说话段 → speech.jsonl 落 t0/t1 → user.said 带上同一区间。

断言的是「能对轴」这件事，不是某一毫秒：
  · /__health 认出帧头 v2，且拿到采集时刻；
  · /__state 有全场时钟（t0 > 0、t_ms 在合理范围）；
  · speech.jsonl 至少一段，t1 > t0，时长像一句 1 秒左右的话；
  · audio.jsonl 的 user.said 和这段对得上（t0_ms/t1_ms 与 speech 行一致）。

  python3 tests/test_audio_clock.py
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


def _jsonl(path):
    if not path.exists():
        return []
    out = []
    for line in path.read_text("utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


async def main():
    sandbox = Path(tempfile.mkdtemp(prefix="audio-clock-"))
    svc = Services({"id": "clock", "title": "时钟", "subtitle": "对轴"}, sandbox,
                   engine="mock")
    c = None
    try:
        svc.start()
        st, d = await svc.post("/__newshow", {"title": "时钟", "subtitle": "对轴"})
        if st != 200 or not d.get("ok"):
            bad("建场", str(d)[:80])
            return 1
        c = StageClient(svc.srv_port, mic_ver=2)
        await c.connect()
        st, d = await svc.post("/__phase", {"phase": "live"})
        (ok if st == 200 and d.get("ok") else bad)("切 live", str(d)[:60])
        await svc.wait_stream(timeout=20)

        # 一句 1 秒的话 + 800ms 尾巴，让 VAD 能判「说完」
        await c.stream(make_audio({"kind": "speech", "seconds": 1.0}),
                       tail_ms=800)
        await asyncio.sleep(2.0)

        h = await svc.health()
        up = h.get("uplink") or {}
        (ok if up.get("mic_hdr") == 2 else bad)(
            "服务端认出帧头 v2", str(up.get("mic_hdr")))
        (ok if isinstance(up.get("mic_cap_ms"), int) else bad)(
            "拿到客户端采集时刻", str(up.get("mic_cap_ms")))

        st = await svc.get("/__state")
        clk = st.get("clock") or {}
        (ok if clk.get("t0", 0) > 0 else bad)("全场时钟有原点", str(clk)[:80])
        (ok if 0 < clk.get("t_ms", 0) < 3600_000 else bad)(
            "已经过得在合理范围", "%s ms" % clk.get("t_ms"))
        (ok if 0 <= clk.get("live_ms", 0) <= clk.get("t_ms", 0) else bad)(
            "live 起点在开播之后、当前之前", "%s ms" % clk.get("live_ms"))

        root = svc.sandbox
        cur = json.loads((root / "sessions" / ".current.json").read_text("utf-8"))
        sid = cur["id"]
        speech = [r for r in _jsonl(root / "sessions" / sid / "speech.jsonl")
                  if r.get("type") == "speech"]
        (ok if speech else bad)("语音段落盘", "%d 段" % len(speech))
        if speech:
            s0 = speech[-1]
            dur = int(s0.get("t1_ms", 0)) - int(s0.get("t0_ms", 0))
            (ok if dur > 0 else bad)("段落有起止", "%s → %s (%dms)" % (
                s0.get("t0_ms"), s0.get("t1_ms"), dur))
            (ok if 200 <= dur <= 8000 else bad)(
                "时长像一句话（0.2–8s）", "%dms" % dur)
            (ok if int(s0.get("t0_ms", -1)) >= 0 else bad)("起点非负，锚在开播")

        said = [r for r in _jsonl(root / "sessions" / sid / "audio.jsonl")
                if r.get("type") == "user.said"]
        (ok if said else bad)("有定稿转写", "%d 条" % len(said))
        if said and speech:
            w = said[-1]
            (ok if w.get("t0_ms") is not None and w.get("t1_ms") is not None else bad)(
                "user.said 带上区间", str({k: w.get(k) for k in ("t0_ms", "t1_ms")}))
            (ok if speech[-1].get("t0_ms") == w.get("t0_ms") else bad)(
                "两边对得上", "%s vs %s" % (speech[-1].get("t0_ms"), w.get("t0_ms")))
    except Exception as e:
        bad("端到端", "%s: %s" % (type(e).__name__, e))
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
    print("-" * 54)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
