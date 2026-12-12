#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
xknot_rtc 协议的**替身服务**（mock，protocol v6）。

用途：真机连不上时也能把适配器写完、测完；协议变了先改这里。

按 doc/rtc.md（protocol v6）的事件名和字段走，不实现智能：
  ASR   → 返回一段固定转写
  TTS   → 返回一段 24k 正弦
  FULL  → session.configure → session.ready → finish_text
          → response.created → audio_started → 音频 → done
  cancel → 有活动响应回 response.canceled（带 played_ms/truncated_text），
           空闲/重复只回 cancel.ack
  mode  → transcribe 只回 text/finish_text；translate 回一段替身译文（llm.delta）；
          repeat 照读；conversation 走决策核心形态。MOCK_NO_MODES=1 时
          握手不带 capabilities.modes，模拟 0.8 的老 v6 网关。

  python3 -m agentic_rtc.mock_server 8099
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import sys
import time
import uuid

import numpy as np
from aiohttp import WSMsgType, web

from app.config import cfg as _cfg
from agentic_rtc.protocol import (
    EV_AGENT_THINKING, EV_ASSIST_CANCELED, EV_ASSIST_CONTENT, EV_ASSIST_DONE,
    EV_ASSIST_FETCH, EV_ASSIST_FETCH_FAILED, EV_ASSIST_REQUEST, EV_ASSIST_RESULT,
    EV_AUDIO_META, EV_CANCEL,
    EV_CANCEL_ACK, EV_CLOCK_ACK, EV_CLOCK_HELLO, EV_CLOCK_PING, EV_CLOCK_PONG,
    EV_FINISH, EV_FINISH_AUDIO, EV_FINISH_TEXT, EV_INPUT_IGNORED,
    EV_LLM_DELTA, EV_RESPONSE_AUDIO_STARTED, EV_RESPONSE_CANCELED,
    EV_RESPONSE_CREATED, EV_RESPONSE_DONE, EV_SESSION_CONFIG_PATCH,
    EV_SESSION_CONFIG_PATCHED, EV_SESSION_CONFIGURE, EV_SESSION_CREATED,
    EV_SESSION_INJECT, EV_SESSION_INJECTED, EV_SESSION_READY, EV_SPEECH_TEXT, EV_TEXT,
    FEATURE_ASSIST,
    FEATURE_AUDIO_STARTED, FEATURE_CANCEL_ACK, FEATURE_CLOCK, FEATURE_HOLD,
    FEATURE_INPUT_IGNORED, FEATURE_PLAYED_MS_TRUNCATE, FEATURE_SEQ, FEATURE_TURN_ID,
    FINISH_REPLACED, FINISH_SERVICE_ERROR, FINISH_SUCCESS, FEATURE_ASSIST_PULL,
    CODEC_OPUS, CODEC_PCM,
    MODE_CONVERSATION, MODE_REPEAT, MODE_TRANSCRIBE, MODE_TRANSLATE,
)
from agentic_rtc.opus import DECODE_RATE, OpusDecoder, OpusEncoder, OpusError
from agentic_rtc.v6 import config_receipt, make_capabilities

TOKEN = _cfg.mock_api_key   # 只从环境变量来
SR_OUT = 24000

# session.configure 支持字段（见 rtc.md §9.2）
_CFG_FIELDS = {
    "input", "output", "voice_id", "speed", "language", "prompt",
    "send_reasoning", "enable_thinking", "history", "agent",
    "max_tokens", "top_p", "bypass_llm", "speech_text",
    # 编排模式（rtc.md §4.8）：ASR 之后走哪条腿，与 input/output 正交。
    "mode", "target_language", "source_language",
    "translate_style", "bidirectional",
}
# 服务端支持的编排模式；MOCK_NO_MODES=1 时握手不带 capabilities.modes，
# 模拟 0.8 的老 v6 网关（验证端侧会退回 bypass_llm 语义）。
_MODES = (MODE_CONVERSATION, MODE_TRANSCRIBE, MODE_TRANSLATE, MODE_REPEAT)
_NO_MODES = os.environ.get("MOCK_NO_MODES") == "1"
# 模拟服务端级默认值 XKNOT_TOOLS_RTC_BYPASS_LLM=true：客户端不显式关掉，
# 对话流就会被 _effective_mode 静默降成 repeat。
_DEFAULT_BYPASS = os.environ.get("MOCK_BYPASS_LLM") == "1"
# 每条连接开始时的配置；bypass_llm 是「服务端默认值」，客户端要显式覆盖它。
_DEFAULT_CFG = {"input": "audio", "output": "audio",
                "bypass_llm": _DEFAULT_BYPASS, "mode": MODE_CONVERSATION}


