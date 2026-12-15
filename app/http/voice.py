# -*- coding: utf-8 -*-
"""
语音控制端点：health / interrupt / phase / mute / hold / subtitle / mic / busy / nudge / mic.wav / session。

依赖方向：http → turn → (audio, director)。
"""

from __future__ import annotations

import asyncio
import io
import time

from aiohttp import web

from app.config import cfg
from app.turn.core import (
    ACT, ENGINE, SHOW, KIND_ALERT, KIND_SESSION, SR_IN, VR_MIC_RE, _VERSION,
    _SafeLock, _broadcast, current_phase, log, tts_lock,
)
from app.turn.hub import HUB
from app.turn.engine import prewarm_show_stream
from app.turn.rtc import nudge, set_phase
from app.audio.peaks import WaveCursor


async def phase_endpoint(request):
    """按钮切阶段。和语音指令走同一条路：开播前提炼，下播前总结。"""
    try:
        data = await request.json()
    except Exception:
        data = {}
    ph = (data.get("phase") or "").strip()
    if ph not in ("prep", "live", "pause", "end"):
        return web.json_response({"ok": False, "why": "不认识的阶段"}, status=400)
    if current_phase() == ph:
        return web.json_response({"ok": True, "phase": ph, "unchanged": True})
    if ph == "prep" and current_phase() != "prep":
        return web.json_response(
            {"ok": False, "why": "已经开播了，回不到准备。要重新准备就新建一场"}, status=409)

    labels = {"prep": "准备", "live": "直播中", "pause": "暂停", "end": "结束"}

    # 恢复（pause→live）与首次开播（prep→live）走不同的过渡页：
    # 本场包在首次开播时已经提炼过，恢复别重新调研 —— DSH 一次要几十秒，
    # 会把「继续直播」拖成一分钟。
    is_resume = ph == "live" and current_phase() == "pause"

    # 开播的过渡页：三步。点下去就有东西看，别让人盯着空屏等提炼。
    # 第三步「连接引擎」在 set_phase 之后才亮，最后再压 2.4s 收尾 ——
    # 正好盖住「开播头两秒丢帧」那段说不了话的窗口。
    open_steps = (["确认本场身份", "恢复会话", "连接引擎"] if is_resume
                  else ["确认本场身份", "整理本场包与热词", "连接引擎"])

    async def _say_open(step: int, note: str = "") -> None:
        await _broadcast({"type": "busy", "on": True, "text": "即将开始",
                          "mode": "open", "steps": open_steps,
                          "step": step, "note": note})

    if ph == "live":
        # 身份不全不许开播：没标题没副标题，这场在历史里就是一个编号
        try:
            from show import schema as _sc
            from show.recorder import current_session as _cur
            _m = _cur()
            bad = _sc.problems(_m)
            log("开播校验：%s（title=%r subtitle=%r）", bad or "合规",
                _m.get("title"), _m.get("subtitle"), kind=KIND_SESSION)
            if bad:
                return web.json_response(
                    {"ok": False, "why": "；".join(bad),
                     "fix": "python3 live.py start \"标题\" \"副标题\""}, status=409)
        except Exception as e:
            log("身份校验跳过：%s", e, kind=KIND_ALERT, warn=True)

        open_note = ""
        await _say_open(0)
        await asyncio.sleep(0.15)      # 只留一帧，让页面画出第一步
        await _say_open(1)
        if is_resume:
            # 从暂停恢复：本场包（brief.md / cards）首次开播已写，重提炼会白等几十秒。
            log("从暂停恢复：跳过本场包提炼（首次开播已就绪）", kind=KIND_SESSION)
            open_note = "恢复直播"
        else:
            try:
                from show.distill import distill
                r = await distill()
                log("开播前提炼：%s", ("成功 %d 字" % r.get("chars", 0)) if r.get("ok") else r.get("why"), kind=KIND_SESSION)
                if not r.get("ok"):
                    open_note = "没有准备内容，这一场直接开播"
                    await _say_open(1, open_note)
            except Exception as e:
                log("提炼失败（继续开播）：%s", e, kind=KIND_ALERT, warn=True)
                open_note = "简报没提炼出来，先开播"
                await _say_open(1, open_note)

    if ph == "pause":
        sess = ACT.get("sess")
        try:
            if sess is not None:
                played = sess.played_ms()      # 先算再清零
                sess.play_end()
                sess.end_turn()
                sess.cut = True
                eng = getattr(sess, "engine", None)
                if eng is not None:
                    await eng.cancel(played_ms=played, reason="client_cancel")
            await _broadcast({"type": "stop_play"})
        except Exception as e:
            log("暂停取消失败：%s", e, kind=KIND_ALERT, warn=True)

    if ph == "end":
        # 收播要跑一次模型（实测量级 9–14s），是整套流程里最长的一段静默。
        # 台上不能干等：弹一张过程卡，按步推进，让人看得见「到哪一步了」。
        steps = ["收拢本场对白", "生成本场总结", "归档本场记忆", "翻开结束页"]

        async def _say(step: int, note: str = "") -> None:
            await _broadcast({"type": "busy", "on": True, "text": "正在收播",
                              "steps": steps, "step": step, "note": note})

        await _say(0)
        await asyncio.sleep(0.25)     # 第一步留一拍，看得见再往下走
        try:
            from show.distill import summarize_show

            async def _on_stage(name: str) -> None:
                if name == "generate":
                    await _say(1)
                elif name == "save":
                    await _say(1, "写完了，正在归档")

            r = await summarize_show(on_stage=_on_stage)
            if r.get("ok"):
                log("下播总结：%d 字", r["chars"], kind=KIND_SESSION)
            else:
                log("下播总结：%s", r.get("why"), kind=KIND_SESSION)
                await _say(1, "这一场没有可总结的对白")
            await _say(2)
            await asyncio.sleep(0.22)
            from show.memory import write_memory_file
            m = write_memory_file()
            log("本场记忆：%d 字（归档到 sessions/<id>/memory.md）", len(m or ""), kind=KIND_SESSION)
            await _say(3)
            await asyncio.sleep(0.3)
        except Exception as e:
            log("总结/记忆失败（不影响下播）：%s", e, kind=KIND_ALERT, warn=True)
            await _say(3, "这一步没过，直接翻页")

    # 开播预连：把手握（正常 0.5s、偶发 TLS 抖动 3s）放进过渡页，而不是
    # 切到 live 之后——那时页面已经开麦，抖动就是「开播没声」。
    ready = False
    if ph == "live":
        if ACT.get("leader") is not None:
            ready = await prewarm_show_stream()
        await _say_open(2, open_note or "正在接通声音")

    ok = await set_phase(ph)
    await _broadcast({"type": "directive", "name": "phase",
                      "state": "on" if ok else "bad",
                      "label": labels[ph] if ok else "切换失败"})
    log("按钮切阶段：%s", ph, kind=KIND_SESSION)
    if ph == "live":
        # 预连成功：流已经在了，留一拍让页面画出直播态就收遮罩；
        # 预连失败：等 2.4s 兜底，让 rtc_loop 自己重试。
        await asyncio.sleep(0.25 if ready else 2.4)
        await _broadcast({"type": "busy", "on": False})
    if ph == "end":
        # 先让结束页渲染出来，再收遮罩；否则会闪一下直播画面。
        await asyncio.sleep(0.35)
        await _broadcast({"type": "busy", "on": False})
    return web.json_response({"ok": bool(ok), "phase": ph})


