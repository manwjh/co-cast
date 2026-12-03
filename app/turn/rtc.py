# -*- coding: utf-8 -*-
"""
轮次编排：常开流 / 翻译会话 / 递话 / 阶段切换 / 空闲守望。

从 audio_server.py 抽出。依赖方向：turn → (director[惰性], voice, brain)。
director 通过函数内延迟 import 调用，避免 turn↔director 环。
"""

from __future__ import annotations

import asyncio
import json
import time

import numpy as np

from app.audio.dsp import resample
from app.config import cfg
from app.turn.core import (
    ACT, ENGINE, IDLE_KICK, KIND_ALERT, KIND_CUE, KIND_DIRECTOR, KIND_HEARD,
    KIND_SESSION, KIND_STREAM, KIND_TOOL, MAX_KICKS, SR_OUT,
    _HANDOFF, _MEM, _SHOW, _SafeLock,
    _attribution_now, _broadcast, _emit_asr, _floor, _hold, _memory, _mic_dump,
    _record_said, _studio, _translate_langs, _translate_on, _translate_prompt,
    _warn_dir_mismatch, build_prompt, current_phase, is_echo, is_filler,
    is_listen_mode, is_muted, is_watching, log, tts_lock,
)
from app.turn.engine import get_show_engine
from voice.ports import (AsrFinal, AsrPartial, AudioChunk, AudioStarted, Mode,
                         ResponseCanceled, ResponseDone, TextDelta, TurnRequest)
from voice.vad import VadConfig, build_detector

# 引擎 WS 下发事件分三类，聆听/翻译循环（bypass_llm）只处理第一类：
#   1. 处理：text / finish_text / llm.delta / response.done / response.canceled / done
#   2. 已知但忽略——不是「不支持」，是协议帧或 FULL 专属帧，此循环收不到也用不上：
#      response.created / session.created = Realtime 回合/会话开场帧，无业务内容
#      agent.thinking / response.tool_call = 仅 FULL（带 LLM）模式出现
#   3. 其它 = 没见过的新事件，走兜底日志报警，当协议升级的唯一线索。
_KNOWN_IGNORED_EVENTS = frozenset({
    "response.created", "session.created",
    "agent.thinking", "response.tool_call",
    # protocol v2 控制帧：已在 rtc_loop 显式处理，这里只为聆听循环免报警
    "response.audio_started", "cancel.ack", "input.ignored",
})


async def _pump(ws, req, emit, sess, R, tag, engine=None):
    """跑一轮，把文字和音频推给客户端，并把双方原话落到记录里。

    注意：这里每跑一次就是**一条新的引擎会话**。
    所以常开流在跑的时候绝不能进来——同一个 token 只允许一条，
    新的一开，服务端就把正在跑的那条 1000 断开。
    """
    if getattr(sess, "rtc_q", None) is not None:
        log("%s 跳过：常开流在跑，不另开会话", tag, kind=KIND_SESSION)
        return "", ""
    ENGINE_ = engine or ENGINE
    log("%s 开了一条临时会话", tag, kind=KIND_SESSION)
    said, answer, skip = "", [], False
    sess.engine = ENGINE_
    log("%s 开始，引擎已登记", tag, kind=KIND_SESSION)
    await ENGINE_.open()
    sess.play_start(600)
    async for ev in ENGINE_.turn(req):
        if isinstance(ev, AsrPartial):
            await _emit_asr(emit, ev.text, False, _attribution_now())
        elif isinstance(ev, AsrFinal):
            said = ev.text
            if is_filler(said):
                # 只是"嗯"了一声：整轮不说话（兜底路径是 FULL 模式，
                # 音频已经发出去了，只能在这里把回答吞掉）
                log("语气词，忽略（兜底）：%r", said, kind=KIND_HEARD)
                skip = True
                continue
            _attr = _attribution_now()
            _record_said(said, R, _attr)
            await _emit_asr(emit, ev.text, True, _attr)
        elif isinstance(ev, TextDelta):
            if skip:
                continue
            answer.append(ev.text)
            await emit({"type": "ai_text", "text": ev.text})
        elif isinstance(ev, AudioStarted):
            continue
        elif isinstance(ev, AudioChunk):
            if skip:
                continue
            a = np.frombuffer(ev.pcm, dtype=np.int16)
            if ev.sr != SR_OUT:
                a = resample(a, SR_OUT, ev.sr)
            async with sess.send_lock:
                await ws.send_bytes(a.tobytes())
        elif isinstance(ev, ResponseDone):
            break
        elif isinstance(ev, ResponseCanceled):
            await emit({"type": "ai_done", "canceled": True})
            return said, "".join(answer)
    if answer:
        R.emit("ai.said", text="".join(answer), heard=said)
    log("%s %r → %d 字", tag, "".join(answer)[:14], len("".join(answer)), kind=KIND_CUE)
    sess.engine = None
    await emit({"type": "ai_done"})

    # 它说完了 —— 如果王哥不接，稍后递一句。
    # 但不给"递话/自述/回执"自己安排递话，否则会自我接话停不下来。
    if tag not in ("递话", "自述", "回执"):
        ACT["last_ai_done"] = time.monotonic()
        _schedule_handoff(ws, sess, emit)
    return said, "".join(answer)


async def handle_delegate(task: str) -> str:
    """RTC 决策的暗线：先交给主 agent（导演），答不了再回本地兜底。

    联网查实时信息由导演（DSH）原生完成 —— 它自带 DeepSeek 网页搜索/抓取
    工具，director_answer 的任务提示里已要求「实时类问题先用搜索工具查证」。
    这里不再自己外挂 HTTP 检索，避免和 DSH 的能力重复。
    """
    # ① 主 agent（导演）
    try:
        from show import director
        ctx = ""
        try:
            from show import prep as _pp
            from show.distill import render
            ctx = render(_pp.read())
        except Exception:
            pass
        a = await director.answer(task, ctx)
        if (a or "").strip():
            log("导演代答：%s", a[:40].replace("\n", " "), kind=KIND_DIRECTOR)
            return a.strip()
    except Exception as e:
        log("导演代答失败（回退本地）：%s", e, kind=KIND_DIRECTOR, warn=True)

    # ② 本地兜底（材料/笔记/记忆/时间/画面）
    from app.brain.local import handle
    sess = ACT.get("sess")
    v = getattr(sess, "vision", None) if sess else None
    try:
        mem = _memory()
    except Exception:
        mem = ""
    return handle(task, vision=v, memory=mem)


