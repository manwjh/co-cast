# -*- coding: utf-8 -*-
"""音频泵：把一条连接的 PCM 队列变成「VAD 段 → audio.meta → finish_audio」。

Phase 1 第一块：从 `rtc_loop` 里原样搬出来，只移动、不改行为。

边界：
- 泵只读 `answering`（决定要不要清 `sess.cut`），写回 `finish_sent`；
- 段号、预卷、`audio.meta` 时序都在这里；
- 状态机（开轮/收轮/委托/看门狗）仍留在 `rtc_loop`。
"""

from __future__ import annotations

import asyncio
import time

from app.turn.core import ACT, KIND_ALERT, KIND_STREAM, log

# 预卷：判到说话前的几帧也要送上去。只按时间留最近 400ms —— 按帧数会把
# 上一段的老音频留在队首，下一段开口时当成预卷发上去，t0/t1 会跨过整个空档。
PRE_ROLL_MS = 400
PRE_ROLL_MAX = 20

# VAD 段号：进程内单调，跨重连/换场都不重置。服务端要求
# `(conversation_id, clock_id)` 内严格递增；宁可比它更严格。
_SEG_SEQ = {"n": -1}


def next_seg() -> int:
    _SEG_SEQ["n"] += 1
    return _SEG_SEQ["n"]


class AudioPump:
    """一条连接的音频泵。`run()` 常驻；`close()` 由 `run()` 的 finally 兜底。"""

    def __init__(self, queue, vad, eng, sess, *, note_speech,
                 get_answering, set_finish_sent) -> None:
        self.q = queue
        self.vad = vad
        self.eng = eng
        self.sess = sess
        self.note_speech = note_speech
        self.get_answering = get_answering
        self.set_finish_sent = set_finish_sent

    async def _close_seg(self, seg: dict | None) -> bool:
        """收一段：先 audio.meta end，再 finish_audio。任何退出路径都走这里。"""
        if not seg:
            return False
        if seg.get("meta"):
            seg["meta"] = False
            t1 = int(seg.get("last_t") or seg.get("t0") or 0) + 20
            frames = int(seg.get("frames") or 0)
            try:
                await self.eng.audio_meta_end(seg["seg"], t1, frames)
                log("audio.meta end seg=%s t1=%s frames=%s",
                    seg["seg"], t1, frames, kind=KIND_STREAM)
            except Exception:
                pass
        try:
            await self.eng.trigger()
            log("finish_audio seg=%s", seg["seg"], kind=KIND_STREAM)
            return True
        except Exception:
            return False

    async def run(self) -> None:
        # _finish_sent 在 rtc_loop 外层：必须经回调写回，否则 VAD 扣完扳机后
        # finish_text 会再 trigger 一次。
        _push = self.vad is None
        _pre: list = []      # [(pcm, t_ms)] 预卷
        _seg: dict | None = None
        try:
            while True:
                item = await self.q.get()
                # 队列三元组 (engine_pcm, vad_pcm, t_ms)：engine_pcm 已过静音门（填零），
                # vad_pcm 是静音门之前的干净信号。端点 VAD 看 vad_pcm —— 静音门填零
                # 只该影响送引擎，不该污染「说没说完」的判断。老路径/兜底兼容裸 bytes。
                if isinstance(item, tuple) and len(item) == 3:
                    data, vad_data, t_ms = item
                elif isinstance(item, tuple):
                    data, vad_data, t_ms = item[0], item[0], item[1]
                else:
                    data = vad_data = item
                    t_ms = None
                if t_ms is None:
                    try:
                        from show import clock as _clock
                        t_ms = _clock.t_ms()
                    except Exception:
                        t_ms = 0
                events = list(self.vad.feed(vad_data)) if self.vad is not None else []
                started = "speech_started" in events
                stopped = "speech_stopped" in events
                # 用户在说话时，看门狗要认这个事实，否则「用户插话超过
                # TURN_STALL 秒」会被误判成引擎卡死（就算下行不 hold，也照样记）。
                if self.vad is not None and (started or stopped or self.vad.in_speech):
                    ACT["last_user_speech"] = time.monotonic()
                if self.vad is None:
                    _push = True
                else:
                    _pre.append((data, t_ms))
                    while len(_pre) > 1 and t_ms - _pre[0][1] > PRE_ROLL_MS:
                        _pre.pop(0)
                    if len(_pre) > PRE_ROLL_MAX:
                        _pre.pop(0)
                    if started:
                        _push = True
                        self.set_finish_sent(False)
                        _seg = {"t0": _pre[0][1] if _pre else t_ms,
                                "vad_t0": t_ms, "last_t": t_ms, "frames": 0,
                                "seg": next_seg(), "meta": False}
                        # ★ VAD 一判开口，**这一帧立刻发 audio.meta start**，
                        #   先于任何 PCM。带 seg/t0/played_ms 供服务端做时钟域
                        #   对齐与语义 barge-in 的切点；不再触发「开口即暂停
                        #   下行」（hold 已移除）。
                        played = int(self.sess.played_or_last() or 0)
                        # 检测延迟 = 这一帧采集到现在。>300ms 说明泵/网络在
                        # 排队，这正是「开口了但停不下来」的根因。
                        lag = None
                        try:
                            from show import clock as _c
                            lag = _c.t_ms() - t_ms
                        except Exception:
                            pass
                        try:
                            await self.eng.audio_meta_start(
                                _seg["seg"], _seg["t0"], played)
                            _seg["meta"] = True
                            log("audio.meta start seg=%s t0=%s played=%sms lag=%sms",
                                _seg["seg"], _seg["t0"], played, lag,
                                kind=KIND_STREAM)
                            if lag is not None and lag > 300:
                                log("audio.meta 迟到 %dms（VAD 开口 → 发出）", lag,
                                    kind=KIND_STREAM, warn=True)
                        except Exception:
                            pass
                if started and not (self.get_answering() or self.sess.speaking):
                    # v5 语义 barge-in：她说话时用户开口，先当候选转写交给服务端判定，
                    # 本地不按第一帧语音切流 —— 否则「嗯嗯」会把整段回答掐掉。
                    self.sess.cut = False
                if _push:
                    frames = list(_pre) if started else [(data, t_ms)]
                    if started:
                        _pre.clear()
                    if started and len(frames) > 1:
                        # 预卷 + 当前帧合成一个二进制包：当前音频不再排在
                        # 几十次 WS send 后面，发完 meta 就立刻跟在后面出去。
                        blob = b"".join(f for f, _ in frames)
                        try:
                            await self.eng.push_audio(blob)
                        except Exception:
                            return
                        self.sess.up_pushed += len(frames)
                        self.sess.up_last_push = time.monotonic()
                        _seg["frames"] += len(frames)
                        _seg["last_t"] = frames[-1][1]
                    else:
                        for frame, ft in frames:
                            try:
                                await self.eng.push_audio(frame)
                                self.sess.up_pushed += 1
                                self.sess.up_last_push = time.monotonic()
                                if _seg is not None:
                                    _seg["frames"] += 1
                                    _seg["last_t"] = ft
                            except Exception:
                                return
                if stopped:
                    _push = False
                    _pre.clear()          # 下一段的预卷不能跨段复用
                    # audio.meta end 必须在 finish_audio **之前**：它给同一段
                    # ASR 带区间/帧数，服务端拿它核对丢帧和切点。
                    self.set_finish_sent(await self._close_seg(_seg))
                    self.note_speech(self.sess, _seg, t_ms, data)
                    _seg = None
        finally:
            # 段没走完就退出（断线/换场/异常/被取消）：也要把
            # audio.meta end + finish_audio 发掉。否则服务端的 hold 会
            # 一直挂到它自己的超时，期间新回答/新连接都听得莫名其妙。
            if _seg is not None and _seg.get("meta"):
                try:
                    await asyncio.wait_for(self._close_seg(_seg), 1.5)
                except Exception:
                    pass


