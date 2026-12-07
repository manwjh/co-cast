# -*- coding: utf-8 -*-
"""
麦克风帧的入口与体检（MicIngest）。

所有上行音频先过这里。它做四件事，**一个字节都不改**：

  1 拆帧头（协商后才生效）：magic + seq + flags，剥掉再往下送
  2 校验：长度、序号空洞、全零帧 —— 丢帧第一次可被发现
  3 体检：5 秒一个窗口，算零帧率/中位电平/空洞数，异常才出声
  4 留证：按连接隔离的 10 秒诊断环，调用方要盯现场时再落 wav

帧头只是观测，不是协议：没协商的老客户端发裸 PCM，照原样透传；拆帧失败
也退化成原样透传，绝不吞音频。宁可少一次观测，不能少一帧声音。

    python3 -m app.audio.mic --in .private/last-mic.wav     # 体检一段录音
"""

from __future__ import annotations

import json
import time
from typing import Optional

import numpy as np

from .peaks import PeakRing
from .vad import rms

# 帧头：magic(1) + seq_lo(1) + seq_hi(1) + flags(1)，seq 小端
#
# v2 在 flags 后面加 cap_ms(4，小端)：客户端采集这一帧的时刻（页面 monotonic
# 毫秒）。它不带协议语义，只是给服务端算「这帧在场上落在第几毫秒」——服务端
# 首帧对齐后写进全场时钟，VAD 段落边界就都有了绝对时间。v1 帧照旧收，两种
# 混着来也能按帧长认出来。
MAGIC = 0xA7
HEADER = 4
HEADER_V2 = 8
CAP_MAX = 0xFFFFFFFF

SR = 16000
FRAME_MS = 20
FRAME_SAMPLES = SR * FRAME_MS // 1000        # 320
FRAME_BYTES = FRAME_SAMPLES * 2              # 640

# flags 位：客户端自报「我看到这帧是零」。和服务端看到的零对不上时，
# 就能判断零是发送端产生的还是链路产生的。
FLAG_CLIENT_ZERO = 0x01

# 5 秒一个窗口。太短会天天告警，太长看不出交替。
WINDOW_FRAMES = 250
# 体检报告里"数字静音占比"的参考线（只看累计统计，不触发告警）。
ZERO_RATIO_BAD = 0.35
# 连续这么多帧全零才算"麦克风没了"（20ms/帧 → 10 秒）。
# 正常说话的空隙、思考停顿都在几秒内，不该报警——旧规则按 5 秒窗口的
# 零帧率报警，一场直播刷出几百条，把真正的异常全埋了。
LONG_SILENCE_FRAMES = 500
# 语音带 20ms 的中位电平低于这个值，说明增益严重不足（不是噪声大）。
LOW_LEVEL_DBFS = -45.0
# 回滞：落回这个值以上才算"恢复"。只用单一阈值时，电平在 -45 附近
# 上下抖动会让状态反复翻转，日志里连出好几对"过低/恢复"——
# 那还是在刷屏，只是换了样子。放宽到 10dB（-35 才算恢复）：只有真的把
# 音量拉够才报恢复，中间带不再抖。
LOW_LEVEL_OK_DBFS = -35.0
# 同类告警最短间隔，避免刷屏。
EMIT_GAP = 10.0


