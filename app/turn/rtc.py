# -*- coding: utf-8 -*-
"""
轮次编排：常开流 / 翻译会话 / 手动自述 / 阶段切换。

依赖方向：turn → (audio, brain)；导演只在暗线问答时惰性调用。
"""

from __future__ import annotations

from app.runtime import spawn

import asyncio
import json
import time

import numpy as np

from app.audio.dsp import resample
from app.config import cfg
from app.turn.core import (
    ACT, ENGINE, KIND_ALERT, KIND_CUE, KIND_HEARD,
    KIND_SESSION, KIND_STREAM, KIND_TOOL, SR_OUT,
    _MEM, _SHOW,
    _attribution_now, _broadcast, _emit_asr, _floor, _hold, _mic_dump_async,
    _record_said, _studio, _translate_langs, _translate_on, _translate_prompt,
    _warn_dir_mismatch, build_prompt, current_phase, is_echo, is_filler,
    is_listen_mode, is_muted, is_watching, log, persona_prompt,
)
from app.turn.assist import AssistManager
from app.turn.engine import get_show_engine
from app.turn.pump import AudioPump, ListenPump
from app.turn.turnstate import TurnState
from app.turn.watchdog import TICK_S, stall_reason
from app.turn.hub import HUB
from agentic_rtc.ports import (AsrFinal, AsrPartial, AudioChunk, AudioStarted, Mode,
                         ResponseCanceled, ResponseDone, TextDelta, TurnRequest)
from agentic_rtc.protocol import (
    ERROR_ALIASES, EV_AGENT_THINKING, EV_ASSIST_CANCELED, EV_ASSIST_FETCH,
    EV_ASSIST_REQUEST,
    EV_CANCEL_ACK, EV_CLOCK_ACK, EV_CLOCK_PONG, EV_DONE, EV_FINISH_TEXT,
    EV_INPUT_IGNORED, EV_LLM_DELTA,
    EV_LLM_REASONING, EV_RESPONSE_AUDIO_STARTED, EV_RESPONSE_CANCELED, EV_RESPONSE_CREATED,
    EV_RESPONSE_DONE, EV_SESSION_CONFIG_APPLIED, EV_SESSION_CONFIG_PATCH,
    EV_SESSION_CONFIG_PATCHED, EV_SESSION_CREATED, EV_SESSION_READY,
    EV_SESSION_INJECTED, EV_SESSION_STATE, EV_SPEECH_TEXT, EV_TEXT,
    PHASE_AWAITING, PHASE_LISTENING,
    PHASE_RESPONDING,
)
from app.audio.vad import VadConfig, build_detector

# 引擎 WS 下发事件分三类，聆听/翻译循环（mode=transcribe/translate）只处理第一类：
#   1. 处理：text / finish_text / llm.delta / response.done / response.canceled / done
#   2. 已知但忽略——不是「不支持」，是协议帧或 FULL 专属帧，此循环收不到也用不上：
#      response.created / session.created = Realtime 回合/会话开场帧，无业务内容
#      agent.thinking / llm.reasoning = 仅 FULL（带 LLM）模式出现
#   3. 其它 = 没见过的新事件，走兜底日志报警，当协议升级的唯一线索。
_KNOWN_IGNORED_EVENTS = frozenset({
    EV_RESPONSE_CREATED, EV_SESSION_CREATED,
    EV_AGENT_THINKING, EV_LLM_REASONING,
    # 握手/回执与控制帧：已在 rtc_loop 显式处理，这里只为聆听循环免报警
    EV_SESSION_READY, EV_SESSION_CONFIG_APPLIED, EV_SESSION_CONFIG_PATCHED,
    EV_RESPONSE_AUDIO_STARTED, EV_CANCEL_ACK, EV_INPUT_IGNORED, EV_SESSION_INJECTED,
    # 聆听 lane 同样协商了 assist/speech_text：相位广播与朗读回声不是转写，
    # 不该每条都报一次「未识别事件」。
    EV_SESSION_STATE, EV_SPEECH_TEXT,
})


def _terminal_event_is_stale(turn_id: str, current_id: str,
                             abandoned: set[str]) -> bool:
    """服务端终态是否属于已放弃或不是当前服务端轮的回合。"""
    return bool(turn_id and (turn_id in abandoned
                             or (current_id and turn_id != current_id)))


def _spawn_motion(said: str, ai: str, turn_id: int = 0) -> None:
    """回合收尾后 fire-and-forget 触发动作导演（DSH 子 agent）。

    失败绝不影响对话主流程；惰性 import 避免启动期 import 链。
    """
    try:
        from app.turn import motion as _motion
        _motion.spawn(said, ai, turn_id)
    except Exception:
        pass


async def _pump(ws, req, emit, sess, R, tag, engine=None, turn_id=0):
    """跑一轮临时会话，把文字和音频推给客户端，并把双方原话落记录。

    每跑一次就是**一条新的引擎会话**。常开流在跑的时候绝不能进来：
    同一 token 只允许一条，新的一开，服务端会把正在跑的那条断开。
    """
    if getattr(sess, "rtc_q", None) is not None:
        log("%s 跳过：常开流在跑，不另开会话", tag, kind=KIND_SESSION)
        return "", ""
    ENGINE_ = engine or ENGINE
    # 临时会话也是本场的一条 lane：给它稳定的 <场次>-say，别再裸连。
    # 已有活连接时不动 —— 改 id 不影响已握手的那条，只给下次用。
    if ENGINE_ is ENGINE and hasattr(ENGINE_, "conversation_id"):
        try:
            cid = HUB.conversation_id("say")
            if cid and not ENGINE_.stream_ready():
                ENGINE_.conversation_id = cid
        except Exception:
            pass
    log("%s 开了一条临时会话", tag, kind=KIND_SESSION)
    turn_id = turn_id or int(time.time() * 1000)
    said, answer, skip = "", [], False
    completed = False
    sess.engine = ENGINE_
    log("%s 开始，引擎已登记", tag, kind=KIND_SESSION)
    try:
        await ENGINE_.open()
        sess.play_start(600)
        async for ev in ENGINE_.turn(req):
            if isinstance(ev, AsrPartial):
                await _emit_asr(emit, ev.text, False, _attribution_now())
            elif isinstance(ev, AsrFinal):
                said = ev.text
                if is_filler(said):
                    # 只是「嗯」了一声：FULL 模式音频已经发出去了，只能吞掉回答。
                    log("语气词，忽略（兜底）：%r", said, kind=KIND_HEARD)
                    skip = True
                    continue
                _attr = _attribution_now()
                _record_said(said, R, _attr)
                await _emit_asr(emit, ev.text, True, _attr)
                ACT["last_heard"] = said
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
                completed = True
                break
            elif isinstance(ev, ResponseCanceled):
                await emit({"type": "ai_done", "canceled": True})
                return said, "".join(answer)
    finally:
        sess.engine = None
        # 正常收尾等客户端回报播放结束；异常/取消时没有回执，必须自己开门。
        if not completed:
            try:
                sess.play_end()
            except Exception:
                pass
    if answer:
        R.emit("ai.said", text="".join(answer), heard=said)
    log("%s %r → %d 字", tag, "".join(answer)[:14], len("".join(answer)), kind=KIND_CUE)
    await emit({"type": "ai_done"})
    _spawn_motion(said, "".join(answer), turn_id)

    ACT["last_ai_done"] = time.monotonic()
    return said, "".join(answer)