def _mem_mb() -> float:
    """进程常驻内存（峰值）。直播跑久了看它有没有一路涨。"""
    try:
        import resource
        import sys as _sys
        v = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(v / (1024 * 1024) if _sys.platform == "darwin" else v / 1024, 1)
    except Exception:
        return 0.0


def _codec_health(eng) -> dict:
    """上行/下行编码的现场判据：配了什么、实际收发什么、为什么没切。"""
    up = getattr(eng, "uplink", None)
    down = getattr(eng, "downlink", None)
    return {
        "codec": getattr(up, "codec", None),
        "codec_want": getattr(up, "want", None),
        "codec_server": getattr(up, "server_codec", "") or None,
        "codec_reason": getattr(up, "reason", "") or None,
        "output_codec": getattr(down, "codec", None),
        "output_codec_want": getattr(down, "want", None),
        "output_codec_server": getattr(down, "server_codec", "") or None,
        "output_codec_reason": getattr(down, "reason", "") or None,
        "output_decode_errors": int(getattr(down, "errors", 0) or 0),
    }


def _engine_protocol(eng, cfg: dict) -> dict | None:
    """这条连接协商到了什么、实际在用什么（/rtc v6 握手 + 编排模式 + 编码）。"""
    if eng is None:
        return None
    return {
        "version": getattr(eng, "protocol_version", None),
        "features": sorted(getattr(eng, "features", set()) or []),
        "limits": dict(getattr(eng, "limits", {}) or {}),
        "configure_required": bool(getattr(eng, "configure_required", False)),
        "configured": bool(getattr(eng, "configured", False)),
        # 编排模式：modes 是服务端声明的支持面，stream_mode 是本条流实际生效的。
        "modes": list(getattr(eng, "modes", ()) or ()),
        "stream_mode": getattr(eng, "stream_mode", "") or None,
        "configure": cfg,
        "applied": dict(getattr(eng, "config_applied", {}) or {}),
        "session_request_id": getattr(eng, "session_request_id", "") or None,
        # 上行/下行编码：codec 是实际收发，want 是意愿，*_reason 说明降级原因。
        **_codec_health(eng),
        "unsupported": list(getattr(eng, "unsupported", []) or []),
        # audio_started 之前被丢的二进制帧：非 0 说明音频归属/时序有问题。
        "dropped_audio_frames": int(getattr(eng, "dropped_audio_frames", 0) or 0),
    }


