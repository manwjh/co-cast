# -*- coding: utf-8 -*-
"""
轮次/导演/路由共享的运行时与纯函数。

这里只放「共享状态 + 无副作用的判定/拼装」，不 import rtc / director / http
（core 是基层，依赖方向只能往下）。

持有：
  · 引擎实例 ENGINE 与 TTS 串行锁
  · 活状态别名 ACT / SHOW（真身在 app.runtime.CTX）
  · 各类缓存（记忆 / 简报 / 专名 / 准备记录）
  · prompt 拼装、语气词、归属、模式判定、广播等纯函数
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path

from app.config import cfg
from app.runtime import CTX as _CTX, spawn
from agentic_rtc import registry

HERE = Path(__file__).resolve().parent.parent.parent
SR_IN, SR_OUT = 16000, 48000

try:
    from show.version import VERSION as _VERSION
except Exception:
    _VERSION = "0.0.0"

try:
    from show.logging_setup import get as _get_logger
    _lg = _get_logger("agentic-rtc")
except Exception:
    import logging as _logging
    _lg = _logging.getLogger("co-cast.agentic-rtc")

VOICE = cfg.say_voice


# 日志类别（kind）：观测台据此渲染标签。语义收敛在这里，不散落各文件。
KIND_HEARD = "听"      # ASR 转写 / 听到
KIND_ALERT = "警"      # 告警（配 warn/error 级别）
KIND_DIRECTOR = "导"   # 导演
KIND_CUE = "话"        # 主动自述
KIND_SESSION = "会"    # 会话 / 引擎生命周期
KIND_TOOL = "委"       # 委托 / 工具调用
KIND_STREAM = "流"     # 连接 / 上行 / 握手


def log(fmt, *a, kind="", warn=False, error=False):
    """结构化日志。落可解析的 5 列（时间/级别/服务/类别/消息）。

    kind：语义类别，见 KIND_* 常量；空 = 普通日志（观测台占位 "-"）。
    warn/error：真实日志级别（观测台按级别着色）。
    """
    if error:
        lvl = logging.ERROR
    elif warn:
        lvl = logging.WARNING
    else:
        lvl = logging.INFO
    try:
        _lg.log(lvl, fmt, *a, extra={"kind": kind})
    except Exception:
        print("[audio] " + (fmt % a if a else fmt), flush=True)


# 人设即 prompt：它自己 + 它对面的那个人。缺一半，它就不认识对面是谁。
def _load_prompt():
    """默认人设 + 主播人设拼成一份 prompt（实现在 show/compose.py）。"""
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


def tts_lock():
    """TTS 串行锁的实时读取。它在 main() 里才被赋成真锁，别 import 时绑定。"""
    return _TTS_LOCK

# 活状态住在 app/runtime.py（有主人、能重置、带单会话守卫），这里只做别名。
ACT = _CTX.act
SHOW = _CTX.show

_MEM = {"ts": 0.0, "text": ""}
_SHOW = {"ts": 0.0, "text": ""}

_QUALITY_LOG = cfg.state_file.parent / "audio-quality.jsonl"

# 常见虚拟声卡：没被喂数据时整段静音。客户端报上来的设备名要能被认出来并告警。
VR_MIC_RE = re.compile(
    r"virtual|虚拟|TFFAudio|tranScreen|BlackHole|Soundflower|Loopback|"
    r"Parrot|MAXHUB|VB-?Cable|Aggregate|聚合", re.I)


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
        f = cfg.state_file.parent / "memory.md"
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
    """把准备阶段最近的记录拼进 prompt。

    准备期的打字只写 prep.jsonl，不一定到得了语音服务；直接拼进 prompt，
    打字和说话对模型就等价了。只在还没有简报时拼。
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
    """这句话是不是只是「嗯」了一声。

    主播清嗓子、点头附和都不该算一轮 —— 算了，她就会接一句废话。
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
        from app import state as _st
        return _watching(_st.cached())
    except Exception:
        return False


def is_muted(sess) -> bool:
    """静默：只听不说 / 观看模式。状态存在 show.state，会话上的 mode 是兜底。"""
    try:
        from app import state as _st
        s = _st.cached()        # 热路径：100ms 只读快照；写状态会立刻失效
        if (s.get("studio") or "talk") != "talk":
            return True         # 聆听：窗口在记，不出声
        if s.get("muted") or _watching(s):
            return True
    except Exception:
        pass
    return getattr(sess, "mode", "talk") == "silent"


def _hold() -> bool:
    """「这一轮别接」：按一次只挡下一轮。

    第一次命中后留 4 秒 guard：同一声「说完」可能从本地 VAD 与云端
    finish_text 两条路径先后到达，要一起挡住。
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
        from app import state as _st
        return bool(_st.read().get("translate", True))
    except Exception:
        return True


