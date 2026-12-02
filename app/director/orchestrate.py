# -*- coding: utf-8 -*-
"""
导演编排：建立在 brain 之上，观察整场，决定要不要带外递话 / 纠偏。

从 audio_server.py 抽出。依赖方向：director → (turn.engine, turn.core, brain)。
turn.rtc 通过函数内延迟 import 调用 _director_kick，避免环。

事件触发（_director_kick）+ 心跳兜底（director_watch）共用同一道闸门
（_director_enabled）和同一次评估（_director_evaluate）。
"""

from __future__ import annotations

import asyncio
import json
import time

from app.config import cfg
from app.turn.core import ACT, KIND_DIRECTOR, _BRIEF_MAIN, _broadcast, _watching, log
from app.turn.engine import get_show_engine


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
        log("导演拿引擎失败 %s", e, kind=KIND_DIRECTOR, warn=True)
        return None
    return eng


async def _director_inject(text: str) -> bool:
    """导演带外递话：复用直播引擎会话 inject，不另开连接，直播中安全。"""
    if not (text or "").strip():
        return False
    eng = await _director_engine()
    if eng is None or not hasattr(eng, "inject"):
        log("导演注入跳过：引擎不支持 inject（%s）", getattr(eng, "name", "?"), kind=KIND_DIRECTOR, warn=True)
        return False
    return await eng.inject(text.strip())


async def _director_hush(text: str) -> bool:
    """导演纠偏：先打断她正在说的这一轮，再注入纠偏指令。"""
    if not (text or "").strip():
        return False
    eng = await _director_engine()
    if eng is None or not hasattr(eng, "interrupt_http"):
        log("导演纠偏跳过：引擎不支持 interrupt（%s）", getattr(eng, "name", "?"), kind=KIND_DIRECTOR, warn=True)
        return False
    ok_int = await eng.interrupt_http()
    if not ok_int:
        log("导演纠偏：打断失败，跳过注入", kind=KIND_DIRECTOR, warn=True)
        return False
    ok_inj = await eng.inject(text.strip())
    return ok_inj


def _director_enabled() -> bool:
    """导演此刻是否允许出手：开关 + 直播 + 对话 + 非静默/观看。

    事件触发与心跳兜底共用这一道闸门，规则只有一处，不会漂。
    """
    try:
        from app import state as _st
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
            log("导演带外递话[%s]：%s", reason, instr[:40].replace("\n", " "), kind=KIND_DIRECTOR)
            # 重置冷场计时，避免导演连环递话
            ACT["last_asr"] = time.monotonic()
            ACT["last_ai_done"] = time.monotonic()
        else:
            log("导演递话失败（inject 未成功）[%s]", reason, kind=KIND_DIRECTOR, warn=True)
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
                            log("导演纠偏打断：%s", instr[:40].replace("\n", " "), kind=KIND_DIRECTOR)
                        else:
                            log("导演纠偏失败", kind=KIND_DIRECTOR, warn=True)
                    gated_since = 0.0         # 无论成败，这一轮不再重复打断
                finally:
                    ACT["director_busy"] = False
                continue

            # 场景 2：纯冷场兜底（事件触发没接住、双方沉默的情况）
            since = now - max(ACT.get("last_asr", 0.0), ACT.get("last_ai_done", 0.0))
            if since < cfg.director_cooldown:
                continue                      # 还没冷到要介入
            if await _director_evaluate("heartbeat", "冷场时长：%.0f 秒" % since):
                log("导演心跳兜底递话", kind=KIND_DIRECTOR)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log("导演观察：%s", e, kind=KIND_DIRECTOR, warn=True)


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
        log("导演已回：%d 字", len(text), kind=KIND_DIRECTOR)
        await _broadcast({"type": "prep", "count": len(_pp.read())})
    except Exception as e:
        log("导演失败：%s", e, kind=KIND_DIRECTOR, warn=True)
        try:
            _pp.append("导演", "（导演没回：%s）" % e, "text")
            await _broadcast({"type": "prep", "count": len(_pp.read())})
        except Exception:
            pass
