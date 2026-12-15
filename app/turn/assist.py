# -*- coding: utf-8 -*-
"""委托子系统：assist.request → done / fetch / canceled 一条生命周期。

Phase 2：从 `rtc_loop` 里把「反向求助」独立出来，只搬移、不改行为。

边界：
- 进程级状态（`AssistManager._tasks` / `_active`）跨连接存活：/rtc 的
  `assist.fetch` / `assist.canceled` 可能落在重连后的新连接上，而任务属于
  旧连接。放类属性（不是实例属性）就是为了这个语义。
- 连接级状态（`eng` / `turn` / `_assist` / `_jobs`）在每次 `rtc_loop` 重建时
  由新实例携带；重连时旧实例随旧循环一起回收，但 `_tasks` 里的任务继续跑完，
  结果仍会落 `research.jsonl` / `delegations/`。

依赖方向：turn → (brain, show)。`handle_delegate` 是「导演 prompt + brain
调用」的适配层，属 turn 层，不反向依赖 http / ws。
"""

from __future__ import annotations

import asyncio
import time

from app.config import cfg
from app.turn.core import KIND_DIRECTOR, KIND_TOOL, _memory, log
from agentic_rtc.protocol import FEATURE_ASSIST_PULL
from show.logtext import preview as _preview


async def handle_delegate(task: str, sid: str = "",
                          quiet: bool = False) -> tuple[str, str]:
    """RTC 决策的暗线：先交给主 agent（导演）查事实，查不到再回本地兜底。

    返回 ``(文本, 来源)``，来源是 ``"dsh"``（真查到）或 ``"local"``（本地兜底）。
    只有 dsh 的结果值得当「本场资料」存下来。

    顺序固定：**先查本轮知识库，再联网**。库里有的直接给导演，省一次搜索；
    库里没有的，导演自己有搜索工具，不用这边外挂 HTTP 检索。

    不设 deadline：查到为止，由调用方决定何时取消。
    ``quiet``：pull 契约下正文不出端侧，日志只报字数（契约 §12）。
    """
    # ① 主 agent（导演）
    t0 = time.monotonic()
    log("委托开始：%s" % (task or "")[:80], kind=KIND_TOOL)
    sid = sid or ""
    kb, n_kb = "", 0
    try:
        from show import knowledge
        from show.recorder import current_id as _sid_now
        sid = sid or _sid_now()
        kb = knowledge.block(task, sid=sid)
        n_kb = knowledge.size(sid)
    except Exception as e:
        log("本轮知识库读取失败（照常委托）：%s", e, kind=KIND_DIRECTOR, warn=True)

    # ⓪ 预研命中：准备阶段他提前点过的，未过期就直接回，不启 DSH。
    if sid:
        try:
            from show import prepared as _pre
            hit = _pre.find(task, sid=sid)
        except Exception as e:
            hit = None
            log("预研查询失败（照常委托）：%s", e, kind=KIND_DIRECTOR, warn=True)
        if hit:
            left = max(0.0, float(hit.get("expires_at") or 0) - time.time()) / 60.0
            ans = str(hit.get("answer") or "").strip()
            as_of = str(hit.get("as_of") or "").strip().replace("T", " ")
            if as_of and "截至" not in ans:
                ans = "截至 %s：%s" % (as_of[:16], ans)
            log("预研命中（剩 %.0f 分钟）：%s", left, task[:40], kind=KIND_DIRECTOR)
            return ans, "prepared"

    # 同问复用：现场「刚才不是查过吗」很常见，窗口内不再花几十秒重新联网。
    if sid and cfg.research_reuse_s > 0:
        try:
            from show import knowledge as _kb
            _hit = _kb.recent(task, sid=sid, within=cfg.research_reuse_s)
        except Exception as e:
            _hit = None
            log("知识库同问查询失败（照常委托）：%s", e,
                kind=KIND_DIRECTOR, warn=True)
        if _hit:
            log("同问复用（%.1f 分钟前查过 · 库 %d 条）：%s",
                _hit["age"] / 60.0, n_kb, task[:40], kind=KIND_DIRECTOR)
            return str(_hit["text"]).strip(), "cache"

    try:
        from show import director
        ctx = ""
        try:
            from show import prep as _pp
            from show.distill import render
            ctx = render(_pp.read())
        except Exception:
            pass
        # 现场切片放最后：director.answer 只截尾 1500 字，放前面会被截掉。
        # 内容是「当前哪张图 + 最近几句 + 没答的问题」，不是整场转写。
        try:
            from show import view as _view
            _live = _view.slice_for(task, limit=600)
            if _live:
                ctx = (ctx + "\n\n" + _live).strip() if ctx else _live
        except Exception:
            pass
        a = await director.answer(task, ctx, kb=kb)
        if (a or "").strip():
            if quiet:
                log("导演查得 · 库 %d 条 · %d 字（pull：正文只留本地）",
                    n_kb, len(a), kind=KIND_DIRECTOR)
            else:
                log("导演查得 · 库 %d 条 · %d 字：%s", n_kb, len(a),
                    a[:40].replace("\n", " "), kind=KIND_DIRECTOR)
            return a.strip(), "dsh"
        # 导演超时/空回答时 brain 层会吞掉异常返回空串，这里补一条，
        # 否则日志里只剩一条「DSH 超时」，看不出已经落到本地兜底。
        log("导演无结果（%.1fs，库 %d 条），回退本地", time.monotonic() - t0,
            n_kb, kind=KIND_DIRECTOR, warn=True)
    except Exception as e:
        log("导演查询失败（回退本地）：%s", e, kind=KIND_DIRECTOR, warn=True)

    # ② 本地兜底（材料/笔记/记忆/时间）
    from app.brain.local import handle
    try:
        mem = _memory()
    except Exception:
        mem = ""
    return handle(task, memory=mem), "local"