def _recorder_status() -> dict:
    try:
        from show import recorder
        return recorder.status()
    except Exception:
        return {}


async def health_endpoint(request):
    """一眼看清语音通道死活。直播时排查用。"""
    sess = ACT.get("sess")
    leader = ACT.get("leader")
    _eng = SHOW.get("eng") or ENGINE
    _cfg = dict(getattr(_eng, "configure_payload", {}) or {}) if _eng is not None else {}
    _prompt = str(_cfg.pop("prompt", "") or "")
    if _prompt:
        _cfg["prompt_chars"] = len(_prompt)
        _cfg["prompt_head"] = _prompt[:120]
    try:
        from app.brain import stats as _brain_stats
        _dir_stats = _brain_stats()
    except Exception:
        _dir_stats = None
    # 导演台点名的音源：舞台页刷新后靠它重开麦克风（见 mic_device_endpoint）。
    try:
        from app import state as _st
        _want_mic = str(_st.read().get("micDevice") or "")
    except Exception:
        _want_mic = ""
    st = {
        "leader": leader is not None,
        "clients": len(ACT.get("clients") or {}),
        "stream": bool(sess is not None and getattr(sess, "rtc_q", None) is not None),
        "stream_age": (round(time.monotonic() - ACT.get("rtc_ready_at", 0), 1)
                       if ACT.get("rtc_ready_at") else None),
        "engine": (_eng.name if _eng is not None else None),
        "engine_protocol": _engine_protocol(_eng, _cfg),
        # 中台当前开着的每条会话（lane → conversation_id / ready / resumed）。
        # 看板上一排「可续」卡片时，先看这里是不是同一场开了多条裸连。
        "lanes": HUB.snapshot(),
        "phase": current_phase(),
        "version": _VERSION,
        "mem_mb": _mem_mb(),
        "recorders": _recorder_status(),
        "config": cfg.dump(),
        "reconnects": ACT.get("rtc_reconnects", 0),
        # 导演（DSH）调用账本：成功/超时/取消/最近耗时。观测台据此判断
        # 「答得慢」是导演慢、还是我们自己超时降级了。
        "director": _dir_stats,
        "last_asr_age": (round(time.monotonic() - ACT.get("last_asr", 0), 1)
                         if ACT.get("last_asr") else None),
        "last_ai_done_age": (round(time.monotonic() - ACT.get("last_ai_done", 0), 1)
                             if ACT.get("last_ai_done") else None),
        # 出不出声，这几个数就能判断
        "last_audio_sent_age": (round(time.monotonic() - ACT.get("last_audio", 0), 1)
                                if ACT.get("last_audio") else None),
        "audio_bytes_sent": ACT.get("audio_bytes", 0),
        "player": ACT.get("player"),
        # 上行有没有真的送到引擎。只有客户端帧数、没有这一组数的时候，
        # "说了话但没转写"就分不清是没送出去还是引擎没回话。
        "uplink": ({
            "pushed": getattr(sess, "up_pushed", 0),
            "drops": getattr(sess, "up_drops", 0),
            "gated": getattr(sess, "up_gated", 0),
            "gated_noise": getattr(sess, "up_gated_noise", 0),
            "last_push_age": (round(time.monotonic() - sess.up_last_push, 1)
                              if getattr(sess, "up_last_push", 0) else None),
            "engine_events": getattr(sess, "eng_events", 0),
            "turn_state": getattr(sess, "turn_state", "listening"),
            # 上行帧头版本与最近一帧的采集时刻（v2 才有采集时刻）。
            "mic_hdr": (sess.mic.stats.get("hdr") if sess is not None else None),
            "mic_frames": (sess.mic.frames if sess is not None else None),
            "queued": (getattr(sess, "up_queued", 0) if sess is not None else None),
            "mode": (getattr(sess, "mode", None) if sess is not None else None),
            "mic_cap_ms": (sess.mic.last_cap_ms if sess is not None else None),
            "last_seg": getattr(sess, "last_seg", None),
            "busy": bool(sess.busy()),
            "last_event": getattr(sess, "eng_last_name", "") or None,
            "last_event_age": (round(time.monotonic() - sess.eng_last_at, 1)
                               if getattr(sess, "eng_last_at", 0) else None),
        } if sess is not None else None),
        # 按连接列出：两个标签页同时开着时，只有 leader 的音频有意义；
        # 上面 mic 数只看 leader，这里逐条对照，才看得出是谁在刷 zero_ratio。
        "conns": [{
            "cid": getattr(s, "cid", 0),
            "client_id": getattr(s, "client_id", "") or None,
            "leader": (w is leader),
            "device": getattr(s, "mic_device", "") or None,
            "frames": getattr(s, "mic", None).frames if getattr(s, "mic", None) else 0,
            "zero_ratio": round(getattr(s, "mic", None).zeros /
                                max(1, getattr(s, "mic", None).frames), 3)
                          if getattr(s, "mic", None) else 0,
            "dbfs": getattr(s, "mic", None).report().get("dbfs_median")
                    if getattr(s, "mic", None) else None,
            "pushed": getattr(s, "up_pushed", 0),
        } for w, (s, _e) in (ACT.get("clients") or {}).items()],
        # 上行体检：这些数为 0 才正常
        "mic": (dict(sess.mic.report(),
                     device=getattr(sess, "mic_device", "") or None,
                     # 导演台点的那台。和 device（这一页实际开着的）分开：
                     # 舞台页还没重开、或者换到别的机器上时，两者会不一样。
                     want=_want_mic or None,
                     # 页面能看见的输入设备（带权限后才拿得到 label）。导演台的
                     # 下拉靠它填，服务端自己枚举不了麦克风。
                     devices=list(getattr(sess, "mic_devices", []) or []),
                     gain_db=getattr(sess, "mic_gain_db", None),
                     virtual=bool(VR_MIC_RE.search(getattr(sess, "mic_device", "") or "")))
                if sess is not None and getattr(sess, "mic", None) is not None
                else ({"want": _want_mic} if _want_mic else None)),
        # 浏览器实际授予的 AEC/NS/AGC。和 enhance.stats 一起看，才知道
        # 哪一段是浏览器 NS 干的、哪一段是服务端谱减干的。
        "client_caps": (getattr(sess, "client_caps", None) or None
                        if sess is not None else None),
        # 客户端电平链路观测（dBFS）：raw=采集（48k，已过 AEC/NS）、
        # up=降采样后的 16k；和 mic.dbfs_now（服务端收包）、
        # enhance.out_dbfs_now（前处理后）拼成完整上行对照。都不含服务端 AGC。
        "client_levels": ({
            "raw_dbfs": getattr(sess, "client_raw_dbfs", None),
            "up_dbfs": getattr(sess, "client_up_dbfs", None),
        } if sess is not None else None),
        # VAD 实际后端：配置写 silero 不代表真的跑上了 silero。
        "vad": ({
            "requested": getattr(sess, "vad_requested", None) or cfg.vad_backend,
            "actual": getattr(sess, "vad_actual", None) or "energy",
            # 每个布尔判决覆盖的毫秒数：silero 32 / energy 20。
            # 端点 VAD 还没建（准备阶段）时，先借前处理链的 hop —— 两者
            # 用同一个实际后端，hop 必然一致。
            "hop_ms": (getattr(sess, "vad_hop_ms", None)
                       or (getattr(sess.enhancer, "hop_ms", None)
                           if getattr(sess, "enhancer", None) is not None else None)),
            # off 只关端点判定；前处理里的门控 VAD 仍会跑。
            "endpoint": cfg.vad_backend != "off",
        } if sess is not None else None),
        # 前处理压掉了多少帧。None = 谱减层没接（AUDIO_ENHANCE=off），
        # 但下面的 noise_gate 仍会在跑 —— 想彻底透传要再把 NOISE_GATE_DB 设到 -120。
        "enhance": (getattr(sess.enhancer, "stats", None)
                    if sess is not None and getattr(sess, "enhancer", None) is not None
                    else None),
        # 帧级静音门（和谱域门控分开记账，避免两个 gated 指标互相污染）。
        "noise_gate": (getattr(sess.noise_gate, "stats", None)
                       if sess is not None and getattr(sess, "noise_gate", None) is not None
                       else None),
        # 下行播放电平（dBFS）：客户端报「喇叭当前播的这帧 RMS」，观测台看响没响。
        "push_tap": (getattr(sess.push_tap, "stats", None)
                     if sess is not None and getattr(sess, "push_tap", None) is not None
                     else None),
        "downlink": ({
            "spk_dbfs": getattr(sess, "spk_dbfs", None),
            # protocol v2：cancel 的 played_ms 与服务端 audio_end_ms
            "played_ms": sess.played_ms(),
            "audio_started_age": (round(time.monotonic() - sess.audio_started_at, 1)
                                  if getattr(sess, "audio_started_at", 0) else None),
            "audio_end_ms": getattr(sess, "audio_end_ms", 0),
            "dropped_input_ms": getattr(sess, "dropped_input_ms", 0),
            "requested_played_ms": getattr(sess, "cancel_requested_ms", None),
            "played_estimate_ms": getattr(sess, "cancel_estimate_ms", None),
            "buffered_ms": getattr(sess, "cancel_buffered_ms", None),
            "clamped": bool(getattr(sess, "cancel_clamped", False)),
        } if sess is not None else None),
    }
    return web.json_response(st)