def _effective_mode(cfg: dict) -> str:
    """与真网关同一个解析顺序（session.py::_effective_mode）。"""
    mode = str(cfg.get("mode") or MODE_CONVERSATION).strip().lower()
    audio_out = "audio" in str(cfg.get("output") or "audio")
    if mode in _MODES and mode != MODE_CONVERSATION:
        if mode == MODE_REPEAT and not audio_out:
            return MODE_TRANSCRIBE
        return mode
    if cfg.get("bypass_llm"):
        return MODE_REPEAT if audio_out else MODE_TRANSCRIBE
    return MODE_CONVERSATION


def _reply_plan(cfg: dict, text_in: list[str]) -> tuple[str, str, bool, bool]:
    """替身这一轮的 (生效模式, 回答文本, 有文本产出, 有音频产出)。

    transcribe 是纯文本记录：服务端会强制 output=text，不会有音频。
    """
    eff = _effective_mode(cfg)
    out = str(cfg.get("output") or "")
    if eff == MODE_TRANSCRIBE:
        answer = "这是一段替身转写，用来验证 ASR 通道。"
    elif eff == MODE_REPEAT:
        answer = "（TTS 照读）" + "".join(text_in)[:40]
    elif eff == MODE_TRANSLATE:
        target = str(cfg.get("target_language") or "中文")
        answer = "（替身译文→%s）%s" % (target, "".join(text_in)[:24])
    else:
        answer = "这是替身回答，服务端此刻不在线。"
    return eff, answer, "text" in out, "audio" in out and eff != MODE_TRANSCRIBE


_FEATURES = [FEATURE_TURN_ID, FEATURE_SEQ, FEATURE_CANCEL_ACK,
             FEATURE_PLAYED_MS_TRUNCATE, FEATURE_INPUT_IGNORED,
             FEATURE_AUDIO_STARTED, FEATURE_ASSIST, FEATURE_CLOCK, FEATURE_HOLD]

# 测试用：clock.hello / ping / audio.meta / finish_text 切点字段的接收记录。
_CLOCK: dict[str, dict] = {}

# 测试用：每轮先发一次 assist.request，等 assist.result 再继续。
# 走编排层的委托分支（异步、预算、回传），默认关。
ASSIST = os.environ.get("MOCK_ASSIST") == "1"
# 测试用：按 pull 契约回（assist.done / fetch / content）。
PULL = os.environ.get("MOCK_ASSIST_PULL") == "1"
# 摘要之后强制走一次 fetch（验证 fetch 路径本身）。
PULL_FETCH = os.environ.get("MOCK_ASSIST_FETCH") == "1"
# 委托一发出就 fetch（应当拿到 not_ready）。
PULL_EARLY_FETCH = os.environ.get("MOCK_ASSIST_EARLY_FETCH") == "1"
# 委托发出后这么久发 assist.canceled（验证显式取消会停任务并回 done）。
PULL_CANCEL_MS = int(os.environ.get("MOCK_ASSIST_CANCEL_MS") or 0)
if PULL:
    _FEATURES.append(FEATURE_ASSIST_PULL)
