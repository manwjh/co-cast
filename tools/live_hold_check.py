#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在**正在跑的 Live 舞台**上验一次「开口 hold → 停声 → 恢复/打断」。

  python3 tools/live_hold_check.py
  python3 tools/live_hold_check.py --count-wav /tmp/live-count.wav \
                                  --stop-wav /tmp/live-stop.wav

它扮演一个舞台页（leader）：
  1. 先问一个会触发长回答的问题（默认「从一数到五十」）；
  2. 回答播放中推第二段人声「停一下，别数了」；
  3. 同时轮询网关会话快照的 `time.hold`，并记录下行音频的到达时刻；
  4. 判定：hold 是否在开口后立即生效；随后是「打断停声」还是
     「backchannel 恢复播放」（两者都是正确分支）。

要求：`server.py` 在 :8765 跑着、当前没有别的页面占着 leader（clients=0）。

测试语音默认在 /tmp，可用 macOS 的 say 生成：

  say -v Tingting "请用一百个字左右介绍一下你自己。" -o /tmp/a.aiff
  afconvert -f WAVE -d LEI16@16000 -c 1 /tmp/a.aiff /tmp/live-intro.wav
  say -v Tingting "停一下，先别说了，我有别的问题。" -o /tmp/b.aiff
  afconvert -f WAVE -d LEI16@16000 -c 1 /tmp/b.aiff /tmp/live-stop2.wav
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

from app.config import cfg                      # noqa: E402
from tests.e2e.client import StageClient        # noqa: E402

OK, BAD = [], []


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


class Probe(StageClient):
    """记下每一片下行音频的到达时刻，用来量 hold 的静音段。"""

    def __init__(self, port: int):
        super().__init__(port, mic_ver=2)
        self.audio_at: list[tuple[float, int]] = []

    def _note_audio(self, nbytes: int) -> None:
        if nbytes:
            self.audio_at.append((time.monotonic(), nbytes))
        super()._note_audio(nbytes)


def load_wav(path: Path) -> np.ndarray:
    w = wave.open(str(path))
    if w.getnchannels() != 1 or w.getframerate() != 16000 or w.getsampwidth() != 2:
        raise SystemExit("需要 16k/单声道/s16le 的 wav：%s" % path)
    return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


async def http_json(session, url: str, method: str = "GET", body=None,
                    headers=None, timeout: float = 3.0):
    import aiohttp
    kw = {"timeout": aiohttp.ClientTimeout(total=timeout), "headers": headers or {}}
    if body is not None:
        kw["json"] = body
    async with session.request(method, url, **kw) as r:
        try:
            return r.status, await r.json(content_type=None)
        except Exception:
            return r.status, {}