# 波形增量游标（上/下行各一个）：只推「上次之后」的新峰值。
# 逻辑在 app/audio/peaks.py 里，这里只持有实例，方便单测不 import 整个服务端。
_WAVE_CURSOR = {"up": WaveCursor(), "down": WaveCursor()}
# 电平推送是纯观测路径：出错限速记一条，别 100ms 刷一次日志。
_LEVELS_ERR_AT = [0.0]


async def levels_push_loop():
    """每 100ms 把电平链路快照推给 SSE（观测台），替代 HTTP 轮询。

    电平是 20ms 帧级信号，HTTP 轮询 /__health 撑死 500ms，音节级包络和
    门控/AGC 瞬态全被抹平。这里直接 SSE 推送，100ms 一帧：观测台订阅
    `levels` 事件即可看实时起伏，不必再为电平轮询 /__health。

    字段：raw=采集（AEC/NS 后）、up=降采样后、recv=服务端收包、
    out=前处理后、spk=播放、gate=谱域门控瞬时占空比（0~1）、
    ngate=帧级静音门瞬时占空比（0~1）。

    wave：上/下行的 20ms 峰值增量 [[epoch_ms, min, max], ...]（int16 原值）。
    放在同一个事件里而不是另开通道 —— 波形和电平必须同一时刻采样，
    否则「图上有声、波形没声」这种自相矛盾要花一晚上查。
    """
    from app.bus import SUBSCRIBERS, publish
    while True:
        await asyncio.sleep(0.1)
        if not SUBSCRIBERS:
            continue
        sess = ACT.get("sess")
        if sess is None:
            continue
        try:
            mic = sess.mic.report() if getattr(sess, "mic", None) is not None else {}
            enh = sess.enhancer.stats if getattr(sess, "enhancer", None) is not None else {}
            ng = (sess.noise_gate.stats
                  if getattr(sess, "noise_gate", None) is not None else {})
            now_s = time.time()
            wave = {
                "up": _WAVE_CURSOR["up"].take(
                    getattr(getattr(sess, "mic", None), "peaks", None), now_s),
                "down": _WAVE_CURSOR["down"].take(
                    getattr(sess, "down_peaks", None), now_s),
            }
            await publish("levels", {
                "raw": getattr(sess, "client_raw_dbfs", None),
                "up": getattr(sess, "client_up_dbfs", None),
                "recv": mic.get("dbfs_now"),
                "out": enh.get("out_dbfs_now"),
                "spk": getattr(sess, "spk_dbfs", None),
                # gate 用最近 100ms 的瞬时占空比（不是累计 gated_ratio），
                # 否则画在 100ms 曲线上是一条几乎不动的斜线。
                "gate": enh.get("gate_now", enh.get("gated_ratio")),
                "ngate": ng.get("gate_now"),
                "wave": wave,
            })
        except Exception as e:
            now = time.monotonic()
            if now - _LEVELS_ERR_AT[0] > 60.0:
                _LEVELS_ERR_AT[0] = now
                log("电平推送失败：%s", e, kind=KIND_ALERT, warn=True)