def _floor() -> str:
    try:
        from app import state as _st
        return (_st.read().get("floor") or "auto")
    except Exception:
        return "auto"


_LANG_CN = {"en": "英文", "zh": "中文"}


def _translate_langs() -> tuple[str, str]:
    try:
        from app import state as _st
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

    只用来发现「配置方向和实际说话不符」，不参与任何判定。
    """
    if not text:
        return ""
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return "zh" if cjk / max(len(text), 1) > 0.3 else "en"


def _warn_dir_mismatch(sess, said: str, src: str, tgt: str) -> None:
    """方向和实际语言不符时提醒一次。

    不符时提示词会把中文「翻」成中文：不报错、不出声、字幕照旧，
    最容易被当成「翻译坏了」查半天。让日志直接说清该改哪个方向。
    """
    if getattr(sess, "_dir_warned", False):
        return
    got = _spoken_lang(said)
    if not got or got == src:
        return
    sess._dir_warned = True
    want = "zh2en" if got == "zh" else "en2zh"
    log("翻译方向是 %s→%s，但听到的是%s；这条会原样输出不翻译。"
        "想真正翻译请切方向：python3 live.py direction %s",
        _LANG_CN.get(src, src), _LANG_CN.get(tgt, tgt), _LANG_CN.get(got, got), want,
        kind=KIND_ALERT, warn=True)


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

    对话常开流和聆听会话共用同一份字段；否则前端按一条路写的行为
    （例如「语气词不进转录」）会在另一条路上静默失效。
    """
    if filler is None:
        filler = is_filler(text) if final else False
    msg = {"type": "asr", "text": text, "final": bool(final),
           "filler": bool(filler)}
    msg.update(attr.as_event())
    await emit(msg)
    # 端侧感知：记一句现场 + 试一次自动翻图。都是纯内存/百微秒级，
    # 不联网、不启 DSH；失败绝不影响这一轮对话。
    if final and not msg["filler"]:
        try:
            from show import view as _view, cues as _cues
            _view.note(msg.get("who"), text)
            _cues.feed(text, True, msg.get("who"), bool(msg.get("known")))
        except Exception:
            pass