def _speech_end_ms(t_ms: int, pcm: bytes) -> int:
    """一帧音频覆盖到哪个毫秒：16k 单声道 s16le，每字节 1/32 毫秒。"""
    try:
        ms = len(pcm) / 32.0
    except Exception:
        ms = 20.0
    return int(round((t_ms or 0) + ms))


def _note_speech(sess, seg: dict | None, t_ms: int, pcm: bytes) -> None:
    """一段人声收口时落一条 speech.jsonl，并把它挂到连接上给 user.said 反查。

    落盘失败不影响直播：这段的价值在事后对轴，不在这一轮。
    """
    if not seg or seg.get("t0") is None:
        return
    t0 = int(seg["t0"])
    t1 = _speech_end_ms(t_ms, pcm)
    if t1 < t0:
        t1 = t0
    try:
        from show import speech
        speech.append(t0, t1, frames=int(seg.get("frames") or 0),
                      vad_t0_ms=seg.get("vad_t0"), vad_t1_ms=t_ms)
        sess.last_seg = {"t0_ms": t0, "t1_ms": t1, "at": time.time()}
        log("语音段 %s → %s（%d ms，%d 帧）", _speech_rel(t0), _speech_rel(t1),
            t1 - t0, int(seg.get("frames") or 0), kind=KIND_HEARD)
    except Exception:
        pass


def _speech_rel(ms: int) -> str:
    try:
        from show import clock
        return clock.rel(ms)
    except Exception:
        return "%d ms" % ms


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
        # 端侧感知跟着阶段走：开播/续播以当前画面对齐序号；
        # 回准备、收播则清空，避免上一场的现场串到下一场。
        try:
            from show import view as _view, cues as _cues
            if ph == "live":
                _view.reset()
                _cues.reset(sync=True)
            elif ph in ("prep", "end"):
                _view.reset()
                _cues.reset()
        except Exception:
            pass
        return True
    except Exception as e:
        log("切阶段失败：%s", e, kind=KIND_ALERT, warn=True)
        return False