async def mic_wav_endpoint(request):
    """GET /__mic.wav —— 当前这条连接最近 10 秒的上行音频。

    直接拉下来就能听、能算频谱，不必等它出怪话时落盘。
    """
    sess = ACT.get("sess")
    mic = getattr(sess, "mic", None) if sess is not None else None
    if mic is None:
        return web.Response(status=404, text="还没有连接")
    pcm = mic.ring_pcm()
    if not pcm:
        return web.Response(status=404, text="环里还没有音频")
    import wave as _w
    buf = io.BytesIO()
    with _w.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR_IN)
        w.writeframes(pcm)
    return web.Response(body=buf.getvalue(), content_type="audio/wav",
                        headers={"Cache-Control": "no-store"})


async def push_wav_endpoint(request):
    """GET /__push.wav —— 最近 30 秒**真正入队送给引擎**的 PCM。

    和 __mic.wav 的区别：那个是麦克风收到的原始帧；这个是过完前处理和
    静音门、即将推给引擎的字节。配合 __push.jsonl 的 kind 字段，能分清
    哪一帧是本地填的静音（gate_zero）。
    """
    sess = ACT.get("sess")
    tap = getattr(sess, "push_tap", None) if sess is not None else None
    if tap is None or not tap.frames:
        return web.Response(status=404, text="还没有推送帧")
    return web.Response(body=tap.wav(), content_type="audio/wav",
                        headers={"Cache-Control": "no-store"})


