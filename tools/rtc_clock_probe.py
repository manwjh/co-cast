#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对真实 /rtc 验一次 `features=clock,hold`（不经过 Live 舞台服务）。

  python3 tools/rtc_clock_probe.py
  python3 tools/rtc_clock_probe.py --wav /tmp/clock-probe.wav --out /tmp/clock.jsonl

做四件事：
  1. 带 `clock,hold` 连接，确认服务端回显；
  2. `clock.hello` → `clock.ack`；`clock.ping` → `clock.pong`（量 RTT）；
  3. configure 后用**带切点字段的键盘提交**走一轮，确认下行带 `t_server_ms`；
  4. 推一段真语音（默认先用 `say` 合成），段首/段尾各发一帧 `audio.meta`，
     确认 `finish_text` 带回同一个 `seg`；
  5. 回答播放中再提交一次键盘（`played_ms`），确认 `response.canceled`
     的 `audio_end_ms_source=client_played`（语义门判打断时）。

安全：直播会话在跑（`/__health` 的 `stream=true`）时拒绝运行——同一 token
只允许一条。探测自己占一条会话十几秒，请在下播/准备阶段跑。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import wave
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import cfg                                  # noqa: E402
from agentic_rtc.adapters.xknot_rtc import _with_features, ws_connect  # noqa: E402
from agentic_rtc.protocol import (                          # noqa: E402
    EV_ASSIST_DONE, EV_ASSIST_REQUEST,
    EV_CLOCK_ACK, EV_CLOCK_HELLO, EV_CLOCK_PING, EV_CLOCK_PONG,
    EV_FINISH, EV_FINISH_AUDIO, EV_FINISH_TEXT, EV_RESPONSE_CANCELED,
    EV_RESPONSE_DONE, EV_SESSION_CONFIGURE, EV_SESSION_CREATED,
    EV_SESSION_READY, EV_TEXT,
)

OK, BAD = [], []


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


class ProbeClock:
    def __init__(self) -> None:
        self.origin_epoch_ms = int(time.time() * 1000) - 30_000
        self._t0 = 30_000
        self._mono0 = time.monotonic()

    def ms(self) -> int:
        return int(self._t0 + (time.monotonic() - self._mono0) * 1000)


def credentials() -> tuple[str, str]:
    """和 rtc_probe 同口径：VOICE_URI/VOICE_ENGINE 优先，再退 .private/rtc.json。"""
    uri = cfg.uri
    tok = cfg.token_or()
    if not uri and cfg.engine.startswith("xknot://"):
        uri = cfg.engine.split("://", 1)[1].split("?", 1)[0]
    if not uri or not tok:
        base, file_tok = cfg._rtc_file()
        uri = uri or base
        tok = tok or file_tok
    if not uri or not tok:
        raise SystemExit("没有引擎凭据（VOICE_URI / VOICE_ENGINE / .private/rtc.json）")
    return uri, tok


def session_http_base(uri: str) -> str:
    """wss://host/v1/tools/rtc?… → https://host/v1/tools/rtc/sessions"""
    p = urlsplit(uri)
    scheme = "https" if p.scheme == "wss" else "http"
    return urlunsplit((scheme, p.netloc, p.path.rstrip("/") + "/sessions", "", ""))


async def fetch_snapshot(base: str, sid: str, tok: str) -> dict:
    """best-effort 读服务端会话快照（多 worker 部署可能 404，不当失败）。"""
    import aiohttp
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(base + "/" + sid,
                             headers={"Authorization": "Bearer " + tok},
                             timeout=3) as r:
                if r.status != 200:
                    return {"_status": r.status}
                return await r.json()
    except Exception as e:
        return {"_status": str(e)[:80]}


async def live_is_busy() -> bool:
    import aiohttp
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get("http://127.0.0.1:%d/__health" % cfg.stage_port,
                             timeout=3) as r:
                h = await r.json()
        return bool(h.get("stream"))
    except Exception:
        return False