def _recent_block(limit: int = 10) -> str:
    """把这一场最近几轮对白拼成一段，重连/刷新后补进 prompt。

    刷新时和服务端的那条会话会重建，上下文就没了；与其求服务端保活，
    不如把刚才说过的话带过去。
    """
    try:
        from show.recorder import current_session, SESSIONS, tail_jsonl
        p = SESSIONS / current_session()["id"] / "audio.jsonl"
        rows = []
        for line in tail_jsonl(p, 80):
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

      我：持续推流；本地 VAD 判「说完」发 finish_audio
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
    try:
        from show.recorder import current_id
        sid = current_id()
    except Exception:
        sid = ""

    # 流还活着就**不要再发 session.configure**：那会把服务端那条会话的上下文清掉。
    # 页面刷新时引擎会话本来是常驻的，重发一次就变成"失忆"。
    if getattr(eng, "stream_ready", lambda: False)():
        log("复用现有流（不重发配置，保留上下文）", kind=KIND_SESSION)
    else:
        # v6 §9.7：先按基础 prompt 握手，再看服务端有没有把历史续上。
        #  - resumed=true：history 已经在服务端，prompt 里再补一遍就是重复；
        #  - resumed=false：历史过期/换场，补最近几轮，别失忆。
        base = build_prompt(sess, persona_prompt())
        recent = _recent_block()
        # input=both：语音 + 键盘并行。键盘随时能进，不用再把会话切成
        # text 再切回来（切模式期间麦克风是聋的，切回时还要挡迟到的 ASR）。
        await eng.open_stream(prompt=base, input="both")
        _in = (getattr(eng, "config_applied", {}) or {}).get("input")
        if _in and _in != "both":
            # 老引擎会把 input 收成 audio：这时键盘帧会被静默忽略，
            # 必须让观测台看见，不能让人以为「打字没反应」是前端坏了。
            log("引擎没接受 input=both（applied=%s）：键盘输入会收不到", _in,
                kind=KIND_ALERT, warn=True)
        if getattr(eng, "resumed", False) and getattr(eng, "history_turns", 0) > 0:
            # 只有服务端**真的有历史**才免补；resumed=true 但 0 轮（刚换过
            # 服务端/重启）时，本机 audio.jsonl 里的最近几轮仍是唯一线索。
            log("会话续接：服务端恢复了 %d 轮历史（不再补对话）",
                getattr(eng, "history_turns", 0), kind=KIND_SESSION)
        elif recent:
            try:
                await eng._send({"event": EV_SESSION_CONFIG_PATCH,
                                 "prompt": base + "\n\n【本场对话 · 最近几轮（重连补回）】\n" + recent})
                log("服务端没有可续历史，补最近几轮（%d 字）", len(recent),
                    kind=KIND_SESSION)
            except Exception as e:
                log("补最近几轮失败：%s", e, kind=KIND_SESSION, warn=True)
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

    # features=clock：每条连接绑定一次端侧时钟域（场次开播 = 原点），
    # 之后每 15s ping；capabilities.clock.enabled=false 时整段跳过。
    try:
        from show import clock as _clock
    except Exception:
        _clock = None
    _clock_ping_n = 0

    async def _bind_clock() -> None:
        """把本连接的时钟域交给 /rtc。已绑/未协商/没场次时什么都不做。"""
        if not getattr(eng, "clock_ok", lambda: False)():
            return
        if getattr(eng, "clock_bound", False):
            return
        if _clock is None or not _clock.available():
            return
        try:
            cid = "show-" + (sid or str(int(_clock.t0())))
            ok = await eng.clock_hello(cid, int(_clock.t0() * 1000),
                                       _clock.t_ms())
        except Exception:
            return
        if ok:
            log("时钟域已提交（%s，原点 %s）", cid, _clock.rel(0), kind=KIND_SESSION)

    async def _clock_ping_loop() -> None:
        """15s 一次；重连后 /rtc 换了会话，hello 会在这里补发。"""
        nonlocal _clock_ping_n
        while True:
            await asyncio.sleep(15.0)
            try:
                if not getattr(eng, "stream_ready", lambda: False)():
                    return
                await _bind_clock()
                if getattr(eng, "clock_bound", False) and _clock is not None:
                    _clock_ping_n += 1
                    await eng.clock_ping("p%d" % _clock_ping_n, _clock.t_ms())
            except asyncio.CancelledError:
                raise
            except Exception:
                pass          # 时钟是观测面，断了不能影响直播

    await _bind_clock()
    if getattr(eng, "clock_bound", False) and _clock is not None:
        # 重连立即同步一次，别等满 15s 才拿到第一组 offset。
        _clock_ping_n += 1
        await eng.clock_ping("p%d" % _clock_ping_n, _clock.t_ms())
    _clock_task = asyncio.create_task(_clock_ping_loop())

    # 音频实时透传；VAD 只判「说完」做提前 flush，答不答由云端 finish_text 定。
    # VAD_BACKEND=off 时不 build（也不尝试 silero 下载），vad=None 即关断。
    vad_backend = cfg.vad_backend
    _vc = VadConfig()
    _vc.min_silence_ms = cfg.vad_silence_ms
    # 用连接建立时解析好的实际后端（sess.vad_actual）：不要再让这里单独
    # 试一次 silero，否则会出现「门控 silero、端点 energy」的错位。
    _vb = getattr(sess, "vad_actual", None) or vad_backend
    vad = (await asyncio.to_thread(build_detector, _vc, backend=_vb)
           if vad_backend != "off" else None)
    if vad is not None:
        sess.vad_hop_ms = vad.hop_ms

    turn = TurnState()        # 回合状态（turn.answering/id/时钟/awaiting），见 turnstate.py
    _ans = []                 # 这一轮她说的话，落记录用
    _mute_cut = False         # 本轮是否已因"只听不说"掐掉

    TURN_TIMEOUT = cfg.turn_timeout   # 扣了扳机一直没出声
    TURN_STALL = cfg.turn_stall       # 出声后音频停太久
    # 主动续期：平台对空闲会话 ~60s 踢线（close 1000）。抢在它前面，
    # 空闲满 IDLE_REFRESH_S 且无人声就自己重连——把断线时机控制在安静时，
    # 用户一开口流一定是新鲜的，平台踢线永远赶不上。
    IDLE_REFRESH_S = cfg.idle_refresh
    # 回合/委托在跑时的静音保活间隔：平台按「收到上行」计 60s 空闲，
    # 委托一查就是几十秒，不顶时钟会被 input_timeout 踢掉。
    KEEPALIVE_S = cfg.keepalive
    _keepalive_at = time.monotonic()
    # 引擎占着一轮、本地却没有回合：assist 取消后网关偶尔留下的烂状态。
    ENGINE_STUCK_S = cfg.engine_stuck
    _busy_since = 0.0
    _turn_tasks = set()
    _finish_sent = False
    # 直播文字输入：常开流是 input=both（语音+键盘并行），键盘只管
    # 抢占中的 cancel 和旧 ASR 屏蔽窗口，不切换文本轮模式。
    _text_pending = None
    _text_cancel_at = 0.0
    _ignore_asr_until = 0.0
    # v5：转写交出去之后，等服务端用 session.state/response.created 开一轮。
    # none 决策不发任何事件 —— 到点就静默回到聆听，不能自己造一个回合。
    _pending_decision = 0.0
    _server_turn_id = ""
    _abandoned_turns: set[str] = set()

    def _abandon_turn() -> None:
        nonlocal _server_turn_id
        tid = _server_turn_id or str(getattr(eng, "current_turn_id", "") or "")
        if tid:
            _abandoned_turns.add(tid)
        _server_turn_id = ""

    def _terminal_stale(ev: dict) -> bool:
        tid = str(ev.get("turn_id") or "")
        return _terminal_event_is_stale(tid, _server_turn_id, _abandoned_turns)

    # 委托子系统：assist.request → done / fetch / canceled。
    # _am 是连接级的（每个 rtc_loop 一个实例），但 _tasks/_active 挂在类上
    # （进程级），重连后旧任务继续跑完。
    async def _refresh_prompt():
        """把新落盘的资料拼进系统提示；下一轮起生效，不新开一轮。"""
        try:
            base = build_prompt(sess, persona_prompt())
            await eng._send({"event": EV_SESSION_CONFIG_PATCH, "prompt": base})
            log("本场资料已补进提示（%d 字）", len(base), kind=KIND_SESSION)
        except Exception as e:
            log("补提示失败：%s", e, kind=KIND_SESSION, warn=True)

    _am = AssistManager(eng, turn, sess, refresh_prompt=_refresh_prompt)

    async def _watch_turn(tid):
        """这一轮卡住就强制收尾：不让 turn.answering 把后面的轮次全吞掉。"""
        while True:
            await asyncio.sleep(TICK_S)
            if not turn.answering or turn.id != tid:
                return
            now = time.monotonic()
            why = stall_reason(
                now=now, turn_t0=turn.t0, first_audio=turn.first_audio,
                last_delta=turn.last_delta,
                last_audio=ACT.get("last_audio", turn.first_audio),
                last_user_speech=ACT.get("last_user_speech", 0.0),
                assist_pending=_am.oldest() is not None,
                awaiting_engine=turn.awaiting,
                turn_stall=TURN_STALL, turn_timeout=TURN_TIMEOUT)
            if why is None:
                continue
            log("这一轮卡住（%s），重开：%0.1fs", why, now - turn.t0, kind=KIND_ALERT, warn=True)
            _am.drop("看门狗收尾")
            _abandon_turn()
            turn.reset()
            _ans.clear()
            sess.cut = True
            played = sess.played_or_last()
            sess.end_turn()
            try:
                await eng.cancel(played_ms=played, reason="client_cancel")
            except Exception:
                pass
            try:
                sess.play_end()
            except Exception:
                pass
            await emit({"type": "ai_done", "timeout": True})
            return

    async def begin_turn(said: str = "") -> bool:
        """开一轮：只由服务端的开轮信号调用。

        `session.state responding` 或兜底的 `response.created` 到达时进入；
        状态机保证只有第一条能扣扳机，后到的看到 turn.answering/busy() 就返回
        False。这样不存在第二条 trigger。
        """
        if turn.answering or (sess.busy() and sess.turn_state != "waiting") or current_phase() != "live":
            return False
        if is_muted(sess) or is_watching():
            return False
        _was_hold = bool(ACT.get("hold_once"))
        if _floor() == "human" or _hold():
            if _was_hold and not ACT.get("hold_once"):
                # 「这一轮别接」已被消费（挡掉了这轮），通知前端复位按钮高亮。
                await emit({"type": "directive", "name": "hold",
                            "state": "off", "label": ""})
            return False
        turn.begin(time.monotonic())
        sess.begin_turn()
        if said:
            ACT["last_trigger_text"] = said
            ACT["last_trigger_at"] = time.monotonic()
        _wt = asyncio.create_task(_watch_turn(turn.id))
        _turn_tasks.add(_wt)
        _wt.add_done_callback(_turn_tasks.discard)
        await emit({"type": "turn", "state": "start", "turn_id": turn.id})
        return True

    def _abort_turn_for_text():
        """ASR 在途/没有 response 的轮次：取消 ack 后直接作废，进入文本轮。"""
        _abandon_turn()
        turn.reset()
        _ans.clear()
        sess.end_turn()

    async def _release_waiting(reason: str) -> bool:
        """等待中的回合没有回答（语气词/空转写）：不要占着麦克风等 20s。"""
        if sess.turn_state != "waiting":
            return False
        _abandon_turn()
        turn.reset()
        _ans.clear()
        sess.end_turn()
        sess.cut = False
        log("等待中的回合作废（%s），重开麦克风", reason, kind=KIND_STREAM)
        await emit({"type": "ai_done", "empty": True})
        return True

    async def _start_text(text: str) -> bool:
        """文字轮：直接发 text + finish_text，**不切 input 模式**。

        常开流按 ``input=both`` 建立（语音 + 键盘并行），所以键盘提交不需要
        先 patch 成 text、结束后也不用切回 audio —— 麦克风一直在听。
        键盘是「一次提交」：一次 finish_text 只触发一次决策，不累积。

        v5：不在发送前 begin_turn —— 服务端可能判 none，那样不会有任何事件。
        轮次等 session.state/response.created。
        """
        nonlocal _text_pending
        _text_pending = None
        sess.cut = False
        if is_muted(sess) or is_watching() or _floor() == "human" or _hold() or current_phase() != "live":
            log("文字输入未进主会话（当前阶段/策略不可打断）", kind=KIND_STREAM, warn=True)
            await emit({"type": "directive", "name": "note",
                        "state": "off", "label": "文字未送达"})
            return False
        try:
            await eng._send({"event": EV_TEXT, "text": text})
            # 回答期间键盘提交也是打断候选：带上端侧时间和真实播放位置，
            # 服务端才能用 client_played 切，而不是按已发送量估（clock 协商后）。
            await eng.finish_text(
                client_time_ms=(_clock.t_ms()
                                if _clock is not None and _clock.available()
                                else None),
                played_ms=sess.played_or_last())
        except Exception as e:
            log("文字输入发送失败：%s", e, kind=KIND_ALERT, warn=True)
            sess.end_turn()
            return False
        log("文字输入 → 主会话：%r（%d 字）", text[:30], len(text),
            kind=KIND_HEARD)
        return True

    async def _barge_text(text: str) -> None:
        """文字抢占：空闲直接进；回答/ASR 中先 cancel，等终止再进。"""
        nonlocal _text_pending, _text_cancel_at, _ignore_asr_until
        if _text_pending:
            # 已经有一次文字在等取消：新的覆盖旧的，只保留最后一次输入。
            _text_pending = text
            return
        if not (turn.answering or sess.busy()):
            await _start_text(text)
            return
        _text_pending = text
        _text_cancel_at = time.monotonic()
        # 只挡「取消前已经在途」的那段 ASR（通常 1s 内到）；input=both 之后
        # 麦克风一直开着，窗口开太长会把用户接着说的话一起吞掉。
        _ignore_asr_until = _text_cancel_at + 1.5
        sess.cut = True
        played = sess.played_or_last()
        try:
            # 协议只认 barge_in / client_cancel（rtc.md §9.2），别的值服务端
            # 一律归一成 client_cancel。「打字抢占」是用户主动插话 → barge_in；
            # 本地日志仍叫「文字抢占」，区别留在端侧。
            await eng.cancel(played_ms=played, reason="barge_in")
            log("文字抢占：已请求取消当前轮（played=%sms）", played, kind=KIND_STREAM)
        except Exception as e:
            log("文字抢占 cancel 失败：%s，直接进文本轮", e, kind=KIND_ALERT, warn=True)
            _abort_turn_for_text()
            await _start_text(text)

    def _set_finish_sent(v: bool) -> None:
        nonlocal _finish_sent
        _finish_sent = v
        if v and not turn.answering:
            sess.turn_state = "waiting"

    # Phase 1：音频泵搬进 app/turn/pump.py；回合状态机仍留在本函数。
    _pump_impl = AudioPump(q, vad, eng, sess,
                           note_speech=_note_speech,
                           get_answering=lambda: turn.answering,
                           set_finish_sent=_set_finish_sent)
    pump_task = asyncio.create_task(_pump_impl.run())

    def _pump_done(t):
        # 泵静默死掉 = 麦克风还在收、引擎永远收不到音频，日志里却什么都没有。
        if t.cancelled():
            return
        e = t.exception()
        if e is not None:
            log("音频泵异常退出：%r", e, kind=KIND_ALERT, warn=True)

    pump_task.add_done_callback(_pump_done)
    log("音频泵已启动（VAD=%s）", "off" if vad is None else type(vad).__name__,
        kind=KIND_STREAM)
    # 重连补报：上一条连接里 done 过、但结果还没被取回的，再报一次（幂等）。
    if _am.pull_ok():
        spawn(_am.replay_done())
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
                # v5 静默决策：交完转写后迟迟没有 created/state，就当 none 收场。
                if _pending_decision and now - _pending_decision > cfg.decision_grace:
                    log("服务端未应答（none/空转）：%.1fs 内没有 created，保持聆听",
                        now - _pending_decision, kind=KIND_STREAM)
                    _pending_decision = 0.0
                    if sess.turn_state == "waiting":
                        sess.end_turn()
                    # 「听了、想了、决定不接话」—— 这是只有 RTC 决策层知道的一瞬，
                    # 头像闪一下 decide，观众才知道她不是没听见，是选择沉默。
                    await emit({"type": "decide", "state": "none"})
                try:
                    from show.recorder import current_session
                    if current_session()["id"] != sid or \
                            current_phase() not in ("live", "pause"):
                        log("换场次/收场：关掉旧会话", kind=KIND_SESSION)
                        return
                except Exception:
                    pass
                # 主动续期：只在**真正安静**时退出（supervisor 会立刻重连）。
                #
                # 「安静」不能只看人声：回答/委托期间麦克风是闭着的，
                # last_voice 必然一直不动；只看它会把长回合掐掉。
                if turn.answering or sess.busy() or _am.pending():
                    # 引擎占着这一轮、本地却早没有回合、也没有在等的委托：
                    # 这是 assist 被取消/打断后网关偶尔没退回 listening 的烂状态。
                    # 之后所有输入都会被 input_ignored（转写出来了她不回），
                    # 而且 busy 会把主动续期一起挡住，只能等平台踢线（实测 198s）。
                    if sess.busy() and not turn.answering and not _am.pending():
                        _busy_since = _busy_since or now
                        if now - _busy_since > ENGINE_STUCK_S:
                            log("引擎卡在 %s %.0fs（本地已无回合），强制重连",
                                sess.turn_state, now - _busy_since,
                                kind=KIND_ALERT, warn=True)
                            try:
                                await eng.close()
                            except Exception:
                                pass
                            return
                    else:
                        _busy_since = 0.0
                    # 回合没结束：绝不重连（会把回答掐掉）。但一直静音的话
                    # 服务端 60s 就 input_timeout —— 发一帧 20ms 静音顶一下
                    # 它的 input 时钟。服务端此刻不在听，这帧会被丢掉。
                    if now - max(sess.eng_last_at, ACT.get("last_audio", 0.0),
                                 ACT.get("last_play", 0.0),
                                 sess.last_voice, _keepalive_at) > KEEPALIVE_S:
                        try:
                            await eng.push_audio(b"\x00" * 640)
                            _keepalive_at = now
                            log("静音保活，顶住会话（%.0fs 没上行）",
                                now - sess.last_voice, kind=KIND_SESSION)
                        except Exception:
                            pass
                    continue
                _busy_since = 0.0
                # 现在的口径：没人说话 + 没有在跑的回合 + 没有在等的委托
                # + 引擎也没有新事件（含下行音频），四个都满足才算安静。
                quiet_since = max(sess.last_voice, sess.eng_last_at,
                                  ACT.get("last_audio", 0.0),
                                  ACT.get("last_play", 0.0))
                if (now - quiet_since > IDLE_REFRESH_S
                        and not (turn.answering or sess.busy() or _am.pending())):
                    log("空闲 %.0fs，主动续期（换一条新会话）", now - quiet_since,
                        kind=KIND_SESSION)
                    # 退出去之前必须**把这条会话关掉**。supervisor 重连时看到
                    # 连接还活着就会复用（刷新页面要的正是这个行为），平台照样
                    # 按「60s 没收到上行」踢线；而如果只丢引用不关，云端那条
                    # 会话会一直挂到空闲超时 —— 面板上就是一串僵尸会话。
                    try:
                        await eng.close()
                    except Exception:
                        pass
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
                if not turn.answering:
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
                turn.awaiting = False
                if not turn.first_audio:
                    turn.first_audio = time.monotonic()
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
            if name == EV_SESSION_STATE:
                phase = str(ev.get("phase") or "")
                _tid = str(ev.get("turn_id") or "")
                if _tid and _tid in _abandoned_turns:
                    log("忽略旧轮 session.state %s（turn_id=%s）", phase, _tid,
                        kind=KIND_STREAM)
                    continue
                if _tid and phase in (PHASE_RESPONDING, PHASE_AWAITING):
                    _server_turn_id = _tid
                sess.session_phase = phase
                sess.pending_tools = int(ev.get("pending_tools") or 0)
                # 把引擎的语义相位透传给头像：awaiting=求助导演查资料、
                # responding=思考/说话、listening=回到聆听。这是头像区别于
                # 音量计的关键 —— 音频波形表达不了的「心思」，只有这里知道。
                await emit({"type": "phase", "phase": phase})
                if phase == PHASE_RESPONDING:
                    _pending_decision = 0.0
                    if not turn.answering:
                        # v5：服务端开一轮 = 这一句不是 none。轮次从这里开始。
                        # 先 begin_turn 再 mark_responding —— begin_turn 会看 busy()，
                        # 反过来会把这一轮挡在门外。
                        await begin_turn("")
                    sess.mark_responding()
                elif phase == PHASE_AWAITING:
                    # 委托等待期：这一轮还活着，只是停在等 assist.result。
                    if turn.answering:
                        sess.turn_state = "awaiting"
                elif phase == PHASE_LISTENING:
                    _pending_decision = 0.0
                    if turn.answering:
                        turn.answering = False
                        turn.id = 0
                        sess.end_turn()
                    elif sess.turn_state == "waiting":
                        sess.end_turn()
                    sess.cut = False
                continue
            if name == EV_RESPONSE_CREATED:
                # 引擎已确认进入回答：状态 waiting → responding。
                _tid = str(ev.get("turn_id") or "")
                if _tid and _tid in _abandoned_turns:
                    log("忽略旧轮 response.created（turn_id=%s）", _tid,
                        kind=KIND_STREAM)
                    continue
                _pending_decision = 0.0
                if not turn.answering:
                    # 兜底：有的路径只发 created 不发 session.state。
                    # 必须在 mark_responding 之前：begin_turn 会检查 busy()。
                    await begin_turn("")
                if _tid:
                    _server_turn_id = _tid
                sess.mark_responding()
                continue
            if name == EV_RESPONSE_AUDIO_STARTED:
                sess.mark_responding()
                # protocol v2：第一片 PCM 前的标记。真正的 played_ms 以
                # 浏览器上报为准；这里只记服务端时间，供日志/健康归因。
                sess.audio_started_at = time.monotonic()
                continue
            if name == EV_INPUT_IGNORED:
                log("引擎忽略了输入：reason=%s dropped=%sms/%s字",
                    ev.get("reason"), ev.get("dropped_ms"),
                    ev.get("dropped_text_chars"), kind=KIND_STREAM, warn=True)
                continue
            if name == EV_CLOCK_ACK:
                # 服务端确认绑定了时钟域；之后 ping/pong 才建立映射。
                was = bool(getattr(eng, "clock_bound", False))
                eng.clock_bound = True
                if not was:
                    log("时钟已对齐（clock_id=%s，server_ms=%s）",
                        ev.get("clock_id"), ev.get("server_mono_ms"),
                        kind=KIND_SESSION)
                    # 重连立即同步一次，别等满 15s 才拿到第一组 offset。
                    if _clock is not None:
                        _clock_ping_n += 1
                        try:
                            await eng.clock_ping("p%d" % _clock_ping_n,
                                                 _clock.t_ms())
                        except Exception:
                            pass
                continue
            if name == EV_CLOCK_PONG:
                # 每 15s 一次，只用来维持 ClockMap；不进业务、不打日志。
                continue
            if name == EV_CANCEL_ACK:
                log("cancel.ack active=%s state=%s already=%s",
                    ev.get("active"), ev.get("state"),
                    ev.get("already_canceled"), kind=KIND_STREAM)
                if _text_pending and ev.get("active") is False:
                    # ASR 在途/空闲时 cancel 只回 ack；作废旧轮，进入文本轮。
                    _abort_turn_for_text()
                    await _start_text(_text_pending)
                continue
            if name in (EV_TEXT, EV_FINISH_TEXT) and (
                    time.monotonic() < _ignore_asr_until):
                # 文字抢占前在途的 ASR 会迟到；不能让它再形成一轮。
                log("文字抢占：忽略取消前的旧 ASR：%s", name, kind=KIND_STREAM)
                continue
            if name == EV_TEXT:
                ACT["last_asr"] = time.monotonic()
                await _emit_asr(emit, ev.get("text", ""), False, _attribution_now())
            elif name == EV_FINISH_TEXT:
                sess.cut = False          # 新的一轮，恢复播放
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

                # 回声防御：如果引擎把「她自己上一句回答」当成用户发言发回来，
                # 就忽略 —— 否则会陷入自问自答，而且会污染字幕/记录/翻图。
                if is_echo(said, ACT.get("last_ai_said")):
                    log("忽略回声：%r 是她自己的回答，不是用户说话", said[:20], kind=KIND_HEARD)
                    await _release_waiting("回声")
                    continue

                filler = is_filler(said)
                _attr = _attribution_now()
                await _emit_asr(emit, said, True, _attr, filler)

                # 语气词：不算一轮有效发言。端点由本地 VAD 与云端 finish_text
                # 共同判定 —— 纯语气词进来就静默，不扣扳机。
                if filler:
                    log("语气词：%r%s", said[:12],
                        "（VAD 已扣，云端静默）" if turn.answering else "", kind=KIND_HEARD)
                    R.emit("user.filler", text=said)      # 单独记，别混进"说过的话"
                    if not await _release_waiting("语气词") and not turn.answering:
                        await emit({"type": "ai_done", "empty": True})
                    continue
                if said:
                    ACT["last_heard"] = said
                    _record_said(said, R, _attr)
                    # 留一段最近 10 秒的现场音频，出怪话时可以回听。
                    _mic_dump_async(sess)
                    log("转写：%r（她当时%s说话）", said[:30],
                        "正在" if sess.speaking else "没在", kind=KIND_HEARD)

                # 同一句话被云端延迟重复上报时别再扣 —— 否则她会答两遍。
                dup = (said and said == ACT.get("last_trigger_text")
                       and time.monotonic() - ACT.get("last_trigger_at", 0) < 4.0)
                if dup:
                    log("重复端点，忽略：%r", said[:16], kind=KIND_HEARD)
                if turn.answering and not dup:
                    # 本地 VAD 已经扣过扳机；finish_text 只补转写，不触发。
                    log("本轮已扣过扳机，finish_text 只记转写", kind=KIND_STREAM)
                if not turn.answering and not dup:
                    # finish_text ≠ 开一轮：LLM 可能判 none（空转/垫话），
                    # 服务端一个事件都不发。绝不能在这里自己 begin_turn，
                    # 否则会变成一条假的「没有出声」。
                    if not _finish_sent:
                        _finish_sent = True
                        try:
                            await eng.trigger()
                        except Exception as e:
                            # 触发器失败 = 这句不会有人接：必须留日志，
                            # 否则只剩用户说了一句、然后没有下文，排查时完全断线。
                            log("开轮失败（文本转写）：%s", e,
                                kind=KIND_ALERT, warn=True)
                    # 记下“已交给服务端”的这句，重复上报时能认出来。
                    ACT["last_trigger_text"] = said
                    ACT["last_trigger_at"] = time.monotonic()
                    _pending_decision = time.monotonic()
                    if sess.turn_state == "listening":
                        sess.turn_state = "waiting"
                    log("转写已交服务端，等应答（none 则静默）", kind=KIND_STREAM)
            elif name == EV_LLM_DELTA:
                if is_muted(sess) or current_phase() != "live":
                    continue
                turn.awaiting = False
                turn.last_delta = time.monotonic()
                piece = ev.get("text") or ev.get("delta") or ""
                _ans.append(piece)
                await emit({"type": "ai_text", "text": piece})
            elif name == EV_ASSIST_REQUEST:
                # v5：delegate 委托单。task 直接在本帧里。
                # 关键：这里**不能 await**——一次委托 10–30 秒，堵住 recv 循环
                # 会让 cancel.ack / response.done / 音频全部排队，最后被看门狗误杀。
                call_id = ev.get("id") or ""
                task_text = (ev.get("task") or "").strip()
                # deadline_ms 只是引擎自己的等待上限，端侧不据此截断：
                # 查到一半被杀比慢几十秒贵得多。
                log("委托求助（%s）：%s", call_id[:8] or "-",
                    (task_text or "?")[:40], kind=KIND_TOOL)
                await emit({"type": "ai_text", "text": ""})   # 保活，不算回答
                if not call_id:
                    call_id = "local-%d" % int(time.monotonic() * 1000)
                pull = bool((ev.get("result_mode") or "") == "pull")
                pull = pull and _am.pull_ok()
                if pull and call_id:
                    _job = _am.task(call_id)
                    if _am.has(call_id) or (_job is not None and not _job.done()):
                        # 幂等：还在跑的同 id 请求不重复执行，等这一份 done 就行。
                        log("委托重复请求（%s）仍在跑，忽略", call_id[:8],
                            kind=KIND_TOOL)
                        continue
                    if _am.at_capacity():
                        log("委托并发已满（%d），回 busy", AssistManager._active,
                            kind=KIND_TOOL, warn=True)
                        await _am.send_done(call_id, status="error",
                                            summary="当前任务排队已满",
                                            has_content=False,
                                            reset_turn=turn.answering,
                                            expected_turn=turn.id)
                        continue
                if pull:
                    # 幂等（契约 §5.3）：同一 id 重发不重复执行，直接复用已存结果。
                    try:
                        from show import delegation
                        _rec = delegation.get(call_id)
                    except Exception:
                        _rec = None
                    if _rec is not None:
                        log("委托重复请求（%s），复用已存结果", call_id[:8],
                            kind=KIND_TOOL)
                        _am.register(call_id, pull=True)
                        await _am.send_done_rec(call_id, _rec,
                                               reset_turn=turn.answering,
                                               expected_turn=turn.id)
                        continue
                _am.register(call_id, pull)
                _am.spawn(call_id, task_text, pull)

            elif name == EV_ASSIST_FETCH:
                # 快路径：查表 + 切片 + 回包。不能排在任何长任务后面。
                await _am.serve_fetch(ev)

            elif name == EV_ASSIST_CANCELED:
                # 引擎放弃这个委托（超时/打断/断线）：**不杀 DSH 进程**。
                # 它是查资料，不是这一轮的附属品 —— 查到的东西下一句还用得上。
                # 只是把它从「这一轮」摘下来，完成后再落盘（AssistManager.run）。
                cid = ev.get("id") or ""
                _canceled = _am.pop(cid)
                _was_pull = bool(_canceled is not None and _canceled.get("pull"))
                if not _was_pull and _canceled is None and _am.pull_ok():
                    # 结果已经 done 过了才收到取消：也要按终态处理（契约 §5.3）。
                    try:
                        from show import delegation
                        _was_pull = delegation.exists(cid)
                    except Exception:
                        _was_pull = False
                if _was_pull:
                    await _am.cancel_pull(cid)
                elif _canceled is not None:
                    # 引擎自己等满了（默认 120s），接下来它会播一句「没查到」。
                    # 看门狗从现在起重新计时，别把这句话当成「一直没出声」掐掉。
                    turn.t0 = time.monotonic()
                    log("委托转后台（引擎取消）：%s", cid[:8] or "?", kind=KIND_TOOL)

            elif name == EV_RESPONSE_CANCELED:
                if _terminal_stale(ev):
                    log("忽略旧轮 response.canceled（turn_id=%s）", ev.get("turn_id"),
                        kind=KIND_STREAM)
                    continue
                _server_turn_id = ""
                # 被打断：protocol v2 的 truncated_text 是「已播前缀」，
                # 比我们自己攒的 _ans（可能包含没播出的文字）更准。
                #
                # 这里不把 cut 置 True。WS 是保序的：服务端发 canceled
                # 之前已经把它要发的旧轮音频全发完了，canceled 之后再到的
                # 音频只能属于下一轮。若在这里置 True，打断后服务端开的新轮
                # （barge-in 语义：cancel 同一决策里就开新轮）走 begin_turn，
                # 而 begin_turn 不复位 cut → 新轮音频全被 rtc_loop 丢掉，
                # 页面上只剩 llm.delta 的文字，听不到声音。
                # 客户端自己发起 cancel 的窗口（_barge_text / _watch_turn /
                # 只听不说 / 掐断未经请求的音频）仍然在发 cancel 前置 True。
                turn.answering = False
                turn.awaiting = False
                _pending_decision = 0.0
                turn.first_audio = 0.0
                sess.play_end()   # canceled 是终止事件：立刻重开麦克风
                sess.end_turn()
                _am.drop("被打断")
                sess.audio_started_at = 0.0
                sess.audio_end_ms = int(ev.get("audio_end_ms") or 0)
                sess.dropped_input_ms = int(ev.get("dropped_input_ms") or 0)
                sess.cancel_requested_ms = ev.get("requested_played_ms")
                sess.cancel_estimate_ms = ev.get("played_estimate_ms")
                sess.cancel_buffered_ms = ev.get("buffered_ms")
                sess.cancel_clamped = bool(ev.get("clamped"))
                _mute_cut = False
                cut = (ev.get("truncated_text") or "").strip()
                spoken = cut or "".join(_ans)
                if spoken:
                    ACT["last_ai_said"] = spoken[:200]
                    R.emit("ai.interrupted", text=spoken)
                    _ans.clear()
                    if cut:
                        # 用已播前缀替换页面上「生成了但没播出去」的部分。
                        await emit({"type": "ai_cut", "text": cut})
                log("被打断：played=%sms source=%s approx=%s 保留 %d 字 dropped=%sms",
                    ev.get("audio_end_ms"), ev.get("audio_end_ms_source"),
                    ev.get("truncated_approximate"), len(spoken),
                    ev.get("dropped_input_ms"), kind=KIND_SESSION)
                # 被打断：独立于 ai_done 的一瞬，头像闪一下「被打断」，
                # 别让它和「正常说完」混成一个表情。
                await emit({"type": "interrupted"})
                await emit({"type": "ai_done", "canceled": True})
                if _text_pending:
                    await _start_text(_text_pending)
            elif name in (EV_RESPONSE_DONE, EV_DONE):
                # 服务端收尾可能是 response.done，也可能补一个 done；都算这轮结束。
                if _terminal_stale(ev):
                    log("忽略旧轮 %s（turn_id=%s）", name, ev.get("turn_id"),
                        kind=KIND_STREAM)
                    continue
                _server_turn_id = ""
                was = turn.answering
                turn.answering = False
                turn.awaiting = False
                _pending_decision = 0.0
                sess.end_turn()
                _am.drop("本轮结束")
                sess.audio_started_at = 0.0
                sess.audio_end_ms = int(ev.get("audio_end_ms") or 0)
                sess.dropped_input_ms = int(ev.get("dropped_input_ms") or 0)
                if sess.dropped_input_ms:
                    log("回答期间丢弃了 %dms 上行（服务端未收，需要时重发）",
                        sess.dropped_input_ms, kind=KIND_SESSION, warn=True)
                if ev.get("status") and ev.get("status") != "completed":
                    log("response.done status=%s canceled=%s",
                        ev.get("status"), ev.get("canceled"), kind=KIND_STREAM)
                sess.play_end()       # 音频/播放收尾，麦克风立刻开
                if _ans:
                    ACT["last_ai_said"] = "".join(_ans)[:200]
                _mute_cut = False
                if was:
                    if _ans:
                        _said = "".join(_ans)
                        lat = (int((turn.first_audio - turn.t0) * 1000)
                               if (turn.t0 and turn.first_audio > turn.t0) else None)
                        R.emit("ai.said", text=_said, ttfb_ms=lat)
                        try:
                            from show import view as _view
                            _view.note("半拍", _said)
                        except Exception:
                            pass
                        _ans.clear()
                    turn.t0 = turn.first_audio = 0.0
                    await emit({"type": "ai_done", "turn_id": turn.id})
                    ACT["last_ai_done"] = time.monotonic()
                    _spawn_motion(ACT.get("last_heard", ""), ACT.get("last_ai_said", ""), turn.id)
                else:
                    _ans.clear()
                if _text_pending:
                    await _start_text(_text_pending)
            elif name == EV_LLM_REASONING:
                # 推理过程文本（仅 send_reasoning=true 下发）；观测台不需要，静默放过。
                continue
            elif name == EV_AGENT_THINKING:
                # v5 只剩 deep 相位；观测台不需要，静默放过。
                continue
            elif name in ERROR_ALIASES:
                # v6 的结构化输入错误（input.rejected）以前会落到「未识别事件」，
                # 现场看着像引擎多说了个新事件。把 code/被拒事件单列出来。
                log("引擎拒绝输入：code=%s event=%s retryable=%s %s",
                    ev.get("code") or name, ev.get("event_name") or "-",
                    ev.get("retryable"), (ev.get("message") or "")[:120],
                    kind=KIND_ALERT, warn=True)
                continue
            else:
                # 不认识的引擎事件：限流记下来。云端加事件时，这里是唯一线索。
                _unknown = ACT.setdefault("unknown_events", {})
                _n = int(_unknown.get(name or "?", 0)) + 1
                _unknown[name or "?"] = _n
                if _n <= 3:
                    log("引擎事件（未识别）：%s %s", name or "?", str(ev)[:200],
                        kind=KIND_ALERT, warn=True)
    except Exception as e:
        # protocol v2 finish.retry_after_ms：交给 supervisor 做退避。
        hint = getattr(e, "retry_after_ms", None)
        if hint:
            ACT["rtc_retry_after_ms"] = int(hint)
        if getattr(e, "finish_code", "") == "replaced":
            # 同一个 conversation_id 被另一条连接接管了（双开/旧连接没死透）。
            # 这时**绝不能自动重连**：两个实例会互相顶，永远在抢。
            sess.rtc_stop = True
            log("会话被另一条连接接管（replaced）：本页停止自动重连",
                kind=KIND_ALERT, warn=True)
            try:
                await emit({"type": "log", "level": "err",
                            "msg": "会话被另一条连接接管（同 conversation_id），"
                                   "本页已停止重连；刷新或关掉重复的页面后重试"})
            except Exception:
                pass
        elif getattr(e, "finish_code", "") == "busy":
            # 同一 token 已有别的会话（或并发上限）：重试只会继续被拒，
            # 反而放大负载。按协议文档「busy：不自动重连」处理。
            sess.rtc_stop = True
            log("会话被拒（busy：同 token 已有别的会话/并发上限）：本页停止自动重连",
                kind=KIND_ALERT, warn=True)
            try:
                await emit({"type": "log", "level": "err",
                            "msg": "引擎会话被拒（busy/并发上限），本页已停止重连；"
                                   "稍后再试或关掉其它会话"})
            except Exception:
                pass
        elif getattr(e, "code", None) == 1000:
            # code 1000 = 服务端「正常关闭」（会话到期/空闲踢线），是平台的
            # 例行行为，不是故障。降级为 INFO，别让观测台满屏「错误」。
            log("会话到期（服务端正常关闭），准备重连", kind=KIND_SESSION)
        else:
            log("rtc_loop: %s", e, kind=KIND_ALERT, error=True)
    finally:
        # 任何退出路径（正常续期、service_error、连接中断）都必须把
        # turn_state 归位；否则 busy=True 会永久闭上麦克风，
        # 现象就是观测台「上行 0 帧/秒、闭麦丢弃很高」。
        turn.answering = False
        turn.t0 = turn.first_audio = 0.0
        _ans.clear()
        try:
            sess.end_turn()
            sess.cut = False
        except Exception:
            pass
        _am.drop("会话退出")
        pump_task.cancel()
        _clock_task.cancel()
        for _t in list(_turn_tasks):
            _t.cancel()
        sess.rtc_q = None
        # 不关：它是场次的会话，下一个连接还要接着用