async def yield_floor() -> bool:
    """人拿话权时，按「说完了」才扣扳机。"""
    sess = ACT.get("sess")
    if sess is None or getattr(sess, "speaking", False):
        return False
    eng = getattr(sess, "engine", None)
    if eng is None:
        return False
    try:
        await eng.trigger()
        log("说完了：扣扳机", kind=KIND_SESSION)
        return True
    except Exception as e:
        log("说完了失败：%s", e, kind=KIND_ALERT, warn=True)
        return False


async def set_phase(ph: str) -> bool:
    """切阶段。直接写状态文件，不绕 HTTP。"""
    try:
        from app import state as _st
        cur = _st.read()
        scene = {"prep": "intro", "pause": None, "end": "outro"}.get(ph)
        if ph == "live":
            # 从暂停回来时保持当前版面（观看 / 经典 / 黑场）；
            # 只有从准备页开播才默认回经典。
            now = (cur.get("scene") or "").strip()
            scene = "dual" if now in ("", "intro", "blank", "outro") else now
        kw = {"phase": ph, "scene": (scene or cur.get("scene"))}
        if ph == "live":
            if not cur.get("live_at"):
                kw["live_at"] = time.time()
        _st.update(**kw)
        if ph == "live":
            ACT["live_since"] = time.monotonic()
            _SHOW["ts"] = 0.0        # 开播前刚提炼过，强制重读
        return True
    except Exception as e:
        log("切阶段失败：%s", e, kind=KIND_ALERT, warn=True)
        return False


def _recent_block(limit: int = 10) -> str:
    """把这一场最近几轮对白拼成一段，重连/刷新后补进 prompt。

    为什么需要：刷新页面时我们和服务端的那条会话会重建，
    上下文就没了。与其求服务端保活，不如自己把刚才说过的话带过去。
    """
    try:
        from show.recorder import current_session, SESSIONS
        p = SESSIONS / current_session()["id"] / "audio.jsonl"
        rows = []
        for line in p.read_text("utf-8", errors="replace").splitlines()[-80:]:
            try:
                d = json.loads(line)
            except Exception:
                continue
            t = d.get("type")
            if t == "user.filler":
                continue          # 语气词不补，否则模型会以为"只接到一串嗯"
            if t == "user.said":
                rows.append("王哥：" + (d.get("text") or "")[:120])
            elif t == "ai.said":
                rows.append("你：" + (d.get("text") or "")[:120])
            elif t == "ai.interrupted":
                rows.append("你（没说完，被王哥打断）：" + (d.get("text") or "")[:100])
            elif t == "interrupt":
                rows.append("—— 王哥在这儿打断过你 ——")
        rows = rows[-limit:]
        if len(rows) < 2:
            return ""
        return ("【刚才说过的话】（页面刷新/重连后补给你，别当没听见，"
                "也别重复自我介绍）\n" + "\n".join(rows))
    except Exception:
        return ""