async def push_jsonl_endpoint(request):
    """GET /__push.jsonl —— __push.wav 的逐帧元数据（kind/raw_db/out_db）。"""
    sess = ACT.get("sess")
    tap = getattr(sess, "push_tap", None) if sess is not None else None
    if tap is None or not tap.frames:
        return web.Response(status=404, text="还没有推送帧")
    return web.Response(text=tap.jsonl(), content_type="application/x-ndjson",
                        headers={"Cache-Control": "no-store"})


async def busy_endpoint(request):
    """POST /__busy {"on":true,"text":"…"} —— 让页面弹/收遮罩。"""
    try:
        data = await request.json()
    except Exception:
        data = {}
    ok = await _broadcast({"type": "busy", "on": bool(data.get("on")),
                           "text": data.get("text") or ""})
    return web.json_response({"ok": ok})


async def mic_endpoint(request):
    """把主播这边的麦克风关掉/打开（浏览器停发音频）。"""
    try:
        data = await request.json()
    except Exception:
        data = {}
    on = bool(data.get("on"))
    ok = await _broadcast({"type": "mic", "on": on})
    await _broadcast({"type": "directive", "name": "mic",
                      "state": "on" if on else "off",
                      "label": "麦克风开" if on else "麦克风关"})
    log("主播麦克风：%s", "开" if on else "关", kind=KIND_SESSION)
    return web.json_response({"ok": bool(ok), "mic": on})


