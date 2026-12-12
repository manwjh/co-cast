#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""编排模式回归：/rtc protocol v6 §4.8 的 `mode` 在端侧怎么发、怎么收。

服务端 0.9.0 起 `session.configure.mode` 决定「ASR 之后走哪条腿」：

  conversation（默认）  决策核心（Call1+Call2）
  transcribe            只转写：不调 LLM/TTS，不写 history
  translate             翻译：翻译模板，无 Call 1
  repeat                转写原样交 TTS

端侧要验证的六件事：

  1. 只在 `capabilities.modes` 里声明过才发 `mode`；缺席（0.8 的老 v6 网关）
     退回 `bypass_llm` 语义，translate 退回「conversation + 翻译 prompt」；
  2. `mode=transcribe` 下没有音频、没有正文增量，产出就是 finish_text；
  3. `mode=translate` 带 target/source/translate_style，译文走 llm.delta；
  4. repeat 没有音频输出时与服务端同样降级成 transcribe；
  5. 服务端级 `bypass_llm=true` 不能把对话流静默降成 repeat（显式关掉）；
  6. 逐句翻译时聆听定稿（无 turn_id）不能把后续 `llm.delta` 顶成旧轮。

  python3 tests/test_mode_rtc.py
"""

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OK, BAD = [], []


def ok(m, cond=True, e=""):
    if not cond:
        bad(m, e)
        return
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


def section(title):
    print("\n" + title)
    print("-" * 46)


def free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def wait_port(port, timeout=12.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.3):
                return True
        except OSError:
            time.sleep(0.15)
    return False


def get_json(path):
    with urllib.request.urlopen(path, timeout=5) as r:
        return json.loads(r.read().decode())


def last_config(port):
    """替身网关收到的最后一条连接的 configure/patch 原文与生效模式。"""
    d = get_json("http://127.0.0.1:%d/__config" % port)
    sessions = d.get("sessions") or {}
    if not sessions:
        return {}
    return sessions[list(sessions)[-1]]


def tone_pcm(seconds=0.3, sr=16000):
    """短促的 16k s16le 单声道音频：只需要让 ASR 有一条上行可收。"""
    n = int(sr * seconds)
    return b"".join(int(12000).to_bytes(2, "little", signed=True) for _ in range(n))


# ---------------------------------------------------------------- 纯函数

def plan_unit():
    """_plan_mode：有/没有 capabilities.modes 时的字段面。"""
    from agentic_rtc.adapters.xknot_rtc import XknotRTC
    from agentic_rtc.protocol import (
        MODE_CONVERSATION, MODE_REPEAT, MODE_TRANSCRIBE, MODE_TRANSLATE, MODES)

    eng = XknotRTC("ws://127.0.0.1:1/v1/tools/rtc", "x")
    ok("新连接还没握手时不敢发 mode", eng.supports_mode(MODE_TRANSCRIBE) is False)

    # 服务端声明了 modes（0.9.0+）
    eng.modes = MODES
    eff, cfg, _ = eng._plan_mode(MODE_TRANSCRIBE, "text")
    ok("transcribe → mode=transcribe", (eff, cfg) == (MODE_TRANSCRIBE,
                                                      {"mode": MODE_TRANSCRIBE}), str(cfg))
    eff, cfg, _ = eng._plan_mode(
        MODE_TRANSLATE, "text", target_language="zh", source_language="en",
        translate_style="sentence")
    ok("translate 带 target/source/style",
       cfg.get("mode") == MODE_TRANSLATE and cfg.get("target_language") == "zh"
       and cfg.get("source_language") == "en"
       and cfg.get("translate_style") == "sentence", str(cfg))
    eff, cfg, _ = eng._plan_mode(MODE_TRANSLATE, "text", target_language="zh")
    ok("translate 默认 turn 粒度", cfg.get("translate_style") == "turn", str(cfg))
    eff, cfg, _ = eng._plan_mode(MODE_REPEAT, "text")
    ok("repeat 没 audio 输出 → 降级 transcribe",
       (eff, cfg) == (MODE_TRANSCRIBE, {"mode": MODE_TRANSCRIBE}), str(cfg))
    eff, cfg, _ = eng._plan_mode(MODE_CONVERSATION, "audio+text")
    ok("conversation 也显式声明 + 显式关 bypass_llm（防服务端默认值顶掉）",
       (eff, cfg) == (MODE_CONVERSATION,
                      {"mode": MODE_CONVERSATION, "bypass_llm": False}), str(cfg))

    # 老 v6 网关（没有 capabilities.modes）
    old = XknotRTC("ws://127.0.0.1:1/v1/tools/rtc", "x")
    eff, cfg, _ = old._plan_mode(MODE_TRANSCRIBE, "text")
    ok("老网关 transcribe → bypass_llm",
       (eff, cfg) == (MODE_TRANSCRIBE, {"bypass_llm": True}), str(cfg))
    eff, cfg, _ = old._plan_mode(MODE_TRANSLATE, "text",
                                 translate_prompt="把英文翻成中文")
    ok("老网关 translate → conversation + 翻译 prompt（并显式关 bypass_llm）",
       (eff, cfg) == (MODE_CONVERSATION, {"bypass_llm": False}), str(cfg))
    ok("老网关 translate 不丢翻译 prompt", 
       old._plan_mode(MODE_TRANSLATE, "text", translate_prompt="翻译提示")[2]
       == "翻译提示")
    eff, cfg, _ = old._plan_mode(MODE_CONVERSATION, "audio+text")
    ok("老网关 conversation 不发 mode，但仍显式关 bypass_llm",
       (eff, cfg) == (MODE_CONVERSATION, {"bypass_llm": False}), str(cfg))


# ---------------------------------------------------------------- 替身网关

def start_mock(extra_env=None):
    port = free_port()
    env = dict(os.environ)
    env.update(extra_env or {})
    env["PYTHONPATH"] = str(ROOT)
    proc = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(port)],
        cwd=str(ROOT), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if not wait_port(port):
        out = (proc.stdout.read().decode() if proc.stdout else "")
        proc.kill()
        raise RuntimeError("替身网关没起来：%s" % out[-300:])
    return port, proc


def stop_mock(proc):
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()


async def drain(eng, timeout=6.0):
    """收完一轮：返回 (事件 dict 列表, AudioChunk 列表)。"""
    events, chunks = [], []
    end = time.time() + timeout
    while time.time() < end:
        ev = await eng.recv_event(0.6)
        if ev is None:
            continue
        if hasattr(ev, "pcm"):
            chunks.append(ev)
            continue
        events.append(ev)
        if ev.get("event") in ("response.done", "response.canceled", "finish"):
            break
    return events, chunks


async def mode_cases():
    from agentic_rtc.adapters.xknot_rtc import XknotRTC
    from agentic_rtc.ports import EngineError, Mode, TurnRequest
    from agentic_rtc.protocol import (
        MODE_CONVERSATION, MODE_REPEAT, MODE_TRANSCRIBE, MODE_TRANSLATE)

    port, proc = start_mock()
    url = "ws://127.0.0.1:%d/v1/tools/rtc?token=x" % port
    try:
        # 1. transcribe：只记，不出声
        eng = XknotRTC(url, "x")
        try:
            eff = await eng.open_stream(mode=MODE_TRANSCRIBE, output="text")
            ok("transcribe：返回生效模式", eff == MODE_TRANSCRIBE, eff)
            ok("transcribe：握手声明了 modes",
               MODE_TRANSCRIBE in eng.modes, str(eng.modes))
            cfg = last_config(port)
            sent = cfg["configures"][-1]
            ok("transcribe：configure 发的是 mode", sent.get("mode") == MODE_TRANSCRIBE,
               str(sent.get("mode")))
            ok("transcribe：不带 bypass_llm", "bypass_llm" not in sent)
            ok("transcribe：不需要 prompt", not sent.get("prompt"), repr(sent.get("prompt")))
            await eng.push_audio(tone_pcm())
            await eng.trigger()
            events, chunks = await drain(eng)
            names = [e.get("event") for e in events]
            ok("transcribe：有 finish_text 定稿", "finish_text" in names, str(names))
            ok("transcribe：没有正文增量", "llm.delta" not in names, str(names))
            ok("transcribe：没有音频", not chunks, "%d 块" % len(chunks))
            ok("transcribe：以 response.done 收尾", names[-1:] == ["response.done"], str(names))
        finally:
            await eng.close()

        # 2. translate：译文走 llm.delta
        eng = XknotRTC(url, "x")
        try:
            eff = await eng.open_stream(
                mode=MODE_TRANSLATE, output="text", target_language="zh",
                source_language="en", translate_style="sentence")
            ok("translate：返回生效模式", eff == MODE_TRANSLATE, eff)
            sent = last_config(port)["configures"][-1]
            ok("translate：configure 带齐字段",
               sent.get("mode") == MODE_TRANSLATE
               and sent.get("target_language") == "zh"
               and sent.get("source_language") == "en"
               and sent.get("translate_style") == "sentence", str(sent))
            ok("translate：不需要 prompt", not sent.get("prompt"))
            await eng.push_audio(tone_pcm())
            await eng.trigger()
            events, chunks = await drain(eng)
            names = [e.get("event") for e in events]
            text = "".join(e.get("text") or "" for e in events
                           if e.get("event") == "llm.delta")
            ok("translate：译文走 llm.delta", "替身译文" in text, text[:40])
            ok("translate：没有音频（output=text）", not chunks)
            ok("translate：以 response.done 收尾", names[-1:] == ["response.done"], str(names))
        finally:
            await eng.close()

        # 3. translate 缺 target_language 在发出去之前就报清楚
        eng = XknotRTC(url, "x")
        try:
            try:
                await eng.open_stream(mode=MODE_TRANSLATE, output="text")
                bad("translate 缺 target_language 被拒", "居然开起来了")
            except EngineError as e:
                ok("translate 缺 target_language 被拒", "target_language" in str(e), str(e))
        finally:
            await eng.close()

        # 4. conversation：人格 prompt 照旧
        eng = XknotRTC(url, "x")
        try:
            eff = await eng.open_stream(prompt="本场人设", output="audio+text")
            ok("conversation：返回生效模式", eff == MODE_CONVERSATION, eff)
            sent = last_config(port)["configures"][-1]
            ok("conversation：mode + prompt + bypass_llm=false 都在",
               sent.get("mode") == MODE_CONVERSATION
               and sent.get("bypass_llm") is False
               and sent.get("prompt") == "本场人设",
               str({k: sent.get(k) for k in ("mode", "bypass_llm", "prompt")}))
        finally:
            await eng.close()

        # 5. 一次性回合：ASR → transcribe，TTS → repeat
        eng = XknotRTC(url, "x")
        try:
            seen = []
            async for ev in eng.turn(TurnRequest(mode=Mode.ASR, pcm=tone_pcm(), sr=16000)):
                seen.append(type(ev).__name__)
            cfg = last_config(port)
            ok("turn(ASR)：configure 用 transcribe",
               (cfg["configures"] or cfg["patches"])[-1].get("mode") == MODE_TRANSCRIBE,
               str((cfg["configures"] or cfg["patches"])[-1].get("mode")))
            ok("turn(ASR)：拿到 AsrFinal", "AsrFinal" in seen, str(seen))
        finally:
            await eng.close()

        eng = XknotRTC(url, "x")
        try:
            seen, audio = [], 0
            async for ev in eng.turn(TurnRequest(mode=Mode.TTS, text="照读这句")):
                seen.append(type(ev).__name__)
                audio += len(getattr(ev, "pcm", b"") or b"")
            cfg = last_config(port)
            ok("turn(TTS)：configure 用 repeat",
               (cfg["configures"] or cfg["patches"])[-1].get("mode") == MODE_REPEAT,
               str((cfg["configures"] or cfg["patches"])[-1].get("mode")))
            ok("turn(TTS)：真的出了音频", audio > 0, "%d 字节" % audio)
        finally:
            await eng.close()
    finally:
        stop_mock(proc)


async def default_bypass_case():
    """服务端级 bypass_llm=true 时，对话流不能被默认值降成 repeat。"""
    from agentic_rtc.adapters.xknot_rtc import XknotRTC
    from agentic_rtc.protocol import MODE_CONVERSATION

    port, proc = start_mock({"MOCK_BYPASS_LLM": "1"})
    url = "ws://127.0.0.1:%d/v1/tools/rtc?token=x" % port
    try:
        eng = XknotRTC(url, "x")
        try:
            eff = await eng.open_stream(prompt="本场人设", output="audio+text")
            cfg = last_config(port)
        finally:
            await eng.close()
        sent = (cfg.get("configures") or [{}])[-1]
        ok("对话流显式发 bypass_llm=false", sent.get("bypass_llm") is False, str(sent))
        ok("服务端默认 bypass_llm=true 不改变对话模式",
           eff == MODE_CONVERSATION and cfg.get("mode") == MODE_CONVERSATION,
           "%s / %s" % (eff, cfg.get("mode")))
    finally:
        stop_mock(proc)


async def sentence_case():
    """逐句翻译：聆听轮定稿（无 turn_id）与译文增量交替到达，译文一条都不能丢。

    真网关的聆听事件只带 request_id、不带 turn_id（rtc.md §9.4）。端侧如果把
    聆听轮的 request_id 当成「当前轮」，第二句定稿一到，后续 llm.delta 就会被
    判成旧轮丢掉 —— 页面只剩第一句译文。
    """
    from agentic_rtc.adapters.xknot_rtc import XknotRTC
    from agentic_rtc.protocol import MODE_TRANSLATE, TRANSLATE_STYLE_SENTENCE

    port, proc = start_mock({"MOCK_TRANSLATE_SENTENCES": "1"})
    url = "ws://127.0.0.1:%d/v1/tools/rtc?token=x" % port
    try:
        eng = XknotRTC(url, "x")
        try:
            await eng.open_stream(mode=MODE_TRANSLATE, output="text",
                                  target_language="zh",
                                  translate_style=TRANSLATE_STYLE_SENTENCE)
            await eng.push_audio(tone_pcm())
            await eng.trigger()
            events, _ = await drain(eng)
        finally:
            await eng.close()
        names = [e.get("event") for e in events]
        text = "".join(e.get("text") or "" for e in events
                       if e.get("event") == "llm.delta")
        ok("逐句翻译：两句原文都到了", names.count("finish_text") == 2, str(names))
        ok("逐句翻译：第一句译文到了", "译文一" in text, text[:60])
        ok("逐句翻译：第二句译文没被当旧轮丢掉", "译文二" in text, text[:60])
    finally:
        stop_mock(proc)


async def legacy_cases():
    """0.8 的老 v6 网关：没有 capabilities.modes，退回 bypass_llm。"""
    from agentic_rtc.adapters.xknot_rtc import XknotRTC
    from agentic_rtc.protocol import MODE_CONVERSATION, MODE_TRANSCRIBE, MODE_TRANSLATE

    port, proc = start_mock({"MOCK_NO_MODES": "1"})
    url = "ws://127.0.0.1:%d/v1/tools/rtc?token=x" % port
    try:
        eng = XknotRTC(url, "x")
        try:
            eff = await eng.open_stream(mode=MODE_TRANSCRIBE, output="text")
            sent = last_config(port)["configures"][-1]
            ok("老网关：transcribe 退回 bypass_llm",
               sent.get("bypass_llm") is True and "mode" not in sent, str(sent))
            ok("老网关：生效模式仍是 transcribe", eff == MODE_TRANSCRIBE, eff)
            await eng.push_audio(tone_pcm())
            await eng.trigger()
            events, chunks = await drain(eng)
            ok("老网关：照旧拿到 finish_text",
               "finish_text" in [e.get("event") for e in events])
            ok("老网关：照旧没有音频", not chunks)
        finally:
            await eng.close()

        eng = XknotRTC(url, "x")
        try:
            eff = await eng.open_stream(
                mode=MODE_TRANSLATE, output="text", target_language="zh",
                translate_prompt="把英文翻成中文")
            sent = last_config(port)["configures"][-1]
            ok("老网关：translate 退回 conversation 且关掉 bypass_llm",
               eff == MODE_CONVERSATION and "mode" not in sent
               and sent.get("bypass_llm") is False
               and sent.get("prompt") == "把英文翻成中文", str(sent))
            await eng.push_audio(tone_pcm())
            await eng.trigger()
            events, chunks = await drain(eng)
            names = [e.get("event") for e in events]
            ok("老网关：译文仍由 llm.delta 出", "llm.delta" in names, str(names))
        finally:
            await eng.close()
    finally:
        stop_mock(proc)


def main():
    print("编排模式（protocol v6 §4.8）")
    section("_plan_mode（进程内）")
    plan_unit()
    section("替身网关：mode 声明面")
    asyncio.run(mode_cases())
    section("替身网关：服务端默认值")
    asyncio.run(default_bypass_case())
    section("替身网关：逐句翻译")
    asyncio.run(sentence_case())
    section("替身网关：老网关降级")
    asyncio.run(legacy_cases())
    print("\n" + "-" * 46)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(main())