async def rtc_loop(ws, sess, emit, R):
    """
    常开流。

      我：持续推流，本地 VAD（若开）判「说完」提前 flush 扣 finish_audio
      它：收 finish_audio 做最终转写，发 finish_text
      它：由 finish_text 决定答不答，回答
    """
    if ENGINE is None or not ENGINE.caps.supports("full"):
        return

    if ACT.get("leader") is not None and ACT.get("leader") is not ws:
        return          # 已经不是台上那页了，别抢

    # 准备阶段没有耳朵 —— 连流都不该开。
    # 准备期占着会话没有意义（同一 token 只允许一条），直播开始再建。
    while current_phase() not in ("live", "pause"):
        await asyncio.sleep(1.0)
        if ACT.get("leader") is not None and ACT.get("leader") is not ws:
            return

    # 会话按场次常驻；leader 选举保证同时只有一个人在 recv 它。
    try:
        eng = await get_show_engine()
    except Exception as e:
        log("rtc_loop 建引擎失败：%s", e, kind=KIND_ALERT, error=True)
        return

    # 流还活着就**不要再发 session.config**：那会把服务端那条会话的上下文清掉。
    # 页面刷新时引擎会话本来是常驻的，重发一次就变成"失忆"。
    if getattr(eng, "stream_ready", lambda: False)():
        log("复用现有流（不重发配置，保留上下文）", kind=KIND_SESSION)
    else:
        base = build_prompt(sess, ENGINE.prompt or "")
        recent = _recent_block()
        if recent:
            base = base + "\n\n【本场对话 · 最近几轮（重连补回）】\n" + recent
            log("重连补上刚才的对话（%d 字）", len(recent), kind=KIND_SESSION)
        await eng.open_stream(prompt=base)
    q: asyncio.Queue = asyncio.Queue(maxsize=200)
    sess.rtc_q = q
    ACT["rtc_ready_at"] = time.monotonic()
    # 重连即重新计时：从「现在」起算空闲窗口，别让上次的 last_voice
    # 残留，否则一重连又立刻满足「空闲 > 50s」→ 死循环重连。
    sess.last_voice = time.monotonic()
    # 流（重）建了，就没有"她正在说话"这回事 —— 重新开门。
    # 否则引擎在她说话时断线，speaking 卡 True，主播的麦就永远进不去。
    # turn_state 也必须归位：上一轮 service_error 可能把 responding 留在这里。
    sess.speaking = False
    sess.cut = False
    sess.end_turn()
    # 建流期间攒下的那几帧，先补进去 —— 否则"刚连上说的第一句"永远丢
    pre = list(getattr(sess, "rtc_pre", []) or [])
    sess.rtc_pre = []
    # 刚开播的头两秒不补推：那时候的帧是"按开播之前"的杂音/呼吸，
    # 推进去她会先冒一声"嗯"。重连时补推才是有意义的。
    if time.monotonic() - ACT.get("live_since", 0) < 2.0:
        if pre:
            log("开播头两秒，丢弃 %d 帧（不是有效发言）", len(pre), kind=KIND_SESSION)
        pre = []
    for b in pre:
        try:
            q.put_nowait(b)
        except asyncio.QueueFull:
            break
    if pre:
        log("补推了建流前的 %d 帧", len(pre), kind=KIND_SESSION)
    sess.engine = eng

    # 音频实时透传；VAD 只判「说完」做提前 flush，答不答由云端 finish_text 定。
    # VAD_BACKEND=off 时不 build（也不尝试 silero 下载），vad=None 即关断。
    vad_backend = cfg.vad_backend
    _vc = VadConfig()
    _vc.min_silence_ms = cfg.vad_silence_ms
    # 用连接建立时解析好的实际后端（sess.vad_actual）：不要再让这里单独
    # 试一次 silero，否则会出现「门控 silero、端点 energy」的错位。
    _vb = getattr(sess, "vad_actual", None) or vad_backend
    vad = build_detector(_vc, backend=_vb) if vad_backend != "off" else None
    if vad is not None:
        sess.vad_hop_ms = vad.hop_ms

    answering = False
    _ans = []                 # 这一轮她说的话，落记录用
    _turn_t0 = 0.0            # 扣扳机时刻（量延迟用）
    _turn_first_audio = 0.0
    _interrupted = False      # 这一轮有没有被主播打断
    _mute_cut = False         # 本轮是否已因"只听不说"掐掉

    TURN_TIMEOUT = 20.0       # 扣了扳机一直没出声
    TURN_STALL = 12.0         # 出声后音频停太久
    # 主动续期：平台对空闲会话 ~60s 踢线（close 1000）。抢在它前面，
    # 空闲满 50s 且无人声就自己重连——把断线时机控制在安静时，
    # 用户一开口流一定是新鲜的，平台踢线永远赶不上。
    IDLE_REFRESH_S = 50.0
    _turn_seq = 0
    _turn_id = 0
    _turn_tasks = set()
    _audio_finished_at = 0.0
    _finish_sent = False
    # 直播文字输入：抢占中的 cancel、文本轮、旧 ASR 屏蔽窗口。
    _text_turn = False
    _text_pending = None
    _text_cancel_at = 0.0
    _ignore_asr_until = 0.0

    async def _watch_turn(tid):
        """这一轮卡住就强制收尾：不让 answering 把后面的轮次全吞掉。"""
        nonlocal answering, _turn_t0, _turn_first_audio, _turn_id, _text_turn
        while True:
            await asyncio.sleep(2.0)
            if not answering or _turn_id != tid:
                return
            now = time.monotonic()
            if _turn_first_audio == 0:
                if now - _turn_t0 <= TURN_TIMEOUT:
                    continue
                why = "没有出声"
            else:
                last = ACT.get("last_audio", _turn_first_audio)
                if now - last <= TURN_STALL:
                    continue
                why = "音频停了 %.1fs" % (now - last)
            log("这一轮卡住（%s），重开：%0.1fs", why, now - _turn_t0, kind=KIND_ALERT, warn=True)
            answering = False
            _turn_id = 0
            _turn_t0 = _turn_first_audio = 0.0
            _ans.clear()
            sess.cut = True
            played = sess.played_ms()
            sess.end_turn()
            try:
                await eng.cancel(played_ms=played, reason="client_cancel")
            except Exception:
                pass
            try:
                sess.play_end(force=True)
            except Exception:
                pass
            if _text_turn:
                _text_turn = False
                try:
                    await eng._send({"event": "session.config",
                                     "input": "audio", "output": "audio+text"})
                except Exception:
                    pass
            await emit({"type": "ai_done", "timeout": True})
            return

    async def begin_turn(said: str = "") -> bool:
        """一轮的唯一入口：本地 VAD 与云端 finish_text 都走这里。

        状态机保证只有第一个到达的调用能扣扳机；后到的看到
        answering/sess.busy() 就返回 False。这样不存在第二条 trigger。
        """
        nonlocal answering, _turn_first_audio, _turn_seq, _turn_id, _turn_t0
        if answering or sess.busy() or sess.gated():
            return False
        if is_muted(sess) or is_watching():
            return False
        if _floor() == "human" or _hold():
            return False
        answering = True
        sess.begin_turn()
        if said:
            ACT["last_trigger_text"] = said
            ACT["last_trigger_at"] = time.monotonic()
        _turn_first_audio = 0.0
        _turn_seq += 1
        _turn_id = _turn_seq
        _turn_t0 = time.monotonic()
        _wt = asyncio.create_task(_watch_turn(_turn_id))
        _turn_tasks.add(_wt)
        _wt.add_done_callback(_turn_tasks.discard)
        await emit({"type": "turn", "state": "start"})
        return True

    def _abort_turn_for_text():
        """ASR 在途/没有 response 的轮次：取消 ack 后直接作废，进入文本轮。"""
        nonlocal answering, _turn_id, _turn_t0, _turn_first_audio
        answering = False
        _turn_id = 0
        _turn_t0 = _turn_first_audio = 0.0
        _ans.clear()
        sess.end_turn()

    async def _release_waiting(reason: str) -> bool:
        """等待中的回合没有回答（语气词/空转写）：不要占着麦克风等 20s。"""
        nonlocal answering, _turn_id, _turn_t0, _turn_first_audio
        if not answering or sess.turn_state != "waiting":
            return False
        answering = False
        _turn_id = 0
        _turn_t0 = _turn_first_audio = 0.0
        _ans.clear()
        sess.end_turn()
        sess.cut = False
        log("等待中的回合作废（%s），重开麦克风", reason, kind=KIND_STREAM)
        await emit({"type": "ai_done", "empty": True})
        return True

    async def _start_text(text: str) -> bool:
        """文字轮：input=text + text + finish_text，复用同一套回合状态。"""
        nonlocal _text_turn, _text_pending, _ignore_asr_until, answering
        _text_pending = None
        sess.cut = False
        if not await begin_turn(text):
            log("文字输入未进主会话（当前阶段/策略不可打断）", kind=KIND_STREAM, warn=True)
            await emit({"type": "directive", "name": "note",
                        "state": "off", "label": "文字未送达"})
            return False
        _text_turn = True
        _ignore_asr_until = time.monotonic() + 2.0
        try:
            await eng._send({"event": "session.config",
                             "input": "text", "output": "audio+text"})
            await eng._send({"event": "text", "text": text})
            await eng._send({"event": "finish_text"})
        except Exception as e:
            log("文字输入发送失败：%s", e, kind=KIND_ALERT, warn=True)
            answering = False
            _text_turn = False
            sess.end_turn()
            return False
        log("文字输入 → 主会话：%r", text[:30], kind=KIND_HEARD)
        return True

    async def _barge_text(text: str) -> None:
        """文字抢占：空闲直接进；回答/ASR 中先 cancel，等终止再进。"""
        nonlocal _text_pending, _text_cancel_at, _ignore_asr_until
        if _text_pending:
            # 已经有一次文字在等取消：新的覆盖旧的，只保留最后一次输入。
            _text_pending = text
            return
        if not (answering or sess.busy() or sess.gated()):
            await _start_text(text)
            return
        _text_pending = text
        _text_cancel_at = time.monotonic()
        _ignore_asr_until = _text_cancel_at + 3.0
        sess.cut = True
        played = sess.played_ms()
        try:
            await eng.cancel(played_ms=played, reason="text_barge")
            log("文字抢占：已请求取消当前轮（played=%sms）", played, kind=KIND_STREAM)
        except Exception as e:
            log("文字抢占 cancel 失败：%s，直接进文本轮", e, kind=KIND_ALERT, warn=True)
            _abort_turn_for_text()
            await _start_text(text)

    async def pump():
        _push = vad is None
        _pre = []
        while True:
            data = await q.get()
            events = list(vad.feed(data)) if vad is not None else []
            started = "speech_started" in events
            stopped = "speech_stopped" in events
            if vad is None:
                _push = True
            else:
                _pre.append(data)
                if len(_pre) > 50:
                    _pre.pop(0)
                if started:
                    _push = True
                    _finish_sent = False
            if started:
                if answering or sess.speaking:
                    sess.cut = True
                    sess.play_end(force=True)
                    await emit({"type": "stop_play"})
                else:
                    sess.cut = False
            if _push:
                frames = list(_pre) if started else [data]
                if started:
                    _pre.clear()
                for frame in frames:
                    try:
                        await eng.push_audio(frame)
                        sess.up_pushed += 1
                        sess.up_last_push = time.monotonic()
                    except Exception:
                        return
            if stopped:
                _push = False
                _audio_finished_at = time.monotonic()
                try:
                    await eng.trigger()
                    _finish_sent = True
                except Exception:
                    pass

    pump_task = asyncio.create_task(pump())
    _last_idle_check = 0.0
    try:
        while True:
            # 文字输入优先于普通事件：入队后由本循环串行执行，
            # 不另开 recv 任务，避免和音频事件抢同一条 WS。
            try:
                _t = sess.text_q.get_nowait()
            except asyncio.QueueEmpty:
                _t = None
            if _t:
                await _barge_text(_t)
            if _text_pending and time.monotonic() - _text_cancel_at > 1.5:
                log("文字抢占：等待取消超时，直接切文本轮",
                    kind=KIND_ALERT, warn=True)
                _abort_turn_for_text()
                await _start_text(_text_pending)
            # 50ms 轮询：文字输入要能抢在短回答结束前 cancel；
            # 100ms 以上会让「刚出第一个字就打字」变成下一轮。
            ev = await eng.recv_event(0.05)
            if ev is None:
                now = time.monotonic()
                if now - _last_idle_check < 1.0:
                    continue
                _last_idle_check = now
                try:
                    from show.recorder import current_session
                    if current_session()["id"] != sid or \
                            current_phase() not in ("live", "pause"):
                        log("换场次/收场：关掉旧会话", kind=KIND_SESSION)
                        return
                except Exception:
                    pass
                # 主动续期：空闲满 IDLE_REFRESH_S 且这段时间没检测到人声，
                # 自己退出（supervisor 会立刻重连）。退出时机只在「安静时」，
                # 绝不打断正在说的话——平台 60s 踢线就永远赶不上我们。
                if time.monotonic() - sess.last_voice > IDLE_REFRESH_S:
                    log("空闲 %.0fs，主动续期（重连）", IDLE_REFRESH_S, kind=KIND_SESSION)
                    return
                continue
            # 事件计数：不认识的、报错的、正常的一律算进来。
            # 「没转写」的时候，光看这个数就能分出是没送到还是引擎没回话。
            _en = getattr(ev, "event", None) or (ev.get("event") if isinstance(ev, dict) else None)
            sess.eng_events += 1
            sess.eng_last_name = _en or type(ev).__name__
            sess.eng_last_at = time.monotonic()
            if isinstance(ev, AudioChunk) and getattr(sess, "cut", False):
                # 主播按了打断。引擎那边取消要几百毫秒，
                # 这段时间飞过来的音频块一律丢——不然"按了还在响"。
                continue

            if isinstance(ev, AudioChunk) and is_muted(sess):
                # 只听不说：她要说什么都丢掉，并让她停下别浪费算力
                if not _mute_cut:
                    _mute_cut = True
                    sess.end_turn()
                    try:
                        await eng.cancel(played_ms=0, reason="client_cancel")
                    except Exception:
                        pass
                    log("只听不说：掐掉这一轮", kind=KIND_SESSION)
                continue

            if isinstance(ev, AudioChunk):
                if not answering:
                    # 我们没扣扳机，它却开始出声 —— 引擎服务端 VAD 自主开口了。
                    # 应用层明确不接这轮（floor=human / hold / 观看 / 静默），
                    # 别再让它继续说、也别把告警刷屏：直接掐断，等下一轮真正的触发。
                    ACT["unsolicited"] = ACT.get("unsolicited", 0) + 1
                    if ACT["unsolicited"] <= 3:
                        log("未经请求的音频（第 %d 次）—— 引擎自己开口了，已掐断", ACT["unsolicited"],
                            kind=KIND_ALERT, warn=True)
                    sess.end_turn()
                    try:
                        await eng.cancel(played_ms=0, reason="client_cancel")
                    except Exception:
                        pass
                    sess.cut = True
                    continue
                if not _turn_first_audio:
                    _turn_first_audio = time.monotonic()
                sess.play_start()        # ← 闭麦：她出声，麦克风就不听
                a = np.frombuffer(ev.pcm, dtype=np.int16)
                if ev.sr != SR_OUT:
                    a = resample(a, SR_OUT, ev.sr)
                ACT["last_audio"] = time.monotonic()
                ACT["audio_bytes"] = ACT.get("audio_bytes", 0) + a.nbytes
                # 波形只记「真正发出去的这份样本」，和 audio_bytes 同一口径，
                # 所以图上「下行帧/秒」和「下行波形」永远对得上。
                # 绝不能因为它失败就少发一帧声音。
                try:
                    sess.down_peaks.add_array(a, SR_OUT)
                except Exception:
                    pass
                async with sess.send_lock:
                    await ws.send_bytes(a.tobytes())
                continue

            name = ev.get("event", "")
            if name == "session.state":
                phase = str(ev.get("phase") or "")
                sess.session_phase = phase
                sess.pending_tools = int(ev.get("pending_tools") or 0)
                if phase == "responding":
                    sess.mark_responding()
                    if not answering:
                        await begin_turn("")
                elif phase == "listening":
                    if answering:
                        answering = False
                        _turn_id = 0
                        sess.end_turn()
                    sess.cut = False
                continue
            if name == "response.created":
                # 引擎已确认进入回答：状态 waiting → responding。
                sess.mark_responding()
                continue
            if name == "response.audio_started":
                sess.mark_responding()
                # protocol v2：第一片 PCM 前的标记。真正的 played_ms 以
                # 浏览器上报为准；这里只记服务端时间，供日志/健康归因。
                sess.audio_started_at = time.monotonic()
                continue
            if name == "input.ignored":
                log("引擎忽略了输入：reason=%s dropped=%sms/%s字",
                    ev.get("reason"), ev.get("dropped_ms"),
                    ev.get("dropped_text_chars"), kind=KIND_STREAM, warn=True)
                continue
            if name == "cancel.ack":
                log("cancel.ack active=%s state=%s already=%s",
                    ev.get("active"), ev.get("state"),
                    ev.get("already_canceled"), kind=KIND_STREAM)
                if _text_pending and ev.get("active") is False:
                    # ASR 在途/空闲时 cancel 只回 ack；作废旧轮，进入文本轮。
                    _abort_turn_for_text()
                    await _start_text(_text_pending)
                continue
            if name in ("text", "finish_text") and (
                    _text_turn or time.monotonic() < _ignore_asr_until):
                # 文字抢占后，旧音频的 ASR 还会迟到；不能让它再形成一轮。
                log("文字抢占中，忽略旧 ASR：%s", name, kind=KIND_STREAM)
                continue
            if name == "text":
                ACT["last_asr"] = time.monotonic()
                await _emit_asr(emit, ev.get("text", ""), False, _attribution_now())
            elif name == "finish_text":
                sess.cut = False          # 新的一轮，恢复播放
                if _HANDOFF["task"] is not None:
                    _HANDOFF["task"].cancel()
                    _HANDOFF["task"] = None
                said = (ev.get("text") or "").strip()
                # 英文专名归一（大小写/近词）。中文不动，交给 prompt 里的专名块。
                try:
                    from show.hotwords import apply_fixes, load as _hots
                    said = apply_fixes(said, _hots())
                except Exception:
                    pass
                if not said:
                    await _release_waiting("空转写")
                    continue
                filler = is_filler(said)
                _attr = _attribution_now()
                await _emit_asr(emit, said, True, _attr, filler)

                # 语气词：不算一轮有效发言。端点判定现在是云端 finish_text 主判——
                # 纯语气词进来就静默，不扣扳机。
                if filler:
                    log("语气词：%r%s", said[:12],
                        "（VAD 已扣，云端静默）" if answering else "", kind=KIND_HEARD)
                    R.emit("user.filler", text=said)      # 单独记，别混进"说过的话"
                    await _release_waiting("语气词")
                    if not answering:
                        await emit({"type": "ai_done", "empty": True})
                    continue
                if said:
                    _record_said(said, R, _attr)
                    # 出怪话时，这一段就在 .private/last-mic.wav
                    try:
                        _mic_dump(sess)
                    except Exception:
                        pass
                    log("转写：%r（她当时%s说话）", said[:30],
                        "正在" if sess.speaking else "没在", kind=KIND_HEARD)
                    # 话轮边界事件：王哥刚说完一句，导演立刻评估要不要带外递话。
                    from app.director.orchestrate import _director_kick
                    _director_kick("user_said", "王哥刚说完一句，半拍该接话")

                # 回声防御：如果引擎把"她自己上一句回答"当成用户发言发回来，
                # 就忽略 —— 这曾在模拟引擎上把编排层逼进无限自问自答。
                # 真实场景里不该发生（她说话时麦克风是关的），但服务端
                # 可能延迟补发 finish_text，绝不能据此再扣一轮。
                if is_echo(said, ACT.get("last_ai_said")):
                    log("忽略回声：%r 是她自己的回答，不是用户说话", said[:20], kind=KIND_HEARD)
                    continue

                # 同一句话被云端延迟重复上报时别再扣 —— 否则她会答两遍。
                dup = (said and said == ACT.get("last_trigger_text")
                       and time.monotonic() - ACT.get("last_trigger_at", 0) < 4.0)
                if dup:
                    log("重复端点，忽略：%r", said[:16], kind=KIND_HEARD)
                if answering and not dup:
                    # 本地 VAD 已经扣过扳机；finish_text 只补转写，不再触发。
                    log("本轮已扣过扳机，finish_text 只记转写", kind=KIND_STREAM)
                if not answering and not dup:
                    if await begin_turn(said):
                        if not _finish_sent:
                            _finish_sent = True
                            try:
                                await eng.trigger()
                            except Exception:
                                pass
                        else:
                            log("finish_audio 已发，finish_text 只记转写", kind=KIND_STREAM)
            elif name == "llm.delta":
                if is_muted(sess):
                    continue
                piece = ev.get("text") or ev.get("delta") or ""
                _ans.append(piece)
                await emit({"type": "ai_text", "text": piece})
            elif name == "response.tool_waiting":
                call_id = ev.get("id") or ev.get("call_id") or ""
                task = (sess.tool_tasks or {}).get(call_id, "")
                log("委托等待中：%s", (task or "?")[:40], kind=KIND_TOOL)
                await emit({"type": "ai_text", "text": ""})   # 保活，不算回答
                try:
                    content = await handle_delegate(task)
                    log("委托结果：%s", content[:40].replace("\n", " "), kind=KIND_TOOL)
                    await eng.tool_result(call_id, content)
                except Exception as e:
                    log("委托处理失败：%s", e, kind=KIND_TOOL, warn=True)

            elif name == "response.tool_call":
                call_id = ev.get("id") or ""
                args = ev.get("arguments") or "{}"
                try:
                    task = json.loads(args).get("task", "") if isinstance(args, str) else (args or {}).get("task", "")
                except Exception:
                    task = str(args)
                if not hasattr(sess, "tool_tasks") or sess.tool_tasks is None:
                    sess.tool_tasks = {}
                sess.tool_tasks[call_id] = task
                log("它想委托：id=%s task=%r args=%r", call_id[:18], task[:40], str(args)[:80],
                    kind=KIND_TOOL)

            elif name == "response.canceled":
                # 被打断：protocol v2 的 truncated_text 是「已播前缀」，
                # 比我们自己攒的 _ans（可能包含没播出的文字）更准。
                _interrupted = True
                answering = False
                _turn_first_audio = 0.0
                sess.cut = True
                sess.play_end(force=True)   # canceled 是终止事件：立刻重开麦克风
                sess.end_turn()
                sess.audio_started_at = 0.0
                sess.audio_end_ms = int(ev.get("audio_end_ms") or 0)
                sess.dropped_input_ms = int(ev.get("dropped_input_ms") or 0)
                cut = (ev.get("truncated_text") or "").strip()
                spoken = cut or "".join(_ans)
                if spoken:
                    ACT["last_ai_said"] = spoken[:200]
                    R.emit("ai.interrupted", text=spoken)
                    _ans.clear()
                    if cut:
                        # 用已播前缀替换页面上「生成了但没播出去」的部分。
                        await emit({"type": "ai_cut", "text": cut})
                    # 话轮边界事件：半拍被打断、话没收尾，导演判断要不要让它收个尾。
                    from app.director.orchestrate import _director_kick
                    _director_kick("ai_interrupted", "半拍被打断，话没收尾")
                log("被打断：played=%sms source=%s approx=%s 保留 %d 字 dropped=%sms",
                    ev.get("audio_end_ms"), ev.get("audio_end_ms_source"),
                    ev.get("truncated_approximate"), len(spoken),
                    ev.get("dropped_input_ms"), kind=KIND_SESSION)
                await emit({"type": "ai_done", "canceled": True})
                if _text_pending:
                    await _start_text(_text_pending)
                elif _text_turn:
                    # 不是文字抢占，而是手动打断/超时：恢复语音模式。
                    _text_turn = False
                    _ignore_asr_until = time.monotonic() + 0.5
                    try:
                        await eng._send({"event": "session.config",
                                         "input": "audio", "output": "audio+text"})
                    except Exception:
                        pass
            elif name in ("response.done", "done"):
                # 服务端收尾可能是 response.done，也可能补一个 done；都算这轮结束。
                was = answering
                answering = False
                sess.end_turn()
                sess.audio_started_at = 0.0
                sess.audio_end_ms = int(ev.get("audio_end_ms") or 0)
                sess.dropped_input_ms = int(ev.get("dropped_input_ms") or 0)
                if sess.dropped_input_ms:
                    log("回答期间丢弃了 %dms 上行（服务端未收，需要时重发）",
                        sess.dropped_input_ms, kind=KIND_SESSION, warn=True)
                if ev.get("status") and ev.get("status") != "completed":
                    log("response.done status=%s canceled=%s",
                        ev.get("status"), ev.get("canceled"), kind=KIND_STREAM)
                sess.play_end(force=True)       # 音频/播放收尾，麦克风立刻开
                if _ans:
                    ACT["last_ai_said"] = "".join(_ans)[:200]
                _mute_cut = False
                if was:
                    if _ans:
                        lat = (int((_turn_first_audio - _turn_t0) * 1000)
                               if (_turn_t0 and _turn_first_audio > _turn_t0) else None)
                        R.emit("ai.said", text="".join(_ans), ttfb_ms=lat)
                        _ans.clear()
                    _turn_t0 = _turn_first_audio = 0.0
                    await emit({"type": "ai_done"})
                    ACT["last_ai_done"] = time.monotonic()
                    _schedule_handoff(ws, sess, emit)
                    # 话轮边界事件：半拍刚说完一轮，导演判断要不要补充或纠偏。
                    from app.director.orchestrate import _director_kick
                    _director_kick("ai_said", "半拍刚说完一轮，王哥该接话")
                else:
                    _ans.clear()
                if _text_turn:
                    _text_turn = False
                    _ignore_asr_until = time.monotonic() + 0.5
                    try:
                        await eng._send({"event": "session.config",
                                         "input": "audio", "output": "audio+text"})
                    except Exception:
                        pass
                    log("文字轮结束，恢复语音", kind=KIND_STREAM)
                if _text_pending:
                    await _start_text(_text_pending)
    except Exception as e:
        # protocol v2 finish.retry_after_ms：交给 supervisor 做退避。
        hint = getattr(e, "retry_after_ms", None)
        if hint:
            ACT["rtc_retry_after_ms"] = int(hint)
        # code 1000 = 服务端「正常关闭」（会话到期/空闲踢线），是平台的例行
        # 行为，不是故障。降级为 INFO，别让观测台满屏「错误」。
        if getattr(e, "code", None) == 1000:
            log("会话到期（服务端正常关闭），准备重连", kind=KIND_SESSION)
        else:
            log("rtc_loop: %s", e, kind=KIND_ALERT, error=True)
    finally:
        # 任何退出路径（正常续期、service_error、连接中断）都必须把
        # turn_state 归位；否则 busy=True 会永久闭上麦克风，
        # 现象就是观测台「上行 0 帧/秒、闭麦丢弃很高」。
        answering = False
        _turn_t0 = _turn_first_audio = 0.0
        _ans.clear()
        try:
            sess.end_turn()
            sess.cut = False
        except Exception:
            pass
        pump_task.cancel()
        for _t in list(_turn_tasks):
            _t.cancel()
        sess.rtc_q = None
        # 不关：它是场次的会话，下一个连接还要接着用