async def mic_device_endpoint(request):
    """导演台换输入设备：落盘 + 广播，由持有麦克风的那一页自己重开。

    设备 id 只在本机有效（同一台机器上才一致），所以按 label 走：
    页面 enumerateDevices 拿到 id，这里只转述 label。

    选择必须落 state.json：舞台页一刷新 deviceWant 就丢了，服务端记着它，
    重开麦时才不会退回「USB 优先」的自动挑法。
    """
    try:
        data = await request.json()
    except Exception:
        data = {}
    label = str(data.get("label") or "").strip()[:120]
    if not label:
        return web.json_response({"ok": False, "why": "没说要换哪个设备"}, status=400)
    try:
        from app import state as _st
        _st.update(micDevice=label)
    except Exception as e:
        log("切音源没落盘：%s", e, kind=KIND_ALERT, warn=True)
        return web.json_response({"ok": False, "why": "状态写不进去"}, status=500)
    heard = await _broadcast({"type": "mic_device", "label": label})
    log("切音源：%s%s", label,
        "" if heard else "（现在没有舞台页在跑，下次开麦生效）", kind=KIND_SESSION)
    return web.json_response({"ok": True, "label": label, "heard": bool(heard)})


async def mic_refresh_endpoint(request):
    """导演台「刷新设备」：让持有麦克风权限的那一页重新枚举输入设备。

    只有握着麦克风权限的舞台页拿得到完整 label（服务端枚举不了麦克风），
    所以这里不自查，只广播一句；页面收到后重新 enumerateDevices 并把最新的
    mic_devices 报回来（见 app/turn/ws.py 的 mic_devices），/__health 的下拉随之更新。
    """
    heard = await _broadcast({"type": "mic_rescan"})
    log("刷新输入设备：%s", "已通知舞台页重扫" if heard else "现在没有舞台页在跑",
        kind=KIND_SESSION)
    return web.json_response({"ok": True, "heard": bool(heard)})