class ListenPump:
    """聆听/翻译会话的音频泵：VAD 段落 → finish_audio（无预卷、无 audio.meta）。

    和 AudioPump（主对话）共用同一条「端点 VAD → 触发」语义，但更简单：

      · 无预卷 —— 聆听 lane 不参与 barge-in，不用留「开口前几帧」；
      · 无 audio.meta —— 翻译会话不进主对话的 hold/打断流程；
      · 无 cut —— turn.answering 直接就是状态。

    VAD 关断（vad=None）时只 push、不触发，等价直通。
    """

    def __init__(self, queue, vad, eng, sess, *, turn, note_speech) -> None:
        self.q = queue
        self.vad = vad
        self.eng = eng
        self.sess = sess
        self.turn = turn
        self.note_speech = note_speech

    async def run(self) -> None:
        _seg = None
        while True:
            item = await self.q.get()
            # 队列三元组 (engine_pcm, vad_pcm, t_ms)，和 AudioPump 同一约定：
            # push 用 engine_pcm（已填零），端点 VAD 用 vad_pcm（静音门前）。
            if isinstance(item, tuple) and len(item) == 3:
                data, vad_data, t_ms = item
            elif isinstance(item, tuple):
                data, vad_data, t_ms = item[0], item[0], item[1]
            else:
                data = vad_data = item
                t_ms = None
            if t_ms is None:
                try:
                    from show import clock as _clock
                    t_ms = _clock.t_ms()
                except Exception:
                    t_ms = 0
            try:
                await self.eng.push_audio(data)
                self.sess.up_pushed += 1
                self.sess.up_last_push = time.monotonic()
                if _seg is not None:
                    _seg["frames"] += 1
            except Exception:
                return
            if self.vad is None:
                continue
            for ev_name in self.vad.feed(vad_data):
                if ev_name == "speech_started":
                    self.turn.answering = False
                    _seg = {"t0": t_ms, "vad_t0": t_ms, "frames": 1}
                elif ev_name == "speech_stopped" and not self.turn.answering:
                    self.turn.answering = True
                    try:
                        await self.eng.trigger()
                    except Exception as e:
                        self.turn.answering = False
                        log("开轮失败（语音说完）：%s", e,
                            kind=KIND_ALERT, warn=True)
                    self.note_speech(self.sess, _seg, t_ms, data)
                    _seg = None