async def translate_loop(ws, sess, emit, R):
    """专职翻译会话：转录/翻译模式下，麦克风只进这条。

    input=audio, output=text；转录模式 bypass_llm=True（只转写），
    转录+翻译 bypass_llm=False（转写 + LLM 译文）。
    finish_text → 原文（notes + 页面）；llm.delta → 译文（页面）。
    """
    while True:
        if ACT.get("leader") is not ws:
            return
        if not (is_listen_mode() and current_phase() == "live"):
            sess.tr_q = None
            await asyncio.sleep(0.3)
            continue
        trans = _translate_on()
        src, tgt = _translate_langs()
        key = ("listen", trans, src, tgt)
        eng = None
        pump_task = None
        try:
            from voice.adapters.xknot_rtc import XknotRTC
            uri = getattr(ENGINE, "uri", "") if ENGINE is not None else ""
            tok = getattr(ENGINE, "token", "") if ENGINE is not None else ""
            if not uri:
                from app.config import cfg as _cfg
                uri, tok = _cfg.uri, _cfg.token
            if not uri or not tok:
                raise RuntimeError("没有引擎凭据")
            bypass = not trans
            prompt = None if bypass else _translate_prompt(src, tgt)
            # ASR 语言必须给 auto，不能钉成翻译的源语言。
            # 之前写成 language=src（en2zh → "en"），代码和 README 说的"先听对再翻译"
            # 正好相反；说中文时会被当成英文去识别。实测平台自带自动语言模式，
            # 同一段录音在 en/zh/auto 三种设置下转写结果一字不差。
            eng = XknotRTC(uri, tok, language=cfg.language)
            await eng.open_stream(prompt=prompt, output="text", bypass_llm=bypass)
            q = asyncio.Queue(maxsize=200)
            sess.tr_q = q
            sess.tr_engine = eng
            pre = list(getattr(sess, "tr_pre", []) or [])
            sess.tr_pre = []
            for b in pre:
                try:
                    q.put_nowait(b)
                except asyncio.QueueFull:
                    break
            _vc = VadConfig()
            _vc.min_silence_ms = cfg.vad_silence_ms
            _vb = getattr(sess, "vad_actual", None) or cfg.vad_backend
            vad = (build_detector(_vc, backend=_vb)
                   if cfg.vad_backend != "off" else None)
            if vad is not None:
                sess.vad_hop_ms = vad.hop_ms
            answering = False

            async def pump():
                nonlocal answering
                while True:
                    data = await q.get()
                    try:
                        await eng.push_audio(data)
                        sess.up_pushed += 1
                        sess.up_last_push = time.monotonic()
                    except Exception:
                        return
                    for ev_name in vad.feed(data) if vad is not None else ():
                        if ev_name == "speech_stopped" and not answering:
                            answering = True
                            try:
                                await eng.trigger()
                            except Exception:
                                pass

            pump_task = asyncio.create_task(pump())
            if bypass:
                log("聆听会话已开（只记，不翻译）", kind=KIND_SESSION)
            else:
                log("聆听会话已开（翻译 %s→%s）", src, tgt, kind=KIND_SESSION)
            while True:
                ev = await eng.recv_event(1.0)
                if ev is None:
                    if current_phase() != "live" or \
                            (_studio(), _translate_on(), *_translate_langs()) != key:
                        break
                    continue
                if isinstance(ev, dict):
                    name = ev.get("event", "")
                    sess.eng_events += 1
                    sess.eng_last_name = name or "?"
                    sess.eng_last_at = time.monotonic()
                    if name in ("error", "failed", "exception") or ev.get("error"):
                        log("引擎报错：%s", ev, kind=KIND_ALERT, warn=True)
                    elif name not in ("text", "finish_text", "llm.delta",
                                      "response.done", "response.canceled", "done") \
                            and name not in _KNOWN_IGNORED_EVENTS:
                        # 没转写的时候，不认识的引擎事件是唯一的线索。
                        log("引擎事件（未识别）：%s", ev, kind=KIND_SESSION, warn=True)
                    if name == "text":
                        await _emit_asr(emit, ev.get("text", ""), False,
                                        _attribution_now())
                    elif name == "finish_text":
                        said = (ev.get("text") or "").strip()
                        # 服务端要留一行：聆听模式以前只往页面发，
                        # 出了问题时日志里查不到"她到底听成了什么"。
                        if said:
                            if bypass:
                                log("只记：%r", said[:80], kind=KIND_HEARD)
                            else:
                                log("听译 %s→%s：%r", src, tgt, said[:80], kind=KIND_HEARD)
                                _warn_dir_mismatch(sess, said, src, tgt)
                        _attr = _attribution_now()
                        await _emit_asr(emit, said, True, _attr)
                        if said:
                            _record_said(said, R, _attr)
                    elif name == "llm.delta":
                        piece = ev.get("text") or ev.get("delta") or ""
                        if piece:
                            await emit({"type": "translation", "text": piece})
                    elif name in ("response.done", "response.canceled", "done"):
                        answering = False
                        await emit({"type": "translation", "final": True})
                if current_phase() != "live" or \
                        (_studio(), _translate_on(), *_translate_langs()) != key:
                    break
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log("翻译会话失败：%s", e, kind=KIND_ALERT, warn=True)
        finally:
            if pump_task is not None:
                pump_task.cancel()
            sess.tr_q = None
            sess.tr_engine = None
            if eng is not None:
                try:
                    await eng.close()
                except Exception:
                    pass
        await asyncio.sleep(0.3)