# 测试用：模拟 v5 的 reply_mode=none —— 只回 ASR 定稿，然后什么都不发。
NONE = os.environ.get("MOCK_NONE") == "1"
# 测试用：逐句翻译（translate_style=sentence）——聆听轮定稿与译文增量交替到达，
# 用来抓「聆听事件把当前轮 id 顶掉、后续 llm.delta 被当旧轮丢掉」这类错。
SENTENCE_STREAM = os.environ.get("MOCK_TRANSLATE_SENTENCES") == "1"
# 测试用：固定 ASR 定稿文本（语气词/指定问题都靠它，默认用序号占位）。
ASR_TEXT = (os.environ.get("MOCK_ASR_TEXT") or "").strip()
# 测试用：response.created 之后空等这么久再出字/出声，模拟 LLM 慢。
# 用来验证「长回合期间客户端不能主动续期把回答掐掉」。
DELAY_MS = int(os.environ.get("MOCK_REPLY_DELAY_MS") or 0)
# 测试用：正文增量之间的间隔（毫秒）。真实引擎里长句生成可能几十秒不出声，
# 用来验证客户端的看门狗会把「还在出字」当活着的证据。0 = 用默认 20ms。
DELTA_SPREAD_MS = int(os.environ.get("MOCK_DELTA_SPREAD_MS") or 0)
# 测试用：reply 启动后自动打断当前回答（语义 barge-in）——模拟「用户插话、
# 云端决策核心判定打断」，主动下发 response.canceled。0 = 关。
AUTO_CANCEL_MS = int(os.environ.get("MOCK_AUTO_CANCEL_MS") or 0)
# 测试用：protocol v6 §9.7。同一个 conversation_id 第二次连上来就回
# resumed=true，模拟服务端把 config/history 接上。
_CONVS: dict[str, int] = {}
_HANDSHAKES: list[dict] = []
# 测试用：configure 完过这么久，用 finish{code:"replaced"} + 4001 关掉，
# 模拟「另一条连接用同一个 conversation_id 接管」。
REPLACED_AFTER_MS = int(os.environ.get("MOCK_REPLACED_AFTER_MS") or 0)
# 测试用：configure 完过这么久直接断链（模拟网络掉线），验证客户端带着
# 同一个 conversation_id 重连、服务端回 resumed=true。
DROP_AFTER_MS = int(os.environ.get("MOCK_DROP_AFTER_MS") or 0)
# 卡住：音频发到这个毫秒数就不再发，也不发 response.done（连接一直开着）。
# 用来回归「引擎半边卡死」——本地看门狗该在多长时间内收尾。
STALL_AFTER_MS = int(os.environ.get("MOCK_STALL_AFTER_MS") or 0)
# 测试用：首次连接的 session.created 延迟这么久才发（模拟服务器重启期
# 连接被半接受、首帧迟迟不来）。第二次连接起正常秒回，用于验证客户端的
# 建流看门狗会强制重连并恢复。0 = 关。
FIRST_SESSION_DELAY_MS = int(os.environ.get("MOCK_FIRST_SESSION_DELAY_MS") or 0)
# 测试用：模拟「服务端装不上 libopus」——握手前就 finish(service_error)，
# 验证端侧会降级 PCM 重连一次，而不是在 opus 上无限重试。
REJECT_OPUS = os.environ.get("MOCK_REJECT_OPUS") == "1"
# 测试用：每条连接的上行编码账本，测试从 /__uplink 读。
_UPLINK: dict[str, dict] = {}
# 测试用：每条连接收到的 configure / patch 原文，挂在 /__config。
# 端侧发没发 `mode`、有没有多带 prompt，都靠它看（rtc.md §4.8 §9.2）。
_CONFIGS: dict[str, dict] = {}


def _up48(pcm24: bytes) -> bytes:
    """替身用 24k → 48k 最近邻上采样：只让 opus 编码器有活干，不追求音质。"""
    x = np.frombuffer(pcm24, dtype=np.int16)
    return np.repeat(x, 2).tobytes()


async def _send_downlink(ws, pcm24: bytes, enc) -> None:
    """发一块 24k 源 PCM：pcm 会话原样，opus 会话编成 48k/20ms 包。"""
    if enc is None:
        await ws.send_bytes(pcm24)
    else:
        for packet in enc.feed(_up48(pcm24)):
            await ws.send_bytes(packet)
    await asyncio.sleep(0.02)


def pcm_tone(seconds=0.3, freq=440, sr=SR_OUT) -> bytes:
    n = int(sr * seconds)
    t = np.arange(n, dtype=np.float32) / sr
    x = (np.sin(2 * math.pi * freq * t) * 0.25 * 32767).astype(np.int16)
    return x.tobytes()


def _sentences(text: str) -> list[str]:
    """替身用的粗切句：按句末标点切成若干段，用来模拟 speech.text 的逐段回声。"""
    parts = re.split(r"(?<=[。！？!?…])", text or "")
    return [p for p in (s.strip() for s in parts) if p] or ([text] if text else [])


def ok_auth(request) -> bool:
    # 没设 TOKEN = 测试模式，来者不拒。它是替身，不是真门面。
    if not TOKEN:
        return True
    h = request.headers.get("Authorization", "")
    if h == "Bearer " + TOKEN:
        return True
    # 浏览器场景：子协议携带
    for p in request.headers.get("Sec-WebSocket-Protocol", "").split(","):
        if p.strip() == "bearer." + TOKEN:
            return True
    return False


async def _sentence_translate(send, tid: str, target: str) -> None:
    """替身逐句翻译：定稿（聆听轮，无 turn_id）与译文（turn_id）交替下发。"""
    listen = "listen-" + tid
    await send(EV_FINISH_TEXT, text="第一句原文。", request_id=listen)
    await send(EV_RESPONSE_CREATED, status="in_progress",
               turn_id=tid, item_id=tid, request_id=tid)
    await send(EV_LLM_DELTA, text="（译文一→%s）" % target,
               turn_id=tid, item_id=tid, request_id=tid)
    await send(EV_FINISH_TEXT, text="第二句原文。", request_id=listen)
    await send(EV_LLM_DELTA, text="（译文二→%s）" % target,
               turn_id=tid, item_id=tid, request_id=tid)
    await send(EV_RESPONSE_DONE, status="completed", canceled=False,
               content_index=0, audio_end_ms=0, dropped_input_ms=0,
               turn_id=tid, item_id=tid, request_id=tid)


