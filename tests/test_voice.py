#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
语音引擎一致性测试。

同一套用例，可以打替身服务，也可以打真机：

  # 替身（本机，随时能跑）
  python3 test_voice.py --base http://127.0.0.1:8099 \
      --uri ws://127.0.0.1:8099/v1/tools/rtc --token sk-xk-... 

  # 真机
  python3 test_voice.py --base http://39.106.162.120:8090 \
      --uri ws://39.106.162.120:8090/v1/tools/rtc --token sk-xk-...

这就是"换模型"的安全网：换完跑一遍，行为不变才算接上。
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agentic_rtc.adapters.local_say import LocalSay
from agentic_rtc.adapters.xknot_rtc import XknotRTC
from agentic_rtc.ports import (AsrFinal, AudioChunk, EngineError, Mode,
                         ResponseCanceled, ResponseDone, TextDelta,
                         TurnRequest)


def speech_16k(text: str) -> bytes:
    # 模拟一段"说话"：正弦波够 VAD 判成语音即可，不真去合成人声。
    # 不用 macOS 的 say + ffmpeg —— CI 跑在 Ubuntu 上，没有这两个。
    import numpy as np
    dur = max(0.5, min(2.0, len(text) * 0.08))
    n = int(16000 * dur)
    t = np.arange(n) / 16000
    wave = (np.sin(2 * np.pi * 220 * t) * 12000).astype(np.int16)
    return wave.tobytes()


def rms(pcm: bytes) -> float:
    import numpy as np
    if not pcm:
        return 0.0
    a = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype=np.int16).astype("float32") / 32768
    return float((a ** 2).mean() ** 0.5)


class Report:
    def __init__(self):
        self.rows = []

    def skip(self, name, note=""):
        print("  – " + name + ("  " + note if note else ""), flush=True)

    def add(self, name, ok, detail=""):
        self.rows.append((name, ok, detail))
        print(("  ✓ " if ok else "  ✗ ") + name + ("  " + detail if detail else ""), flush=True)

    def summary(self):
        bad = [r for r in self.rows if not r[1]]
        print("-" * 58)
        print(f"{len(self.rows) - len(bad)}/{len(self.rows)} 通过")
        return 0 if not bad else 1


async def usage(engine, req: TurnRequest):
    """跑一轮，收集事件，返回 (事件列表, 音频字节, 首包延迟)"""
    events, audio, first = [], b"", None
    t0 = time.perf_counter()
    async for ev in engine.turn(req):
        events.append(ev)
        if isinstance(ev, AudioChunk):
            if first is None:
                first = time.perf_counter() - t0
            audio += ev.pcm
    return events, audio, first