async def reset_context() -> None:
    """新的一场：清掉上一场留在缓存、挂起动作和对白痕迹里的东西。"""
    _SHOW["ts"] = 0.0
    _SHOW["text"] = ""
    _MEM["ts"] = 0.0
    _MEM["text"] = ""
    t = _HANDOFF.get("task")
    if t is not None:
        t.cancel()
        _HANDOFF["task"] = None
    for k in ("last_ai_said", "last_trigger_text", "last_trigger_at",
              "last_asr", "last_ai_done", "last_audio", "audio_bytes",
              "unsolicited", "kicks", "rtc_ready_at"):
        ACT.pop(k, None)
    ACT["last"] = time.monotonic()
    ACT["hold_once"] = False
    ACT["hold_guard"] = 0.0
    sess = ACT.get("sess")
    if sess is not None:
        try:
            sess.play_end(force=True)
            sess.speaking = False
            sess.cut = True
        except Exception:
            pass
    await _broadcast({"type": "stop_play"})
    log("新的一场：上下文缓存/挂起动作已清", kind=KIND_SESSION)


def _schedule_handoff(ws, sess, emit, delay: float = 6.0):
    """
    它刚说完，王哥 6 秒没接 —— 递一句话过去。
    这是搭档该做的；无端开口是抢话，人设里明确禁止，实测它也会拒绝。
    """
    if not cfg.handoff:
        return
    if _HANDOFF["task"] is not None:
        _HANDOFF["task"].cancel()
        _HANDOFF["task"] = None

    async def later():
        await asyncio.sleep(delay)
        try:
            log("递话计时到：phase=%s gated=%s", current_phase(), sess.gated(), kind=KIND_CUE)
            if current_phase() != "live" or is_muted(sess):
                return
            # 它自己那段话可能还在放（门关着），等门开 —— 不等门开就永远递不出去
            waited = 0.0
            while sess.gated() and waited < 30:
                await asyncio.sleep(0.5)
                waited += 0.5
            if sess.gated():
                return
            if time.monotonic() - ACT.get("last_ai_done", 0) < delay - 0.5:
                return                      # 这期间有人说话，取消
            async with _SafeLock(tts_lock(), "TTS"):
                await nudge(ws, sess, emit, reason="handoff")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log("递话异常：%s", e, kind=KIND_CUE, warn=True)
        finally:
            _HANDOFF["task"] = None

    _HANDOFF["task"] = asyncio.create_task(later())