async def rtc(request):
    if not ok_auth(request):
        raise web.HTTPUnauthorized(text="bad token")

    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=64 * 1024 * 1024)
    await ws.prepare(request)

    sid = "mock-" + uuid.uuid4().hex[:8]
    want_codec = (request.query.get("codec") or CODEC_PCM).strip().lower()
    if want_codec == CODEC_OPUS and REJECT_OPUS:
        await ws.send_str(json.dumps({
            "event": EV_FINISH, "code": FINISH_SERVICE_ERROR,
            "message": "libopus is not installed; the Opus uplink is unavailable.",
        }, ensure_ascii=False))
        await ws.close()
        return ws
    want_out = (request.query.get("output_codec") or CODEC_PCM).strip().lower()
    output_codec = CODEC_PCM
    down_enc = None
    if want_out == CODEC_OPUS:
        try:
            down_enc = OpusEncoder(DECODE_RATE)
            output_codec = CODEC_OPUS
        except OpusError:
            down_enc = None
    codec = CODEC_PCM
    decoder = None
    if want_codec == CODEC_OPUS:
        try:
            decoder = OpusDecoder()
            codec = CODEC_OPUS
        except OpusError:
            decoder = None
    uplink = {"codec": codec, "want": want_codec, "output_codec": output_codec,
              "packets": 0, "wire_bytes": 0, "decoded_ms": 0.0, "peak": 0,
              "decode_errors": 0, "sizes": []}
    _UPLINK[sid] = uplink
    conv = (request.query.get("conversation_id") or "").strip()
    resumed = bool(conv) and conv in _CONVS
    if conv:
        _CONVS[conv] = _CONVS.get(conv, 0) + 1
    _HANDSHAKES.append({"conversation_id": conv or sid, "resumed": resumed,
                        "session_id": sid, "at": time.time()})
    cfg = dict(_DEFAULT_CFG)
    replaced_task = None
    audio_bytes = 0
    text_in = []
    seq = 0
    current = None
    pending: dict[str, asyncio.Future] = {}
    turn_no = 0
    dropped_ms = 0
    last_canceled = ""
    cur = {"turn_id": "", "answer": "", "sent_ms": 0}
    clock_info = {"hello": None, "pings": [], "metas": [], "finish_texts": [],
                  "acks": 0, "pongs": 0, "last_seg": None,
                  "order": []}
    _CLOCK[sid] = clock_info
    _CONFIGS[sid] = {"configures": [], "patches": [], "mode": _effective_mode(cfg)}
    t_server0 = time.monotonic()

    async def send(event: str, *, no_seq: bool = False, **fields):
        nonlocal seq
        obj = {"event": event}
        obj.update(fields)
        if not no_seq:
            seq += 1
            obj["seq"] = seq
        await ws.send_str(json.dumps(obj, ensure_ascii=False))
        return obj

    if FIRST_SESSION_DELAY_MS and len(_HANDSHAKES) == 1:
        await asyncio.sleep(FIRST_SESSION_DELAY_MS / 1000.0)

    await send(EV_SESSION_CREATED, session_id=sid, session_request_id=sid,
               request_id=sid, protocol_version=6, configure_required=True,
               capabilities=make_capabilities(
                   codec, output_codec, _FEATURES, modes=() if _NO_MODES else _MODES),
               rejected_features={}, limits={},
               conversation_id=conv or sid, resumed=resumed,
               history_turns=(2 if resumed else 0))
    print(f"[mock] + {sid}", flush=True)

    async def _do_cancel(played, reason="client_cancel", client_event_id=None):
        """取消当前回答并回 response.canceled（语义 barge-in 的落地事件）。"""
        nonlocal dropped_ms, last_canceled
        if current is None or current.done():
            return
        tid = cur["turn_id"]
        sent = cur["sent_ms"]
        current.cancel()
        try:
            await current
        except asyncio.CancelledError:
            pass
        if down_enc is not None:
            # 取消的回答不把尾包带进下一轮（与真网关一致）。
            down_enc.reset()
        end = sent if played is None else min(max(0.0, played), sent)
        source = "server_sent" if played is None else "client_played"
        cut = ""
        if cur["answer"]:
            if played is None:
                # 它可能比实际播放多（客户端还有缓冲）。
                cut = cur["answer"]
            elif end > 0 and sent > 0:
                ratio = max(0.0, min(1.0, end / sent))
                cut = cur["answer"][:max(1, int(len(cur["answer"]) * ratio))]
        await send(EV_RESPONSE_CANCELED, turn_id=tid, item_id=tid,
                   content_index=0, status="cancelled", canceled=True,
                   reason=reason,
                   audio_end_ms=int(end), audio_end_ms_source=source,
                   truncated_text=cut, truncated_chars=len(cut),
                   truncated_approximate=True, cancel_ms=1,
                   client_event_id=client_event_id,
                   dropped_input_ms=int(dropped_ms), request_id=tid)
        last_canceled = tid
        dropped_ms = 0

    async def _auto_cancel():
        await asyncio.sleep(AUTO_CANCEL_MS / 1000.0)
        await _do_cancel(None, "barge_in")

    async def reply(via: str = "audio"):
        """按当前配置产出一轮回答。via: audio=语音提交 / text=键盘提交。"""
        nonlocal turn_no, dropped_ms
        turn_no += 1
        tid = "turn-%d" % turn_no
        cur.update(turn_id=tid, answer="", sent_ms=0)
        dropped_ms = 0
        eff, answer, mode_text_out, mode_audio_out = _reply_plan(cfg, text_in)
        cur["answer"] = answer
        if eff == MODE_TRANSLATE and SENTENCE_STREAM:
            await _sentence_translate(send, tid, str(cfg.get("target_language") or "中文"))
            return

        # 真实引擎先回 ASR 定稿（聆听事件：只有 request_id、无 turn_id，§9.4）。
        if via == "audio" and eff in (MODE_CONVERSATION, MODE_TRANSLATE):
            asr = {"text": ASR_TEXT or "（替身转写 %d）" % turn_no,
                   "request_id": "listen-%d" % turn_no}
            # 服务端把 seg 挂到同一段的 ASR 回包上（clock 协商后）。
            if clock_info["last_seg"] is not None:
                asr["seg"] = clock_info["last_seg"]
            await send(EV_FINISH_TEXT, **asr)
        if NONE and eff == MODE_CONVERSATION:
            # v5：none 决策不发任何事件。客户端必须保持聆听、不能自造回合。
            return

        await send(EV_RESPONSE_CREATED, status="in_progress",
                   turn_id=tid, item_id=tid, request_id=tid)

        if eff == MODE_CONVERSATION and cfg.get("enable_thinking"):
            await send(EV_AGENT_THINKING, phase="deep",
                       turn_id=tid, item_id=tid, request_id=tid)

        if DELAY_MS > 0:
            await asyncio.sleep(DELAY_MS / 1000.0)

        # 委托分支：真实引擎在 response 进行中发 assist.request。
        # 这里必须放在 response.created 之后 —— 编排层要靠它认这一轮。
        async def _collect_assist(cid: str, slot: dict) -> str:
            if PULL and PULL_CANCEL_MS:
                await asyncio.sleep(PULL_CANCEL_MS / 1000.0)
                await send(EV_ASSIST_CANCELED, id=cid, reason="user_canceled",
                           turn_id=tid, request_id=tid)
                try:
                    m = await asyncio.wait_for(slot["canceled"], 3.0)
                    print("MOCK_CANCELED", m.get("status"), flush=True)
                except Exception:
                    print("MOCK_CANCELED", "timeout", flush=True)
                return "已取消"
            try:
                done = await asyncio.wait_for(slot["done"], 12.0)
            except Exception:
                return "（委托没回来）"
            if not PULL:
                return str(done)[:60]
            status = done.get("status") if isinstance(done, dict) else ""
            summary = (done.get("summary") or "") if isinstance(done, dict) else ""
            print("MOCK_DONE", status, len(summary), flush=True)
            if status != "ok":
                return "%s:%s" % (status, summary)
            if PULL_FETCH or not summary:
                fid = "f-" + uuid.uuid4().hex[:6]
                await send(EV_ASSIST_FETCH, id=cid, fetch_id=fid,
                           max_bytes=8192, offset=0, turn_id=tid)
                try:
                    content = await asyncio.wait_for(slot["content"], 5.0)
                except Exception:
                    try:
                        why = await asyncio.wait_for(slot["failed"], 1.0)
                    except Exception:
                        why = "timeout"
                    return "fetch失败:%s" % why
                print("MOCK_CONTENT", len(content), flush=True)
                return content
            print("MOCK_SUMMARY_ONLY", len(summary), flush=True)
            return summary

        if ASSIST and eff == MODE_CONVERSATION:
            cid = "call-" + uuid.uuid4().hex[:8]
            loop = asyncio.get_running_loop()
            slot = {"done": loop.create_future(), "content": loop.create_future(),
                    "failed": loop.create_future(), "canceled": loop.create_future()}
            pending[cid] = slot
            await send(EV_ASSIST_REQUEST, id=cid, task="替身委托：查一下天气",
                       deadline_ms=15000,
                       result_mode=("pull" if PULL else "inline"),
                       turn_id=tid, request_id=tid)
            if PULL and PULL_EARLY_FETCH:
                await send(EV_ASSIST_FETCH, id=cid, fetch_id="f-early",
                           max_bytes=4096, offset=0, turn_id=tid)
                try:
                    why = await asyncio.wait_for(slot["failed"], 3.0)
                except Exception:
                    why = "timeout"
                print("MOCK_EARLY_FETCH", why, flush=True)
            got = await _collect_assist(cid, slot)
            pending.pop(cid, None)
            answer = answer + "｜委托：" + str(got)[:80]
            cur["answer"] = answer
        if eff in (MODE_CONVERSATION, MODE_TRANSLATE):
            for piece in [answer[:6], answer[6:12], answer[12:]]:
                await send(EV_LLM_DELTA, text=piece,
                           turn_id=tid, item_id=tid, request_id=tid)
                await asyncio.sleep(DELTA_SPREAD_MS / 1000.0
                                    if DELTA_SPREAD_MS else 0.02)

        # ASR-only：text/finish_text 才是本轮产出（回答不走这两个事件）。
        if eff == MODE_TRANSCRIBE and mode_text_out:
            await send(EV_TEXT, text=answer[:8], request_id="listen-%d" % turn_no)
            await send(EV_FINISH_TEXT, text=answer, request_id="listen-%d" % turn_no)

        if mode_audio_out:
            await send(EV_RESPONSE_AUDIO_STARTED, content_index=0,
                       turn_id=tid, item_id=tid, request_id=tid)
            if cfg.get("speech_text"):
                # speech_text=true：逐段回声该段将要朗读的确切文本（先于其音频）。
                segs = _sentences(answer)
                total_dur = max(0.3, min(6.0, len(answer) * 0.06))
                for seg_i, seg in enumerate(segs):
                    await send(EV_SPEECH_TEXT, segment_id=seg_i, text=seg,
                               turn_id=tid, item_id=tid, request_id=tid)
                    seg_dur = total_dur * len(seg) / max(1, len(answer))
                    tone = pcm_tone(max(0.05, seg_dur))
                    step = 960 * 2         # 40ms/片，24k
                    for i in range(0, len(tone), step):
                        chunk = tone[i:i + step]
                        if current is not None and current.cancelled():
                            return
                        if STALL_AFTER_MS and cur["sent_ms"] >= STALL_AFTER_MS:
                            while current is None or not current.cancelled():
                                await asyncio.sleep(0.1)
                            return
                        await _send_downlink(ws, chunk, down_enc)
                        cur["sent_ms"] += (len(chunk) / 2) / SR_OUT * 1000.0
            else:
                dur = max(0.3, min(6.0, len(answer) * 0.06))
                tone = pcm_tone(dur)
                step = 960 * 2             # 40ms/片，24k
                for i in range(0, len(tone), step):
                    chunk = tone[i:i + step]
                    if current is not None and current.cancelled():
                        return
                    if STALL_AFTER_MS and cur["sent_ms"] >= STALL_AFTER_MS:
                        while current is None or not current.cancelled():
                            await asyncio.sleep(0.1)
                        return
                    await _send_downlink(ws, chunk, down_enc)
                    cur["sent_ms"] += (len(chunk) / 2) / SR_OUT * 1000.0
            if down_enc is not None:
                for packet in down_enc.flush():
                    await ws.send_bytes(packet)

        await send(EV_RESPONSE_DONE, status="completed", canceled=False,
                   content_index=0, audio_end_ms=int(cur["sent_ms"]),
                   dropped_input_ms=int(dropped_ms),
                   turn_id=tid, item_id=tid, request_id=tid)

    async for msg in ws:
        if msg.type == WSMsgType.BINARY:
            audio_bytes += len(msg.data)
            uplink["wire_bytes"] += len(msg.data)
            clock_info["order"].append(["binary", len(msg.data)])
            ms = (len(msg.data) / 2) / 16000 * 1000.0
            if codec == CODEC_OPUS:
                uplink["packets"] += 1
                if len(uplink["sizes"]) < 4000:
                    uplink["sizes"].append(len(msg.data))
                try:
                    pcm = decoder.decode(msg.data)
                except OpusError as exc:
                    uplink["decode_errors"] += 1
                    if uplink["decode_errors"] <= 3:
                        print(f"[mock] opus decode failed sid={sid}: {exc}", flush=True)
                    continue
                ms = (len(pcm) / 2) / float(DECODE_RATE) * 1000.0
                uplink["decoded_ms"] += ms
                if pcm:
                    samples = np.frombuffer(pcm, dtype=np.int16)
                    uplink["peak"] = max(uplink["peak"], int(np.abs(samples).max()))
            if current is not None and not current.done():
                # 半双工：回答期间的音频被丢弃，显式计数
                dropped_ms += ms
            continue
        if msg.type != WSMsgType.TEXT:
            break
        try:
            m = json.loads(msg.data)
        except json.JSONDecodeError:
            continue

        ev = m.get("event", "")
        if ev == EV_SESSION_CONFIGURE:
            for k in _CFG_FIELDS:
                if k in m:
                    cfg[k] = m[k]
            applied = {k: cfg[k] for k in _CFG_FIELDS if k in m}
            _CONFIGS[sid]["configures"].append(dict(m))
            _CONFIGS[sid]["mode"] = _effective_mode(cfg)
            await send(EV_SESSION_READY, ready=True, applied=applied,
                       effective_at="now", **config_receipt(m, _CFG_FIELDS),
                       request_id="cfg-%d" % (seq + 1))
            if DROP_AFTER_MS > 0 and replaced_task is None:
                async def _drop():
                    await asyncio.sleep(DROP_AFTER_MS / 1000.0)
                    try:
                        await ws.close()
                    except Exception:
                        pass
                replaced_task = asyncio.create_task(_drop())
            if REPLACED_AFTER_MS > 0 and replaced_task is None:
                async def _takeover():
                    await asyncio.sleep(REPLACED_AFTER_MS / 1000.0)
                    try:
                        await send(EV_FINISH, no_seq=True, code=FINISH_REPLACED,
                                   message="Conversation resumed by a newer connection.",
                                   request_id=sid)
                        await ws.close(code=4001, message=b"replaced")
                    except Exception:
                        pass
                replaced_task = asyncio.create_task(_takeover())
        elif ev == EV_SESSION_CONFIG_PATCH:
            for k in _CFG_FIELDS:
                if k in m:
                    cfg[k] = m[k]
            applied = {k: cfg[k] for k in _CFG_FIELDS if k in m}
            _CONFIGS[sid]["patches"].append(dict(m))
            _CONFIGS[sid]["mode"] = _effective_mode(cfg)
            await send(EV_SESSION_CONFIG_PATCHED, applied=applied,
                       effective_at="next_turn", **config_receipt(m, _CFG_FIELDS),
                       request_id="cfg-%d" % (seq + 1))
        elif ev == EV_CLOCK_HELLO:
            clock_info["hello"] = {k: m.get(k) for k in
                                   ("clock_id", "origin_epoch_ms",
                                    "origin_mono_ms", "client_mono_ms")}
            clock_info["acks"] += 1
            await send(EV_CLOCK_ACK, clock_id=m.get("clock_id"),
                       client_mono_ms=m.get("client_mono_ms"),
                       server_mono_ms=int((time.monotonic() - t_server0) * 1000),
                       server_origin_epoch_ms=int(t_server0 * 1000),
                       boot_id="mock")
        elif ev == EV_CLOCK_PING:
            clock_info["pings"].append({"id": m.get("id"),
                                        "client_mono_ms": m.get("client_mono_ms")})
            clock_info["pongs"] += 1
            await send(EV_CLOCK_PONG, id=m.get("id"),
                       client_mono_ms=m.get("client_mono_ms"),
                       server_mono_ms=int((time.monotonic() - t_server0) * 1000),
                       server_origin_epoch_ms=int(t_server0 * 1000))
        elif ev == EV_AUDIO_META:
            meta = {k: m.get(k) for k in
                    ("phase", "seg", "t0_ms", "t1_ms", "frames",
                     "played_ms", "src")}
            clock_info["metas"].append(meta)
            clock_info["order"].append(["meta", meta.get("phase"),
                                        meta.get("seg")])
            if meta.get("phase") == "start":
                clock_info["last_seg"] = meta.get("seg")
        elif ev == EV_ASSIST_RESULT:
            slot = pending.get(m.get("id") or "")
            if slot is not None and not slot["done"].done():
                slot["done"].set_result(m.get("content") or "")
        elif ev == EV_ASSIST_DONE:
            slot = pending.get(m.get("id") or "")
            if slot is not None:
                if (m.get("status") or "") == "canceled":
                    if not slot["canceled"].done():
                        slot["canceled"].set_result(m)
                elif not slot["done"].done():
                    slot["done"].set_result(m)
        elif ev == EV_ASSIST_CONTENT:
            slot = pending.get(m.get("id") or "")
            if slot is not None and not slot["content"].done():
                slot["content"].set_result(m.get("content") or "")
        elif ev == EV_ASSIST_FETCH_FAILED:
            slot = pending.get(m.get("id") or "")
            if slot is not None and not slot["failed"].done():
                slot["failed"].set_result(m.get("reason") or "?")
        elif ev == EV_TEXT:
            # input=text / both 才收键盘；默认 audio 时按协议静默忽略。
            if cfg.get("input") not in ("text", "both"):
                continue
            text_in.append(m.get("text", ""))
        elif ev in (EV_FINISH_TEXT, EV_FINISH_AUDIO, EV_SESSION_INJECT):
            # 键盘提交（finish_text）和语音提交（finish_audio）是两条并行入口，
            # 各自按 input 模式开关；一次提交只触发一次决策。
            if ev == EV_FINISH_AUDIO:
                clock_info["order"].append(["finish_audio"])
            if ev == EV_FINISH_TEXT and cfg.get("input") not in ("text", "both"):
                continue
            if ev == EV_FINISH_TEXT:
                clock_info["finish_texts"].append(
                    {k: m.get(k) for k in ("client_time_ms", "played_ms")})
            if ev == EV_FINISH_AUDIO and cfg.get("input") not in ("audio", "both"):
                continue
            if ev == EV_SESSION_INJECT and m.get("client_event_id"):
                await send(EV_SESSION_INJECTED, accepted=True,
                           client_event_id=m.get("client_event_id"), request_id=sid)
            if current is not None and not current.done():
                # 回答期间：按 §4.6 回 input.ignored，不排队到下一轮。
                if ev == EV_FINISH_AUDIO:
                    await send(EV_INPUT_IGNORED, reason="response_in_progress",
                               dropped_ms=int(dropped_ms),
                               turn_id=cur["turn_id"], request_id=cur["turn_id"])
                else:
                    await send(EV_INPUT_IGNORED, reason="response_in_progress",
                               dropped_text_chars=len(m.get("text") or ""),
                               turn_id=cur["turn_id"], request_id=cur["turn_id"])
                continue
            via = "text" if ev == EV_FINISH_TEXT else "audio"
            current = asyncio.create_task(reply(via=via))
            if AUTO_CANCEL_MS > 0:
                asyncio.create_task(_auto_cancel())
        elif ev == EV_CANCEL:
            played = m.get("played_ms")
            try:
                played = None if played is None else float(played)
            except (TypeError, ValueError):
                played = None
            if current is not None and not current.done():
                await _do_cancel(
                    played,
                    str(m.get("reason") or "client_cancel"),
                    m.get("client_event_id"),
                )
            else:
                await send(EV_CANCEL_ACK, active=False,
                           state="canceled" if last_canceled else "idle",
                           turn_id=None, already_canceled=bool(last_canceled),
                           cancel_ms=1, client_event_id=m.get("client_event_id"),
                           request_id="ack-%d" % (seq + 1))
        elif ev == EV_FINISH:
            # sid 是 "mock-xxxx" 字符串，不能按 %d 格式化 —— 否则客户端一
            # 主动收会话（刷新/续期/收场都会发 finish），替身就抛异常掉线。
            await send(EV_FINISH, no_seq=True, code=FINISH_SUCCESS, message="bye",
                       request_id="finish-%s" % sid)
            break

    if current is not None and not current.done():
        current.cancel()
    for codec_obj in (decoder, down_enc):
        if codec_obj is not None:
            codec_obj.close()
    print(f"[mock] - {sid}  audio_in={audio_bytes}B codec={codec} "
          f"pkts={uplink['packets']}  text_in={''.join(text_in)[:20]!r}", flush=True)
    return ws