async def session_reuse(uri: str, token: str, r: "Report") -> None:
    """刷新页面 / 断线重连时的会话账：活着的复用，真断的关掉再重拨。

    回归 websockets >= 13 删掉 `ws.closed` 之后的事故：适配器用
    `getattr(ws, "closed", True)` 判断死活，活连接被当成死的 ——
    `open()` 每刷一次就另拨一条，旧的那条既不发 finish 也不关，
    云端面板上就是一串没人认领的 `listening` 会话。
    """
    eng = XknotRTC(uri, token, language="zh")
    try:
        await eng.open_stream(prompt="会话复用自测")
        sid = eng.session_id
        r.add("常开流的连接被判为活着", eng.stream_ready(), sid)
        await eng.open()                     # 刷新页面走的就是这条路
        r.add("还活着就复用同一条会话", eng.session_id == sid and eng.stream_ready(),
              "%s → %s" % (sid, eng.session_id or "（新会话）"))
        # 平台踢线 / 网络断：连接真的没了，重拨时必须先把旧的关掉
        old_ws, old_sid = eng._ws, eng.session_id
        await old_ws.close()
        await asyncio.sleep(0.2)
        r.add("真断了不再报活着", not eng.stream_ready())
        await eng.open()
        r.add("断线后换新会话",
              bool(eng.session_id) and eng.session_id != old_sid,
              "%s → %s" % (old_sid, eng.session_id))
        r.add("旧连接已关闭",
              getattr(old_ws, "state", None) is not None
              and getattr(old_ws.state, "name", "") == "CLOSED")
    except EngineError as e:
        r.add("会话复用", False, str(e)[:70])
    finally:
        await eng.close()
    r.add("close 之后不再报活着", not eng.stream_ready())


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8099")
    ap.add_argument("--uri", default="ws://127.0.0.1:8099/v1/tools/rtc")
    ap.add_argument("--token", default=os.environ.get("VOICE_TOKEN", ""))
    ap.add_argument("--bad-token", action="store_true", help="顺带测错误令牌")
    args = ap.parse_args()

    r = Report()

    # 1 探活
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(args.base + "/healthz", timeout=aiohttp.ClientTimeout(total=5)) as resp:
                body = await resp.json()
        r.add("healthz", body.get("status") == "ok", str(body))
    except aiohttp.ContentTypeError:
        # 公网部署前面挂了 SPA，/healthz 返回 HTML。这不是故障，跳过。
        r.skip("healthz", "未暴露（前缀是前端页面）")
    except Exception as e:
        # 公网部署可能不暴露 /healthz，不该因此跳过全部
        r.add("healthz", False, f"未暴露（{type(e).__name__}）—— 继续测 WS")

    pcm = speech_16k("你好，我们试一下这条链路。")

    # 2 FULL：语音进、语音出
    eng = XknotRTC(args.uri, args.token, language="zh")
    try:
        await eng.open()
        r.add("握手 session.created", bool(eng.session_id), eng.session_id)
        if eng.protocol_version >= 2:
            r.add("protocol v2 features",
                  {"audio_started", "cancel_ack", "seq"} <= eng.features,
                  ",".join(sorted(eng.features))[:70])
        else:
            r.skip("protocol v2 features", f"server v{eng.protocol_version}")

        t0 = time.perf_counter()
        evs, audio, first = await usage(eng, TurnRequest(mode=Mode.FULL, pcm=pcm, sr=16000))
        kinds = {type(e).__name__ for e in evs}
        r.add("FULL 有回答文本", "TextDelta" in kinds, ",".join(sorted(kinds))[:60])
        r.add("FULL 有音频", len(audio) > 1000, f"{len(audio)}B  首包 {first*1000:.0f}ms" if first else "无")
        r.add("FULL 正常收尾", "ResponseDone" in kinds, f"总 {time.perf_counter()-t0:.2f}s")
        if eng.protocol_version >= 2:
            r.add("FULL 有 audio_started", "AudioStarted" in kinds,
                  ",".join(sorted(kinds))[:60])
            r.add("config.applied 回执", bool(eng.config_applied),
                  ",".join(sorted(eng.config_applied))[:60])
            await eng.cancel()
            ack = await eng.recv_event(2.0)
            r.add("空闲 cancel → cancel.ack",
                  isinstance(ack, dict) and ack.get("event") == "cancel.ack"
                  and ack.get("active") is False,
                  str(ack)[:60])

        # 3 ASR：语音进、文本出
        evs, _, _ = await usage(eng, TurnRequest(mode=Mode.ASR, pcm=pcm, sr=16000))
        final = [e.text for e in evs if isinstance(e, AsrFinal)]
        r.add("ASR 出了定稿", bool(final) and bool(final[0]), (final[0][:28] if final else "空"))

        # 4 TTS：文本进、语音出
        evs, audio, first = await usage(eng, TurnRequest(mode=Mode.TTS, text="这是绕过大模型，直接读的一段话。"))
        r.add("TTS 有音频", len(audio) > 1000, f"{len(audio)}B  首包 {first*1000:.0f}ms" if first else "无")
        r.add("TTS 不是静音", rms(audio) > 0.01, f"rms={rms(audio):.3f}")

        # 5 打断
        task = asyncio.create_task(usage(eng, TurnRequest(mode=Mode.TTS, text="这段话比较长，用来测试打断是否有效。" * 4)))
        await asyncio.sleep(0.3)
        await eng.cancel(played_ms=200, reason="barge_in")
        try:
            evs, _, _ = await asyncio.wait_for(task, 5)
            canceled = [e for e in evs if isinstance(e, ResponseCanceled)]
            r.add("cancel 有回执", bool(canceled))
            if canceled and eng.protocol_version >= 2:
                c = canceled[0]
                r.add("cancel 带 played_ms",
                      c.audio_end_ms_source in ("client_played", "server_sent"),
                      f"{c.audio_end_ms_source} end={c.audio_end_ms} cut={len(c.truncated_text)}")
                r.add("cancel 有已播前缀",
                      c.audio_end_ms_source != "client_played" or bool(c.truncated_text),
                      c.truncated_text[:24])
        except asyncio.TimeoutError:
            r.add("cancel 有回执", False, "超时")

        # 5b 不带 played_ms：新契约要求 server_sent 也给 best-effort 前缀
        task2 = asyncio.create_task(usage(eng, TurnRequest(mode=Mode.TTS, text="没有播放时钟时的取消测试，用来验证服务端估算的前缀。" * 4)))
        await asyncio.sleep(0.3)
        await eng.cancel()
        try:
            evs2, _, _ = await asyncio.wait_for(task2, 5)
            canceled2 = [e for e in evs2 if isinstance(e, ResponseCanceled)]
            if canceled2 and eng.protocol_version >= 2:
                c2 = canceled2[0]
                r.add("server_sent 有 best-effort 前缀",
                      c2.audio_end_ms_source == "server_sent" and bool(c2.truncated_text),
                      f"{c2.audio_end_ms_source} cut={len(c2.truncated_text)}")
        except asyncio.TimeoutError:
            r.add("server_sent 有 best-effort 前缀", False, "超时")

    except EngineError as e:
        r.add("xknot 主链路", False, str(e)[:70])
    finally:
        await eng.close()

    # 5c 刷新/重连的会话账（见 session_reuse 的注释）
    await session_reuse(args.uri, args.token, r)

    # 6 错误令牌
    if args.bad_token:
        bad = XknotRTC(args.uri, "sk-wrong-token", language="zh")
        try:
            await bad.open()
            r.add("错误令牌被拒", False, "居然连上了")
        except EngineError:
            r.add("错误令牌被拒", True)
        finally:
            await bad.close()

    # 7 端口抽象：本地引擎只支持 TTS，应用要能按 caps 降级
    local = LocalSay()
    r.add("local 只声明 tts", local.caps.modes == ("tts",) and not local.caps.supports("asr"))
    try:
        await usage(local, TurnRequest(mode=Mode.ASR, pcm=pcm, sr=16000))
        r.add("local 拒绝 asr", False, "居然没报错")
    except EngineError:
        r.add("local 拒绝 asr", True)
    import shutil
    if shutil.which("say"):
        evs, audio, _ = await usage(local, TurnRequest(mode=Mode.TTS, text="本地合成测试。"))
        r.add("local 能出音频", len(audio) > 1000, f"{len(audio)}B rms={rms(audio):.3f}")
    else:
        r.skip("local 能出音频（非 macOS，跳过）")

    return r.summary()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