async def nudge(ws, sess, emit, reason="idle"):
    """它自己想说话。由长安静、或导演点一下触发。"""
    if ENGINE is None or not ENGINE.caps.supports("chat"):
        return False
    v = sess.vision
    scene = ""
    if v and v.get("ok"):
        scene = "镜头里：" + v.get("desc", "") + "。"
    # 给足上下文：没有话题它只能说"没什么可说的"。
    recent = ""
    try:
        from show.distill import prep_rows
        from show.recorder import current_session
        said = [r for r in prep_rows(current_session()["id"]) if r.get("who") == "王哥"]
        if said:
            recent = "刚才说的：" + said[-1].get("text", "")[:80] + "。"
    except Exception:
        pass
    if reason == "handoff":
        # 有理由的开口：它刚说完，王哥没接。这是搭档该做的，不是抢话。
        hint = ("（系统提示：你刚才说完了一句，王哥没有接。"
                "如果你有一个具体的东西想补充（一个数字、一个反例、一个判断），就补一句；"
                "如果没有，只回一个「无」。\n"
                "禁止问「你是不是卡了」「你还在吗」「你在忙吗」——直播里问这个最伤。"
                "也不要把同一句话再说一遍。）" + scene + recent)
        req = TurnRequest(mode=Mode.CHAT, text=hint,
                          prompt=build_prompt(sess, ENGINE.prompt or ""))
        R = recorder_get()
        await emit({"type": "turn", "state": "start"})
        try:
            _, ans = await _pump(ws, req, emit, sess, R, "递话")
            if ans.strip():
                R.emit("ai.proactive", text=ans, reason=reason)
                return True
        except Exception as e:
            log("递话失败：%s", e, kind=KIND_CUE, warn=True)
        return False

    hint = (scene + recent + "王哥有一会儿没说话了。"
            "挑一个刚才提到的具体点，说一句你自己的判断，一句话。"
            "如果确实没有可说的，只回一个「无」字。")
    req = TurnRequest(mode=Mode.CHAT, text=hint,
                      prompt=build_prompt(sess, ENGINE.prompt or ""))
    R = recorder_get()
    await emit({"type": "turn", "state": "start"})
    try:
        _, ans = await _pump(ws, req, emit, sess, R, "自述")
        if len(ans.strip(" 。.！!，,~～无")) < 2:
            # 它选择不说。屏幕上不能留一个句号。
            await emit({"type": "ai_done", "empty": True})
            return False
        R.emit("ai.proactive", text=ans)
        return True
    except Exception as e:
        log("自述失败：%s", e, kind=KIND_CUE, warn=True)
        return False


def recorder_get():
    """记录器的统一取用：避免每个调用点都自己写一遍。"""
    from show import recorder
    return recorder.get("audio", "audio_server")


async def idle_watch():
    """安静太久且镜头前有人时，允许它自己开口一次。默认关闭。"""
    while True:
        await asyncio.sleep(5)
        try:
            if IDLE_KICK <= 0 or not ACT["ws"] or ACT["sess"] is None:
                continue
            if is_watching():
                continue          # 观看模式：不自己开口
            if time.monotonic() - ACT["last"] < IDLE_KICK:
                continue
            if ACT["sess"].gated() or ACT["kicks"] >= MAX_KICKS:
                continue
            v = ACT["sess"].vision
            if not v or not v.get("ok") or not v.get("faces"):
                continue          # 镜头里没人，别自言自语
            ACT["kicks"] += 1
            ACT["last"] = time.monotonic()
            async with _SafeLock(tts_lock(), "TTS"):
                await nudge(ACT["ws"], ACT["sess"], ACT["emit"])
        except Exception as e:
            log("idle_watch: %s", e, kind=KIND_ALERT, warn=True)