async def open_listen_engine(trans: bool, src: str, tgt: str):
    """建聆听 lane 的引擎并开流，返回配置好的引擎。

    只记走 ``mode=transcribe``，翻译走 ``mode=translate``（逐句粒度）。服务端
    没有 ``capabilities.modes`` 时适配器自己退回旧路径，这里把退化说清楚。
    """
    from agentic_rtc.adapters.xknot_rtc import XknotRTC
    from agentic_rtc.protocol import (
        MODE_TRANSCRIBE, MODE_TRANSLATE, TRANSLATE_STYLE_SENTENCE)
    uri = getattr(ENGINE, "uri", "") if ENGINE is not None else ""
    tok = getattr(ENGINE, "token", "") if ENGINE is not None else ""
    if not uri:
        from app.config import cfg as _cfg
        uri, tok = _cfg.uri, _cfg.token
    if not uri or not tok:
        raise RuntimeError("没有引擎凭据")
    # ASR 语言必须给 auto：钉成翻译的源语言后，说的不是该语言就转不出来。
    # 聆听/翻译是本场固定的一条 lane，走 HUB 拿稳定的 conversation_id。
    eng = HUB.spawn("listen", lambda: XknotRTC(uri, tok, language=cfg.language))
    try:
        eff = await eng.open_stream(
            mode=MODE_TRANSLATE if trans else MODE_TRANSCRIBE,
            output="text",
            target_language=tgt if trans else None,
            source_language=src if trans else None,
            translate_style=TRANSLATE_STYLE_SENTENCE if trans else None,
            translate_prompt=_translate_prompt(src, tgt) if trans else None)
    except Exception:
        await HUB.release("listen", eng)
        raise
    if trans and eff != MODE_TRANSLATE:
        # 0.8 的老网关：退回「对话 + 翻译提示词」。句子会被决策核心过一遍
        # （可能判 none 而不翻），且写进本 lane 的 history。
        log("引擎没有 mode=translate（capabilities.modes=%s），"
            "退回对话式翻译：每句多一次决策，且可能被判成不翻",
            list(getattr(eng, "modes", ()) or ()), kind=KIND_ALERT, warn=True)
    return eng