async def subtitle_endpoint(request):
    """字幕：含外部音源 / 仅对话。"""
    try:
        data = await request.json()
    except Exception:
        data = {}
    on = bool(data.get("on"))
    try:
        from app import state as _st
        _st.update(subtitle_ext=on)   # 写进 state.json：刷新控制台后开关状态不丢
    except Exception as e:
        log("字幕口径落盘失败：%s", e, kind=KIND_ALERT, warn=True)
    sess = ACT.get("sess")
    if sess is not None:
        sess.subtitle_ext = on
    await _broadcast({"type": "directive", "name": "subtitle",
                      "state": "on" if on else "off",
                      "label": "字幕 · 含外部音源" if on else "字幕 · 仅对话"})
    return web.json_response({"ok": True, "subtitle": on})


async def hold_endpoint(request):
    """这一轮别接：按一次，只挡下一轮；之后自动恢复。"""
    try:
        data = await request.json()
    except Exception:
        data = {}
    on = bool(data.get("on", True))
    ACT["hold_once"] = on
    ACT["hold_until"] = (time.monotonic() + 120) if on else 0.0
    if not on:
        ACT["hold_guard"] = 0.0
    log("这一轮别接：%s", "armed" if on else "取消", kind=KIND_SESSION)
    return web.json_response({"ok": True, "hold": on})


async def mute_endpoint(request):
    """准备期间让台上闭嘴 / 或放它说话。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    on = bool(body.get("on", True))
    sess = ACT.get("sess")
    try:
        from app import state as _st
        _st.set_muted(on)
    except Exception as e:
        log("静音状态落盘失败：%s", e, kind=KIND_ALERT, warn=True)
    if sess is not None:
        sess.mode = "silent" if on else "talk"
    if ACT.get("emit"):
        try:
            await ACT["emit"]({"type": "directive", "name": "mute",
                               "state": "on" if on else "off",
                               "label": "后方准备中 · 已静音" if on else ""})
        except Exception:
            pass
    log("静默 → %s", "开" if on else "关", kind=KIND_SESSION)
    return web.json_response({"ok": True, "muted": on})


async def nudge_endpoint(request):
    """导演点一下，让它自己接一句。

    直播中走 session.inject，不会另开引擎会话；非直播期走临时会话。
    """
    if not ACT["ws"] or ACT["sess"] is None:
        return web.json_response({"ok": False, "why": "没有在线客户端"}, status=409)
    try:
        async with _SafeLock(tts_lock(), "TTS"):
            ok = await nudge(ACT["ws"], ACT["sess"], ACT["emit"])
        return web.json_response({"ok": ok})
    except Exception as e:
        return web.json_response({"ok": False, "why": str(e)}, status=500)


async def session_info(request):
    """把当前直播引擎会话的 session_id 和 HTTP 基地址交出去，供带外干预使用。

    取的是 SHOW["eng"]（按场次建的直播会话），不是启动时的 ENGINE ——
    后者没预连，拿它永远拿不到直播的 session_id。
    """
    _eng = SHOW.get("eng") or ENGINE
    sid = getattr(_eng, "session_id", "") if _eng else ""
    uri = getattr(_eng, "uri", "") if _eng else ""
    base = ""
    if uri:
        # 保留完整路径（切掉路径会让 /sessions 调用打到 404），去掉 query 和
        # fragment：调用方会在 base 后面拼 /sessions/<id>/...，留着
        # ?features=assist 会把路径吃进 query。
        base = uri.split("?", 1)[0].split("#", 1)[0]
        base = base.replace("wss://", "https://", 1).replace("ws://", "http://", 1)
    return web.json_response({"session_id": sid, "base": base,
                              "engine": _eng.name if _eng else None})
