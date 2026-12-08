#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Opus 上下行回归：编解码 / 协商降级 / 对替身网关的端到端字节。

服务端 0.6.0 起 `?codec=opus` 是上行 Opus，0.7.0 起 `?output_codec=opus` 是下行
Opus（48 kHz 裸包，20 ms/包）。端侧必须做到：

  1. v6 capabilities 与请求必须一致，不能瞎发瞎解；
  2. 本机没 libopus、或服务端装不上 libopus，整条会话退回 PCM 而不是半路换编码；
  3. 一个 WS 二进制帧 = 一个 Opus 包，20 ms 一包，解出来的时长和送进去的一致；
  4. 下行解不开只丢那一包，不终止本轮。

  python3 tests/test_opus_rtc.py        # 有 libopus 时全跑，没有就跳过编码用例

纯进程内用例不需要网关；端到端用例起一个替身网关（agentic_rtc.mock_server）。
"""

import asyncio
import json
import math
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentic_rtc.downlink import DownlinkCodec  # noqa: E402
from agentic_rtc.ports import AudioChunk  # noqa: E402
from agentic_rtc.opus import (  # noqa: E402
    FRAME_BYTES, OpusDecoder, OpusEncoder, available,
)
from agentic_rtc.uplink import UplinkCodec  # noqa: E402

OK, BAD, SKIP = [], [], []


def ok(m, cond=True, e=""):
    if not cond:
        bad(m, e)
        return
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


def skip(m, e=""):
    SKIP.append(m)
    print("  · " + m + (("  " + e) if e else ""))


def tone_pcm(seconds=1.0, freq=440, sr=16000):
    n = int(sr * seconds)
    x = (np.sin(2 * math.pi * freq * np.arange(n) / sr) * 6000).astype(np.int16)
    return x.tobytes()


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


def last_uplink(port):
    """替身网关收到的最后一条连接的上行账本。"""
    d = get_json("http://127.0.0.1:%d/__uplink" % port)
    sessions = d.get("sessions") or {}
    if not sessions:
        return {}
    return sessions[list(sessions)[-1]]


# ---------------------------------------------------------------- 编码器单元

def created_codec(uplink="pcm", downlink="pcm"):
    return {"capabilities": {"audio": {
        "uplink": {"codec": uplink, "sample_rate": 48000, "channels": 1},
        "downlink": {"codec": downlink, "sample_rate": 48000, "channels": 1},
    }}}


def unit_codec():
    print("编码器 / 协商（进程内）")
    if not available():
        skip("本机没有 libopus，编码用例跳过")
        return
    enc = OpusEncoder()
    dec = OpusDecoder()
    try:
        pcm = tone_pcm(0.2)
        packets = enc.feed(pcm)
        ok("20 ms 一包（%d 包 / %d 字节）" % (len(packets), len(pcm)),
           len(packets) == 10)
        sizes = [len(p) for p in packets]
        ok("每包都远小于 PCM（max=%dB）" % max(sizes), max(sizes) < FRAME_BYTES // 2)
        decoded = b"".join(dec.decode(p) for p in packets)
        ms = len(decoded) / 2 / 48.0     # 48 kHz 输出
        ok("解回来的时长对得上（%.0f ms）" % ms, abs(ms - 200.0) <= 1.0)
        peak = int(np.abs(np.frombuffer(decoded, dtype=np.int16)).max())
        ok("解回来不是静音（peak=%d）" % peak, peak > 1000)

        # 不足一帧先攒着：100 + 540 字节 = 恰好一包，尾巴不丢。
        enc2 = OpusEncoder()
        try:
            ok("半帧不编码", enc2.feed(pcm[:100]) == [])
            one = enc2.feed(pcm[100:640])
            ok("补齐后编成一包（%d 字节）" % len(one[0]), len(one) == 1)
            enc2.close()
        finally:
            enc2.close()

        # 非法帧长要报错，而不是悄悄编出一包。
        try:
            enc.encode(b"\x00" * 100)
            bad("非法帧长被拒", "居然编过去了")
        except Exception:
            ok("非法帧长被拒")
    finally:
        enc.close()
        dec.close()

    # v6 协商：capabilities 与实际请求必须一致。
    u = UplinkCodec("opus")
    u.prepare()
    ok("回显 opus → opus", u.on_created(created_codec(uplink="opus")) == "opus")
    ok("opus 包按帧切", len(u.frames(tone_pcm(0.04))) == 2)
    u.close()

    mismatch = UplinkCodec("opus")
    mismatch.prepare()
    try:
        mismatch.on_created(created_codec(uplink="pcm"))
        bad("上行协商不一致被拒", "居然退回了 pcm")
    except Exception:
        ok("上行协商不一致被拒")
    mismatch.close()

    rejected = UplinkCodec("opus")
    rejected.prepare()
    rejected.note_reject({"event": "finish", "code": "service_error",
                          "message": "libopus is not installed; the Opus uplink is unavailable."})
    ok("服务端拒绝 opus → 要求重试", rejected.retry_pcm() is True)
    ok("重试时带 pcm", rejected.want == "pcm" and rejected.query() == {"codec": "pcm"})
    rejected.close()

    pcm_mode = UplinkCodec("pcm")
    ok("配成 pcm 时不建编码器", pcm_mode.query() == {"codec": "pcm"}
       and pcm_mode.frames(b"\x00" * 640) == [b"\x00" * 640])

    # 下行协商：同样是回显为准。
    down = DownlinkCodec("opus")
    down.prepare()
    ok("下行回显 opus → 48k", down.on_created(created_codec(downlink="opus")) == "opus"
       and down.sr == 48000)
    enc48 = OpusEncoder(48000)
    try:
        packet = enc48.feed(b"\x00" * 960 * 2 * 20)[0]   # 20 ms @48k
        ok("下行解包时长 20 ms", len(down.pcm(packet)) == 960 * 2)
    finally:
        enc48.close()
        down.close()
    down_mismatch = DownlinkCodec("opus")
    down_mismatch.prepare()
    try:
        down_mismatch.on_created(created_codec(downlink="pcm"))
        bad("下行协商不一致被拒", "居然退回了 pcm")
    except Exception:
        ok("下行协商不一致被拒")
    down_mismatch.close()


# ---------------------------------------------------------------- 替身网关端到端

async def mock_case(name, adapter_env, expect_codec, *, seconds=1.0,
                    expect_out=None, turn=False):
    """起替身网关 + 适配器，送 1 秒音频，检查两边的编码账本。

    ``turn=True`` 时再触发一轮回答，读回下行音频（顺带验 Opus 解包）。
    """
    from agentic_rtc.adapters.xknot_rtc import XknotRTC

    port = free_port()
    env = dict(os.environ)
    env.update(adapter_env)
    env["PYTHONPATH"] = str(ROOT)
    proc = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(port)],
        cwd=str(ROOT), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if not wait_port(port):
        out = (proc.stdout.read().decode() if proc.stdout else "")
        bad("%s：替身网关没起来" % name, out[-120:])
        proc.kill()
        return
    old = os.environ.get("VOICE_CODEC")
    old_out = os.environ.get("VOICE_OUTPUT_CODEC")
    if adapter_env.get("VOICE_CODEC"):
        os.environ["VOICE_CODEC"] = adapter_env["VOICE_CODEC"]
    if adapter_env.get("VOICE_OUTPUT_CODEC"):
        os.environ["VOICE_OUTPUT_CODEC"] = adapter_env["VOICE_OUTPUT_CODEC"]
    eng = None
    try:
        eng = XknotRTC("ws://127.0.0.1:%d/v1/tools/rtc?token=x" % port, "x")
        # 要验下行就必须让替身出音频（output 含 audio 才会发 response.audio_started）。
        out_mode = "audio+text" if expect_out else "text"
        await eng.open_stream(prompt="测试", output=out_mode, bypass_llm=True)
        ok("%s：连上替身网关（codec=%s）" % (name, eng.uplink.codec))
        ok("%s：实际编码 %s（codec=%s reason=%s）"
           % (name, expect_codec, eng.uplink.codec, eng.uplink.reason or "-"),
           eng.uplink.codec == expect_codec)
        pcm = tone_pcm(seconds)
        for i in range(0, len(pcm), 640):
            await eng.push_audio(pcm[i:i + 640])
        await asyncio.sleep(0.4)
        up = last_uplink(port)
        if expect_codec == "opus":
            ok("%s：网关按 opus 解（%s）" % (name, up.get("codec")),
               up.get("codec") == "opus")
            ok("%s：包数 = 时长/20ms（%s）" % (name, up.get("packets")),
               up.get("packets") == int(seconds * 50))
            ok("%s：解码时长对得上（%.0f ms）" % (name, float(up.get("decoded_ms") or 0)),
               abs(float(up.get("decoded_ms") or 0) - seconds * 1000) <= 25)
            ok("%s：不是静音（peak=%s）" % (name, up.get("peak")),
               int(up.get("peak") or 0) > 1000)
            ok("%s：没有解码错误（%s）" % (name, up.get("decode_errors")),
               up.get("decode_errors") == 0)
            wire = int(up.get("wire_bytes") or 0)
            ok("%s：带宽降到 PCM 的 1/4 以下（%dB vs %dB）" % (name, wire, len(pcm)),
               wire < len(pcm) // 4)
        else:
            ok("%s：网关按 pcm 收（%s）" % (name, up.get("codec")),
               up.get("codec") == "pcm")
            ok("%s：一个 PCM 帧一个包（wire=%s pkts=%s）"
               % (name, up.get("wire_bytes"), up.get("packets")),
               up.get("packets") == 0 and up.get("wire_bytes") == len(pcm))
        if expect_out:
            await check_downlink(name, eng, up, expect_out)
        elif turn:
            await drain_reply(eng)
    except Exception as e:
        bad("%s：端到端" % name, "%s: %s" % (type(e).__name__, e))
    finally:
        if eng is not None:
            try:
                await eng.close()
            except Exception:
                pass
        for key, val in (("VOICE_CODEC", old), ("VOICE_OUTPUT_CODEC", old_out)):
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


async def drain_reply(eng, timeout=8.0):
    """触发一轮回答，读完下行事件（返回收到的 AudioChunk 列表）。"""
    chunks = []
    await eng.trigger()
    end = time.time() + timeout
    while time.time() < end:
        ev = await eng.recv_event(1.0)
        if ev is None:
            continue
        if isinstance(ev, AudioChunk):
            chunks.append(ev)
        if getattr(ev, "canceled", False) or type(ev).__name__ in (
                "ResponseDone", "ResponseCanceled"):
            break
    return chunks


async def check_downlink(name, eng, up, expect_out):
    ok("%s：下行编码 %s（codec=%s reason=%s）"
       % (name, expect_out, eng.downlink.codec, eng.downlink.reason or "-"),
       eng.downlink.codec == expect_out)
    ok("%s：网关下行回显 %s" % (name, up.get("output_codec")),
       up.get("output_codec") == expect_out)
    chunks = await drain_reply(eng)
    sr = 48000 if expect_out == "opus" else 24000
    ok("%s：下行采样率 %d" % (name, sr),
       bool(chunks) and all(c.sr == sr for c in chunks),
       "chunks=%d srs=%s" % (len(chunks), sorted({c.sr for c in chunks})))
    pcm = b"".join(c.pcm for c in chunks)
    ms = len(pcm) / 2 / (sr / 1000.0)
    ok("%s：下行时长合理（%.0f ms）" % (name, ms), 200 < ms < 8000)
    peak = int(np.abs(np.frombuffer(pcm, dtype=np.int16)).max())
    ok("%s：下行不是静音（peak=%d）" % (name, peak), peak > 500)


async def e2e():
    print("替身网关（端到端）")
    if available():
        await mock_case("默认 opus", {}, "opus", expect_out="opus")
        # 服务端报一次「装不上 libopus」，两个方向一起退回 PCM（共用同一个库）。
        await mock_case("服务端拒绝 opus", {"MOCK_REJECT_OPUS": "1"}, "pcm",
                        expect_out="pcm")
    else:
        # CI（ubuntu 默认没装 libopus）走这条：默认值也要能干净地退回 PCM。
        skip("本机没有 libopus，默认配置按 PCM 跑")
        await mock_case("没装 libopus 自动退回", {}, "pcm", expect_out="pcm")
    # 只回滚一个方向时，另一个方向仍按本机能力走：CI 没装 libopus 就都是 pcm。
    side = "opus" if available() else "pcm"
    await mock_case("配置 pcm", {"VOICE_CODEC": "pcm"}, "pcm", expect_out=side)
    await mock_case("配置下行 pcm", {"VOICE_OUTPUT_CODEC": "pcm"}, side,
                    expect_out="pcm")


async def main():
    print("上行 Opus（/rtc ?codec=opus）")
    print("-" * 56)
    unit_codec()
    await e2e()
    print("-" * 56)
    print("%d 通过，%d 跳过，%d 失败" % (len(OK), len(SKIP), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