def _record_said(said: str, rec=None, attr=None) -> None:
    """他说的话落记录：正常进对话；聆听只进本场笔记。

    attr 是归属；不给就当场求一次（判定只在 attribution 里做）。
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
                rec = _rec("audio", "agentic-rtc")
            extra = {}
            # 这句话对应哪段音频：VAD 收口时挂在连接上的 last_seg（show/speech.py）。
            # 只认 60 秒内的，避免把上一段的区间贴到后来的文字输入上。
            seg = getattr(ACT.get("sess"), "last_seg", None)
            try:
                if isinstance(seg, dict) and \
                        time.time() - float(seg.get("at") or 0) < 60:
                    extra = {"t0_ms": int(seg["t0_ms"]), "t1_ms": int(seg["t1_ms"])}
            except Exception:
                extra = {}
            rec.emit("user.said", text=said, who=attr.who,
                     known=attr.known, basis=attr.basis, **extra)
    except Exception:
        pass


def current_phase() -> str:
    """现在哪个阶段。控制面信号，直接读文件，不经过热路径缓存。"""
    try:
        from app import state as _st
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


def _research_block() -> str:
    """本场查到的资料：委托结果（可能比那一轮对话晚几十秒才回来）。

    单独一块，不和「聆听笔记」混：笔记是听到的（来源可能不确定），
    资料是查实的（可以当事实引用）。
    """
    try:
        from show.research import block
        return block()
    except Exception:
        return ""


def persona_prompt():
    """本场人设 prompt：按本场 meta.json 选的 persona 拼 persona + host。

    这是「base」的唯一来源；ENGINE.prompt 是启动时的兜底。
    """
    try:
        from show.compose import current_roles
        return current_roles()
    except Exception:
        return (getattr(ENGINE, "prompt", "") or "") if ENGINE is not None else ""


def build_prompt(sess, base):
    """本场 prompt 只放本场的东西：本场简报 / 素材 / 专名 / 笔记 / 资料。

    上一场的记忆不在这里 —— 它只走 delegate 的显式召回。
    状态 skill 由 compose.skills_for 按 state 挂载。
    """
    from show.compose import skills_for, assemble

    parts = [base] if base else []

    # 状态 skill（按 state.json 挂载）
    try:
        from app import state as _st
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

    # 准备阶段预研的「他等会儿会问到」：只露最近 3 条，RTC 能直接答。
    try:
        from show import prepared as _pre
        pre = _pre.block(3)
    except Exception:
        pre = ""
    if pre:
        parts.append(pre)

    hots = _hotwords_block()
    if hots:
        parts.append(hots)

    notes = _notes_block()
    if notes:
        parts.append(notes)

    research = _research_block()
    if research:
        parts.append(research)

    return assemble(*parts)


async def _broadcast(obj):
    """把事件发给所有舞台页，同时推给 SSE。

    多标签时只有一个 leader 跑引擎/开麦/出声；但对话文本、阶段提示、
    turn 状态属于所有舞台页共享的「画面」，必须一起收到，否则第二个
    页面看起来像另一条流。音频二进制仍只发给 leader。
    """
    ok = False
    for cws in list((ACT.get("clients") or {}).keys()):
        if getattr(cws, "closed", False):
            continue
        try:
            await cws.send_json(obj)
            ok = True
        except Exception:
            pass
    try:
        from app.bus import publish
        await publish(str(obj.get("type") or "prep"), obj)
    except Exception as e:
        log("SSE 广播失败：%s", e, kind=KIND_ALERT, warn=True)
    return ok


# 最近的麦克风原始音频（10 秒）。出怪话时存成 wav，一听就知道是哪儿来的。
# 环挂在 Session 上（按连接隔离）；这里只保留落盘的路径与写法。
def _mic_dump(sess=None, out=None) -> str:
    """把这条连接最近 10 秒的上行音频存成 wav，返回路径。"""
    out = out or (cfg.state_file.parent / "last-mic.wav")
    try:
        if sess is not None and getattr(sess, "mic", None) is not None:
            return sess.mic.dump_wav(out)
    except Exception:
        pass
    return ""


def _write_wav(path, pcm) -> str:
    try:
        import wave
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(p), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(pcm)
        return str(p)
    except Exception:
        return ""


def _mic_dump_async(sess=None, out=None) -> None:
    """留证写盘挪出事件循环：PCM 先在主线程快照，避免和收帧并发改环。"""
    out = out or (cfg.state_file.parent / "last-mic.wav")
    try:
        mic = getattr(sess, "mic", None) if sess is not None else None
        if mic is not None:
            spawn(asyncio.to_thread(_write_wav, out, mic.ring_pcm()))
    except Exception as e:
        log("留证异步写盘失败：%s", e, kind=KIND_ALERT, warn=True)


def _mic_event(sess, ev: dict) -> None:
    """上行体检告警：打一条日志 + 落一行 JSONL。

    除了「她说了怪话」，持续静音/丢帧这类问题也要留证，所以入口处就记。
    """
    ev_kind = ev.get("kind", "?")
    detail = " ".join("%s=%s" % (k, v) for k, v in ev.items()
                      if k not in ("kind", "at"))
    if ev_kind in ("low_level", "low_level_ok"):
        # 「系统卡住了」最常见真因：麦克风几乎没声音 → 门控把上行全填零 →
        # 本地 VAD 收不到语音段。台上必须看见，不能只写在日志里。
        try:
            if current_phase() in ("live", "pause"):
                spawn(_broadcast({
                    "type": "directive", "name": "mic",
                    "state": "bad" if ev_kind == "low_level" else "on",
                    "label": ("麦克风声音很低" if ev_kind == "low_level"
                              else "麦克风已恢复"),
                }))
        except Exception:
            pass
    if ev_kind == "low_level_ok":
        log("上行电平恢复（%s）", detail, kind=KIND_STREAM)
    elif ev_kind == "long_silence":
        log("上行连续静默 %ss（麦克风可能关了/断了）—— 这一段不会有声音",
            ev.get("seconds", "?"), kind=KIND_ALERT, warn=True)
    elif ev_kind == "low_level":
        log("上行电平过低（%s）—— ASR 可能判不出人声："
            "拉高输入音量、关掉系统降噪、靠近麦克风", detail,
            kind=KIND_ALERT, warn=True)
    else:
        log("上行音频异常（%s）：%s", ev_kind, detail, kind=KIND_ALERT, warn=True)
    try:
        _QUALITY_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(_QUALITY_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    except Exception:
        pass
    if cfg.audio_debug:
        try:
            p = cfg.state_file.parent / "debug" / ("mic-%d.wav" % int(ev["at"]))
            _mic_dump(sess, p)
        except Exception:
            pass


class _SafeLock:
    """带超时的锁。

    锁被一条卡住的回合占着，后来的回合会永远阻塞且不打日志 ——
    表现就是「输入了没反应」。等 8 秒拿不到就放弃并记一笔，
    抛给调用方跳过这次临界区——宁可这句没回声，也不能并发用引擎。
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
            log("%s 等 8 秒没拿到，跳过本次占用", self.name, kind=KIND_ALERT, warn=True)
            raise TimeoutError("%s 等锁超时" % self.name)
        return self

    async def __aexit__(self, *a):
        if self.held:
            try:
                self.lock.release()
            except Exception:
                pass
        return False
