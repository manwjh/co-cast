# -*- coding: utf-8 -*-
"""直播中台的会话路由：进程内**所有**引擎连接的唯一出口。

职责三件，每件都必须是唯一入口：

  1. **身份**：每条连接带按场次稳定的 conversation_id（talk 用本场
     conversation_id，其它 lane 加固定后缀）。刷新 = 重连 = 续上，不是新建。
  2. **登记**：当前进程开着哪些 lane，`/__health.lanes` 一眼能看见。
  3. **关闭**：谁开的谁关，但都要经过 `release()`。

不在这里做的事：open / configure / 收帧。每条 lane 的协议时序由调用方
负责（talk 在 rtc_loop，listen 在 translate_loop），这里只保证它们拿到的是
「有身份、被登记过」的引擎。
"""

from __future__ import annotations

import logging

log = logging.getLogger("co-cast.hub")

# lane 名字就是 conversation_id 的后缀（talk 除外）。新增旁路会话时
# 必须在这里登记，否则它会退化成「每次连接一个新会话」。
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
        同一 lane 被重复 spawn 时以后者为准；旧连接的关闭由它自己的
        `release()` 负责，这里不替别人关。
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

        典型场景：离开直播阶段时 talk 会话已释放，对象还挂在 SHOW["eng"]
        上；再开播复用它时补回登记，health 才不会假装这条 lane 不存在。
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
                # 这条 lane 实际生效的编排模式（conversation/transcribe/translate/repeat）。
                # 翻译 lane 显示 conversation，说明服务端没有 mode，已经退回旧路径。
                "mode": getattr(eng, "stream_mode", "") or "",
                "resumed": bool(getattr(eng, "resumed", False)),
                "history_turns": int(getattr(eng, "history_turns", 0) or 0),
            }
        return out


HUB = EngineHub()