async def gateway_snapshot(session, sid: str) -> dict:
    base, tok = cfg._rtc_file()
    if not base or not sid:
        return {"_status": "no-creds"}
    p = urlsplit(base)
    scheme = "https" if p.scheme in ("wss", "https") else "http"
    url = urlunsplit((scheme, p.netloc,
                      p.path.rstrip("/") + "/sessions/" + sid, "", ""))
    st, d = await http_json(session, url, headers={"Authorization": "Bearer " + tok})
    if st != 200 or not isinstance(d, dict):
        return {"_status": st}
    return d


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count-wav", default="/tmp/live-intro.wav")
    ap.add_argument("--stop-wav", default="/tmp/live-stop2.wav")
    a = ap.parse_args()

    count_pcm = load_wav(Path(a.count_wav))
    stop_pcm = load_wav(Path(a.stop_wav))
    port = cfg.stage_port
    import aiohttp

    async with aiohttp.ClientSession() as http:
        st, health = await http_json(http, "http://127.0.0.1:%d/__health" % port)
        if st != 200:
            bad("Live 服务在跑", "HTTP %s" % st)
            return 1
        ok("Live 服务在跑", ":%d" % port)
        if health.get("clients"):
            bad("没有别的页面占着 leader",
                "clients=%s；先关掉控制台/舞台页" % health.get("clients"))
            return 1
        if not health.get("stream"):
            # 没有页面时常开流是停的；连上后会自动建。
            print("  · 当前无页面，连上后由本工具触建流")

        c = Probe(port)
        await c.connect()
        try:
            _, stt = await http_json(http, "http://127.0.0.1:%d/__state" % port)
            if ((stt.get("state") or {}).get("phase") or "") != "live":
                await http_json(http, "http://127.0.0.1:%d/__phase" % port,
                                "POST", {"phase": "live"}, timeout=20)
            # 等常开流/引擎就绪
            engine = {}
            end = time.monotonic() + 30
            while time.monotonic() < end:
                _, h = await http_json(http, "http://127.0.0.1:%d/__health" % port)
                if h.get("stream") and (h.get("lanes") or {}).get("talk", {}).get("ready"):
                    engine = h
                    break
                await asyncio.sleep(0.25)
            if not engine:
                bad("常开流/引擎就绪", "超时")
                return 1
            feats = (engine.get("engine_protocol") or {}).get("features") or []
            (ok if "clock" in feats and "hold" in feats else bad)(
                "这条流协商到 clock/hold", str(feats))
            sid = ((engine.get("lanes") or {}).get("talk") or {}).get("session_id") or ""

            # ---- 第一段：长回答问题 ----
            await c.stream(count_pcm, tail_ms=700)
            got_asr = await c.wait_for(
                lambda evs: any(e.get("type") == "asr" and e.get("final")
                                and (e.get("text") or "").strip() for e in evs),
                timeout=25)
            said = ""
            for e in c.events:
                if e.get("type") == "asr" and e.get("final"):
                    said = e.get("text") or ""
            (ok if got_asr else bad)("本地 VAD → ASR 定稿", said)

            # 等回答真正出声（下行 ≥ 0.25s）
            t_wait = time.monotonic() + 35
            while time.monotonic() < t_wait and len(c.down) < 48000 * 2 * 0.25:
                await asyncio.sleep(0.1)
            (ok if len(c.down) > 0 else bad)("回答开始出声",
                                            "%d 字节" % len(c.down))
            if not c.down:
                return 1

            # 让播放位置走 ~0.4s，确保 played_ms 大于 hold 阈值 150ms，
            # 又别等太久（长 TTS 的合成空档会被看门狗判成卡住）。
            await asyncio.sleep(0.4)
            barge_at = time.monotonic()
            holds: list[dict] = []
            stop = asyncio.Event()

            async def poll_hold():
                while not stop.is_set():
                    snap = await gateway_snapshot(http, sid)
                    h = (snap.get("time") or {}).get("hold")
                    if h:
                        holds.append(h)
                    try:
                        await asyncio.wait_for(stop.wait(), 0.2)
                    except asyncio.TimeoutError:
                        pass

            poll = asyncio.create_task(poll_hold())
            await c.stream(stop_pcm, tail_ms=900)
            stop.set()
            try:
                await poll
            except Exception:
                pass

            # 等这一轮收尾：被打断 or 继续播完
            interrupted = await c.wait_for(
                lambda evs: any(e.get("type") == "interrupted" for e in evs),
                timeout=15)
            if not interrupted:
                # 没打断：等回答继续播完（或 ai_done）
                await c.wait_for(
                    lambda evs: any(e.get("type") == "ai_done" for e in evs),
                    timeout=30)
            else:
                # 打断后让承接语/新回答走一小段再收线：bridge 是靠
                # 新回答的第一段 speech.text 播出来的，立刻断开就看不到。
                await asyncio.sleep(2.0)

            # 下行音频在开口附近的静音段
            before = [t for t, _ in c.audio_at if t <= barge_at]
            after = [t for t, _ in c.audio_at if t > barge_at]
            gap_ms = None
            if before and after:
                gap_ms = int((min(after) - max(before)) * 1000)

            (ok if holds else bad)("开口后网关进入 hold", str(holds[:1]))
            if holds:
                h = holds[0]
                (ok if int(h.get("played_ms") or 0) > 150 else bad)(
                    "hold 用的是真实播放位置（>150ms）", str(h.get("played_ms")))
                (ok if int(h.get("held_ms") or 0) > 0 else bad)(
                    "hold 持续了可见的一小段", "%sms" % h.get("held_ms"))
            # 下行 PCM 是按块到达的：hold 只有一两百毫秒时，块间空档可能
            # 看不出来（已发出的块仍在播）。停顿以服务端 held_ms 为准。
            if gap_ms is not None:
                print("  · 下行块间空档 %sms（按块到达，仅供参考）" % gap_ms)

            # 收尾：日志 + 事件证据
            log = ""
            try:
                log = (ROOT / ".private" / "server.log").read_text(
                    "utf-8", errors="replace")[-20000:]
            except Exception:
                pass
            if interrupted:
                (ok if ("被打断" in log and "source=client_played" in log) else bad)(
                    "判定打断，切点用 client_played", "")
                (ok if any(int(h.get("played_ms") or 0) > 150 for h in holds) else bad)(
                    "打断前先停声（hold 生效）", "")
                print("  · 结论：判定为**实质打断**——先 hold 停声，再按 played_ms 切")
            else:
                (ok if holds else bad)("判定非打断：hold 后恢复播放", "")
                print("  · 结论：判定为**backchannel/noise**——hold 后恢复，"
                      "回答继续播完（不误杀）")
            snap = await gateway_snapshot(http, sid)
            cut = (snap.get("time") or {}).get("last_cut") or {}
            if cut:
                print("  · 服务端 last_cut：played=%sms source=%s"
                      % (cut.get("played_ms"), cut.get("played_source")))
            barges = [e.get("text") for e in c.events
                      if e.get("type") == "asr" and e.get("final")
                      and (e.get("text") or "").strip() != said]
            if barges:
                print("  · 打断段转写：%r" % barges[-1])
            print("  · 开口时下行静音 %sms；hold=%s"
                  % (gap_ms, holds[0] if holds else "未观测到"))
        finally:
            await c.close()
    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