async def healthz(request):
    return web.json_response({"status": "ok", "service": "xknot-rtc-mock",
                              "protocol_version": 6})


async def handshakes(request):
    """测试用：看每次连接的 conversation_id / resumed（§9.7）。"""
    return web.json_response({"handshakes": _HANDSHAKES,
                              "conversations": _CONVS})


async def clock_dump(request):
    """测试用：看客户端有没有按 features=clock 发 hello/ping/audio.meta。"""
    return web.json_response({"sessions": _CLOCK})


async def config_dump(request):
    """测试用：端侧发来的 configure / patch 原文与该连接的生效模式。"""
    return web.json_response({"sessions": _CONFIGS})


async def uplink_dump(request):
    """测试用：上行编码账本（codec / 包数 / 解码时长 / 峰值 / 每包字节数）。"""
    return web.json_response({"sessions": _UPLINK})


def make_app():
    app = web.Application()
    app.router.add_get("/healthz", healthz)
    app.router.add_get("/__handshakes", handshakes)
    app.router.add_get("/__clock", clock_dump)
    app.router.add_get("/__uplink", uplink_dump)
    app.router.add_get("/__config", config_dump)
    app.router.add_get("/v1/tools/rtc", rtc)
    return app


async def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    runner = web.AppRunner(make_app(), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    print(f"替身服务 http://127.0.0.1:{port}   ws://127.0.0.1:{port}/v1/tools/rtc", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
