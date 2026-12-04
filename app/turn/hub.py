# -*- coding: utf-8 -*-
"""
直播中台的会话路由：进程内**所有**引擎连接的唯一出口。

为什么需要这一层（/rtc v5 §9.7 之后）：

  · 以前一把 key 只允许一条会话，多开会被服务端踢掉，所以"旁路自己
    建一条"最多是失败，不会留下东西；
  · v5 改成「同一把 key 可同时跑多场（不同 conversation_id）」，于是
    每条裸连都能活下来 —— 每连一次，云端看板就多一个会话。刷新一次
    直播前台，聆听/翻译那条就新建一个，看板上一排「可续 xx m」。

这里的职责只有三件，但每一件都必须是"唯一入口"：

  1. **身份**：每条连接都带上按场次稳定的 conversation_id（talk 用场次
     本身，其它 lane 用派生后缀）。刷新 = 重连 = 续上，不是新建。
  2. **登记**：当前进程开着哪些 lane，`/__health.lanes` 一眼能看见。
  3. **关闭**：谁开的谁关，但都要经过 `release()`，别在别处 `eng.close()`。

不在这里做的事：open / configure / 收帧。每条 lane 的协议时序由调用方
负责（talk 在 rtc_loop，listen 在 translate_loop），这里只保证它们拿到
的是"有身份、被登记过"的引擎。
"""

from __future__ import annotations

import logging

log = logging.getLogger("co-cast.hub")

# lane 名字就是 conversation_id 的后缀（talk 除外）。新增旁路会话时
# 必须在这里登记一个名字，否则它就会退化成"每次连接一个新会话"。
LANES = ("talk", "listen", "plan", "say", "preview")


class EngineHub:
    def __init__(self) -> None:
        self._live: dict[str, object] = {}

    # ---------------- 身份 ----------------
    def conversation_id(self, lane: str) -> str:
        """本场该 lane 的续接键。没有当前场次时返回空串（云端自动生成）。"""
        if lane not in LANES:
            log.warning("未登记的 lane：%r（新增旁路会话要在 hub.LANES 登记）", lane)
        try:
            from show.recorder import lane_conversation_id
            return lane_conversation_id(lane)
        except Exception as e:  # 没场次/磁盘异常都不该让直播挂掉
            log.warning("取 lane 会话 id 失败（%s）：%s", lane, e)
            return ""

    # ---------------- 登记 ----------------
    def spawn(self, lane: str, factory):
        """新建一条 lane 的引擎，强制打上本场该 lane 的 conversation_id。

        不在这里 open()/configure()：各 lane 的握手参数不同，调用方自己来。
        同一个 lane 被重复 spawn（旧连接还没退干净）时以后者为准，旧的
        由它自己的 `release()` 关掉 —— 这里不替别人关，避免把还在读的
        连接从下面抽走。
        """
        eng = factory()
        if hasattr(eng, "conversation_id"):
            cid = self.conversation_id(lane)
            if cid:
                eng.conversation_id = cid
        self._live[lane] = eng
        return eng

    def adopt(self, lane: str, eng):
        """把一条**已经存在**的引擎重新纳入登记（补身份），不新建。

        典型场景：离开直播阶段时把 talk 会话关了，对象还挂在 SHOW["eng"] 上；
        再开播复用它时，登记表里已经没有它了。这里补回去，health 才不会
        假装这条 lane 不存在。
        """
        if eng is None:
            return eng
        if hasattr(eng, "conversation_id") and not getattr(eng, "conversation_id", ""):
            cid = self.conversation_id(lane)
            if cid:
                eng.conversation_id = cid
        self._live[lane] = eng
        return eng

    async def release(self, lane: str, eng=None) -> None:
        """关闭并从登记表里摘掉。eng=None 表示关掉该 lane 当前那条。"""
        cur = self._live.get(lane)
        if eng is None:
            eng = cur
        if cur is not None and (eng is None or cur is eng):
            self._live.pop(lane, None)
        if eng is not None:
            try:
                await eng.close()
            except Exception:
                pass

    async def release_all(self) -> None:
        for lane in list(self._live):
            await self.release(lane)

    # ---------------- 观测 ----------------
    def snapshot(self) -> dict:
        """给 /__health：每条 lane 有没有连上、用的是哪个 conversation。"""
        out = {}
        for lane, eng in list(self._live.items()):
            if eng is None:
                continue
            try:
                ready = bool(eng.stream_ready())
            except Exception:
                ready = False
            out[lane] = {
                "conversation_id": getattr(eng, "conversation_id", "") or "",
                "session_id": getattr(eng, "session_id", "") or "",
                "ready": ready,
                "resumed": bool(getattr(eng, "resumed", False)),
                "history_turns": int(getattr(eng, "history_turns", 0) or 0),
            }
        return out


HUB = EngineHub()
