#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
同台 · 实时语音逻辑（库）

  浏览器采集 ──WS──▶ 常开流 ──▶ ASR
                                     │
  浏览器播放 ◀──WS── 48k PCM ◀── TTS / 回显 / say

三条硬约束（不是可选优化）：
  1. 播放必须在浏览器里 —— AEC 的参考信号才成立
  2. AI 说话时麦克风不听 —— 所以她的话不会被她自己听见（不需要回声消除）
  3. 关门后再留 350ms 余量 —— 扬声器混响尾巴比人耳想的长的多

**这个文件是库**：路由和启动都在 server.py。这里只提供 handler 与全局状态。
"""

import asyncio
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

import base64

import numpy as np
from aiohttp import WSMsgType, web

try:
    import vision
except Exception:                     # 没装 opencv：视觉降级，服务照跑
    vision = None

from show import recorder
from voice import registry
from voice.ports import (AsrFinal, AsrPartial, AudioChunk, Mode, ResponseCanceled,
                         ResponseDone, TextDelta, TurnRequest)
from voice.mic import MicIngest, FRAME_BYTES
from voice.vad import VadConfig, build_detector

HERE = Path(__file__).resolve().parent
SR_IN, SR_OUT = 16000, 48000
from show.config import cfg
try:
    from show.version import VERSION as _VERSION
except Exception:
    _VERSION = "0.0.0"
try:
    from show.logging_setup import get as _get_logger
    _lg = _get_logger("audio")
except Exception:
    import logging as _logging
    _lg = _logging.getLogger("co-cast.audio")
VOICE = cfg.say_voice

# 人设即 prompt：它自己 + 它对面的那个人。缺一半，它就是个不认识你的空壳。
def _load_prompt():
    """两份文件拼成一份 prompt，但必须划清边界（已收敛到 show/compose.py）。"""
    from show.compose import load_roles
    return load_roles()


if not os.environ.get("VOICE_PROMPT"):
    _p = _load_prompt()
    if _p:
        os.environ["VOICE_PROMPT"] = _p
        print("[人设] 已载入 prompts/roles/persona.md + host.md（%d 字）" % len(_p), flush=True)

# 引擎由配置决定，应用层不认识任何厂商。没配置就用本地 say 兜底。
try:
    ENGINE = registry.build()
except Exception as _e:          # 配置缺失不该让服务起不来
    print("[warn] 语音引擎未启用：%s" % _e, flush=True)
    ENGINE = None
_TTS_LOCK = None                  # 引擎是单连接、非并发安全，必须串行


def rms(x):
    """归一化 RMS（0~1）。int16 先除以 32768，否则门限全错。"""
    if x.size == 0:
        return 0.0
    v = x.astype(np.float32)
    if x.dtype == np.int16:
        v /= 32768.0
    return float(np.sqrt(np.mean(np.square(v)) + 1e-12))


# ---------------------------------------------------------------- VAD + 半双工

class Session:
    """一条连接的状态。

    门控只靠两个事实：
      · 她说话时麦克风不听（所以不需要回声消除）
      · 主播想插话，按控制台上的「打断」
    信号处理不参与判断，只有一个布尔量。
    """

    def __init__(self):
        self.cid = 0                 # 连接号：日志和 /__health 用它区分是哪一页
        self.speaking = False        # 她正在说话 → 麦克风不听
        self.cut = False             # 刚被打断：这一轮剩下的音频全部丢弃
        self.rtc_q = None            # 常开流的送音队列
        self.tr_q = None             # 翻译会话的送音队列（转录/翻译模式）
        self.tr_engine = None        # 翻译会话
        self.send_lock = asyncio.Lock()   # 常开流和别的写手共用同一个 socket
        self.engine = None           # 当前正在回答的引擎；打断时要 cancel 它
        self.tool_tasks = {}         # 委托：call_id → 任务描述
        self.mode = "talk"           # talk / external / silent
        self.subtitle_ext = True     # 外部音源的字幕
        self.vision = None           # 最近一次观察
        self.vision_change = None    # 相比上一次的变化
        # 上行的唯一入口：拆帧头、体检、留证。按连接隔离，不跨页共享 ——
        # 之前那个全局环会被第二个标签页/重连重叠污染，证据天生不可信。
        self.mic = MicIngest()
        self.mic_device = ""          # 浏览器报上来的麦克风设备名（查虚拟声卡用）
        self.mic_gain_db = None       # 客户端增益级当前倍率（dB），诊断电平问题用
        # 上行送引擎的账本。之前只统计"收到多少帧"，但"送没送出去、
        # 引擎回没回话"没有数 —— 没转写的时候这两件事分不开。
        self.up_pushed = 0            # 真正 push 给引擎的帧数
        self.up_drops = 0             # 队列满被丢的帧数（静默丢帧最难查）
        self.up_gated = 0             # 她说话时按设计丢掉的帧（不是故障）
        self.up_gated_noise = 0       # 静音门控填零的帧数（底噪被压掉，防"幽灵"）
        self.up_last_push = 0.0       # 最后一次 push 的时刻（monotonic）
        self.eng_events = 0           # 引擎回的事件总数（含超时以外的任何事件）
        self.eng_last_name = ""       # 最近一个事件名
        self.eng_last_at = 0.0        # 最近一个事件的时刻
        # 上行前处理（默认关）。**必须每条连接一个实例**：它自带噪声底和
        # 增益历史，跨连接共用等于把别人的房间噪声当自己的。
        self.enhancer = None

    # --- 门控 ---
    #
    # 只有一个状态：她**正在不在说话**。
    #   在说 → 麦克风不听（所以不需要回声消除）
    #   不在说 → 麦克风直接进引擎
    # 主播想插话就按「打断」，这一下立刻把 speaking 置 false。
    def play_start(self, ms=None):
        self.speaking = True

    def play_end(self, force=False):
        self.speaking = False

    def gated(self):
        return getattr(self, "speaking", False)


# ---------------------------------------------------------------- 音频工具

def resample(x, num, den):
    """
    采样率转换。必须支持非整数倍。

    老版本只做整数倍抽取/复制：48000→16000（3 倍）没问题，
    必须支持非整数倍：24000→16000 是 1.5 倍，按整数倍硬分会把 24k 当 16k
    送出去，转写结果就成乱码。
    """
    if num == den or len(x) == 0:
        return x
    try:
        from math import gcd
        from scipy.signal import resample_poly
        g = gcd(int(num), int(den))
        y = resample_poly(x.astype(np.float32), int(num) // g, int(den) // g)
    except Exception:
        n = int(round(len(x) * int(num) / int(den)))
        y = np.interp(np.linspace(0, len(x) - 1, n),
                      np.arange(len(x)), x.astype(np.float32))
    return y.astype(x.dtype)


_MEM = {"ts": 0.0, "text": ""}
_SHOW = {"ts": 0.0, "text": ""}
_BRIEF_MAIN = {"ts": 0.0, "text": ""}


def _file_cached(rel, box, ttl=30):
    now = time.time()
    if now - box["ts"] < ttl:
        return box["text"]
    box["ts"] = now
    try:
        f = rel if hasattr(rel, "is_absolute") and rel.is_absolute() else HERE / rel
        box["text"] = f.read_text("utf-8").strip() if Path(f).exists() else ""
    except Exception:
        box["text"] = ""
    return box["text"]


def _memory() -> str:
    """上一场的记忆。30 秒缓存，别每轮都读盘。"""
    now = time.time()
    if now - _MEM["ts"] < 30:
        return _MEM["text"]
    _MEM["ts"] = now
    try:
        from show.recorder import SESSIONS
        f = SESSIONS.parent / ".private" / "memory.md"
        _MEM["text"] = f.read_text("utf-8").strip() if f.exists() else ""
    except Exception:
        _MEM["text"] = ""
    return _MEM["text"]


_HOT = {"ts": 0.0, "text": ""}


def _hotwords_block() -> str:
    """本场专名。30 秒缓存，准备阶段一改就能带上。"""
    now = time.time()
    if now - _HOT["ts"] < 30:
        return _HOT["text"]
    _HOT["ts"] = now
    try:
        from show.hotwords import prompt_block
        _HOT["text"] = prompt_block()
    except Exception:
        _HOT["text"] = ""
    return _HOT["text"]


def _prep_context(limit: int = 20) -> str:
    """
    准备阶段的记录。

    为什么要有这个：准备期的对话走两条路 ——
    一条写 prep.jsonl（给开播前的提炼用），一条发给语音服务（让模型听见）。
    第二条一旦失败（比如页面正在重连），模型就永远不知道你说了什么。
    把记录直接拼进 prompt，打字和说话就等价了。
    只在还没提炼出简报时拼 —— 提炼之后 live 阶段读的是简报，不需要全量记录。
    """
    try:
        from show.distill import prep_rows
        from show.recorder import current_session
        rows = prep_rows(current_session()["id"])[-limit:]
    except Exception:
        return ""
    if not rows:
        return ""
    lines = []
    for r in rows:
        role = r.get("who")
        text = (r.get("text") or "").strip().replace("\n", " ")
        if not text:
            continue
        k = r.get("kind", "text")
        if k == "work":
            # 这是后台在干活，不是王哥说的话 —— 标错人，模型会当成胡言乱语。
            lines.append("[后台] " + text[:220])
        elif k == "file":
            lines.append("[附件 %s] %s" % (r.get("name", ""), text[:200]))
        elif k == "link":
            lines.append("[链接 %s] %s" % (r.get("name", ""), text[:200]))
        elif role == "半拍":
            lines.append("你：" + text[:200])
        else:
            lines.append("王哥：" + text[:200])
    if not lines:
        return ""
    return ("【准备阶段的对话】\n"
            "（标记为「后台」的是你自己的后台在工作，不是王哥说的话。"
            "看到后台已经在办了，就不要再问他要不要办。）\n"
            + "\n".join(lines))


# ---------------------------------------------------------------- 语气词 / 静默

FILLER = {"嗯", "嗯嗯", "啊", "啊啊", "哦", "喔", "噢", "呃", "额", "唉", "哎",
          "嗯哼", "哼哼", "啊嗯"}
# 特意不收「好」「对」「是」「行」——它们可能是回答（"要喝水吗？""嗯"= 要）。

# 英文叹词：只收纯语气/犹豫音。不收可能当回答的词（yeah/no/ok/sure/mhm 等）。
FILLER_EN = {"oh", "uh", "um", "ah", "eh", "hmm", "hm", "mm", "mmm", "er", "erm"}


def is_echo(said: str, last_ai: str) -> bool:
    """引擎把自己的回答当成用户发言发回来？"""
    s2 = (said or "").strip()
    a2 = (last_ai or "").strip()
    if not s2 or len(s2) < 4 or not a2:
        return False
    return s2 in a2 or a2 in s2


def is_filler(text: str) -> bool:
    """这句话是不是只是"嗯"了一声。

    主播清嗓子、点头附和，都不该算一轮 —— 算了一轮，她就会接一句废话。
    流式路径和兜底路径都必须调用它。
    """
    t = (text or "").strip()
    if not t:
        return True
    t = t.strip("。，、！？…~～,.!? ")
    if not t:
        return True
    if t in FILLER:
        return True
    # 单字连续重复（"哦哦哦"）
    if len(t) <= 5 and len(set(t)) == 1 and t[0] in "嗯啊哦喔噢呃额":
        return True
    # 英文叹词：单个（"oh"），或连续重复（"oh, oh, oh" → "oh oh oh"）
    low = t.lower()
    if low in FILLER_EN:
        return True
    toks = (low.replace(",", " ").replace("，", " ").replace("、", " ")
            .replace(";", " ").replace("；", " ").split())
    if toks and len(set(toks)) == 1 and toks[0] in FILLER | FILLER_EN:
        return True
    return False


def _watching(s) -> bool:
    """给定一份状态，判断是否观看模式（主画面是主角，AI 只看不说）。"""
    if s.get("scene") != "media":
        return False
    m = s.get("media") or {}
    if m.get("kind") == "none" or not m.get("url"):
        return False
    return bool(m.get("mute_ai", True))


def is_watching() -> bool:
    """观看模式：主画面是主角，AI 只看/只记，不接话。

    条件是「scene=media 且有素材 且 media.mute_ai」。mute_ai 缺省 True，
    所以放上主画面后默认就是只看不说；导演要它参与，再把它关掉。
    """
    try:
        from show import state as _st
        return _watching(_st.read())
    except Exception:
        return False


def is_muted(sess) -> bool:
    """静默：只听不说 / 观看模式。状态存在 show.state，会话上的 mode 是兜底。"""
    try:
        from show import state as _st
        s = _st.read()          # 热路径：只读一次，别 muted 读一次 watching 再读一次
        if (s.get("studio") or "talk") != "talk":
            return True         # 聆听：窗口在记，不出声
        if s.get("muted") or _watching(s):
            return True
    except Exception:
        pass
    return getattr(sess, "mode", "talk") == "silent"


def _hold() -> bool:
    """「这一轮别接」：按一次只挡下一轮。

    本地 VAD 和云端 finish_text 是同一轮的两条触发路径，都要挡；
    所以第一次命中后留 4 秒 guard，让第二条路径也安静。
    """
    now = time.monotonic()
    if ACT.get("hold_once"):
        ACT["hold_once"] = False
        if now <= ACT.get("hold_until", 0):
            ACT["hold_guard"] = now + 4.0
            return True
        return False
    return now < ACT.get("hold_guard", 0)


def _studio() -> str:
    """工作状态：talk / listen。判定收在 show/attribution，这里只是别名。"""
    try:
        from show import attribution
        return attribution.studio()
    except Exception:
        return "talk"


def is_listen_mode() -> bool:
    """聆听：麦克风只进专职翻译会话，主搭档会话不听。"""
    return _studio() == "listen"


def _translate_on() -> bool:
    try:
        from show import state as _st
        return bool(_st.read().get("translate", True))
    except Exception:
        return True


def _floor() -> str:
    try:
        from show import state as _st
        return (_st.read().get("floor") or "auto")
    except Exception:
        return "auto"


_LANG_CN = {"en": "英文", "zh": "中文"}


def _translate_langs() -> tuple[str, str]:
    try:
        from show import state as _st
        d = _st.read().get("translateDir") or "en2zh"
    except Exception:
        d = "en2zh"
    return ("zh", "en") if d == "zh2en" else ("en", "zh")


def _translate_prompt(src: str, tgt: str) -> str:
    from show.compose import load_task
    return (load_task("translate")
            .replace("{src}", _LANG_CN.get(src, src))
            .replace("{tgt}", _LANG_CN.get(tgt, tgt)))


def _spoken_lang(text: str) -> str:
    """粗判这句话是什么语言：中日韩字符占比高就是 zh，否则算 en。

    只用来发现「配置方向和实际说话不符」这件事，不参与任何判定，
    所以不需要模型，字面统计就够。
    """
    if not text:
        return ""
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return "zh" if cjk / max(len(text), 1) > 0.3 else "en"


def _warn_dir_mismatch(sess, said: str, src: str, tgt: str) -> None:
    """方向和实际语言不符时提醒一次。

    不符的时候（配 en→zh，说的是中文）提示词会把中文"翻"成中文：
    不报错、不出声、字幕照旧 —— 最容易被当成"翻译坏了"查半天。
    所以让它在日志里说清楚，并给出该改的那条命令。
    """
    if getattr(sess, "_dir_warned", False):
        return
    got = _spoken_lang(said)
    if not got or got == src:
        return
    sess._dir_warned = True
    want = "zh2en" if got == "zh" else "en2zh"
    log("!! 翻译方向是 %s→%s，但听到的是%s；这条会原样输出不翻译。"
        "想真正翻译请切方向：python3 live.py direction %s",
        _LANG_CN.get(src, src), _LANG_CN.get(tgt, tgt), _LANG_CN.get(got, got), want)


def is_notes_mode() -> bool:
    """聆听：记下的字进 notes（素材），不进对话。

    和 is_listen_mode 是同一件事的两个历史名字，数据源都收在 attribution。
    """
    return _studio() == "listen"


def _attribution_now():
    """此刻的归属。调用点只许问这一个函数，不许自己写人名。"""
    from show import attribution
    try:
        return attribution.current()
    except Exception:
        return attribution.SILENT


def _typed_attr():
    """打字进来的字：他自己敲的，归属确定，和 phase 无关。"""
    from show import attribution
    return attribution.TYPED


async def _emit_asr(emit, text, final, attr, filler=None):
    """`asr` 事件的唯一构造函数。

    对话常开流和聆听专职会话本来是各写一遍 emit，字段不一致 ——
    聆听那条漏了 filler，前端「语气词不进转录」在聆听路上从未生效。
    两条路必须同一份字段，否则前端按一条路写的行为会在另一条路上静默失效。
    """
    if filler is None:
        filler = is_filler(text) if final else False
    msg = {"type": "asr", "text": text, "final": bool(final),
           "filler": bool(filler)}
    msg.update(attr.as_event())
    await emit(msg)


def _record_said(said: str, rec=None, attr=None) -> None:
    """他说的话落记录：正常进对话；聆听只进本场笔记。

    attr 是归属。不给就当场求一次 —— 但判定只在 attribution 里做。
    """
    if not said:
        return
    try:
        if attr is None:
            attr = _attribution_now()
        if attr.mode == "listen":
            from show.notes import append as _note
            _note(said, who=attr.who, known=attr.known, basis=attr.basis)
        else:
            if rec is None:
                from show.recorder import get as _rec
                rec = _rec("audio", "audio_server")
            rec.emit("user.said", text=said, who=attr.who,
                     known=attr.known, basis=attr.basis)
    except Exception:
        pass


def current_phase() -> str:
    """现在哪个阶段。直接读状态文件，不走 HTTP、不缓存。"""
    try:
        from show import state as _st
        return _st.phase() or "prep"
    except Exception:
        return "prep"


def _notes_block(limit: int = 15) -> str:
    try:
        from show.notes import rows
        rs = rows(limit)
        if not rs:
            return ""
        lines = ["【本场素材 · 聆听笔记（不是对话）】"
                 "（转录时记下的。来源可能不确定：可能来自主播，也可能来自"
                 "房间里的其他人或正在播放的音频。参考用，不要逐条回应，"
                 "也不要把不知道来源的话当成他本人说的）"]
        for r in rs:
            t = (r.get("text") or "").strip()
            if t:
                who = r.get("who")
                tag = "〔%s〕" % who if who else "〔现场·来源未知〕"
                lines.append("- " + tag + t[:200])
        return "\n".join(lines)
    except Exception:
        return ""


def build_prompt(sess, base):
    """本场 prompt 只放本场的东西：本场简报 / 本场素材 / 本场专名 / 镜头。

    上一场的记忆不在这里——它只走 delegate 的显式召回。
    状态 skill 由 compose.skills_for 按 state 挂载（当前默认关闭，见 compose.SKILLS_ENABLED）。
    """
    from show.compose import skills_for, assemble

    parts = [base] if base else []

    # 状态 skill（按 state.json 挂载）
    try:
        from show import state as _st
        parts.extend(skills_for(_st.read()))
    except Exception:
        pass

    brief = None
    try:
        from show.recorder import current_session, SESSIONS
        brief = SESSIONS / current_session()["id"] / "brief.md"
    except Exception:
        pass

    show = _file_cached(brief, _SHOW) if brief is not None else ""
    if show:
        parts.append("【本场简报】\n" + show)
    else:
        # 还没提炼出简报 —— 把本场的准备记录给它，别让打字的内容丢掉
        prep = _prep_context()
        if prep:
            parts.append("【本场准备记录（简报未提炼）】\n" + prep)

    hots = _hotwords_block()
    if hots:
        parts.append("【本场专名】\n" + hots)

    notes = _notes_block()
    if notes:
        parts.append(notes)

    v = sess.vision
    if v and v.get("ok"):
        line = "【此刻镜头】" + v.get("desc", "")
        if sess.vision_change:
            line += "。刚才：" + sess.vision_change
        parts.append(line)

    return assemble(*parts)


# 活状态住在 show/runtime.py 里：有主人、能重置、带单会话守卫。
# 这里只是两个别名 —— 调用点保持原样，所有权变清楚。
from show.runtime import CTX as _CTX

ACT = _CTX.act
SHOW = _CTX.show

IDLE_KICK = cfg.idle_kick      # 0 = 关
MAX_KICKS = cfg.max_kicks


async def _pump(ws, req, emit, sess, R, tag, engine=None):
    """跑一轮，把文字和音频推给客户端，并把双方原话落到记录里。

    注意：这里每跑一次就是**一条新的引擎会话**。
    所以常开流在跑的时候绝不能进来——同一个 token 只允许一条，
    新的一开，服务端就把正在跑的那条 1000 断开。
    """
    if getattr(sess, "rtc_q", None) is not None:
        log("%s 跳过：常开流在跑，不另开会话", tag)
        return "", ""
    ENGINE_ = engine or ENGINE
    log("%s 开了一条临时会话", tag)
    said, answer, skip = "", [], False
    sess.engine = ENGINE_
    log("%s 开始，引擎已登记", tag)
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
                log("语气词，忽略（兜底）：%r", said)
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
    log("%s %r → %d 字", tag, "".join(answer)[:14], len("".join(answer)))
    sess.engine = None
    await emit({"type": "ai_done"})

    # 它说完了 —— 如果王哥不接，稍后递一句。
    # 但不给"递话/自述/回执"自己安排递话，否则会自我接话停不下来。
    if tag not in ("递话", "自述", "回执"):
        ACT["last_ai_done"] = time.monotonic()
        _schedule_handoff(ws, sess, emit)
    return said, "".join(answer)


# ---------------- 指令层 ----------------
# 有一类话不是对搭档说的，是对系统说的（"我们来听一下这个新闻"）。
# 当对话处理必然错：不是客气地答应一件做不到的事，就是反问人家"哪个"。
# 规则：认得出 → 真的做 → 看得见。

# 语音里**没有**指令了。
#
# 开播 / 暂停 / 结束 全在控制台的按钮上：按钮不会误认，也不会把正常说话吃掉。
# 麦克风只用来对半拍说话——这样"她听不听得见"和"你要不要切阶段"彻底分开了。


def build_secondary(what: str = ""):
    """**直播中不许开第二条引擎会话。**

    同一个 token 只允许一条。多开一条，服务端会把正在跑的那条 1000 断开，
    表现就是语音莫名断掉。所以任何地方都不许绕过 get_show_engine() 自己建会话。

    所以：从今往后所有"临时用一下引擎"的地方都走这里。
    直播中调用会直接抛错——宁可功能不可用，也不许把语音踢断。
    """
    sess = ACT.get("sess")
    if sess is not None and getattr(sess, "rtc_q", None) is not None:
        log("拒绝开第二条会话（%s）：直播进行中", what or "未命名")
        raise RuntimeError("直播中不允许开第二条引擎会话：%s" % (what or "未命名"))
    return registry.build()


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
            log("导演代答：%s", a[:40].replace("\n", " "))
            return a.strip()
    except Exception as e:
        log("导演代答失败（回退本地）：%s", e)

    # ② 本地兜底（材料/笔记/记忆/时间/画面）
    from show import delegate as _dl
    sess = ACT.get("sess")
    v = getattr(sess, "vision", None) if sess else None
    try:
        mem = _memory()
    except Exception:
        mem = ""
    return _dl.handle(task, vision=v, memory=mem)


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
        log("说完了：扣扳机")
        return True
    except Exception as e:
        log("说完了失败：%s", e)
        return False


async def set_phase(ph: str) -> bool:
    """切阶段。直接写状态文件，不绕 HTTP。"""
    try:
        from show import state as _st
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
        log("切阶段失败：%s", e)
        return False


async def _director_reply() -> None:
    """准备阶段：把当前 prep 全量交给导演，结果写回 prep 并发给控制台。"""
    from show import prep as _pp
    try:
        rows = _pp.read()
        from show import director
        text = await director.reply(rows)
        if not text.strip():
            text = "（导演没给出内容）"
        _pp.append("导演", text, "text")
        log("导演已回：%d 字", len(text))
        await _broadcast({"type": "prep", "count": len(_pp.read())})
    except Exception as e:
        log("导演失败：%s", e)
        try:
            _pp.append("导演", "（导演没回：%s）" % e, "text")
            await _broadcast({"type": "prep", "count": len(_pp.read())})
        except Exception:
            pass


async def _broadcast(obj):
    """把一条消息发给台上那一页（leader），同时推给 SSE。"""
    ok = False
    ws = ACT.get("leader")
    if ws is not None and not getattr(ws, "closed", False):
        try:
            await ws.send_json(obj)
            ok = True
        except Exception:
            pass
    # 关键：同时进 SSE，控制台/多页面才能即时刷新，而不是等轮询
    try:
        from server import _publish
        await _publish(str(obj.get("type") or "prep"), obj)
    except Exception as e:
        log("SSE 广播失败：%s", e)
    return ok


async def phase_endpoint(request):
    """按钮切阶段。和语音指令走同一条路：开播前提炼，下播前总结。"""
    try:
        data = await request.json()
    except Exception:
        data = {}
    ph = (data.get("phase") or "").strip()
    if ph not in ("prep", "live", "pause", "end"):
        return web.json_response({"ok": False, "why": "不认识的阶段"}, status=400)
    if ph == "prep" and current_phase() != "prep":
        return web.json_response(
            {"ok": False, "why": "已经开播了，回不到准备。要重新准备就新建一场"}, status=409)

    labels = {"prep": "准备", "live": "直播中", "pause": "暂停", "end": "结束"}

    if ph == "live":
        # 身份不全不许开播：没标题没副标题，这场在历史里就是一个编号
        try:
            from show import schema as _sc
            from show.recorder import current_session as _cur
            _m = _cur()
            bad = _sc.problems(_m)
            log("开播校验：%s（title=%r subtitle=%r）", bad or "合规",
                _m.get("title"), _m.get("subtitle"))
            if bad:
                return web.json_response(
                    {"ok": False, "why": "；".join(bad),
                     "fix": "python3 live.py start \"标题\" \"副标题\""}, status=409)
        except Exception as e:
            log("身份校验跳过：%s", e)

        await _broadcast({"type": "busy", "on": True, "text": "正在提炼本场简报"})
        try:
            from show.distill import distill
            r = await distill()
            log("开播前提炼：%s", ("成功 %d 字" % r.get("chars", 0)) if r.get("ok") else r.get("why"))
        except Exception as e:
            log("提炼失败（继续开播）：%s", e)
        await _broadcast({"type": "busy", "on": False})
        # 准备阶段没有常开流，开播时把它停掉（没东西可停也无妨）

    if ph == "pause":
        sess = ACT.get("sess")
        try:
            if sess is not None:
                sess.play_end(force=True)
                sess.speaking = False
                sess.cut = True
                eng = getattr(sess, "engine", None)
                if eng is not None:
                    await eng.cancel()
            await _broadcast({"type": "stop_play"})
        except Exception as e:
            log("暂停取消失败：%s", e)

    if ph == "end":
        try:
            from show.distill import summarize_show
            r = await summarize_show()
            log("下播总结：%s", ("%d 字" % r["chars"]) if r.get("ok") else r.get("why"))
            from show.memory import write_memory_file
            m = write_memory_file()
            log("本场记忆：%d 字（归档到 sessions/<id>/memory.md）", len(m or ""))
        except Exception as e:
            log("总结/记忆失败（不影响下播）：%s", e)

    ok = await set_phase(ph)
    if ph == "live":
        ACT["live_since"] = time.monotonic()
    await _broadcast({"type": "directive", "name": "phase",
                      "state": "on" if ok else "bad",
                      "label": labels[ph] if ok else "切换失败"})
    log("按钮切阶段：%s", ph)
    return web.json_response({"ok": bool(ok), "phase": ph})


async def interrupt_endpoint(request):
    """打断：她那句立刻停，麦克风交给主播。

    这是整套"倾听"设计的开关——按下它就不需要回声消除、不需要打断阈值、
    不需要估算她还要说多久。人比算法可靠。
    """
    sess = ACT.get("sess")
    if sess is None:
        return web.json_response({"ok": False, "why": "台上没人"}, status=409)
    try:
        sess.play_end(force=True)          # 开门
        sess.speaking = False
        sess.cut = True                    # 这一轮剩下的音频全丢
        try:
            ACT.setdefault("interrupted_partial", "")
        except Exception:
            pass
    except Exception:
        pass
    eng = getattr(sess, "engine", None)
    try:
        if eng is not None:
            await eng.cancel()
    except Exception as e:
        log("打断引擎失败（继续）：%s", e)
    try:
        from show import state as _st
        _st.update(floor="human")
    except Exception:
        pass
    ok = await _broadcast({"type": "stop_play"})   # 让页面把正在放的掐掉
    try:
        R = recorder.get("audio", "audio_server")
        R.emit("interrupt", by="王哥")
    except Exception:
        pass
    log("主播按下打断")
    return web.json_response({"ok": True, "page": bool(ok)})


async def health_endpoint(request):
    """一眼看清语音通道死活。直播时排查用。"""
    sess = ACT.get("sess")
    leader = ACT.get("leader")
    st = {
        "leader": leader is not None,
        "clients": len(ACT.get("clients") or {}),
        "stream": bool(sess is not None and getattr(sess, "rtc_q", None) is not None),
        "stream_age": (round(time.monotonic() - ACT.get("rtc_ready_at", 0), 1)
                       if ACT.get("rtc_ready_at") else None),
        "engine": (ENGINE.name if ENGINE is not None else None),
        "phase": current_phase(),
        "version": _VERSION,
        "config": cfg.dump(),
        "reconnects": ACT.get("rtc_reconnects", 0),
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
            "last_event": getattr(sess, "eng_last_name", "") or None,
            "last_event_age": (round(time.monotonic() - sess.eng_last_at, 1)
                               if getattr(sess, "eng_last_at", 0) else None),
        } if sess is not None else None),
        # 按连接列出：两个标签页同时开着时，只有 leader 的音频有意义。
        # 之前只报 leader 一条，另一条在刷 zero_ratio 告警，而上面 mic 全是 0 ——
        # 两边对不上，排查就是猜。
        "conns": [{
            "cid": getattr(s, "cid", 0),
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
                     device=getattr(sess, "mic_device", "") or None,                     gain_db=getattr(sess, "mic_gain_db", None),
                     virtual=bool(VR_MIC_RE.search(getattr(sess, "mic_device", "") or "")))
                if sess is not None and getattr(sess, "mic", None) is not None else None),
        # 前处理压掉了多少帧。默认 None = 没接（AUDIO_ENHANCE=off）。
        "enhance": (getattr(sess.enhancer, "stats", None)
                    if sess is not None and getattr(sess, "enhancer", None) is not None
                    else None),
    }
    return web.json_response(st)


async def mic_wav_endpoint(request):
    """GET /__mic.wav —— 当前这条连接最近 10 秒的上行音频。

    没有这个入口的时候，要看"ASR 到底听到了什么"只能等它出怪话落盘，
    或者翻 13 点那份过期录音 —— 全是猜。现在直接拉，就能听、能算频谱。
    """
    sess = ACT.get("sess")
    mic = getattr(sess, "mic", None) if sess is not None else None
    if mic is None:
        return web.Response(status=404, text="还没有连接")
    pcm = mic.ring_pcm()
    if not pcm:
        return web.Response(status=404, text="环里还没有音频")
    import io
    import wave as _w
    buf = io.BytesIO()
    with _w.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR_IN)
        w.writeframes(pcm)
    return web.Response(body=buf.getvalue(), content_type="audio/wav",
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


async def get_show_engine():
    """
    直播会话属于**场次**，不属于连接。

    引擎会话按**场次**常驻：刷新页面不丢上下文，换场次时才关掉旧的。
    每个连接各开一条会失忆。
    """
    try:
        from show.recorder import current_session
        sid = current_session()["id"]
    except Exception:
        sid = None
    if SHOW["sid"] != sid:
        if SHOW["eng"] is not None:
            try:
                await SHOW["eng"].close()
            except Exception:
                pass
            log("直播会话已关闭（换场次）")
        SHOW["eng"] = None
        SHOW["sid"] = sid
    if SHOW["eng"] is None:
        _CTX.install_engine(sid, registry.build())
        log("直播会话已建立（场次 %s）", sid)
    eng = SHOW["eng"]
    try:
        from show import state as _st
        st = _st.read()
        voice = (st.get("voice") or "").strip()
        if eng is not None and voice:
            eng.voice = voice
    except Exception:
        pass
    return eng

# 最近的麦克风原始音频（10 秒）。出怪话时存成 wav，一听就知道是哪儿来的。
# 环现在挂在 Session 上（按连接隔离）；这里只保留落盘的路径与写法。
def _mic_dump(sess=None, out=None) -> str:
    """把这条连接最近 10 秒的上行音频存成 wav，返回路径。"""
    from show.recorder import ROOT as _R
    out = out or (_R / ".private" / "last-mic.wav")
    try:
        if sess is not None and getattr(sess, "mic", None) is not None:
            return sess.mic.dump_wav(out)
    except Exception:
        pass
    return ""


_QUALITY_LOG = HERE / ".private" / "audio-quality.jsonl"

# 常见虚拟声卡的识别：本机默认输入曾经被设成 TFFAudio，整段变成静音。
# 放在服务端也留一份 —— 客户端报上来的设备名要能被认出来并告警。
VR_MIC_RE = re.compile(
    r"virtual|虚拟|TFFAudio|tranScreen|BlackHole|Soundflower|Loopback|"
    r"Parrot|MAXHUB|VB-?Cable|Aggregate|聚合", re.I)


def _mic_event(sess, ev: dict) -> None:
    """上行体检告警：打一条日志 + 落一行 JSONL。

    这是这次重构最要紧的一件：以前只有"她说了怪话"才会留证，
    50% 静音这种问题根本等不到那个触发点。
    """
    kind = ev.get("kind", "?")
    detail = " ".join("%s=%s" % (k, v) for k, v in ev.items()
                      if k not in ("kind", "at"))
    if kind == "low_level_ok":
        log("上行电平恢复（%s）", detail)
    elif kind == "low_level":
        log("!! 上行电平过低（%s）—— ASR 可能判不出人声："
            "拉高输入音量、关掉系统降噪、靠近麦克风", detail)
    else:
        log("!! 上行音频异常（%s）：%s", kind, detail)
    try:
        _QUALITY_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(_QUALITY_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    except Exception:
        pass
    if cfg.audio_debug:
        try:
            p = HERE / ".private" / "debug" / ("mic-%d.wav" % int(ev["at"]))
            _mic_dump(sess, p)
        except Exception:
            pass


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
            import json as _json
            try:
                d = _json.loads(line)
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
        log("rtc_loop 建引擎失败：%s", e)
        return

    # 流还活着就**不要再发 session.config**：那会把服务端那条会话的上下文清掉。
    # 页面刷新时引擎会话本来是常驻的，重发一次就变成"失忆"。
    if getattr(eng, "stream_ready", lambda: False)():
        log("复用现有流（不重发配置，保留上下文）")
    else:
        base = build_prompt(sess, ENGINE.prompt or "")
        recent = _recent_block()
        if recent:
            base = base + "\n\n【本场对话 · 最近几轮（重连补回）】\n" + recent
            log("重连补上刚才的对话（%d 字）", len(recent))
        await eng.open_stream(prompt=base)
    q: asyncio.Queue = asyncio.Queue(maxsize=200)
    sess.rtc_q = q
    ACT["rtc_ready_at"] = time.monotonic()
    # 流（重）建了，就没有"她正在说话"这回事 —— 重新开门。
    # 否则引擎在她说话时断线，speaking 卡 True，主播的麦就永远进不去。
    sess.speaking = False
    sess.cut = False
    # 建流期间攒下的那几帧，先补进去 —— 否则"刚连上说的第一句"永远丢
    pre = list(getattr(sess, "rtc_pre", []) or [])
    sess.rtc_pre = []
    # 刚开播的头两秒不补推：那时候的帧是"按开播之前"的杂音/呼吸，
    # 推进去她会先冒一声"嗯"。重连时补推才是有意义的。
    if time.monotonic() - ACT.get("live_since", 0) < 2.0:
        if pre:
            log("开播头两秒，丢弃 %d 帧（不是有效发言）", len(pre))
        pre = []
    for b in pre:
        try:
            q.put_nowait(b)
        except asyncio.QueueFull:
            break
    if pre:
        log("补推了建流前的 %d 帧", len(pre))
    sess.engine = eng

    # 音频实时透传；VAD 只判「说完」做提前 flush，答不答由云端 finish_text 定。
    # VAD_BACKEND=off 时不 build（也不尝试 silero 下载），vad=None 即关断。
    vad_backend = cfg.vad_backend
    _vc = VadConfig()
    _vc.min_silence_ms = cfg.vad_silence_ms
    vad = build_detector(_vc, backend=vad_backend) if vad_backend != "off" else None

    answering = False
    _ans = []                 # 这一轮她说的话，落记录用
    _turn_t0 = 0.0            # 扣扳机时刻（量延迟用）
    _turn_first_audio = 0.0
    _interrupted = False      # 这一轮有没有被主播打断
    _mute_cut = False         # 本轮是否已因"只听不说"掐掉

    TURN_TIMEOUT = 20.0       # 扣了扳机一直没出声
    TURN_STALL = 12.0         # 出声后音频停太久
    _turn_seq = 0
    _turn_id = 0
    _turn_tasks = set()

    async def _watch_turn(tid):
        """这一轮卡住就强制收尾：不让 answering 把后面的轮次全吞掉。"""
        nonlocal answering, _turn_t0, _turn_first_audio, _turn_id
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
            log("这一轮卡住（%s），重开：%0.1fs", why, now - _turn_t0)
            answering = False
            _turn_id = 0
            _turn_t0 = _turn_first_audio = 0.0
            _ans.clear()
            sess.cut = True
            try:
                await eng.cancel()
            except Exception:
                pass
            try:
                sess.play_end(force=True)
            except Exception:
                pass
            await emit({"type": "ai_done", "timeout": True})
            return

    async def pump():
        while True:
            data = await q.get()
            try:
                await eng.push_audio(data)
                sess.up_pushed += 1
                sess.up_last_push = time.monotonic()
            except Exception:
                return
            # 本地 VAD 只做「提前 flush」：让云端早点出 finish_text。
            # 这一轮该不该答由云端 finish_text 决定；本地不再碰 answering/turn。
            for ev_name in vad.feed(data) if vad is not None else ():
                if ev_name == "speech_stopped":
                    try:
                        await eng.trigger()
                    except Exception:
                        pass

    pump_task = asyncio.create_task(pump())
    try:
        while True:
            ev = await eng.recv_event(1.0)
            if ev is None:
                try:
                    from show.recorder import current_session
                    if current_session()["id"] != sid or \
                            current_phase() not in ("live", "pause"):
                        log("换场次/收场：关掉旧会话")
                        return
                except Exception:
                    pass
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
                    try:
                        await eng.cancel()
                    except Exception:
                        pass
                    log("只听不说：掐掉这一轮")
                continue

            if isinstance(ev, AudioChunk):
                if answering and not _turn_first_audio:
                    _turn_first_audio = time.monotonic()
                sess.play_start()        # ← 闭麦：她出声，麦克风就不听
                if not answering:
                    # 我们没扣扳机，它却开始出声 —— 这就是"飘过来的嗯"。
                    ACT["unsolicited"] = ACT.get("unsolicited", 0) + 1
                    if ACT["unsolicited"] <= 5:
                        log("!! 未经请求的音频（第 %d 次）—— 引擎自己开口了", ACT["unsolicited"])
                a = np.frombuffer(ev.pcm, dtype=np.int16)
                if ev.sr != SR_OUT:
                    a = resample(a, SR_OUT, ev.sr)
                ACT["last_audio"] = time.monotonic()
                ACT["audio_bytes"] = ACT.get("audio_bytes", 0) + a.nbytes
                async with sess.send_lock:
                    await ws.send_bytes(a.tobytes())
                continue

            name = ev.get("event", "")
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
                filler = is_filler(said)
                _attr = _attribution_now()
                await _emit_asr(emit, said, True, _attr, filler)

                # 语气词：不算一轮有效发言。端点判定现在是云端 finish_text 主判——
                # 纯语气词进来就静默，不扣扳机。
                if filler:
                    log("语气词：%r%s", said[:12],
                        "（VAD 已扣，云端静默）" if answering else "")
                    R.emit("user.filler", text=said)      # 单独记，别混进"说过的话"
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
                    log("听到：%r（她当时%s说话）", said[:30],
                        "正在" if sess.speaking else "没在")
                    # 话轮边界事件：王哥刚说完一句，导演立刻评估要不要带外递话。
                    _director_kick("user_said", "王哥刚说完一句，半拍该接话")

                # 回声防御：如果引擎把"她自己上一句回答"当成用户发言发回来，
                # 就忽略 —— 这曾在模拟引擎上把编排层逼进无限自问自答。
                # 真实场景里不该发生（她说话时麦克风是关的），但服务端
                # 可能延迟补发 finish_text，绝不能据此再扣一轮。
                if is_echo(said, ACT.get("last_ai_said")):
                    log("忽略回声：%r 是她自己的回答，不是用户说话", said[:20])
                    continue

                # 同一句话被云端延迟重复上报时别再扣 —— 否则她会答两遍。
                dup = (said and said == ACT.get("last_trigger_text")
                       and time.monotonic() - ACT.get("last_trigger_at", 0) < 4.0)
                if dup:
                    log("重复端点，忽略：%r", said[:16])
                if not answering and not dup and not is_watching() and not is_muted(sess):
                    if _floor() == "human":
                        continue          # 人拿话权：等「说完了」
                    if _hold():
                        log("这一轮别接：跳过（finish_text）")
                        continue
                    ACT["last_trigger_text"] = said
                    ACT["last_trigger_at"] = time.monotonic()
                    _turn_first_audio = 0.0
                    _turn_seq += 1
                    _turn_id = _turn_seq
                    answering = True
                    _turn_t0 = time.monotonic()
                    _wt = asyncio.create_task(_watch_turn(_turn_id))
                    _turn_tasks.add(_wt)
                    _wt.add_done_callback(_turn_tasks.discard)
                    await emit({"type": "turn", "state": "start"})
                    await eng.trigger()
            elif name == "llm.delta":
                if is_muted(sess):
                    continue
                piece = ev.get("text") or ev.get("delta") or ""
                _ans.append(piece)
                await emit({"type": "ai_text", "text": piece})
            elif name == "response.tool_waiting":
                call_id = ev.get("id") or ev.get("call_id") or ""
                task = (sess.tool_tasks or {}).get(call_id, "")
                log("委托等待中：%s", (task or "?")[:40])
                await emit({"type": "ai_text", "text": ""})   # 保活，不算回答
                try:
                    content = await handle_delegate(task)
                    log("委托结果：%s", content[:40].replace("\n", " "))
                    await eng.tool_result(call_id, content)
                except Exception as e:
                    log("委托处理失败：%s", e)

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
                log("它想委托：id=%s task=%r args=%r", call_id[:18], task[:40], str(args)[:80])

            elif name == "response.canceled":
                # 被打断：记下"没说完的那半句"，并告诉页面收尾
                _interrupted = True
                answering = False
                _turn_first_audio = 0.0
                sess.cut = True
                if _ans:
                    R.emit("ai.interrupted", text="".join(_ans))
                    _ans.clear()
                    # 话轮边界事件：半拍被打断、话没收尾，导演判断要不要让它收个尾。
                    _director_kick("ai_interrupted", "半拍被打断，话没收尾")
                await emit({"type": "ai_done", "canceled": True})
            elif name in ("response.done", "done"):
                # 服务端收尾可能是 response.done，也可能补一个 done；都算这轮结束。
                was = answering
                answering = False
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
                    _director_kick("ai_said", "半拍刚说完一轮，王哥该接话")
                else:
                    _ans.clear()
    except Exception as e:
        log("rtc_loop: %s", e)
    finally:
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
                from show.config import cfg as _cfg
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
            vad = (build_detector(_vc, backend=cfg.vad_backend)
                   if cfg.vad_backend != "off" else None)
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
            log("聆听会话已开（%s %s→%s）", "只记" if bypass else "翻译", src, tgt)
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
                        log("!! 引擎报错：%s", ev)
                    elif name not in ("text", "finish_text", "llm.delta",
                                      "response.done", "response.canceled", "done"):
                        # 没转写的时候，不认识的引擎事件是唯一的线索。
                        log("引擎事件（未识别）：%s", ev)
                    if name == "text":
                        await _emit_asr(emit, ev.get("text", ""), False,
                                        _attribution_now())
                    elif name == "finish_text":
                        said = (ev.get("text") or "").strip()
                        # 服务端要留一行：聆听模式以前只往页面发，
                        # 出了问题时日志里查不到"她到底听成了什么"。
                        if said:
                            log("听到（%s→%s）：%r", src, tgt, said[:80])
                            if not bypass:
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
            log("翻译会话失败：%s", e)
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


_HANDOFF = {"task": None}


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
    log("新的一场：上下文缓存/挂起动作已清")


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
            log("递话计时到：phase=%s gated=%s", current_phase(), sess.gated())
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
            async with _SafeLock(_TTS_LOCK, "TTS"):
                await nudge(ws, sess, emit, reason="handoff")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log("递话异常：%s", e)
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
        R = recorder.get("audio", "audio_server")
        await emit({"type": "turn", "state": "start"})
        try:
            _, ans = await _pump(ws, req, emit, sess, R, "递话")
            if ans.strip():
                R.emit("ai.proactive", text=ans, reason=reason)
                return True
        except Exception as e:
            log("递话失败：%s", e)
        return False

    hint = (scene + recent + "王哥有一会儿没说话了。"
            "挑一个刚才提到的具体点，说一句你自己的判断，一句话。"
            "如果确实没有可说的，只回一个「无」字。")
    req = TurnRequest(mode=Mode.CHAT, text=hint,
                      prompt=build_prompt(sess, ENGINE.prompt or ""))
    R = recorder.get("audio", "audio_server")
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
        log("自述失败：%s", e)
        return False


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
            async with _SafeLock(_TTS_LOCK, "TTS"):
                await nudge(ACT["ws"], ACT["sess"], ACT["emit"])
        except Exception as e:
            log("idle_watch: %s", e)


def _brief_mainline() -> str:
    """导演的「题」：本场主线 + 不要碰。这是判断「跑题、卡壳、往哪拉」的基准。

    brief.md 是开播前提炼出的四节（本场主线 / 要聊的点 / 观众可能问 / 不要碰），
    对导演判断最有用的是「主线」和「不要碰」。30 秒缓存，提炼后一改就能带上。
    """
    now = time.time()
    if now - _BRIEF_MAIN["ts"] < 30:
        return _BRIEF_MAIN["text"]
    _BRIEF_MAIN["ts"] = now
    _BRIEF_MAIN["text"] = ""
    try:
        from show.recorder import current_session, SESSIONS
        f = SESSIONS / current_session()["id"] / "brief.md"
        if not f.exists():
            return ""
        raw = f.read_text("utf-8", errors="replace")
        kept, cur = [], None
        for line in raw.splitlines():
            if line.startswith("## "):
                cur = line[3:].strip()
                if "主线" in cur or "不要碰" in cur:
                    kept.append(line)
                else:
                    cur = None
            elif cur is not None:
                kept.append(line)
        _BRIEF_MAIN["text"] = "\n".join(kept).strip()
    except Exception:
        _BRIEF_MAIN["text"] = ""
    return _BRIEF_MAIN["text"]


def _director_context(note: str) -> str:
    """导演观察用的上下文：本场主线 + 一句场景说明 + 最近对白。

    主线放最前 —— 导演先有「题」，再对照最近对白判断跑题/冷场。
    """
    parts = []
    main = _brief_mainline()
    if main:
        parts.append("本场主线：\n" + main)
    if note:
        parts.append(note)
    try:
        from show.recorder import current_session, SESSIONS
        p = SESSIONS / current_session()["id"] / "audio.jsonl"
        if p.exists():
            rows = []
            for line in p.read_text("utf-8", errors="replace").splitlines()[-20:]:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                t = d.get("type")
                if t == "user.said":
                    rows.append("王哥：" + (d.get("text") or "")[:120])
                elif t == "ai.said":
                    rows.append("半拍：" + (d.get("text") or "")[:120])
                elif t == "ai.interrupted":
                    rows.append("半拍（被打断）：" + (d.get("text") or "")[:100])
                elif t == "interrupt":
                    rows.append("—— 王哥打断 ——")
            if rows:
                parts.append("最近对白：\n" + "\n".join(rows[-8:]))
    except Exception:
        pass
    return "\n\n".join(parts)


async def _director_engine():
    """拿直播场次常驻引擎（复用，不另开会话）。"""
    try:
        eng = await get_show_engine()
    except Exception as e:
        log("导演拿引擎失败 %s", e)
        return None
    return eng


async def _director_inject(text: str) -> bool:
    """导演带外递话：复用直播引擎会话 inject，不另开连接，直播中安全。"""
    if not (text or "").strip():
        return False
    eng = await _director_engine()
    if eng is None or not hasattr(eng, "inject"):
        log("导演注入跳过：引擎不支持 inject（%s）", getattr(eng, "name", "?"))
        return False
    return await eng.inject(text.strip())


async def _director_hush(text: str) -> bool:
    """导演纠偏：先打断她正在说的这一轮，再注入纠偏指令。"""
    if not (text or "").strip():
        return False
    eng = await _director_engine()
    if eng is None or not hasattr(eng, "interrupt_http"):
        log("导演纠偏跳过：引擎不支持 interrupt（%s）", getattr(eng, "name", "?"))
        return False
    ok_int = await eng.interrupt_http()
    if not ok_int:
        log("导演纠偏：打断失败，跳过注入")
        return False
    ok_inj = await eng.inject(text.strip())
    return ok_inj


def _director_enabled() -> bool:
    """导演此刻是否允许出手：开关 + 直播 + 对话 + 非静默/观看。

    事件触发与心跳兜底共用这一道闸门，规则只有一处，不会漂。
    """
    try:
        from show import state as _st
        s = _st.read()
        if not s.get("director"):
            return False
        if (s.get("phase") or "prep") != "live":
            return False
        if (s.get("studio") or "talk") != "talk":
            return False
        if s.get("muted") or _watching(s):
            return False
        return True
    except Exception:
        return False


async def _director_evaluate(reason: str, note: str) -> bool:
    """导演评估一次并出手（事件触发 / 心跳兜底共用）。

    reason：触发来源（user_said / ai_said / ai_interrupted / heartbeat）。
    只做「要不要带外递一句」，判断交给 DSH（decide），走 inject 通道。
    返回是否真的递出去。
    """
    if ACT.get("director_busy"):
        return False
    if not _director_enabled():
        return False
    if ACT.get("sess") is None:
        return False
    ACT["director_busy"] = True
    try:
        from show import director as _dir
        instr = await _dir.decide(_director_context(note))
        if not instr or instr.strip(" 。.，,！!？?~～") == "无":
            return False
        ok = await _director_inject(instr)
        if ok:
            log("导演带外递话[%s]：%s", reason, instr[:40].replace("\n", " "))
            # 重置冷场计时，避免导演连环递话
            ACT["last_asr"] = time.monotonic()
            ACT["last_ai_done"] = time.monotonic()
        else:
            log("导演递话失败（inject 未成功）[%s]", reason)
        return ok
    finally:
        ACT["director_busy"] = False


def _director_kick(reason: str, note: str) -> None:
    """事件触发入口：话轮边界到了，非阻塞地触发一次评估。

    和 heartbeat 的区别：heartbeat 等「时间到」，事件是「话轮刚结束」立刻醒。
    防重入（busy）+ 节流（距上次评估不足 cooldown 就跳过），
    别让高频话轮把 DSH 慢活打爆。
    """
    try:
        if not _director_enabled():
            return
    except Exception:
        return
    if ACT.get("director_busy"):
        return
    if time.monotonic() - ACT.get("last_director_eval", 0.0) < cfg.director_cooldown:
        return
    ACT["last_director_eval"] = time.monotonic()
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(_director_evaluate(reason, note))


async def director_watch():
    """导演自主化的**心跳兜底**：只处理「时间流逝型」信号。

    话轮边界的「该不该递话」已由 _director_kick 事件触发，这里只兜两类
    事件覆盖不到的情况：
      1. 纠偏打断 —— 她开口后持续过久（可能跑题/卡壳）。风险高，
         由 director_hush 单独控制。
      2. 纯冷场 —— 双方都沉默超过 cooldown（没有话轮边界事件产生）。

    都不另开引擎连接 —— 直播中安全。
    """
    gated_since = 0.0          # 她这一轮从什么时候开始说话（0 = 没在说）
    while True:
        await asyncio.sleep(cfg.director_tick)
        try:
            if not _director_enabled():
                gated_since = 0.0
                continue
            sess = ACT.get("sess")
            if sess is None:
                continue
            if ACT.get("director_busy"):
                continue                      # 事件触发正在评估，别叠
            # 刚开播这一小段让给人，导演别抢开场
            if time.monotonic() - ACT.get("live_since", 0) < cfg.director_cooldown:
                continue

            now = time.monotonic()
            # 追踪「她正在说」的持续时间
            if sess.gated():
                if gated_since == 0.0:
                    gated_since = now
            else:
                gated_since = 0.0

            # 场景 1：纠偏打断（她持续说太久，且开启了这个高风险开关）
            if (cfg.director_hush and gated_since
                    and now - gated_since >= cfg.director_hush_after):
                ACT["director_busy"] = True
                try:
                    from show import director as _dir
                    ctx = _director_context(
                        "搭档（半拍）已经连续说了 %.0f 秒，可能跑题或卡壳。" % (
                            now - gated_since))
                    instr = await _dir.decide(ctx)
                    if instr and instr.strip(" 。.，,！!？?~～") != "无":
                        ok = await _director_hush(instr)
                        if ok:
                            log("导演纠偏打断：%s", instr[:40].replace("\n", " "))
                        else:
                            log("导演纠偏失败")
                    gated_since = 0.0         # 无论成败，这一轮不再重复打断
                finally:
                    ACT["director_busy"] = False
                continue

            # 场景 2：纯冷场兜底（事件触发没接住、双方沉默的情况）
            since = now - max(ACT.get("last_asr", 0.0), ACT.get("last_ai_done", 0.0))
            if since < cfg.director_cooldown:
                continue                      # 还没冷到要介入
            if await _director_evaluate("heartbeat", "冷场时长：%.0f 秒" % since):
                log("导演心跳兜底递话")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log("导演观察：%s", e)


async def stream_engine_tts(ws, text):
    """
    按端口取音频并**边收边发**。
    等整段合成完再发，首包延迟会等于总时长 —— 这正是 TTS 最容易踩的坑。
    返回是否发出了音频；没发就让调用方回退。
    """
    if ENGINE is None or not ENGINE.caps.supports("tts"):
        return False
    await ENGINE.open()
    sent = 0
    async for ev in ENGINE.turn(TurnRequest(mode=Mode.TTS, text=text, sr=SR_OUT)):
        if isinstance(ev, AudioChunk):
            a = np.frombuffer(ev.pcm, dtype=np.int16)
            if ev.sr != SR_OUT:
                a = resample(a, SR_OUT, ev.sr)
            await ws.send_bytes(a.tobytes())
            sent += len(ev.pcm)
    return sent > 0


async def preview_voice(text: str, voice: str = "") -> bytes:
    """试听：单独开一条短会话合成，别碰她正在用的那条。"""
    import io
    import wave
    from voice.adapters.xknot_rtc import XknotRTC
    uri = getattr(ENGINE, "uri", "") if ENGINE is not None else ""
    tok = getattr(ENGINE, "token", "") if ENGINE is not None else ""
    if not uri:
        from show.config import cfg as _cfg
        uri, tok = _cfg.uri, _cfg.token
    if not uri or not tok:
        raise RuntimeError("没有引擎凭据")
    eng = XknotRTC(uri, tok, voice=voice or None)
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
        try:
            await eng.close()
        except Exception:
            pass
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
    """系统 say → 48k mono int16。占位 TTS，接口来了整体替换这一个函数。"""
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


# ---------------------------------------------------------------- WS

async def ws_handler(request):
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=4 * 1024 * 1024)
    await ws.prepare(request)
    REC = recorder.get("audio", "audio_server")
    sess = Session()
    ACT["cid"] = ACT.get("cid", 0) + 1
    sess.cid = ACT["cid"]
    if cfg.audio_enhance != "off":
        try:
            from voice.enhance import EnhanceConfig, VoiceChain
            # 后端钉 energy：实测和 silero 效果完全一致，但不用下载/加载模型，
            # 也不会因为模型缺失在启动时失败。
            sess.enhancer = VoiceChain(EnhanceConfig(), backend="energy")
            log("上行前处理：谱减 + 门控（AUDIO_ENHANCE=%s，延迟 +20ms）",
                cfg.audio_enhance)
        except Exception as e:
            sess.enhancer = None
            log("!! 上行前处理建不起来，改直通：%s", e)
    last_vad = 0.0
    log("client connected from %s", request.remote)

    async def emit(obj):
        await ws.send_str(json.dumps(obj, ensure_ascii=False))

    # ws / sess / emit 只指向 leader：打断、递话、静音都该打到跑引擎的那一页。
    # 第二个页面连上来只同步画面，不能把这三个指针换掉。
    ACT["last"] = time.monotonic()
    ACT.setdefault("clients", {})[ws] = (sess, emit)

    # 多标签只允许一个客户端跑引擎会话。
    # 否则每个页面各开一条，你开两个窗口就会有两张嘴同时说话。
    loop_task = None

    async def _rtc_supervisor(ws=ws, sess=sess, emit=emit, REC=REC):
        """常开流守护：断了重连；换场次/收场就掐掉旧流。"""
        n = 0
        task = None
        try:
            while True:
                # 准备/收场：不建流，等开播
                while (current_phase() not in ("live", "pause")
                       and ACT.get("leader") is ws):
                    await asyncio.sleep(1.0)
                if ACT.get("leader") is not ws:
                    return
                task = asyncio.create_task(rtc_loop(ws, sess, emit, REC))
                while not task.done():
                    try:
                        await asyncio.wait_for(asyncio.shield(task), 1.0)
                    except asyncio.TimeoutError:
                        pass
                    if ACT.get("leader") is not ws:
                        task.cancel()
                        break
                    if current_phase() not in ("live", "pause"):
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
                    log("常开流异常退出：%s", e)
                task = None
                if ACT.get("leader") is not ws:
                    return
                n += 1
                ACT["rtc_reconnects"] = n
                delay = 0.6 if n <= 2 else min(10.0, 0.6 * (2 ** min(n - 2, 5)))
                if n <= 2 or n % 10 == 0:
                    log("常开流重连（第 %d 次，%.1fs 后，%s）", n, delay,
                        time.strftime("%H:%M:%S"))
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
                log("翻译会话异常：%s", e)
            if ACT.get("leader") is not ws:
                return
            await asyncio.sleep(0.5)

    async def become_leader():
        """把引擎接过来。刷新时新旧连接会短暂重叠，所以这个动作可能发生在
        连接之后（旧 leader 断开、这一页的下一个音频帧）。

        只有舞台页（?role=stage）能接管；控制台、脚本、检查连接都不抢 leader，
        否则它们一断，直播页的常开流就被带停。
        """
        if request.query.get("role") != "stage":
            log("非舞台连接，不接管 leader")
            return False
        if ACT.get("leader") is not None:
            return False
        old = ACT.get("loop_task")
        if old is not None and not old.done():
            old.cancel()
            log("旧的常开流已停（换页）")
        ACT["leader"] = ws
        ACT.update({"ws": ws, "sess": sess, "emit": emit})
        ACT["loop_task"] = asyncio.create_task(_rtc_supervisor())
        ACT["tr_task"] = asyncio.create_task(_tr_supervisor())
        old_dw = ACT.get("dwatch_task")
        if old_dw is not None and not old_dw.done():
            old_dw.cancel()
        ACT["dwatch_task"] = asyncio.create_task(director_watch())
        log("这一页接管引擎（leader）")
        try:
            await emit({"type": "role", "leader": True})
        except Exception:
            pass
        return True

    if ACT.get("leader") is None:
        await become_leader()
    else:
        log("已有一页在跑，这一页只同步画面")
        # 告诉它别开麦：这不只是省带宽，macOS 上两个标签页同抢输入时，
        # 后拿到的那一路常常只收到静音，会把诊断搅乱。
        try:
            await emit({"type": "role", "leader": False})
        except Exception:
            pass

    # 模式缓存：每帧都读 state 会打满磁盘，0.5 秒一次足够
    _mode_cache = {"t": 0.0, "mode": "talk"}

    def _mode_now():
        now = time.monotonic()
        if now - _mode_cache["t"] > 0.5:
            _mode_cache["mode"] = _studio()
            _mode_cache["t"] = now
        return _mode_cache["mode"]

    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                # 准备阶段：它没有耳朵。
                # 不是"听见但不说"，是根本不收 —— 这时候它只跟打字和后台打交道。
                if current_phase() == "prep":
                    continue
                # 暂停阶段同理：遮罩只是给人看的，麦克风还开着就白暂停了。
                if current_phase() == "pause":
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
                            getattr(sess, "cid", 0))
                    continue
                # 上行的唯一入口：拆帧头、体检、留证。返回的 PCM 和以前一字不差，
                # 所以下游（引擎/队列）完全不用改。拆不开的帧记账后原样透传。
                pcm = sess.mic.push(msg.data)
                for ev in sess.mic.take_events():
                    _mic_event(sess, ev)
                if pcm is None:
                    continue
                # 上行前处理（默认开，AUDIO_ENHANCE=off 才关）。只在「正好一帧 640 字节」时过链：
                # 链固定延迟一帧、按整帧吐字节，长度对不上就是对不齐，
                # 那种情况宁可不处理也不能让下游收到错位的音频。
                if sess.enhancer is not None and len(pcm) == FRAME_BYTES:
                    try:
                        pcm = sess.enhancer.process(pcm)
                    except Exception as e:
                        log("!! 上行前处理失败，改直通：%s", e)
                        sess.enhancer = None
                # 静音门控：低于阈值的帧填零再送引擎。没人说话时麦克风收进来的
                # 是 -45~-54 dBFS 底噪，服务端 VAD 会把它判成"语音"→断句→ASR 脑补
                # 乱码（幽灵）。填零（而非丢帧）保住了本地 VAD 的静音检测和协议时序。
                if cfg.noise_gate_db > -120.0 and pcm:
                    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16)
                    if a.size:
                        dbfs = 20.0 * float(np.log10(max(rms(a), 1e-8)))
                        if dbfs < cfg.noise_gate_db:
                            pcm = bytes(len(pcm))
                            sess.up_gated_noise += 1
                # 聆听：只进专职会话；对话：进主会话
                _m = _mode_now()
                if _m == "listen":
                    if getattr(sess, "tr_q", None) is not None:
                        try:
                            sess.tr_q.put_nowait(pcm)
                        except asyncio.QueueFull:
                            sess.up_drops += 1     # 静默丢帧：一定要记账
                        continue
                    if not hasattr(sess, "tr_pre"):
                        sess.tr_pre = []
                    sess.tr_pre.append(pcm)
                    if len(sess.tr_pre) > 90:
                        sess.tr_pre.pop(0)
                    continue
                if getattr(sess, "rtc_q", None) is not None and not sess.gated():
                    try:
                        sess.rtc_q.put_nowait(pcm)
                    except asyncio.QueueFull:
                        sess.up_drops += 1     # 静默丢帧：一定要记账
                    continue
                if getattr(sess, "speaking", False):
                    # 闭麦：她正在说，这一帧按设计丢掉。单独记一笔，
                    # 免得看 uplink.pushed 不动时误以为链路断了。
                    sess.up_gated = getattr(sess, "up_gated", 0) + 1
                    continue
                if ENGINE is not None and ENGINE.caps.supports("full"):
                    # 常开流还没建好（刚连上 / 正在重连，约 0.6 秒）。
                    # 这期间的话不能扔——先攒 3 秒，流一通就补推上去。
                    # 不退回旧断句路径：那条路没有热词、没有委托、语气词也不滤。
                    if not hasattr(sess, "rtc_pre"):
                        sess.rtc_pre = []
                    sess.rtc_pre.append(pcm)
                    if len(sess.rtc_pre) > 90:        # 90 * 20ms ≈ 1.8 秒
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
                        sess.mic.enable_framed()
                    dev = str(cmd.get("device") or "").strip()
                    if dev:
                        sess.mic_device = dev
                        if VR_MIC_RE.search(dev):
                            log("!! 麦克风是虚拟设备（%s）—— 没被喂数据时整段静音，"
                                "请换成内置或外接麦克风", dev)
                        else:
                            log("麦克风设备：%s", dev)
                    await emit({"type": "config_ack", "mic": ver,
                                "micProbe": cfg.audio_debug})
                    log("客户端握手：帧头 v%s，探针 %s", ver,
                        "开" if cfg.audio_debug else "关")
                    continue

                if t == "mic_gain":
                    # 一直上报（不跟探针走）：电平低的时候，这一项是唯一能分清
                    # "没放大"和"放大了但信号本身不行"的证据。
                    try:
                        sess.mic_gain_db = round(float(cmd.get("db")), 1)
                    except (TypeError, ValueError):
                        pass
                    continue

                if t == "mic_stat":
                    # 客户端自报的发送侧统计。和 sess.mic.stats 一比，
                    # 就能分清"零"是发送端产生的还是链路产生的。
                    # gainDb 是客户端增益级的实际倍率 —— 电平还低的时候，
                    # 这一项能立刻分出"没放大"还是"放大了但信号本身不行"。
                    got = {"posts": cmd.get("posts"), "zero": cmd.get("zero"),
                           "rawZero": cmd.get("rawZero"), "rawRms": cmd.get("rawRms"),
                           "preRms": cmd.get("preRms"), "upRms": cmd.get("upRms"),
                           "gainDb": cmd.get("gainDb"), "seq": cmd.get("seq")}
                    if cfg.audio_debug:
                        log("mic_stat %s | 服务端 %s", got, sess.mic.stats)
                        try:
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
                    # 打字只给导演，两个阶段都一样：半拍只听麦克风。
                    REC.emit("user.said", text=text, via="text")
                    try:
                        from show import prep as _pp
                        _pp.append("王哥", text, "text")
                    except Exception as e:
                        log("准备记录写入失败：%s", e)
                    await _emit_asr(emit, text, True, _typed_attr())
                    if current_phase() == "prep":
                        log("准备阶段打字：交给导演")
                        t = ACT.get("director_task")
                        if t is not None and not t.done():
                            t.cancel()
                        ACT["director_task"] = asyncio.create_task(_director_reply())
                    else:
                        # 直播里打字不送引擎 —— 那会另开一条会话，把语音踢断。
                        await emit({"type": "directive", "name": "note",
                                    "state": "on", "label": "已交给导演"})
                        log("直播阶段打字：只给导演，不送引擎")

                elif t == "frame":
                    try:
                        jpg = base64.b64decode(cmd.get("data", ""))
                        loop = asyncio.get_running_loop()
                        if vision is None:
                            continue
                        obs = await loop.run_in_executor(None, vision.observe, jpg)
                        ch = vision.delta(sess.vision, obs)
                        sess.vision, sess.vision_change = obs, ch
                        await emit({"type": "vision", "desc": obs.get("desc", ""),
                                    "change": ch or ""})
                        if ch:
                            log("vision: %s  （%s）", obs.get("desc", ""), ch)
                    except Exception as e:
                        log("vision 失败：%s", e)

                elif t == "play":
                    # 客户端上报真实播放状态，比服务端估的准；只在状态翻转时打日志
                    if cmd.get("state") == "start":
                        if not sess.speaking:
                            log("play start（她正在说话）")
                        sess.play_start(max(0, int(cmd.get("ms") or 0)))
                    else:
                        if sess.speaking:
                            log("play end（她没说话）")
                        sess.play_end()

                elif t == "player":
                    ACT["player"] = {
                        "ctx": cmd.get("ctx"),          # running / suspended / none
                        "playing": bool(cmd.get("playing")),
                        "got": cmd.get("bytes") or 0,
                        "played": cmd.get("played") or 0,
                    }
                    if cmd.get("ctx") == "suspended":
                        log("!! 页面播放器被浏览器挂起（没有手势）→ 没有声音")

                elif t == "interrupt":
                    # 打断：扬声器已经停了，只留 100ms 防尾音
                    sess.play_end(force=True)
                    # 还要让引擎停 —— 否则它继续生成、继续推音频，
                    # 你插的话会被它的下一段盖住。
                    try:
                        if sess.engine is not None:
                            await sess.engine.cancel()
                            log("已取消引擎当前回答")
                    except Exception as e:
                        log("取消失败：%s", e)
                    log("interrupt (%s)", cmd.get("why", "manual"))
                    REC.emit("barge", ratio=cmd.get("ratio"), why=cmd.get("why"))

                elif t == "erle":
                    log("ERLE  α(far→mic)=%.1f dB  β(after AEC)=%.1f dB  Δ=%.1f dB",
                        cmd.get("off", 0), cmd.get("on", 0), cmd.get("erle", 0))
                    REC.emit("erle", off=cmd.get("off"), on=cmd.get("on"),
                             erle=cmd.get("erle"))

                elif t == "speak":
                    text = (cmd.get("text") or "").strip()
                    if not text:
                        continue
                    await emit({"type": "say", "text": text,
                                "engine": ENGINE.name if ENGINE else "say"})
                    REC.emit("ai.say", text=text, engine=ENGINE.name if ENGINE else "say")
                    streamed = False
                    try:
                        sess.play_start(1500)       # 先兜住开头，客户端会报真实时长
                        # 两个标签同时说会把引擎连接打断，串行化
                        async with _SafeLock(_TTS_LOCK, "TTS"):
                            streamed = await stream_engine_tts(ws, text)
                    except Exception as e:
                        await emit({"type": "log", "level": "err",
                                    "msg": "引擎 TTS 失败，回退本地：%s" % e})
                    if not streamed:
                        try:
                            loop = asyncio.get_running_loop()
                            pcm = await loop.run_in_executor(None, render_say, text)
                        except Exception as e:
                            await emit({"type": "log", "level": "err", "msg": "TTS 失败：%s" % e})
                            continue
                        sess.play_start(int(len(pcm) * 1000 / SR_OUT))
                        await stream_pcm(ws, pcm)
                    log("say %r via %s", text[:16], "engine" if streamed else "say")

    except Exception as e:
        log("ws error: %s", e)
    finally:
        log("client disconnected")
        try:
            if loop_task is not None:
                loop_task.cancel()
        except Exception:
            pass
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
            dw = ACT.get("dwatch_task")
            if dw is not None and not dw.done():
                dw.cancel()         # 导演观察跟着 leader 一起停
            ACT["dwatch_task"] = None
            log("leader 页已断开（常开流已停）")
        if ACT.get("ws") is ws:
            ACT.update({"ws": None, "sess": None, "emit": None})
    return ws


class _SafeLock:
    """
    带超时的锁。

    锁被一条卡住的回合占着，后来的回合就会永远阻塞，而且连日志都不打 ——
    表现就是"输入了没反应"。等 8 秒拿不到就放弃并记一笔：
    宁可这句没回声，也不能整条管道装死。
    """
    def __init__(self, lock, name="lock"):
        self.lock = lock
        self.name = name
        self.held = False

    async def __aenter__(self):
        if self.lock is None:
            return self
        try:
            await asyncio.wait_for(self.lock.acquire(), 8.0)
            self.held = True
        except asyncio.TimeoutError:
            log("! %s 等 8 秒没拿到，跳过本次占用", self.name)
            self.held = False
        return self

    async def __aexit__(self, *a):
        if self.held:
            try:
                self.lock.release()
            except Exception:
                pass
        return False



class _null_lock:
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


def log(fmt, *a):
    """结构化日志。落可解析的行（墙钟时间戳 + 级别），同时进 stdout 和文件。"""
    try:
        _lg.info(fmt, *a)
    except Exception:
        print("[audio] " + (fmt % a if a else fmt), flush=True)


# ---------------------------------------------------------------- app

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
    log("主播麦克风：%s", "开" if on else "关")
    return web.json_response({"ok": bool(ok), "mic": on})


async def subtitle_endpoint(request):
    """字幕：含外部音源 / 仅对话。"""
    try:
        data = await request.json()
    except Exception:
        data = {}
    on = bool(data.get("on"))
    try:
        from show import state as _st
        _st.update(subtitle_ext=on)   # 写进 state.json：刷新控制台后开关状态不丢
    except Exception:
        pass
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
    log("这一轮别接：%s", "armed" if on else "取消")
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
        from show import state as _st
        _st.set_muted(on)
    except Exception:
        pass
    if sess is not None:
        sess.mode = "silent" if on else "talk"
    if ACT.get("emit"):
        try:
            await ACT["emit"]({"type": "directive", "name": "mute",
                               "state": "on" if on else "off",
                               "label": "后方准备中 · 已静音" if on else ""})
        except Exception:
            pass
    log("静默 → %s", "开" if on else "关")
    return web.json_response({"ok": True, "muted": on})


async def nudge_endpoint(request):
    """导演点一下，让它自己接一句。"""
    if not ACT["ws"] or ACT["sess"] is None:
        return web.json_response({"ok": False, "why": "没有在线客户端"}, status=409)
    if current_phase() == "live":
        # 手动作一句会另开引擎会话，同一个 token 只允许一条 —— 会把正在跑的语音踢断。
        return web.json_response(
            {"ok": False,
             "why": "直播中不能用：它会另开一个引擎会话，服务端会把正在跑的语音断开"}, status=409)
    try:
        async with _SafeLock(_TTS_LOCK, "TTS"):
            ok = await nudge(ACT["ws"], ACT["sess"], ACT["emit"])
        return web.json_response({"ok": ok})
    except Exception as e:
        return web.json_response({"ok": False, "why": str(e)}, status=500)


async def session_info(request):
    """把引擎当前的 session_id 和它的 HTTP 基地址交出去，供带外干预使用。"""
    sid = getattr(ENGINE, "session_id", "") if ENGINE else ""
    uri = getattr(ENGINE, "uri", "") if ENGINE else ""
    base = ""
    if uri:
        # 保留完整路径：wss://host/v1/tools/rtc → https://host/v1/tools/rtc。
        # 切掉路径会让 inject 打到 404。
        base = uri.replace("wss://", "https://").replace("ws://", "http://")
    return web.json_response({"session_id": sid, "base": base,
                              "engine": ENGINE.name if ENGINE else None})


async def static_file(request):
    name = request.match_info["name"]
    target = (HERE / name).resolve()
    if target != HERE and HERE not in target.parents:
        raise web.HTTPNotFound()
    if not target.is_file():
        raise web.HTTPNotFound()
    resp = web.FileResponse(target)
    if target.suffix in (".html", ".js", ".css"):
        resp.headers["Cache-Control"] = "no-store"   # 本地工具：刷新就该是新代码
    return resp


def _selfcheck():
    """启动自检：关键名字缺一个就不启动。

    宁可起不来，也不要带着半条命上线 —— 语音哑了比报错难查得多。
    """
    need = ("SHOW", "ACT", "ENGINE", "Session", "current_phase", "set_phase",
            "is_filler", "is_muted", "rtc_loop", "ws_handler", "build_prompt",
            "handle_delegate", "get_show_engine", "_pump", "_broadcast",
            # 每个路由的处理函数都必须在 —— 挂了一个不存在的名字，
            # 服务会直接起不来（控制台的「关我的麦」就这么哑过一次）
            "health_endpoint", "interrupt_endpoint", "phase_endpoint",
            "mute_endpoint", "hold_endpoint", "mic_endpoint", "subtitle_endpoint",
            "busy_endpoint", "nudge_endpoint", "mic_wav_endpoint")
    import sys as _sys
    missing = [n for n in need if n not in globals()]
    if missing:
        print("✗ 启动自检失败，缺这些：%s" % ", ".join(missing), file=_sys.stderr)
        print("  这些名字通常是重构时被误删的。先修好再启动。", file=_sys.stderr)
        raise SystemExit(1)