async def translate_loop(ws, sess, emit, R):
    """专职聆听会话：转录/翻译模式下，麦克风只进这条。

    走服务端的编排模式（rtc.md §4.8），不再借 bypass_llm / 自拼翻译提示词：

      · 只记   → ``mode=transcribe``：只转写，不调 LLM/TTS，不写 history；
      · 翻译   → ``mode=translate`` + ``target_language``：翻译模板由服务端自带，
                 不拼人设、不带 history（不会把上一句译文当上下文往下偏）；
                 ``translate_style=sentence`` 让每个 ASR 定稿句立刻开翻，
                 首句译文远早于 finish_audio，同传才跟得上。

    老网关没有 ``capabilities.modes`` 时适配器自动退回旧行为（conversation +
    翻译提示词），这里只负责把「想要哪种模式」说清楚。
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
        bypass = not trans
        try:
            eng = await open_listen_engine(trans, src, tgt)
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
            vad = (await asyncio.to_thread(build_detector, _vc, backend=_vb)
                   if cfg.vad_backend != "off" else None)
            if vad is not None:
                sess.vad_hop_ms = vad.hop_ms
            # 聆听 lane 自己的回合状态，和主对话互不影响。
            turn = TurnState()
            _lp = ListenPump(q, vad, eng, sess, turn=turn, note_speech=_note_speech)
            pump_task = asyncio.create_task(_lp.run())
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
                    if name in ERROR_ALIASES or ev.get("error"):
                        log("引擎报错：%s", ev, kind=KIND_ALERT, warn=True)
                    elif name not in (EV_TEXT, EV_FINISH_TEXT, EV_LLM_DELTA,
                                      EV_RESPONSE_DONE, EV_RESPONSE_CANCELED, EV_DONE) \
                            and name not in _KNOWN_IGNORED_EVENTS:
                        # 没转写的时候，不认识的引擎事件是唯一的线索。
                        log("引擎事件（未识别）：%s", ev, kind=KIND_SESSION, warn=True)
                    if name == EV_TEXT:
                        # 识别健康度是两条 lane 共用的一个钟：聆听模式下麦克风
                        # 只进这条，talk lane 收不到 ASR；不在这里记，/__health
                        # 的 last_asr_age 会在整场聆听里一直涨。
                        ACT["last_asr"] = time.monotonic()
                        await _emit_asr(emit, ev.get("text", ""), False,
                                        _attribution_now())
                    elif name == EV_FINISH_TEXT:
                        said = (ev.get("text") or "").strip()
                        # 服务端要留一行：聆听模式只往页面发的话，
                        # 出问题时日志里查不到「到底听成了什么」。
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
                    elif name == EV_LLM_DELTA:
                        piece = ev.get("text") or ev.get("delta") or ""
                        if piece:
                            await emit({"type": "translation", "text": piece})
                    elif name in (EV_RESPONSE_DONE, EV_RESPONSE_CANCELED, EV_DONE):
                        turn.answering = False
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
                await HUB.release("listen", eng)
        await asyncio.sleep(0.3)


async def reset_context() -> None:
    """新的一场：清掉上一场留在缓存、挂起动作和对白痕迹里的东西。"""
    _SHOW["ts"] = 0.0
    _SHOW["text"] = ""
    _MEM["ts"] = 0.0
    _MEM["text"] = ""
    for k in ("last_ai_said", "last_trigger_text", "last_trigger_at",
              "last_asr", "last_ai_done", "last_audio", "audio_bytes",
              "unsolicited", "rtc_ready_at"):
        ACT.pop(k, None)
    ACT["last"] = time.monotonic()
    ACT["hold_once"] = False
    ACT["hold_guard"] = 0.0
    sess = ACT.get("sess")
    if sess is not None:
        try:
            sess.play_end()
            sess.speaking = False
            sess.cut = True
            sess.rtc_pre = []
            sess.tr_pre = []
        except Exception:
            pass
    await _broadcast({"type": "stop_play"})
    log("新的一场：上下文缓存/挂起动作已清", kind=KIND_SESSION)


async def nudge(ws, sess, emit):
    """导演点一下，让它自己接一句。

    直播常开流在跑时走 `session.inject`：把一句话注入当前会话，由 /rtc
    自己生成并播放，不另开引擎会话（同一 token 的常开流不能被第二条踢掉）。
    非直播期仍走临时 CHAT 会话，结果直接播并落记录。
    """
    if ENGINE is None or not ENGINE.caps.supports("chat"):
        return False
    # 给足上下文：没有话题它只能说「没什么可说的」。
    recent = ""
    try:
        from show.distill import prep_rows
        from show.recorder import current_session
        said = [r for r in prep_rows(current_session()["id"]) if r.get("who") == "王哥"]
        if said:
            recent = "刚才说的：" + said[-1].get("text", "")[:80] + "。"
    except Exception:
        pass
    if getattr(sess, "rtc_q", None) is None and current_phase() in ("live", "pause"):
        # 直播/暂停阶段常开流还没就绪：绝不能退回临时会话（第二条会话会踢断直播）。
        log("常开流未就绪，跳过主动发言（不另开会话）", kind=KIND_CUE)
        return False
    if getattr(sess, "rtc_q", None) is not None:
        eng = getattr(sess, "engine", None)
        if eng is None:
            return False
        if sess.busy() or sess.session_phase not in ("", PHASE_LISTENING):
            log("常开流非空闲（phase=%s busy=%s），跳过主动发言",
                sess.session_phase, sess.busy(), kind=KIND_CUE)
            return False
        if is_muted(sess) or is_watching() or ACT.get("hold_once"):
            return False
        hint = (recent + "王哥把话头递给你了。"
                "挑一个刚才提到的具体点，说一句你自己的判断，一句话。")
        try:
            await eng.session_inject(hint)
        except Exception as e:
            log("主动发言注入失败：%s", e, kind=KIND_CUE, warn=True)
            return False
        log("主动发言：已注入当前会话", kind=KIND_CUE)
        return True
    hint = (recent + "王哥有一会儿没说话了。"
            "挑一个刚才提到的具体点，说一句你自己的判断，一句话。"
            "如果确实没有可说的，只回一个「无」字。")
    req = TurnRequest(mode=Mode.CHAT, text=hint,
                      prompt=build_prompt(sess, persona_prompt()))
    R = recorder_get()
    turn_id = int(time.time() * 1000)
    await emit({"type": "turn", "state": "start", "reason": "proactive", "turn_id": turn_id})
    try:
        _, ans = await _pump(ws, req, emit, sess, R, "自述", turn_id=turn_id)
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
    return recorder.get("audio", "agentic-rtc")
