# -*- coding: utf-8 -*-
"""
WS 通道：浏览器上行帧/文本 + 下行音频（TTS/流式/say）。
打断收敛到云端语义判定，端侧不上行 interrupt。

leader 选举、上行前处理、下行播放都在这里。
依赖方向：turn → (audio, brain, show)。
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
import time

import numpy as np
from aiohttp import WSMsgType, web

from app.audio.dsp import NoiseGate, frame_dbfs, resample
from app.config import cfg
from app.turn.core import (
    ACT, ENGINE, KIND_ALERT, KIND_SESSION, KIND_STREAM, SHOW, SR_OUT,
    VOICE, VR_MIC_RE,
    _SafeLock, _broadcast, _mic_event, current_phase, log, tts_lock,
)
from app.turn.hub import HUB
from app.turn.rtc import rtc_loop, translate_loop
from app.turn.session import Session
from show import recorder
from app.audio.mic import FRAME_BYTES
from agentic_rtc.ports import AudioChunk, Mode, TurnRequest
from app.audio.vad import resolve_backend


async def stream_engine_tts(ws, text):
    """按端口取音频并**边收边发**。

    等整段合成完再发，首包延迟会等于总时长。
    返回 (是否已经发出过音频, 错误文本)；只发过一部分也不回退，免得重复播放。
    """
    if ENGINE is None or not ENGINE.caps.supports("tts"):
        return False, ""
    # 中台身份：旁路 TTS 也算一条 lane，别再裸连（云端每次连接新建会话）。
    try:
        cid = HUB.conversation_id("say")
        if cid and hasattr(ENGINE, "conversation_id"):
            ENGINE.conversation_id = cid
    except Exception:
        pass
    sent = 0
    try:
        await ENGINE.open()
        async for ev in ENGINE.turn(TurnRequest(mode=Mode.TTS, text=text, sr=SR_OUT)):
            if isinstance(ev, AudioChunk):
                a = np.frombuffer(ev.pcm, dtype=np.int16)
                if ev.sr != SR_OUT:
                    a = resample(a, SR_OUT, ev.sr)
                await ws.send_bytes(a.tobytes())
                sent += len(ev.pcm)
        return sent > 0, ""
    except Exception as e:
        return sent > 0, str(e)


async def preview_voice(text: str, voice: str = "") -> bytes:
    """试听：单独开一条短会话合成，别碰她正在用的那条。"""
    import io
    import wave
    from agentic_rtc.adapters.xknot_rtc import XknotRTC
    uri = getattr(ENGINE, "uri", "") if ENGINE is not None else ""
    tok = getattr(ENGINE, "token", "") if ENGINE is not None else ""
    if not uri:
        from app.config import cfg as _cfg
        uri, tok = _cfg.uri, _cfg.token
    if not uri or not tok:
        raise RuntimeError("没有引擎凭据")
    eng = HUB.spawn("preview", lambda: XknotRTC(uri, tok, voice=voice or None))
    pcm = bytearray()
    try:
        await eng.open()
        async for ev in eng.turn(TurnRequest(mode=Mode.TTS, text=text, sr=SR_OUT,
                                                voice=voice or None)):
            if isinstance(ev, AudioChunk):
                a = np.frombuffer(ev.pcm, dtype=np.int16)
                if ev.sr != SR_OUT:
                    a = resample(a, SR_OUT, ev.sr)
                pcm += a.tobytes()
    finally:
        await HUB.release("preview", eng)
    if not pcm:
        raise RuntimeError("没有合成出音频")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR_OUT)
        w.writeframes(bytes(pcm))
    return buf.getvalue()


def render_say(text):
    """系统 say → 48k mono int16。无云端引擎时的本地 TTS 兜底。"""
    with tempfile.TemporaryDirectory() as d:
        aiff = os.path.join(d, "a.aiff")
        cmd = ["say", "-o", aiff]
        if VOICE:
            cmd += ["-v", VOICE]
        cmd.append(text)
        subprocess.run(cmd, check=True, capture_output=True)
        out = subprocess.run(
            ["ffmpeg", "-v", "quiet", "-i", aiff,
             "-f", "s16le", "-ac", "1", "-ar", str(SR_OUT), "-"],
            capture_output=True, check=True,
        )
        return np.frombuffer(out.stdout, dtype=np.int16).copy()


async def stream_pcm(ws, pcm16, chunk_ms=50):
    step = SR_OUT * chunk_ms // 1000
    for i in range(0, len(pcm16), step):
        await ws.send_bytes(pcm16[i:i + step].tobytes())


async def ws_handler(request):
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=4 * 1024 * 1024)
    await ws.prepare(request)
    REC = recorder.get("audio", "agentic-rtc")
    sess = Session()
    ACT["cid"] = ACT.get("cid", 0) + 1
    sess.cid = ACT["cid"]
    # 同一标签页重连会带同一个 cid：服务端据此把 leader 直接接过去，
    # 而不是把它当第二个标签页回 role:false（那会让客户端把自己静音）。
    sess.client_id = (request.query.get("cid") or "").strip()
    # 后端只解析一次：门控 VAD 和端点 VAD 必须用同一个**实际**后端，
    # 否则一个 silero 一个 energy，判决会打架，/__health 也说不清谁在跑。
    sess.vad_requested = cfg.vad_backend
    sess.vad_actual = await asyncio.to_thread(resolve_backend, cfg.vad_backend)
    if cfg.vad_backend == "silero" and sess.vad_actual != "silero":
        log("silero 不可用，VAD 降级为 energy（模型/onnxruntime 缺失）",
            kind=KIND_ALERT, warn=True)
    if cfg.audio_enhance != "off":
        try:
            from app.audio.enhance import EnhanceConfig, VoiceChain
            sess.enhancer = await asyncio.to_thread(
                VoiceChain, EnhanceConfig(), backend=sess.vad_actual)
            log("上行前处理：AGC + 谱减 + 门控（VAD=%s，延迟 +20ms）",
                sess.vad_actual, kind=KIND_STREAM)
        except Exception as e:
            sess.enhancer = None
            log("上行前处理建不起来，改直通：%s", e, kind=KIND_ALERT, warn=True)
    # 静音门：默认 -42 dBFS，带 3dB 回滞 + 100ms 拖尾；设到 -120 关闭。
    # 它只负责「别把底噪送进引擎」，谱域门控负责「压掉稳态噪声」，两者分开记账。
    sess.noise_gate = NoiseGate(cfg.noise_gate_db) if cfg.noise_gate_db > -120.0 else None
    if sess.noise_gate is not None:
        log("上行静音门：< %.0f dBFS 填零（回滞 3dB / 拖尾 100ms）",
            cfg.noise_gate_db, kind=KIND_STREAM)
    log("client connected from %s", request.remote, kind=KIND_STREAM)

    async def emit(obj):
        # 引擎事件广播给所有舞台页（leader 与跟随页），并进 SSE。
        # 音频二进制不在这里，仍只发给 leader。
        await _broadcast(obj)

    # ws / sess / emit 只指向 leader：打断、静音、手动自述都该打到跑引擎的那一页。
    # 跟随页同步事件与画面（经 _broadcast），但 leader 指针不能换。
    ACT["last"] = time.monotonic()
    ACT.setdefault("clients", {})[ws] = (sess, emit)

    # 多标签只允许一个客户端跑引擎会话。
    # 否则每个页面各开一条，开两个窗口就会有两张嘴同时说话。
    async def _rtc_supervisor(ws=ws, sess=sess, emit=emit, REC=REC):
        """常开流守护：断了重连；换场次/收场就掐掉旧流。"""
        n = 0
        task = None
        try:
            while True:
                # 准备/收场：不建流，等开播
                released = False
                while (current_phase() not in ("live", "pause")
                       and ACT.get("leader") is ws):
                    # 离开直播阶段就把会话还回去，别让云端留一条没人用的
                    # 僵尸会话，换场次再建一条越攒越多。
                    if not released:
                        eng = SHOW.get("eng")
                        if eng is not None and getattr(eng, "stream_ready",
                                                       lambda: False)():
                            try:
                                await HUB.release("talk", eng)
                                if SHOW.get("eng") is eng:
                                    SHOW["eng"] = None
                                log("已离开直播阶段，会话归还", kind=KIND_SESSION)
                            except Exception:
                                pass
                        released = True
                    await asyncio.sleep(1.0)
                if ACT.get("leader") is not ws:
                    return
                started = time.monotonic()
                log("建流：第 %d 次尝试", n + 1, kind=KIND_STREAM)
                task = asyncio.create_task(rtc_loop(ws, sess, emit, REC))
                # 建流过没有：rtc_q 在 rtc_loop 的 finally 里会被清 None，
                # 不记这个布尔，会话到点关闭那一下会被误报成「建流超时」。
                ready_once = getattr(sess, "rtc_q", None) is not None
                warned_slow = False
                while not task.done():
                    try:
                        await asyncio.wait_for(asyncio.shield(task), 1.0)
                    except asyncio.TimeoutError:
                        pass
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        # rtc_loop 在等待窗口内就崩了（握手超时/403/网关拒绝）：
                        # wait_for(shield(task)) 会把 task 的异常重新抛出来，
                        # 这里若不接住，它会逃逸出 supervisor 把整个重连循环
                        # 炸掉，之后只能靠手动刷新页面才能恢复。跳出，交给
                        # 下面的 await task 统一收尸 + 记账 + 退避重连。
                        break
                    if ACT.get("leader") is not ws:
                        task.cancel()
                        break
                    if current_phase() not in ("live", "pause"):
                        task.cancel()
                        break
                    # 建流看门狗：流迟迟建不起来（rtc_q 仍是 None）且超过时限，
                    # 说明 rtc_loop 卡在拨号/握手，不是正常慢 —— 强制 cancel
                    # 再重试。否则 supervisor 会永远卡在这个等待循环里，音频
                    # 通道就此永久冻结（服务器重启期最容易踩到）。
                    if getattr(sess, "rtc_q", None) is not None:
                        ready_once = True
                    elif (not warned_slow
                          and time.monotonic() - started > 15):
                        # 握手卡住时日志里一片空白，台上却已经没声了。
                        warned_slow = True
                        log("建流已等 %.0fs 仍未就绪（可能卡在 WSS 握手）",
                            time.monotonic() - started,
                            kind=KIND_ALERT, warn=True)
                    if (not ready_once and getattr(sess, "rtc_q", None) is None
                            and time.monotonic() - started > cfg.rtc_setup_deadline):
                        log("建流超时（%.0fs 未建起），强制重连",
                            time.monotonic() - started, kind=KIND_ALERT, warn=True)
                        task.cancel()
                        break
                    try:
                        from show.recorder import current_session
                        sid = current_session()["id"]
                    except Exception:
                        sid = None
                    if sid and SHOW.get("sid") and sid != SHOW.get("sid"):
                        task.cancel()
                        break
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                except Exception as e:
                    if getattr(e, "finish_code", "") == "replaced":
                        sess.rtc_stop = True
                    else:
                        log("常开流异常退出：%s", e, kind=KIND_ALERT, warn=True)
                task = None
                if ACT.get("leader") is not ws:
                    return
                if getattr(sess, "rtc_stop", False):
                    # /rtc v6 §9.7：同一个 conversation_id 只允许一条活连接。
                    # 本页被另一条连接接管了，再重连会互相顶，永远在抢。
                    log("本页停止重连：会话已被另一条连接接管", kind=KIND_SESSION,
                        warn=True)
                    return
                # 换阶段（收场/回准备）不是掉线：会话在上面那个等待循环里
                # 归还，这里别按重连记账、也别告警。
                if current_phase() not in ("live", "pause"):
                    continue
                # 退避只在「抖动」时才有意义。连接活过 30s 就说明链路健康，
                # 退出是主动续期或平台例行到期 —— 计数器归位，0.6s 快重连，
                # 且不打告警（rtc_loop 已用 INFO 记了原因）。
                # 只有 30s 内就断（真抖动）才计数 + 告警 + 退避。
                lived = time.monotonic() - started
                if lived >= 30:
                    n = 1
                else:
                    n += 1
                ACT["rtc_reconnects"] = n
                delay = 0.6 if n <= 2 else min(10.0, 0.6 * (2 ** min(n - 2, 5)))
                # protocol v2 finish.retry_after_ms：服务端知道该等多久。
                hint = ACT.pop("rtc_retry_after_ms", 0) or 0
                if hint:
                    delay = max(delay, min(30.0, float(hint) / 1000.0))
                if lived < 30 and (n <= 2 or n % 10 == 0):
                    log("常开流重连（第 %d 次，%.1fs 后，%s）", n, delay,
                        time.strftime("%H:%M:%S"), kind=KIND_STREAM, warn=True)
                await asyncio.sleep(delay)
        finally:
            if task is not None and not task.done():
                task.cancel()

    async def _tr_supervisor(ws=ws, sess=sess, emit=emit, REC=REC):
        """翻译会话的守护：它自己会等模式；这里只兜崩溃。"""
        while True:
            try:
                await translate_loop(ws, sess, emit, REC)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log("翻译会话异常：%s", e, kind=KIND_ALERT, warn=True)
            if ACT.get("leader") is not ws:
                return
            await asyncio.sleep(0.5)

    async def become_leader(force: bool = False):
        """把引擎接过来。刷新时新旧连接会短暂重叠，所以这个动作可能发生在
        连接之后（旧 leader 断开、这一页的下一个音频帧）。

        只有舞台页（?role=stage）能接管；控制台、脚本、检查连接都不抢 leader，
        否则它们一断，直播页的常开流就被带停。

        force=True 只给「同一页面重连」用：旧连接可能还没被服务端回收，
        但同一个 cid 的舞台页必须能把 leader 接过去。
        """
        if request.query.get("role") != "stage":
            log("非舞台连接，不接管 leader", kind=KIND_STREAM)
            return False
        if ACT.get("leader") is not None and not force:
            return False
        old = ACT.get("loop_task")
        old_leader = ACT.get("leader")
        if old is not None and not old.done():
            old.cancel()
            log("旧的常开流已停（换页）", kind=KIND_STREAM)
        ACT["leader"] = ws
        ACT["leader_cid"] = sess.client_id
        ACT.update({"ws": ws, "sess": sess, "emit": emit})
        ACT["loop_task"] = asyncio.create_task(_rtc_supervisor())
        ACT["tr_task"] = asyncio.create_task(_tr_supervisor())
        log("这一页接管引擎（leader）", kind=KIND_STREAM)
        if old_leader is not None and old_leader is not ws:
            # 同一 cid 强制接管时，旧页还在线但已经不再是 leader：必须通知它
            # 静音，否则它会继续拿着麦克风（客户端 role:false 处理会关麦）。
            try:
                await old_leader.send_str(json.dumps({"type": "role", "leader": False}))
            except Exception as e:
                log("通知旧 leader 失败：%s", e, kind=KIND_STREAM, warn=True)
        try:
            await ws.send_str(json.dumps({"type": "role", "leader": True}))
        except Exception:
            pass
        return True

    if ACT.get("leader") is None:
        await become_leader()
    elif sess.client_id and ACT.get("leader") is not ws \
            and ACT.get("leader_cid") == sess.client_id:
        # 同一页面的旧连接还没被服务端回收（刷新/断线重连的竞态）：
        # 直接把 leader 接过来。否则新连接收到 role:false 会把自己静音，
        # 表现就是「麦开着，但没有声音」。
        log("同一页面重连，接管 leader（cid=%s）", sess.client_id, kind=KIND_STREAM)
        await become_leader(force=True)
    else:
        log("已有一页在跑，这一页只同步事件、不开麦", kind=KIND_STREAM)
        # 告诉它别开麦：这不只是省带宽，macOS 上两个标签页同抢输入时，
        # 后拿到的那一路常常只收到静音，会把诊断搅乱。
        try:
            await ws.send_str(json.dumps({"type": "role", "leader": False}))
        except Exception:
            pass

    # 模式缓存：每帧都读 state 会打满磁盘，0.5 秒一次足够
    _mode_cache = {"t": 0.0, "mode": "talk"}

    def _mode_now():
        now = time.monotonic()
        if now - _mode_cache["t"] > 0.5:
            from app.turn.core import _studio
            mode = _studio()
            if mode != _mode_cache["mode"]:
                # 切对话/聆听：上一模式攒的预卷音频不能灌进新 lane。
                sess.rtc_pre = []
                sess.tr_pre = []
            _mode_cache["mode"] = mode
            _mode_cache["t"] = now
        return _mode_cache["mode"]

    # 阶段缓存：每个二进制帧都读 state.json 同样会打满磁盘。
    # 100ms 足够跟手，开播瞬间最多丢 5 帧（客户端此时也刚开麦）。
    _phase_cache = {"t": 0.0, "phase": "prep"}

    def _phase_now():
        now = time.monotonic()
        if now - _phase_cache["t"] > 0.1:
            _phase_cache["phase"] = current_phase()
            _phase_cache["t"] = now
        return _phase_cache["phase"]

    # AGC 开关缓存：控制台切「自动增益」→ state.agc 落盘，这里 0.5 秒内跟上。
    _agc_cache = {"t": 0.0, "on": True}

    def _agc_now():
        now = time.monotonic()
        if now - _agc_cache["t"] > 0.5:
            from app import state as _st
            _agc_cache["on"] = bool(_st.read().get("agc", True))
            _agc_cache["t"] = now
        return _agc_cache["on"]

    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                # 准备阶段：它没有耳朵 —— 不是「听见但不说」，是根本不收。
                _ph = _phase_now()
                if _ph == "prep":
                    continue
                # 暂停阶段同理：遮罩只是给人看的，麦克风还开着就白暂停了。
                if _ph == "pause":
                    continue
                # 上一页刚断开：这一帧就把引擎接过来。
                # **必须在「非 leader 丢弃」之前**，否则新页面永远接不了班。
                if ACT.get("leader") is None:
                    await become_leader()
                # 非 leader 页面的音频直接丢：两个标签页同时开麦时，macOS 上
                # 后拿到设备的那一路常常只收到静音，一路安静一路有声会互相
                # 淹没诊断（/__health 全 0，quality 日志却在报 50% 零帧）。
                if ACT.get("leader") is not ws:
                    if not getattr(sess, "_extra_warned", False):
                        sess._extra_warned = True
                        log("连接 %d 不是 leader，忽略它的上行音频（这一页只同步画面）",
                            getattr(sess, "cid", 0), kind=KIND_STREAM)
                    continue
                # 上行的唯一入口：拆帧头、体检、留证。返回的 PCM 原样透传，
                # 下游（引擎/队列）不用感知帧头；拆不开的帧记账后原样送。
                pcm = sess.mic.push(msg.data)
                for ev in sess.mic.take_events():
                    _mic_event(sess, ev)
                # 这一帧在场上落在第几毫秒：优先客户端采集时刻（帧头 v2），
                # 没有就用收到的时刻。之后它跟着音频一起进队列，VAD 段落
                # 的起止就有绝对时间了（show/clock.py）。
                try:
                    from show import clock as _clock
                    t_ms = _clock.audio_ms(sess.mic.last_cap_ms, sess)
                except Exception:
                    t_ms = 0
                if pcm is None:
                    continue
                raw_db = frame_dbfs(pcm) if pcm else None
                raw_zero = bool(pcm) and not any(pcm)
                # 上行前处理（谱减+门控，默认开；AUDIO_ENHANCE=off 只关这一层，
                # 下面的静音门仍会跑）。只在「正好一帧 640 字节」时过链：
                # 链固定延迟一帧、按整帧吐字节，长度对不上就是对不齐，
                # 那种情况宁可不处理也不能让下游收到错位的音频。
                if sess.enhancer is not None and len(pcm) == FRAME_BYTES:
                    try:
                        # AGC 开关跟 state 走（0.5s 内生效），变了就同步给链。
                        _agc_on = _agc_now()
                        if _agc_on != sess.enhancer.agc_on:
                            sess.enhancer.set_agc(_agc_on)
                        pcm = sess.enhancer.process(pcm)
                    except Exception as e:
                        log("上行前处理失败，改直通：%s", e, kind=KIND_ALERT, warn=True)
                        sess.enhancer = None
                # 静音门之前的信号：这是「谱减+AGC 之后、填零之前」的干净人声。
                # 端点 VAD 必须看这份 —— 静音门填零只该影响「送引擎」，不该污染
                # 「这个人说没说完」的判断，否则弱人声被门掉后端点 VAD 会误判断句。
                pre_gate = pcm
                # 静音门控：低于阈值的帧填零再送引擎。没人说话时麦克风收进来的
                # 是 -45~-54 dBFS 底噪，服务端 VAD 会把它判成"语音"→断句→ASR 脑补
                # 乱码（幽灵）。填零（而非丢帧）保住了本地 VAD 的静音检测和协议时序。
                # 它和上面的谱域门控是两层：谱域压稳态噪声（连续增益），这里只做
                # 帧级静音判决（带 3dB 回滞 + 100ms 拖尾，避免门槛抖动切碎尾音）。
                gated = False
                if sess.noise_gate is not None and pcm:
                    pcm, gated = sess.noise_gate.process(pcm)
                    if gated:
                        sess.up_gated_noise += 1
                    else:
                        # 有效声音（≥ 门控阈值，或在拖尾窗口内）：刷新「最后有人声」
                        # 时刻。主动续期拿它判断「是不是安静期」，有人声绝不重连。
                        sess.last_voice = time.monotonic()
                # 逐帧标注：哪一帧是本地填的静音，哪一帧是客户端静音/真音频。
                out_db = frame_dbfs(pcm) if pcm else None
                out_zero = bool(pcm) and not any(pcm)
                # 客户端本来就是零的，优先标 client_zero（不是我们填的）；
                # 只有客户端非零、被静音门填零，才标 gate_zero（我们填的）。
                kind = ("client_zero" if raw_zero else
                        "gate_zero" if gated else
                        "enhancer_zero" if out_zero else "audio")
                # 聆听：只进专职会话；对话：进主会话
                _m = _mode_now()
                if _m == "listen":
                    if getattr(sess, "tr_q", None) is not None:
                        try:
                            sess.push_tap.add(pcm, "tr_" + kind, raw_db, out_db,
                                              seq=getattr(sess.mic, "last_seq", None))
                            sess.tr_q.put_nowait((pcm, pre_gate, t_ms))
                            sess.up_queued = getattr(sess, "up_queued", 0) + 1
                        except asyncio.QueueFull:
                            sess.up_drops += 1     # 静默丢帧：一定要记账
                        continue
                    if not hasattr(sess, "tr_pre"):
                        sess.tr_pre = []
                    sess.tr_pre.append((pcm, pre_gate, t_ms))
                    if len(sess.tr_pre) > 90:
                        sess.tr_pre.pop(0)
                    continue
                if getattr(sess, "rtc_q", None) is not None:
                    try:
                        sess.push_tap.add(pcm, kind, raw_db, out_db,
                                          seq=getattr(sess.mic, "last_seq", None))
                        sess.rtc_q.put_nowait((pcm, pre_gate, t_ms))
                        sess.up_queued = getattr(sess, "up_queued", 0) + 1
                    except asyncio.QueueFull:
                        sess.up_drops += 1
                    continue
                if ENGINE is not None and ENGINE.caps.supports("full"):
                    # 常开流还没建好（刚连上 / 正在重连）。这期间的话不能扔——
                    # 先攒 5 秒，流一通就补推上去。上限放宽到 250 帧（5s），
                    # 配合主动续期：即使重连稍有延迟，说话的开头也绝不丢。
                    # 不走无热词、无委托、不过滤语气词的断句路径。
                    if not hasattr(sess, "rtc_pre"):
                        sess.rtc_pre = []
                    sess.rtc_pre.append((pcm, pre_gate, t_ms))
                    if len(sess.rtc_pre) > 250:       # 250 * 20ms ≈ 5 秒
                        sess.rtc_pre.pop(0)
                    continue

            elif msg.type == WSMsgType.TEXT:
                try:
                    cmd = json.loads(msg.data)
                except Exception:
                    continue
                t = cmd.get("type")

                if t == "config":
                    # 客户端握手：说清它会不会带帧头。老客户端不说，就一直按裸 PCM。
                    # 顺带告诉它要不要发帧级探针（AUDIO_DEBUG 才要）。
                    try:
                        ver = int(cmd.get("mic") or 0)
                    except (TypeError, ValueError):
                        ver = 0
                    if ver >= 1:
                        sess.mic.enable_framed(ver)
                    dev = str(cmd.get("device") or "").strip()
                    if dev:
                        sess.mic_device = dev
                        if VR_MIC_RE.search(dev):
                            log("麦克风是虚拟设备（%s）—— 没被喂数据时整段静音，"
                                "请换成内置或外接麦克风", dev, kind=KIND_ALERT, warn=True)
                        else:
                            log("麦克风设备：%s", dev, kind=KIND_STREAM)
                    # 浏览器实际授予的 AEC/NS/AGC。归因「谁动了这条音频」时，
                    # 这三面旗子和服务端的 enhance.stats 必须一起看。
                    caps = {k: cmd.get(k) for k in ("aec", "ns", "agc")}
                    if any(isinstance(v, bool) for v in caps.values()):
                        sess.client_caps = {k: (v if isinstance(v, bool) else None)
                                            for k, v in caps.items()}

                        def _on(v):
                            return "?" if v is None else ("开" if v else "关")

                        log("浏览器音频处理：AEC=%s NS=%s AGC=%s（NS 在服务端 VAD 之前）",
                            _on(caps["aec"]), _on(caps["ns"]), _on(caps["agc"]),
                            kind=KIND_STREAM)
                    # 逐连接回执：帧头版本是这一条连接握手的结果，不能广播。
                    await ws.send_str(json.dumps(
                        {"type": "config_ack", "mic": ver,
                         "micProbe": cfg.audio_debug}))
                    log("客户端握手：帧头 v%s，探针 %s", ver,
                        "开" if cfg.audio_debug else "关", kind=KIND_STREAM)
                    continue

                if t == "mic_gain":
                    # 探针客户端可能上报浏览器侧增益；生产客户端不做 AGC，
                    # 服务端增益看 enhance.stats 的 agc_db。
                    try:
                        sess.mic_gain_db = round(float(cmd.get("db")), 1)
                    except (TypeError, ValueError):
                        pass
                    continue

                if t == "mic_devices":
                    # 页面握完权限后报一份「本机能选哪些输入」。服务端枚举不了
                    # 麦克风，导演台的下拉只能靠这条消息喂。
                    devs = cmd.get("devices") or []
                    sess.mic_devices = [str(d).strip()[:120] for d in devs
                                        if str(d).strip()][:20]
                    cur = str(cmd.get("current") or "").strip()
                    if cur:
                        sess.mic_device = cur
                    continue

                if t == "levels":
                    # 客户端电平链路观测：raw=采集（48k，已过浏览器 AEC/NS）、
                    # up=降采样后的 16k、spk=下行播放。三者都不含服务端 AGC 的
                    # 增益；「AGC 前/后」的对照在 enhance.stats（agc_db / out_dbfs_now）。
                    # 都是 dBFS（客户端已 clamp 到 [-60,0]，静音为 null）。
                    def _db(v):
                        try:
                            if v is None:
                                return None
                            return round(float(v), 1)
                        except (TypeError, ValueError):
                            return None
                    sess.client_raw_dbfs = _db(cmd.get("raw"))
                    sess.client_up_dbfs = _db(cmd.get("up"))
                    sess.spk_dbfs = _db(cmd.get("spk"))
                    continue

                if t == "mic_stat":
                    # 客户端自报的发送侧统计。和 sess.mic.stats 一比，
                    # 就能分清「零」是发送端产生的还是链路产生的。
                    got = {"posts": cmd.get("posts"), "zero": cmd.get("zero"),
                           "rawZero": cmd.get("rawZero"), "rawRms": cmd.get("rawRms"),
                           "preRms": cmd.get("preRms"), "upRms": cmd.get("upRms"),
                           "gainDb": cmd.get("gainDb"), "seq": cmd.get("seq")}
                    if cfg.audio_debug:
                        log("mic_stat %s | 服务端 %s", got, sess.mic.stats, kind=KIND_STREAM)
                        try:
                            from app.turn.core import _QUALITY_LOG
                            with open(_QUALITY_LOG, "a", encoding="utf-8") as f:
                                f.write(json.dumps({"kind": "client_stat", **got,
                                                    "srv": sess.mic.stats},
                                                   ensure_ascii=False) + "\n")
                        except Exception:
                            pass
                    continue

                if t == "user_text":
                    text = (cmd.get("text") or "").strip()
                    if not text:
                        continue
                    # 打字一律落准备记录；准备阶段交给导演，直播阶段进主会话。
                    REC.emit("user.said", text=text, via="text")
                    try:
                        from show import prep as _pp
                        _pp.append("王哥", text, "text")
                    except Exception as e:
                        log("准备记录写入失败：%s", e, kind=KIND_ALERT, warn=True)
                    from app.turn.core import _emit_asr, _typed_attr
                    await _emit_asr(emit, text, True, _typed_attr())
                    if current_phase() == "prep":
                        log("准备阶段打字：交给导演", kind=KIND_STREAM)
                        from app.director.orchestrate import dispatch
                        dispatch()
                    else:
                        # 直播阶段文字输入 = 主会话的一种输入形式：
                        # 空闲直接进；回答/ASR 中由 rtc_loop 先 cancel 再切
                        # input=text，走文本轮，结束后切回 audio。
                        target = ACT.get("sess") or sess
                        q = getattr(target, "text_q", None)
                        # 引擎已配置、但常开流还在握手/重连时也要排队，不能丢给导演。
                        if q is not None and ENGINE is not None \
                                and ENGINE.caps.supports("full"):
                            q.put_nowait(text)
                            ready = getattr(target, "rtc_q", None) is not None
                            await emit({"type": "directive", "name": "note",
                                        "state": "on",
                                        "label": "已发给半拍" if ready
                                                 else "已排队，连上后发给半拍"})
                            log("直播阶段文字输入：进主会话%s",
                                "" if ready else "（引擎连接中，已排队）",
                                kind=KIND_STREAM)
                        else:
                            # 引擎不支持/未就绪：字已落准备记录，不另起导演任务
                            # （导演在直播中不被自动触发）。
                            await emit({"type": "directive", "name": "note",
                                        "state": "on", "label": "引擎未就绪，已记下"})
                            log("直播阶段文字输入：引擎未就绪，仅记入准备记录",
                                kind=KIND_STREAM, warn=True)

                elif t == "play":
                    # 客户端上报真实播放状态，比服务端估的准；只在状态翻转时打日志
                    # last_play：主动续期用它判断「页面还在放音」——播放期间
                    # 没有引擎事件，但重连一样会把尾巴掐掉。
                    ACT["last_play"] = time.monotonic()
                    if cmd.get("state") == "start":
                        if not sess.speaking:
                            log("play start（开始出声）", kind=KIND_STREAM)
                        sess.play_start(max(0, int(cmd.get("ms") or 0)))
                    else:
                        if sess.speaking:
                            log("play end（结束出声）", kind=KIND_STREAM)
                        sess.play_end()

                elif t == "player":
                    ACT["player"] = {
                        "ctx": cmd.get("ctx"),          # running / suspended / none
                        "playing": bool(cmd.get("playing")),
                        "got": cmd.get("bytes") or 0,
                        "played": cmd.get("played") or 0,
                    }
                    if cmd.get("ctx") == "suspended":
                        log("页面播放器被浏览器挂起（没有手势）→ 没有声音", kind=KIND_ALERT, warn=True)

                elif t == "speak":
                    text = (cmd.get("text") or "").strip()
                    if not text:
                        continue
                    await emit({"type": "say", "text": text,
                                "engine": ENGINE.name if ENGINE else "say"})
                    REC.emit("ai.say", text=text, engine=ENGINE.name if ENGINE else "say")
                    streamed, err = False, ""
                    # 直播中绝不另开第二条引擎会话（同一 token 只允许一条）：
                    # 手动“说一句”退回本地 say，音色不同，但不踢断直播。
                    live = getattr(sess, "rtc_q", None) is not None
                    if live:
                        log("直播中手动台词：不另开引擎会话，回退本地 say",
                            kind=KIND_STREAM, warn=True)
                    try:
                        sess.play_start(1500)       # 先兜住开头，客户端会报真实时长
                        if not live:
                            # 两个标签同时说会把引擎连接打断，串行化
                            async with _SafeLock(tts_lock(), "TTS"):
                                streamed, err = await stream_engine_tts(ws, text)
                    except TimeoutError:
                        sess.play_end()
                        await emit({"type": "log", "level": "err",
                                    "msg": "引擎 TTS 正忙，跳过本次手动台词"})
                        continue
                    except Exception as e:
                        err = str(e)
                    if err:
                        await emit({"type": "log", "level": "err",
                                    "msg": ("引擎 TTS 中途失败：%s" % err) if streamed
                                    else ("引擎 TTS 失败，回退本地：%s" % err)})
                    if not streamed:
                        try:
                            loop = asyncio.get_running_loop()
                            pcm = await loop.run_in_executor(None, render_say, text)
                        except Exception as e:
                            await emit({"type": "log", "level": "err", "msg": "TTS 失败：%s" % e})
                            sess.play_end()
                            continue
                        sess.play_start(int(len(pcm) * 1000 / SR_OUT))
                        await stream_pcm(ws, pcm)
                    log("say %r via %s", text[:16], "engine" if streamed else "say", kind=KIND_SESSION)

    except Exception as e:
        log("ws error: %s", e, kind=KIND_ALERT, warn=True)
    finally:
        log("client disconnected", kind=KIND_STREAM)
        ACT.get("clients", {}).pop(ws, None)
        if ACT.get("leader") is ws:
            ACT["leader"] = None
            t = ACT.get("loop_task")
            if t is not None and not t.done():
                t.cancel()          # 页面没了，常开流必须跟着停
            ACT["loop_task"] = None
            tt = ACT.get("tr_task")
            if tt is not None and not tt.done():
                tt.cancel()
            ACT["tr_task"] = None
            ACT["leader_cid"] = ""
            log("leader 页已断开（常开流已停）", kind=KIND_STREAM)
        if ACT.get("ws") is ws:
            ACT.update({"ws": None, "sess": None, "emit": None})
    return ws
