# -*- coding: utf-8 -*-
"""归属：这句话是谁说的。

三态 × 声源的唯一判定点。任何需要「谁在说」的代码都必须问这里 ——
不许自己默认一个人名，也不许按字落在谁的框里推。

  prep / pause / end   → 没有声源（根本不吃音频，帧直接丢）
  live + talk          → 麦克风 = 王哥（单声源假设成立）
  live + listen        → 麦克风 = 现场（可能是任何人、任何音源）

**聆听为什么是 None 而不是「王哥」**

聆听的音频来自同一支麦克风。同一房间的外放、客人、隔壁，都会被收进来：
帧头只有 magic/seq/flags，没有声源位；上游只有一条 getUserMedia；
工程师里没有声纹、没有分路、没有说话人分离。分辨不出来。

分辨不出来还写一个人名，就是把不确定性伪装成事实。而且这条记录会经
`_notes_block` 回流进 prompt —— 假归属会一路传染。所以这里用 None 表示
「明确的不知道」，让下游每次展示都不得不处理这种情况。

想真分辨，只能物理分路（耳机监听 / 独立声道 / 第二支麦单独成流）。
那是另一件事，不该混进归属语义里。
"""

from __future__ import annotations

import time
from dataclasses import dataclass

# 状态文件很小，但 ASR 的 text 事件来得密。0.25 秒足够挡掉重复读盘，
# 又不会让「切模式」在屏幕上明显滞后。
_TTL = 0.25


@dataclass(frozen=True)
class Attribution:
    """一句话的归属。frozen：判定了就不许中途改。"""

    mode: str            # talk / listen / idle
    who: str | None      # 人名；None = 不知道
    label: str           # 展示用，永远有值
    known: bool          # 是否可确知
    channel: str | None  # 采集通道："mic" / None
    basis: str           # 为什么这么判：进日志、进笔记、进屏幕

    def as_event(self) -> dict:
        """随 WS 事件下行。前端只许照抄，不许自己补人名。"""
        return {"who": self.who, "label": self.label,
                "known": self.known, "basis": self.basis}


HOST = Attribution("talk", "王哥", "王哥", True, "mic", "对话：麦克风单声源")
OPEN = Attribution("listen", None, "现场", False, "mic", "聆听：声源不设限")
SILENT = Attribution("idle", None, "", False, None, "未采集：这个阶段不吃音频")
# 打字进来的字不是「听来的」：他自己敲的，归属确定，和 phase 无关。
TYPED = Attribution("talk", "王哥", "王哥", True, "type", "输入：他自己打的")


def studio(d: dict | None = None) -> str:
    """原始工作状态：talk / listen。不看 phase，只读一个字段。"""
    if d is None:
        try:
            from app import state
            d = state.read()
        except Exception:
            return "talk"
    return d.get("studio") or "talk"


def for_state(d: dict) -> Attribution:
    """纯函数：给一份状态，答一次归属。

    测试不用碰磁盘，也保证「同一种状态永远同一种归属」。
    """
    if (d.get("phase") or "prep") != "live":
        return SILENT
    return OPEN if studio(d) == "listen" else HOST


_cache = {"t": 0.0, "a": SILENT}


def current() -> Attribution:
    """此刻的归属。带 0.25 秒缓存。"""
    now = time.monotonic()
    if now - _cache["t"] < _TTL:
        return _cache["a"]
    try:
        from app import state
        a = for_state(state.read())
    except Exception:
        a = SILENT
    _cache["t"] = now
    _cache["a"] = a
    return a


def invalidate() -> None:
    """状态刚改过、不想等缓存过期时调用。"""
    _cache["t"] = 0.0
    _cache["a"] = SILENT
