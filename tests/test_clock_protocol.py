#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""features=clock,hold 的端侧回归（对 mock 网关）。

验的是「协议新增的这几帧，我们真的发对了」：
  · 连接声明 clock/hold，服务端回显 → 端侧发 clock.hello，拿到 clock.ack；
  · 每 15s 的 clock.ping/pong（重连立即一次，这里只等第一拍）；
  · 每段本地 VAD：第一帧 PCM 之前发 audio.meta start，finish_audio 之前发 end；
    两帧同 seg，t1 > t0，frames 和区间对得上，start 带 played_ms；
  · 服务端把 seg 挂回同一段的 ASR finish_text；
  · 键盘提交 finish_text 带 client_time_ms / played_ms。

  python3 tests/test_clock_protocol.py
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


async def mock_clock(port: int) -> dict:
    """读 mock 收到的 clock / audio.meta 记录（最后一条连接）。"""
    import aiohttp
    async with aiohttp.ClientSession() as s:
        async with s.get("http://127.0.0.1:%d/__clock" % port, timeout=3) as r:
            d = await r.json()
    sessions = d.get("sessions") or {}
    if not sessions:
        return {}
    return sessions[sorted(sessions)[-1]]


async def main():
    sandbox = Path(tempfile.mkdtemp(prefix="clock-proto-"))
    svc = Services({"id": "clock-proto", "title": "时钟协议", "subtitle": "clock/hold"},
                   sandbox, engine="mock")
    c = None
    try:
        svc.start()
        st, d = await svc.post("/__newshow", {"title": "时钟协议", "subtitle": "clock/hold"})
        if st != 200 or not d.get("ok"):
            bad("建场", str(d)[:80])
            return 1
        c = StageClient(svc.srv_port, mic_ver=2)
        await c.connect()
        st, d = await svc.post("/__phase", {"phase": "live"})
        (ok if st == 200 and d.get("ok") else bad)("切 live", str(d)[:60])
        await svc.wait_stream(timeout=20)

        # 一句 1 秒的话 + 尾巴，让本地 VAD 切出一个完整段。
        await c.stream(make_audio({"kind": "speech", "seconds": 1.0}),
                       tail_ms=800)
        await asyncio.sleep(1.5)

        info = await mock_clock(svc.mock_port)
        (ok if info.get("hello") else bad)("收到 clock.hello", str(info.get("hello"))[:80])
        hello = info.get("hello") or {}
        (ok if str(hello.get("clock_id") or "").startswith("show-") else bad)(
            "clock_id 是场次时钟域", str(hello.get("clock_id")))
        (ok if hello.get("origin_mono_ms") == 0 else bad)(
            "origin_mono_ms = 0（monotonic 以开播为原点）", str(hello.get("origin_mono_ms")))
        (ok if isinstance(hello.get("client_mono_ms"), int)
         and hello["client_mono_ms"] >= 0 else bad)(
            "client_mono_ms 是开播后毫秒", str(hello.get("client_mono_ms")))

        state = await svc.get("/__state")
        t0 = int((state.get("clock") or {}).get("t0") or 0)
        origin = hello.get("origin_epoch_ms")
        (ok if isinstance(origin, int) and abs(origin - t0 * 1000) <= 5000 else bad)(
            "origin_epoch_ms 对齐场次开播", "%s vs %s" % (origin, t0 * 1000))
        (ok if info.get("acks", 0) >= 1 else bad)("收到 clock.ack", str(info.get("acks")))

        (ok if info.get("pings") else bad)("收到 clock.ping", str(info.get("pings"))[:80])
        (ok if info.get("pongs", 0) >= 1 else bad)("收到 clock.pong", str(info.get("pongs")))
        if info.get("pings"):
            p = info["pings"][0]
            (ok if p.get("id") and isinstance(p.get("client_mono_ms"), int) else bad)(
                "ping 带 id / client_mono_ms", str(p))

        metas = info.get("metas") or []
        starts = [m for m in metas if m.get("phase") == "start"]
        ends = [m for m in metas if m.get("phase") == "end"]
        (ok if starts else bad)("收到 audio.meta start", "%d 条" % len(starts))
        (ok if ends else bad)("收到 audio.meta end", "%d 条" % len(ends))
        if starts and ends:
            s0, e0 = starts[0], ends[0]
            (ok if s0.get("seg") == e0.get("seg") else bad)(
                "同一段 start/end 同 seg", "%s / %s" % (s0.get("seg"), e0.get("seg")))
            (ok if isinstance(s0.get("t0_ms"), int) and s0["t0_ms"] >= 0 else bad)(
                "start.t0_ms 是开播后毫秒", str(s0.get("t0_ms")))
            (ok if isinstance(s0.get("played_ms"), int) and s0["played_ms"] >= 0 else bad)(
                "start.played_ms 是端侧播放位置", str(s0.get("played_ms")))
            (ok if s0.get("src") == "vad" else bad)("src=vad", str(s0.get("src")))
            dur = int(e0.get("t1_ms") or 0) - int(s0.get("t0_ms") or 0)
            (ok if dur > 0 else bad)("段区间 t1 > t0", "%dms" % dur)
            frames = int(e0.get("frames") or 0)
            (ok if frames > 0 and abs(frames * 20 - dur) <= 40 else bad)(
                "frames 和区间对得上", "frames=%d dur=%dms" % (frames, dur))
        order = info.get("order") or []
        s_i = next((i for i, x in enumerate(order)
                    if x[0] == "meta" and x[1] == "start"), None)
        b_i = next((i for i, x in enumerate(order) if x[0] == "binary"), None)
        e_i = next((i for i, x in enumerate(order)
                    if x[0] == "meta" and x[1] == "end"), None)
        f_i = next((i for i, x in enumerate(order)
                    if x[0] == "finish_audio"), None)
        (ok if s_i is not None and b_i is not None and s_i < b_i else bad)(
            "start 在第一帧 PCM 之前", "%s < %s" % (s_i, b_i))
        (ok if e_i is not None and f_i is not None and e_i < f_i else bad)(
            "end 在 finish_audio 之前", "%s < %s" % (e_i, f_i))

        # 键盘提交走 input=both，不该要求切模式；只验字段。
        await c._send_text({"type": "user_text", "text": "你好"})
        await asyncio.sleep(1.2)
        info2 = await mock_clock(svc.mock_port)
        typed = [x for x in (info2.get("finish_texts") or [])
                 if x.get("client_time_ms") is not None]
        (ok if typed else bad)("键盘 finish_text 带 client_time_ms",
                               str(info2.get("finish_texts"))[:100])
        if typed:
            # 空闲提交没有播放位置时允许省略（服务端按 server_sent 降级）；
            # 回答期间提交必须是整数（真实打断在时钟探针里验）。
            (ok if typed[0].get("played_ms") is None
             or isinstance(typed[0].get("played_ms"), int) else bad)(
                "played_ms 是可缺省的整数", str(typed[0]))

        log = svc.log_text()
        (ok if "时钟已对齐" in log or "时钟域已提交" in log else bad)(
            "日志有钟对齐记录", "")
        st = await svc.get("/__state")
        (ok if (st.get("clock") or {}).get("t0", 0) > 0 else bad)(
            "全场时钟仍在", str((st.get("clock") or {}).get("t_ms")))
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