def load_wav(path: Path) -> np.ndarray:
    w = wave.open(str(path))
    if w.getnchannels() != 1 or w.getframerate() != 16000 or w.getsampwidth() != 2:
        raise SystemExit("需要 16k/单声道/s16le 的 wav：%s" % path)
    return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wav", default="/tmp/clock-probe.wav")
    ap.add_argument("--barge-wav", default="/tmp/clock-barge.wav")
    ap.add_argument("--out", default="/tmp/rtc-clock-probe-%s.jsonl"
                                   % time.strftime("%Y%m%d-%H%M%S"))
    ap.add_argument("--allow-live", action="store_true",
                    help="直播在跑时也探（用独立 conversation，不动场上那条会话）")
    a = ap.parse_args()

    if not a.allow_live and await live_is_busy():
        print("拒绝：直播会话在跑（/__health stream=true）。同一 token 只允许一条。")
        return 2
    wav_path = Path(a.wav)
    if not wav_path.is_file():
        raise SystemExit("没有测试语音：%s（可先用 say/afconvert 合成）" % wav_path)
    pcm = load_wav(wav_path)
    barge_path = Path(a.barge_wav)
    barge_pcm = load_wav(barge_path) if barge_path.is_file() else None

    uri, tok = credentials()
    uri = _with_features(uri)
    clock = ProbeClock()
    frames: list[dict] = []

    def rec(direction: str, **kw):
        frames.append({"t": round(time.monotonic() - clock._mono0, 3),
                       "dir": direction, **kw})

    ws = await ws_connect(uri, additional_headers={"Authorization": "Bearer " + tok},
                          max_size=None, open_timeout=10)

    async def send(obj: dict):
        rec("out", event=obj.get("event"), raw=obj)
        await ws.send(json.dumps(obj, ensure_ascii=False))

    async def recv(timeout: float):
        raw = await asyncio.wait_for(ws.recv(), timeout)
        if isinstance(raw, bytes):
            rec("in", binary=len(raw))
            return {"event": "_audio", "bytes": len(raw)}
        m = json.loads(raw)
        rec("in", event=m.get("event"), raw=m)
        if m.get("event") == EV_ASSIST_REQUEST:
            # 探针没有主 Agent：委托单当场回一个有界摘要，别让这一轮等 120s。
            await ws.send(json.dumps({
                "event": EV_ASSIST_DONE, "id": m.get("id"), "status": "ok",
                "summary": "明天晴，二十到二十八度，微风。",
                "has_content": False, "content_type": "text/plain",
                "size_bytes": 0, "expires_at": 0, "revision": 1,
            }, ensure_ascii=False))
        return m

    async def wait_for(event: str, timeout: float = 10.0) -> dict:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            m = await recv(max(0.1, end - time.monotonic()))
            if m.get("event") == event:
                return m
            if m.get("event") == EV_FINISH:
                raise RuntimeError("会话结束：%s" % m.get("code"))
        raise TimeoutError("等 %s 超时" % event)

    try:
        created = await recv(10)
        clock_cap = (created.get("capabilities") or {}).get("clock") or {}
        rec_ok = created.get("event") == EV_SESSION_CREATED
        (ok if rec_ok else bad)("session.created", created.get("event", ""))
        (ok if clock_cap.get("enabled") else bad)("服务端回显 clock", str(clock_cap))
        (ok if clock_cap.get("hold") else bad)("服务端回显 hold", str(clock_cap))

        # ---- 握手（configure 之前） ----
        await send({"event": EV_CLOCK_HELLO, "clock_id": "probe-" + str(int(time.time())),
                    "origin_epoch_ms": clock.origin_epoch_ms,
                    "origin_mono_ms": 0, "client_mono_ms": clock.ms()})
        ack = await wait_for(EV_CLOCK_ACK, 5)
        (ok if ack.get("clock_id", "").startswith("probe-") else bad)(
            "clock.ack 回同一 clock_id", str(ack.get("clock_id")))
        (ok if isinstance(ack.get("server_mono_ms"), int) else bad)(
            "clock.ack 带 server_mono_ms", str(ack.get("server_mono_ms")))

        t_ping = clock.ms()
        await send({"event": EV_CLOCK_PING, "id": "p1", "client_mono_ms": t_ping})
        m = await wait_for(EV_CLOCK_PONG, 5)
        rtt = clock.ms() - t_ping
        (ok if m.get("id") == "p1" else bad)("clock.pong 回同一 id", str(m.get("id")))
        (ok if isinstance(m.get("server_mono_ms"), int) else bad)(
            "clock.pong 带服务端时刻", str(m.get("server_mono_ms")))
        print("  · 单次 RTT ≈ %dms（含本机处理，不是纯网络）" % rtt)

        # ---- configure ----
        await send({"event": EV_SESSION_CONFIGURE, "language": "zh",
                    "input": "both", "output": "audio+text",
                    "prompt": "你是协议测试助手。回答口语化，天气类问题说"
                              "八十到一百二十字；被要求只回两个字时照做。",
                    "max_tokens": 64})
        ready = await wait_for(EV_SESSION_READY, 15)
        (ok if ready.get("ready", True) else bad)("session.ready", str(ready)[:80])

        # ---- 键盘轮：带端侧时间 ----
        await send({"event": EV_TEXT, "text": "只回两个字：收到"})
        await send({"event": EV_FINISH_TEXT,
                    "client_time_ms": clock.ms(), "played_ms": 0})
        got_done = False
        end = time.monotonic() + 25
        canceled = None
        while time.monotonic() < end:
            try:
                m = await recv(1.0)
            except asyncio.TimeoutError:
                continue
            ev = m.get("event")
            if ev == "_audio":
                continue
            if ev == EV_RESPONSE_DONE:
                got_done = True
                break
            if ev == EV_RESPONSE_CANCELED:
                canceled = m
                break
        (ok if got_done or canceled else bad)("键盘轮有收尾", str(canceled or "done"))
        (ok if any("t_server_ms" in (f.get("raw") or {})
                   for f in frames if f.get("event") in
                   ("response.created", "llm.delta", "response.done")) else bad)(
            "下行事件带 t_server_ms", "")

        # ---- 语音轮：段首/段尾 audio.meta ----
        seg = 7
        t0 = clock.ms()
        await send({"event": "audio.meta", "phase": "start", "seg": seg,
                    "t0_ms": t0, "played_ms": 0, "src": "vad"})
        start = time.monotonic()
        for i in range(0, len(pcm), 320):
            target = start + (i / 320) * 0.02
            delay = target - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            await ws.send(pcm[i:i + 320].tobytes())
        t1 = clock.ms()
        await send({"event": "audio.meta", "phase": "end", "seg": seg,
                    "t1_ms": t1, "frames": int(np.ceil(len(pcm) / 320))})
        await send({"event": EV_FINISH_AUDIO})
        echo = await wait_for(EV_FINISH_TEXT, 20)
        (ok if echo.get("seg") == seg else bad)(
            "ASR finish_text 带回 seg", "%s vs %s" % (echo.get("seg"), seg))
        print("  · 转写：%r" % (echo.get("text") or ""))
        (ok if (echo.get("text") or "").strip() else bad)("ASR 有文本", "")

        # ---- 回答播放中键盘打断：played_ms 切点 ----
        end = time.monotonic() + 30
        played_at = None
        canceled = None
        while time.monotonic() < end:
            try:
                m = await recv(1.0)
            except asyncio.TimeoutError:
                continue
            ev = m.get("event")
            if ev == "_audio":
                if played_at is None:
                    # 第一片音频后约 0.5s 提交，模拟「听到一半打断」。
                    await asyncio.sleep(0.5)
                    played_at = 500
                    await send({"event": EV_TEXT, "text": "等一下，换个话题，说说明天"})
                    await send({"event": EV_FINISH_TEXT,
                                "client_time_ms": clock.ms(),
                                "played_ms": played_at})
                continue
            if ev == EV_RESPONSE_CANCELED:
                canceled = m
                break
            if ev == EV_RESPONSE_DONE:
                break
        if canceled:
            (ok if canceled.get("audio_end_ms_source") == "client_played" else bad)(
                "打断切点用 client_played", str(canceled.get("audio_end_ms_source")))
            (ok if isinstance(canceled.get("client_played_ms"), int) else bad)(
                "response.canceled 带 client_played_ms",
                str(canceled.get("client_played_ms")))
        else:
            print("  · 这一轮没有被打断（语义门判成 backchannel 或回答已完）")

        async def drain_idle(idle: float = 1.5, timeout: float = 20.0) -> None:
            """把上一轮剩下的音频/事件读干净，直到安静 idle 秒。"""
            last = time.monotonic()
            end = last + timeout
            while time.monotonic() < end:
                try:
                    await recv(0.3)
                    last = time.monotonic()
                except asyncio.TimeoutError:
                    if time.monotonic() - last >= idle:
                        return

        # ---- 真开口打断：hold 先停声，再用 played_ms 切 ----
        if barge_pcm is None:
            print("  · 没有打断语音（--barge-wav），跳过 hold 行为验证")
        else:
            await drain_idle()
            seg_q, seg_b = 8, 9
            await send({"event": "audio.meta", "phase": "start", "seg": seg_q,
                        "t0_ms": clock.ms(), "played_ms": 0, "src": "vad"})
            start = time.monotonic()
            for i in range(0, len(pcm), 320):
                target = start + (i / 320) * 0.02
                delay = target - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
                await ws.send(pcm[i:i + 320].tobytes())
            await send({"event": "audio.meta", "phase": "end", "seg": seg_q,
                        "t1_ms": clock.ms(),
                        "frames": int(np.ceil(len(pcm) / 320))})
            await send({"event": EV_FINISH_AUDIO})
            echo2 = await wait_for(EV_FINISH_TEXT, 20)
            (ok if echo2.get("seg") == seg_q else bad)(
                "第二轮 ASR 也带回 seg", "%s vs %s" % (echo2.get("seg"), seg_q))

            got_audio = False
            end = time.monotonic() + 30
            while time.monotonic() < end:
                try:
                    m = await recv(1.0)
                except asyncio.TimeoutError:
                    continue
                if m.get("event") == "_audio":
                    got_audio = True
                    break
                if m.get("event") in (EV_RESPONSE_CANCELED, EV_RESPONSE_DONE):
                    break
            if not got_audio:
                print("  · 第二轮没等到回答音频，跳过 hold 验证")
            else:
                await asyncio.sleep(0.4)
                played = 400
                await send({"event": "audio.meta", "phase": "start",
                            "seg": seg_b, "t0_ms": clock.ms(),
                            "played_ms": played, "src": "vad"})
                base = session_http_base(uri)
                sid_srv = created.get("session_id") or ""
                hold_seen = None

                async def poll_hold() -> None:
                    nonlocal hold_seen
                    for _ in range(12):
                        await asyncio.sleep(0.2)
                        snap = await fetch_snapshot(base, sid_srv, tok)
                        h = (snap.get("time") or {}).get("hold")
                        if h:
                            hold_seen = h
                            return

                poll = asyncio.create_task(poll_hold())
                start = time.monotonic()
                for i in range(0, len(barge_pcm), 320):
                    target = start + (i / 320) * 0.02
                    delay = target - time.monotonic()
                    if delay > 0:
                        await asyncio.sleep(delay)
                    await ws.send(barge_pcm[i:i + 320].tobytes())
                await send({"event": "audio.meta", "phase": "end", "seg": seg_b,
                            "t1_ms": clock.ms(),
                            "frames": int(np.ceil(len(barge_pcm) / 320))})
                await send({"event": EV_FINISH_AUDIO})
                canceled2 = None
                done2 = None
                end = time.monotonic() + 20
                while time.monotonic() < end:
                    try:
                        m = await recv(1.0)
                    except asyncio.TimeoutError:
                        continue
                    if m.get("event") == EV_RESPONSE_CANCELED:
                        canceled2 = m
                        break
                    if m.get("event") == EV_RESPONSE_DONE:
                        done2 = m
                        break
                poll.cancel()
                try:
                    await poll
                except (asyncio.CancelledError, Exception):
                    pass
                if hold_seen:
                    (ok if hold_seen.get("seg") == seg_b else bad)(
                        "开口即 hold（快照 time.hold）", str(hold_seen))
                    (ok if hold_seen.get("played_ms") == played else bad)(
                        "hold 用段首 played_ms", str(hold_seen.get("played_ms")))
                else:
                    # 决策很快时 hold 可能已释放：用最终快照的 last_cut 佐证。
                    snap = await fetch_snapshot(base, sid_srv, tok)
                    if "_status" in snap:
                        print("  · 会话快照不可用（%s），跳过 hold 直证"
                              % snap.get("_status"))
                    else:
                        cut = (snap.get("time") or {}).get("last_cut") or {}
                        (ok if cut.get("played_source") == "client_played" else bad)(
                            "hold 后切点仍是 client_played", str(cut))
                (ok if canceled2 or done2 else bad)(
                    "语音打断有收尾（cancel 或继续说完）", "")
                if canceled2:
                    (ok if canceled2.get("audio_end_ms_source") == "client_played" else bad)(
                        "语音打断切点用 client_played",
                        str(canceled2.get("audio_end_ms_source")))
                    (ok if canceled2.get("client_played_ms") == played else bad)(
                        "client_played_ms = 段首 played_ms（%d）" % played,
                        str(canceled2.get("client_played_ms")))
                    print("  · 打断后 audio_end_ms=%sms"
                          % canceled2.get("audio_end_ms"))
                else:
                    # 语义门判成 backchannel/noise：hold 释放后回答继续播完，
                    # 这是 hold 的「不误杀」分支，也是通过。
                    print("  · 判定非打断：hold 已恢复，回答继续播完"
                          "（audio_end_ms=%sms）" % (done2 or {}).get("audio_end_ms"))
    except Exception as e:
        bad("探针", "%s: %s" % (type(e).__name__, e))
    finally:
        try:
            await ws.send(json.dumps({"event": EV_FINISH}))
        except Exception:
            pass
        try:
            await ws.close()
        except Exception:
            pass

    out = Path(a.out)
    with open(out, "w", encoding="utf-8") as f:
        for fr in frames:
            f.write(json.dumps(fr, ensure_ascii=False) + "\n")
    print("-" * 56)
    print("%d 通过，%d 失败 · 原始帧 %s" % (len(OK), len(BAD), out))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
