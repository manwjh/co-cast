#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
真实引擎延迟测量：从"说完了"到"听见她第一声"。

  python3 measure_latency.py [轮数]

注意：同一 token 只允许一条会话，所以先停掉 server.py，
并等几十秒让服务端释放旧会话。
"""
import asyncio, os, subprocess, sys, tempfile, time
import numpy as np
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agentic_rtc import registry
from agentic_rtc.ports import AudioChunk

QUESTIONS = [
    "说一句话介绍一下你自己",
    "AI 对就业有什么影响",
    "你觉得人会被取代吗",
    "讲一句你今天想聊的话题",
    "用一个比喻说明你的处境",
]


def speech16k(text):
    with tempfile.TemporaryDirectory() as d:
        a = os.path.join(d, "a.aiff")
        subprocess.run(["say", "-o", a, text], check=True, capture_output=True)
        raw = subprocess.run(
            ["ffmpeg", "-v", "quiet", "-i", a, "-f", "s16le",
             "-ac", "1", "-ar", "16000", "-"],
            capture_output=True, check=True).stdout
        return np.frombuffer(raw, dtype=np.int16)


async def drain_quiet(eng, quiet_within=0.6, hard_cap=6.0):
    """把上一轮剩下的帧排空，直到安静下来。"""
    t0 = asyncio.get_event_loop().time()
    last = t0
    while asyncio.get_event_loop().time() - t0 < hard_cap:
        try:
            ev = await eng.recv_event(quiet_within)
        except Exception:
            return
        if ev is None:
            return            # 安静够久了
        last = asyncio.get_event_loop().time()


async def one_turn(eng, question):
    pcm = speech16k(question)
    sil = np.zeros(16000, dtype=np.int16)

    t_end = None
    for buf in (pcm, sil):
        for i in range(0, len(buf), 640):
            await eng.push_audio(buf[i:i + 640].astype(np.int16).tobytes())
            await asyncio.sleep(0.02)
            if buf is pcm and i + 640 >= len(buf):
                t_end = time.perf_counter()

    t_trigger = time.perf_counter()
    await eng.trigger()

    first = None
    created = False
    started = asyncio.get_event_loop().time()
    while asyncio.get_event_loop().time() - started < 30:
        ev = await eng.recv_event(5.0)
        if ev is None:
            continue
        if isinstance(ev, dict):
            name = ev.get("event")
            if name in ("response.created", "llm.delta", "finish_text"):
                created = True
            if name in ("response.done", "response.canceled"):
                break
            continue
        if isinstance(ev, AudioChunk):
            # 只认"新一轮开始之后"的音频，否则量到的是上一轮的尾巴
            if created:
                first = time.perf_counter()
                break

    # 把这一轮剩下的帧扫干净
    t = asyncio.get_event_loop().time()
    while asyncio.get_event_loop().time() - t < 4:
        ev = await eng.recv_event(1.0)
        if ev is None:
            break
        if isinstance(ev, dict) and ev.get("event") in ("response.done", "response.canceled"):
            break

    return (first - t_trigger if first else None,
            first - t_end if first and t_end else None)


async def main(n):
    eng = registry.build()
    try:
        await eng.open_stream(prompt="你是直播搭档，回答口语，一两句。")
    except Exception as e:
        print("  连不上引擎：%s" % str(e)[:80])
        print("  （多半是旧会话还没释放，等 30 秒再试）")
        return 1

    trig, total = [], []
    try:
        for i in range(n):
            await drain_quiet(eng)
            q = QUESTIONS[i % len(QUESTIONS)]
            a, b = await one_turn(eng, q)
            if a is not None:
                trig.append(a * 1000)
            if b is not None:
                total.append(b * 1000)
            print("  第 %d 轮：扣扳机 %s ms  说完 %s ms" % (
                i + 1,
                "%.0f" % (a * 1000) if a else "—",
                "%.0f" % (b * 1000) if b else "—"))
    finally:
        try:
            await eng.close()
        except Exception:
            pass

    def stat(xs, label):
        if not xs:
            return
        xs = sorted(xs)
        p = lambda q: xs[min(len(xs) - 1, int(len(xs) * q))]
        print("  %s：中位 %.0f ms  p90 %.0f ms  最快 %.0f  最慢 %.0f  n=%d"
              % (label, p(0.5), p(0.9), xs[0], xs[-1], len(xs)))

    print()
    stat(trig, "扣扳机 → 第一声")
    stat(total, "说完   → 第一声")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 5)))
