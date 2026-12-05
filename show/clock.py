# -*- coding: utf-8 -*-
"""全场时钟：从开播到下播，只用一条时间轴。

为什么要有：一场直播里，麦克风帧、VAD 段落、ASR 定稿、日志、记录、
观测台、录音调试文件全是不同线程/不同进程写出来的。各自用 `time.time()`
记时间，合并时对不齐；用 `time.monotonic()` 又不能跨进程。所以定一个原点：

    原点 = 场次开播时刻（sessions/<id>/meta.json 的 started，epoch 秒）

这和所有 JSONL 里已有的 `t`（相对场次的秒数）是同一个原点，历史上的记录
不用迁移。进程内推进用 monotonic（不受 NTP 校时跳变影响），跨进程用 epoch
锚定。

对外三个口径：
  · `t_ms()`    相对开播的毫秒 —— 音频帧、语音段落、记录都写这个；
  · `now()`     当前 epoch 秒 —— 需要和外部系统对齐时用；
  · `rel()`/`stamp()`  日志里人看的 MM:SS.mmm / HH:MM:SS.mmm。

没有当前场次时 `t_ms()` 返回 0、`available()` 为 False —— 开播前不该有
「负时间」，也不该拿进程启动时刻冒充开播时刻。
"""

from __future__ import annotations

import time

from .recorder import current_session

# monotonic → epoch 的固定偏移：进程内只定一次，之后完全跟着 monotonic 走。
_SKEW = time.time() - time.monotonic()

_T0 = 0.0          # 场次开播 epoch
_SID = ""
_LIVE_AT = 0.0     # 第一次进入 live 的 epoch（state.live_at）
_CHECK_AT = -1e9   # 上次核对场次的 monotonic 时刻
CHECK_GAP = 2.0    # 和 recorder 同节奏：换场次最多 2 秒跟上


def _sync(force: bool = False) -> None:
    """跟当前场次对齐。热路径（每帧）调用也便宜：2 秒才读一次盘。"""
    global _T0, _SID, _LIVE_AT, _CHECK_AT
    now = time.monotonic()
    if not force and now - _CHECK_AT < CHECK_GAP:
        return
    _CHECK_AT = now
    try:
        meta = current_session()
        sid = meta.get("id") or ""
        t0 = float(meta.get("started") or 0)
        live = float(meta.get("live_at") or 0)
        if not live:
            # live_at 是**状态**不是场次元信息：第一次进 live 时写进 state.json，
            # 暂停/恢复不重置（app/state.py §phase）。
            from app import state as _st
            live = float(_st.read().get("live_at") or 0)
    except Exception:
        sid, t0, live = "", 0.0, 0.0
    if sid != _SID or t0 != _T0:
        _SID, _T0, _LIVE_AT = sid, t0, live
    else:
        _LIVE_AT = live


def available() -> bool:
    _sync()
    return bool(_SID and _T0 > 0)


def t0() -> float:
    """场次开播的 epoch 秒；没有场次返回 0。"""
    _sync()
    return _T0


def now() -> float:
    """当前 epoch 秒，进程内由 monotonic 推进（不受校时跳变影响）。"""
    return time.monotonic() + _SKEW


def t_ms(ts: float | None = None) -> int:
    """相对开播的毫秒。传 `ts`（epoch 秒）则换算那个时刻。"""
    _sync()
    if _T0 <= 0:
        return 0
    at = now() if ts is None else float(ts)
    return int(round((at - _T0) * 1000))


def live_ms() -> int:
    """进入 live 阶段的毫秒（没有 live_at 就是 0）。暂停/恢复不重置。"""
    _sync()
    if _T0 <= 0 or _LIVE_AT <= 0:
        return 0
    return int(round((_LIVE_AT - _T0) * 1000))


def rel(ms: int | None = None) -> str:
    """MM:SS.mmm，日志里看「第几分钟」。超过 1 小时写成 HH:MM:SS.mmm。"""
    v = t_ms() if ms is None else int(ms)
    if v < 0:
        return "-" + rel(-v)
    h, rest = divmod(v, 3600000)
    m, rest = divmod(rest, 60000)
    s, milli = divmod(rest, 1000)
    if h:
        return "%d:%02d:%02d.%03d" % (h, m, s, milli)
    return "%02d:%02d.%03d" % (m, s, milli)


def stamp(ts: float | None = None) -> str:
    """墙上时间 HH:MM:SS.mmm（人读日志用，不进记录）。"""
    at = now() if ts is None else float(ts)
    return time.strftime("%H:%M:%S", time.localtime(at)) + \
        ".%03d" % int((at % 1) * 1000)


def info() -> dict:
    """给 /__state 和自检用：一条时间轴的全貌。"""
    _sync()
    return {
        "t0": round(_T0, 3),
        "t_ms": t_ms(),
        "live_ms": live_ms(),
        "now": round(now(), 3),
        "at": rel(),
    }


def audio_ms(cap_ms, sess=None) -> int:
    """这一帧音频在场上落在什么时刻。

    优先用客户端的采集时刻（cap_ms，页面 monotonic 毫秒）：它扣掉了排队和
    网络抖动，是「声音真正发生」的时间。首帧用服务端此刻对齐，得到这条连接
    的固定偏移；旧客户端没带采集时刻，就退回收到的时刻。

    偏移挂在连接（Session）上：换页/重连各自重新对齐，不会互串。
    """
    now_ms = t_ms()
    if cap_ms is None:
        return now_ms
    try:
        cap = int(cap_ms)
    except Exception:
        return now_ms
    off = getattr(sess, "audio_off", None) if sess is not None else None
    # 偏移属于「这条连接 + 这一场」：同一页里换了一场，t_ms 会跳回 0，
    # 旧偏移必须作废，否则新场的时间会落在上一场的位置上。
    if off is None or getattr(sess, "audio_off_sid", None) != _SID:
        off = now_ms - cap
        if sess is not None:
            sess.audio_off = off
            sess.audio_off_sid = _SID
    return cap + off