class MicIngest:
    """一条连接的麦克风入口。每次连接一个实例，不共享。"""

    def __init__(self, ring_seconds: float = 10.0,
                 window_frames: int = WINDOW_FRAMES) -> None:
        self._framed = False          # 协商前按裸 PCM 处理
        self._hdr = 0                 # 认出来的帧头长度（4=v1 / 8=v2）
        self.last_cap_ms: Optional[int] = None   # 最近一帧的采集时刻（v2 才有）
        self._seq: Optional[int] = None
        self._ring = []               # 只放 PCM（剥掉帧头）
        self._ring_bytes = 0
        self._ring_max = int(ring_seconds * 1000 / FRAME_MS) * FRAME_BYTES

        self._win_n = window_frames
        self._w_frames = 0            # 当前窗口
        self._zero_run = 0            # 连续全零帧（跨窗口累计）
        self._silence_reported = False
        self._w_zeros = 0
        self._w_gaps = 0
        self._w_client_zero = 0
        self._w_bad = 0
        self._w_db = []
        # 实时电平：最近 5 帧（100ms）的线性 RMS 均值，给观测台看即时变化。
        # 5 秒窗口的中位数（dbfs_median）只用来显示；判「增益不足」用 p90（dbfs_loud）。
        # 波形用这个环。
        # 100ms 窗口（而非 200ms）才能露出音节级包络和门控/AGC 瞬态。
        self._now_ring: list[float] = []
        self._now_n = 5

        self.frames = 0               # 累计
        self.zeros = 0
        self.gaps = 0
        self.bad = 0
        self.client_zero = 0
        self.last_seq: Optional[int] = None

        # 波形环：观测台画最近 5 秒的上下行对照；这里留 12 秒，断流/切页
        # 回来还能补上。和 _ring（留证 wav 用）分开 —— 那个只存字节、
        # 没有时间戳，画波形对不齐时间轴。
        self.peaks = PeakRing(12.0)

        self._events = []
        self._last_emit = {}
        self._low_state = False        # 电平"过低"当前是否成立（用来只在翻转时报）
        self._last_mid = None          # 最近一个窗口的中位电平，供 report() 用
        self._last_loud = None         # 同窗口的 p90：判「增益够不够」看它

    # ------------------------------------------------------------ 帧头

    def enable_framed(self, ver: int = 1) -> None:
        """客户端说了它要带帧头。老客户端不说，就一直是裸 PCM。

        `ver` 只用于日志/观测：真实帧长每帧都会核（v1=4 / v2=8），
        客户端说错了也不会把音频读歪。
        """
        self._framed = True
        self._hdr = HEADER_V2 if int(ver or 0) >= 2 else HEADER

    @property
    def framed(self) -> bool:
        return self._framed

    @staticmethod
    def wrap(pcm: bytes, seq: int, flags: int = 0,
             cap_ms: int | None = None) -> bytes:
        """给一帧加上帧头（客户端和服务端共用同一份定义，测试也用它）。

        `cap_ms` 给了就是 v2（8 字节头），不给保持 v1（4 字节头）——老客户端
        和既有测试一个字都不用改。
        """
        head = bytes([MAGIC, seq & 0xFF, (seq >> 8) & 0xFF, flags & 0xFF])
        if cap_ms is not None:
            head += (int(cap_ms) & CAP_MAX).to_bytes(4, "little")
        return head + pcm

    # ------------------------------------------------------------ 入口

    def push(self, data: bytes) -> Optional[bytes]:
        """收一帧，返回要往下游送的 PCM。

        帧头可疑时记一笔 bad 后**原样透传**，不丢音频；只有空帧和奇数字节
        （拼不成 int16）才返回 None。
        """
        if not data:
            self._count_bad()
            return None

        pcm = data
        seq = flags = cap = None
        hdr = 0
        if len(data) > HEADER and data[0] == MAGIC:
            if len(data) == FRAME_BYTES + HEADER_V2:
                hdr = HEADER_V2       # v2：整帧 648，长度和首字节都对得上
            elif len(data) == FRAME_BYTES + HEADER:
                hdr = HEADER          # v1：整帧 644
            elif self._framed:
                hdr = self._hdr or HEADER   # 帧长不标准：沿用这条连接认过的版本
        if hdr:
            # 没来得及协商、但长度和首字节都只可能是带帧头的帧：直接认下来。
            # 否则帧头会被当成音频送进引擎 —— 观测可以少，音频不能脏。
            self._framed = True
            self._hdr = hdr
            seq = data[1] | (data[2] << 8)
            flags = data[3]
            if hdr == HEADER_V2:
                cap = int.from_bytes(data[4:8], "little")
            pcm = data[hdr:]
        elif self._framed:
            # 协商了帧头却收到裸帧：记一笔，但照旧送下去
            self._count_bad()
        self.last_cap_ms = cap

        if not pcm or len(pcm) % 2:
            self._count_bad()
            return None

        if seq is not None:
            if self._seq is not None:
                d = (seq - self._seq) & 0xFFFF
                if d == 0:
                    self._count_bad()          # 重复上报，仍然透传
                elif d < 0x8000:
                    self._w_gaps += d - 1
                    self.gaps += d - 1
            self._seq = seq
            self.last_seq = seq

        if flags is not None and (flags & FLAG_CLIENT_ZERO):
            self.client_zero += 1
            self._w_client_zero += 1

        self._observe(pcm)
        self._remember(pcm)
        self._tick()
        return pcm

    def _observe(self, pcm: bytes) -> None:
        self.frames += 1
        self._w_frames += 1
        zero = pcm.count(0) == len(pcm)
        if zero:
            self.zeros += 1
            self._w_zeros += 1
            self._zero_run += 1
        else:
            self._zero_run = 0
            self._silence_reported = False
        a = np.frombuffer(pcm, dtype=np.int16)
        self.peaks.add_array(a, SR)
        if a.size:
            level = rms(a)
            self._w_db.append(20.0 * float(np.log10(max(level, 1e-8))))
            self._now_ring.append(level)
            if len(self._now_ring) > self._now_n:
                self._now_ring.pop(0)
        else:
            self._w_db.append(-120.0)

    def _remember(self, pcm: bytes) -> None:
        self._ring.append(pcm)
        self._ring_bytes += len(pcm)
        while self._ring_bytes > self._ring_max and self._ring:
            self._ring_bytes -= len(self._ring.pop(0))

    def _count_bad(self) -> None:
        self.bad += 1
        self._w_bad += 1

    # ------------------------------------------------------------ 体检

    def _tick(self) -> None:
        if self._w_frames < self._win_n:
            return
        n = self._w_frames
        ratio = self._w_zeros / n
        mid = float(np.median(self._w_db)) if self._w_db else -120.0
        # 判「增益够不够」不能看中位数：正常情况下一个窗口里大半是安静帧，
        # 中位数永远贴着底噪（实测 -68dB，而说话峰值到 -21dB），
        # 于是只要屋里安静，就会被永久判成「电平过低」——告警比故障还吵。
        # 用 p90：这 5 秒里「响过的那些帧」有多响，才是 ASR 关心的事。
        loud = float(np.percentile(self._w_db, 90)) if self._w_db else -120.0
        # 形状类（零帧/坏帧/丢帧）是"计数就报"，因为它们的出现本身是事实。
        if self._w_bad:
            self._emit("bad_frame", bad=self._w_bad, frames=n)
        # 零帧率只记录，不报警：安静不是异常。只有「连续 10 秒全零」才意味着
        # 麦克风被关掉/链路断了，且同一个静默段只报一次。
        if self._zero_run >= LONG_SILENCE_FRAMES and not self._silence_reported:
            self._silence_reported = True
            # 同一静默段已用 _silence_reported 去重，这里不再叠加时间节流：
            # 否则「恢复说话后再次静默」会被上一次的时间戳挡住。
            self._emit("long_silence", gap=0.0,
                       seconds=round(self._zero_run * FRAME_MS / 1000))
        if self._w_gaps > 10:
            self._emit("seq_gap", gaps=self._w_gaps, frames=n)
        # 电平是"状态类"：正常→过低报一次，过低→恢复也报一次，中间不重复；
        # 进出用两个阈值（回滞），否则电平在门槛上抖动会反复翻转、照样刷屏。
        self._last_mid = mid
        self._last_loud = loud
        low = self._low_state
        if low:
            if loud > LOW_LEVEL_OK_DBFS:
                low = False
        elif loud < LOW_LEVEL_DBFS:
            low = True
        if low != self._low_state:
            self._low_state = low
            self._emit("low_level" if low else "low_level_ok",
                       dbfs=round(loud, 1), frames=n)
        self._w_frames = self._w_zeros = self._w_gaps = 0
        self._w_bad = self._w_client_zero = 0
        self._w_db = []

    def _emit(self, kind: str, gap: float = EMIT_GAP, **kw) -> None:
        now = time.time()
        if now - self._last_emit.get(kind, 0.0) < gap:
            return
        self._last_emit[kind] = now
        ev = {"kind": kind, "at": round(now, 3)}
        ev.update(kw)
        self._events.append(ev)

    def take_events(self) -> list:
        """取走本窗口积下的告警。调用方决定是打日志、落盘还是无视。"""
        ev, self._events = self._events, []
        return ev

    @property
    def stats(self) -> dict:
        n = max(1, self.frames)
        return {
            "frames": self.frames,
            "zeros": self.zeros,
            "zero_ratio": round(self.zeros / n, 3),
            "gaps": self.gaps,
            "bad": self.bad,
            "client_zero": self.client_zero,
            "framed": self._framed,
            "last_seq": self.last_seq,
            "hdr": 2 if self._hdr == HEADER_V2 else 1,
            "cap_ms": self.last_cap_ms,
        }

    # ------------------------------------------------------------ 留证

    def ring_pcm(self) -> bytes:
        return b"".join(self._ring)

    def dump_wav(self, path) -> str:
        """把诊断环写成 wav。路径给谁由调用方决定（不在这里猜目录）。"""
        import wave
        from pathlib import Path
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(p), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(self.ring_pcm())
        return str(p)

    def report(self) -> dict:
        """体检结论：给 /__health 和控制台看，一句话说清哪儿不对。"""
        s = self.stats
        issues = []
        if s["bad"]:
            issues.append("%d 帧拆不开" % s["bad"])
        if s["gaps"]:
            issues.append("丢了 %d 帧" % s["gaps"])
        if s["zero_ratio"] >= ZERO_RATIO_BAD:
            issues.append("%.0f%% 是数字静音" % (100 * s["zero_ratio"]))
        # 电平单独给结论：它决定了 ASR 能不能判出"有人在说话"，
        # 但不算"链路坏了"，所以不算进 ok。中间电平（-45 ~ -30）也要能看出来。
        out = {"ok": not issues, "issues": issues, **s,
               "low_level": self._low_state}
        if self._now_ring:
            now_rms = float(np.mean(self._now_ring))
            out["dbfs_now"] = round(20.0 * float(np.log10(max(now_rms, 1e-8))), 1)
        if self._last_mid is not None:
            out["dbfs_median"] = round(self._last_mid, 1)
        if self._last_loud is not None:
            out["dbfs_loud"] = round(self._last_loud, 1)
            if self._last_loud < LOW_LEVEL_DBFS:
                out["hint"] = "电平过低，ASR 可能判不出人声：拉高输入音量并靠近麦克风"
            elif self._last_loud < -30:
                out["hint"] = "电平偏低但可用；想更稳可以再拉高一些"
        return out


def analyze_pcm(pcm: bytes, window_frames: int = WINDOW_FRAMES) -> dict:
    """体检一段离线 PCM（wav / 诊断环）。命令行和测试共用。"""
    ing = MicIngest(window_frames=window_frames)
    for i in range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES):
        ing.push(pcm[i:i + FRAME_BYTES])
    return ing.report()


def _main(argv=None) -> int:
    import argparse
    import wave
    ap = argparse.ArgumentParser(prog="app.audio.mic",
                                 description="体检一段麦克风录音（16k 单声道 wav）")
    ap.add_argument("--in", dest="src", required=True)
    a = ap.parse_args(argv)
    with wave.open(a.src, "rb") as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            print("只支持 16bit 单声道")
            return 2
        sr = w.getframerate()
        pcm = w.readframes(w.getnframes())
    if sr != SR:
        print("采样率 %d != %d，结论会偏" % (sr, SR))
    r = analyze_pcm(pcm)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(_main())