class AssistManager:
    """一场直播里「反向求助」的处理器：收 assist.request，还 done/fetch。

    ``rtc_loop`` 每建一次流就 new 一个实例；进程级状态挂在类上，跨连接存活。
    ``eng`` / ``turn`` 是引用类型，传进来的是同一个对象，`rtc_loop` 里对它们
    的任何修改（`turn.id` 推进、换 engine）这里都能实时读到。
    """

    # 进程级：pull 契约下在跑的委托任务。放类属性，不随实例回收。
    _tasks: dict[str, asyncio.Task] = {}
    # 进程级：同时跑几个 pull 委托。契约建议 8（对应 /rtc 单 conversation 上限），
    # 超了直接回 done(busy)：DSH 是子进程，堆多了先把机器拖垮。
    _active: int = 0
    _max: int = 8

    def __init__(self, eng, turn, sess, *, refresh_prompt) -> None:
        self.eng = eng
        self.turn = turn
        self.sess = sess
        self._refresh_prompt = refresh_prompt
        # 连接级：在途委托 call_id -> {t0, turn, pull}。
        self._assist: dict[str, dict] = {}
        self._lock = asyncio.Lock()
        # 连接级：在跑任务的强引用，别让协程在 GC 里消失。
        self._jobs: set = set()

    # ---------------- 查询 / 门控 ----------------

    def pull_ok(self) -> bool:
        """这条引擎会话是否协商成功 assist.pull。没协商就退回旧 assist.result。"""
        try:
            return bool(self.eng.has_feature(FEATURE_ASSIST_PULL))
        except Exception:
            return False

    def pending(self) -> bool:
        """还有没有在途委托。主循环的空闲判定用它，代替裸读 `_assist`。"""
        return bool(self._assist)

    def oldest(self):
        """最早开始的那单（看门狗判断「还在等委托」时用）。"""
        if not self._assist:
            return None
        return min(self._assist.values(), key=lambda a: a["t0"])

    def has(self, call_id: str) -> bool:
        return call_id in self._assist

    def at_capacity(self) -> bool:
        return AssistManager._active >= AssistManager._max

    def task(self, call_id: str):
        return AssistManager._tasks.get(call_id)

    def conv_id(self) -> str:
        try:
            return str(getattr(self.eng, "conversation_id", "") or "")
        except Exception:
            return ""

    def register(self, call_id: str, pull: bool) -> None:
        self._assist[call_id] = {"t0": time.monotonic(),
                                 "turn": self.turn.id, "pull": pull}

    def pop(self, call_id: str):
        return self._assist.pop(call_id, None)

    def drop(self, reason: str = "") -> None:
        """把在途委托从「这一轮」摘下来 —— 但**不杀进程**。

        委托是查资料，不是这一轮的附属品：用户打断、引擎取消、回合结束，
        查到的东西照样有用。任务继续跑，完成后由 ``run`` 落盘并补进下一轮提示。
        """
        if not self._assist:
            return
        for cid in list(self._assist):
            self._assist.pop(cid, None)
        if reason:
            log("委托转后台（%s），查到照样存", reason, kind=KIND_TOOL)

    # ---------------- 回传 / 落库 ----------------

    async def send_assist(self, call_id: str, content: str, t0: float,
                          expected_turn: int = 0) -> None:
        """回传结果，并给引擎重新计一次「该出声了」的时间。

        回传之前引擎一直在 awaiting，写回答 + TTS 是从现在才开始；
        不重置的话，看门狗会拿「委托等了 N 秒」去判「没有出声」。
        """
        try:
            async with self._lock:
                ok = await self.eng.assist_result(call_id, content)
        except Exception as e:
            ok = False
            log("assist.result 发送失败：%s", e, kind=KIND_TOOL, warn=True)
        if self.turn.answering and self.turn.id == expected_turn:
            self.turn.t0 = time.monotonic()
            self.turn.first_audio = 0.0
            self.turn.awaiting = True    # 引擎从这一刻才开始写回答
        log("委托结果：%.1fs %d字%s · %s", time.monotonic() - t0, len(content),
            "" if ok else "（回传失败）", _preview(content), kind=KIND_TOOL)

    def store_result(self, call_id: str, task_text: str, content: str, sid0: str):
        """正文落本地库。写库成功是「可取」的提交点，之后才允许发 done。"""
        try:
            from show import delegation
            return delegation.put(call_id, task=task_text, status="ok",
                                  content=content, conversation_id=self.conv_id(),
                                  sid=sid0)
        except Exception as e:
            log("委托落库失败：%s", e, kind=KIND_TOOL, warn=True)
            return None

    async def send_done(self, call_id: str, *, status: str, summary: str,
                        has_content: bool, size_bytes: int = 0,
                        expires_at: float = 0, revision: int = 1,
                        content_type: str = "text/plain",
                        reset_turn: bool = True,
                        expected_turn: int = 0) -> None:
        """发 assist.done 摘要（正文不出端侧）。日志只打 id/status/字数。"""
        try:
            ok = await self.eng.assist_done(
                call_id, status=status, summary=summary,
                has_content=has_content, content_type=content_type,
                size_bytes=size_bytes, expires_at=expires_at,
                revision=revision)
        except Exception as e:
            ok = False
            log("assist.done 发送失败：%s", e, kind=KIND_TOOL, warn=True)
        if reset_turn and self.turn.answering and self.turn.id == expected_turn:
            # 引擎从 done 之后才开始决定要不要 fetch、才开始写回答：
            # 看门狗从这里重新计「该出声了」的时间（和 send_assist 同理）。
            self.turn.t0 = time.monotonic()
            self.turn.first_audio = 0.0
            self.turn.awaiting = True
        log("委托 done · %s · %s · %d 字%s", call_id[:8] or "-", status,
            len(summary or ""), "" if ok else "（回传失败）", kind=KIND_TOOL)

    async def send_done_rec(self, call_id: str, rec: dict | None,
                            reset_turn: bool = True,
                            expected_turn: int = 0) -> None:
        if rec is None:
            await self.send_done(call_id, status="error", summary="结果落库失败",
                                 has_content=False, reset_turn=reset_turn,
                                 expected_turn=expected_turn)
            return
        await self.send_done(call_id, status=rec.get("status") or "ok",
                             summary=rec.get("summary") or "",
                             has_content=bool(rec.get("size_bytes")),
                             content_type=rec.get("content_type") or "text/plain",
                             size_bytes=int(rec.get("size_bytes") or 0),
                             expires_at=float(rec.get("expires_at") or 0),
                             revision=int(rec.get("revision") or 1), reset_turn=reset_turn,
                             expected_turn=expected_turn)

    async def serve_fetch(self, ev: dict) -> None:
        """assist.fetch 快路径：查表 + 切片 + 回包，3 秒内必回（契约 §4.2）。"""
        did = (ev.get("id") or "").strip()
        fid = (ev.get("fetch_id") or "").strip()
        if not did or not fid:
            return
        try:
            job = AssistManager._tasks.get(did)
            if job is not None and not job.done():
                await self.eng.assist_fetch_failed(did, fid, "not_ready")
                return
            from show import delegation
            r = delegation.read(did, int(ev.get("offset") or 0),
                                int(ev.get("max_bytes") or 8192))
            if not r.get("ok"):
                await self.eng.assist_fetch_failed(did, fid,
                                                   r.get("reason") or "not_found")
                log("委托 fetch 失败 · %s · %s", did[:8], r.get("reason"),
                    kind=KIND_TOOL, warn=True)
                return
            await self.eng.assist_content(
                did, fid, content=r["content"],
                content_type=r.get("content_type") or "text/plain",
                encoding=r.get("encoding") or "utf-8",
                total_bytes=int(r.get("total_bytes") or 0),
                truncated=bool(r.get("truncated")),
                next_offset=r.get("next_offset"))
            try:
                delegation.touch_fetched(did)   # 已取回 → 重连不再补报
            except Exception:
                pass
            log("委托 fetch · %s · %d 字节 · offset=%s · 回 %d 字",
                did[:8], int(r.get("total_bytes") or 0), ev.get("offset") or 0,
                len(r.get("content") or ""), kind=KIND_TOOL)
        except Exception as e:
            log("委托 fetch 异常：%s", e, kind=KIND_TOOL, warn=True)
            try:
                await self.eng.assist_fetch_failed(did, fid, "internal")
            except Exception:
                pass

    async def cancel_pull(self, cid: str) -> None:
        """显式取消（契约 §4.1/§5.1）：停任务、删正文、回 done(canceled)。"""
        job = AssistManager._tasks.pop(cid, None)
        if job is not None and not job.done():
            job.cancel()
        rec = None
        try:
            from show import delegation
            rec = delegation.cancel(cid)
        except Exception:
            pass
        # revision 必须比之前那版大：/rtc 按 id+revision 去重，否则取消会被忽略。
        try:
            await self.eng.assist_done(
                cid, status="canceled", summary="已取消", has_content=False,
                revision=int((rec or {}).get("revision") or 2))
        except Exception:
            pass
        log("委托已取消（pull）· %s", cid[:8] or "?", kind=KIND_TOOL)

    async def replay_done(self) -> None:
        """重连补报：最近 10 分钟、未过期的 done 再发一遍。

        /rtc 按 id+revision 去重，所以重发是安全的；端侧不看「有没有被表达」，
        那个信号端侧永远观察不到（契约 §9）。
        """
        try:
            from show import delegation
            delegation.sweep()          # 过期正文删文件，行留着（契约 §6）
            rows = delegation.recent(600, conversation_id=self.conv_id())
        except Exception:
            return
        for rec in rows:
            try:
                await self.eng.assist_done(
                    rec["id"], status=rec.get("status") or "ok",
                    summary=rec.get("summary") or "",
                    has_content=bool(rec.get("size_bytes")),
                    content_type=rec.get("content_type") or "text/plain",
                    size_bytes=int(rec.get("size_bytes") or 0),
                    expires_at=float(rec.get("expires_at") or 0),
                    revision=int(rec.get("revision") or 1))
            except Exception:
                return
        if rows:
            log("重连补报 %d 条未取回的委托结果", len(rows), kind=KIND_TOOL)

    # ---------------- 执行 ----------------

    async def run(self, call_id: str, task_text: str, pull: bool = False) -> None:
        """跑一次委托：一直等到 DSH 查完，查到就回传/落盘。

        两条契约：
          · pull=False：旧契约，正文直接 assist.result 回传；
          · pull=True ：正文写本地库，只报 assist.done 摘要，等 /rtc 来 fetch。

        不设预算：查到一半被杀最贵。引擎自己会在 agent_timeout_s 放弃、
        或发 assist.canceled；pull 契约下只有**显式 canceled**才真的停任务。
        """
        t0 = time.monotonic()
        try:
            from show.recorder import current_id as _sid_now
            sid0 = _sid_now()
        except Exception:
            sid0 = ""
        job = asyncio.create_task(handle_delegate(task_text, sid0, quiet=pull))
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)
        if pull:
            AssistManager._tasks[call_id] = job
            AssistManager._active += 1
        try:
            # shield：即使这个协程被取消，DSH 也继续跑完（结果还能入库）。
            content, source = await asyncio.shield(job)
        except asyncio.CancelledError:
            self._assist.pop(call_id, None)
            if pull:
                AssistManager._tasks.pop(call_id, None)
                AssistManager._active = max(0, AssistManager._active - 1)
            raise
        except Exception as e:
            log("委托处理失败：%s", e, kind=KIND_TOOL, warn=True)
            content, source = "", ""
        if pull:
            AssistManager._tasks.pop(call_id, None)
            AssistManager._active = max(0, AssistManager._active - 1)
        elapsed = time.monotonic() - t0
        content = (content or "").strip()
        from show import knowledge as _kb
        if content and source == "dsh":
            # 查到的都存一份：这一轮回传了，下一轮也不该重复查。
            # 同样的结论只留一条，别让知识库被重复问题喂胖。
            try:
                fresh = _kb.remember(task_text, content, elapsed=elapsed, sid=sid0)
            except Exception as e:
                fresh = False
                log("知识库落盘失败（不影响回传）：%s", e, kind=KIND_TOOL, warn=True)
            if fresh:
                if pull:
                    log("已存入本轮知识库 · %d 条 · %.1fs", _kb.size(sid0),
                        elapsed, kind=KIND_TOOL)
                else:
                    log("已存入本轮知识库 · %d 条 · %.1fs · %s", _kb.size(sid0),
                        elapsed, _preview(content, 40), kind=KIND_TOOL)
            else:
                log("本轮知识库已有这条，不重复存 · %.1fs", elapsed, kind=KIND_TOOL)

        cur = self._assist.pop(call_id, None)
        turn_live = bool(cur and cur.get("turn") == self.turn.id and self.turn.answering)
        live_turn = self.turn.id if turn_live else 0
        if pull:
            if not content:
                log("委托无结果（%.1fs）→ done(error)", elapsed,
                    kind=KIND_TOOL, warn=True)
                await self.send_done(call_id, status="error",
                                     summary="没查到可核实的资料", has_content=False,
                                     reset_turn=turn_live, expected_turn=live_turn)
                return
            rec = self.store_result(call_id, task_text, content, sid0)
            if rec is None:
                await self.send_done(call_id, status="error",
                                     summary="结果落库失败", has_content=False,
                                     reset_turn=turn_live, expected_turn=live_turn)
                return
            log("委托已落库 · %s · %d 字节 · %.1fs", call_id[:8],
                int(rec.get("size_bytes") or 0), elapsed, kind=KIND_TOOL)
            await self.send_done_rec(call_id, rec, reset_turn=turn_live,
                                     expected_turn=live_turn)
            return

        if not content:
            log("委托无结果（%.1fs），不回传", elapsed, kind=KIND_TOOL, warn=True)
            return
        if cur is None or cur.get("turn") != self.turn.id or not self.turn.answering:
            # 这一轮已经结束（被打断/引擎超时/换了轮次）：结果照样有用，
            # 补进提示，下一句话就能用上，不用等下一次重连。
            log("委托结果已存（轮次已结束）：%.1fs %d字 · %s", elapsed,
                len(content), _preview(content), kind=KIND_TOOL)
            await self._refresh_prompt()
            return
        await self.send_assist(call_id, content, t0, expected_turn=self.turn.id)

    def spawn(self, call_id: str, task_text: str, pull: bool = False):
        """后台起一单委托（create_task + 强引用）。不阻塞事件循环。"""
        t = asyncio.create_task(self.run(call_id, task_text, pull))
        self._jobs.add(t)
        t.add_done_callback(self._jobs.discard)
