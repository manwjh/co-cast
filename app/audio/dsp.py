# -*- coding: utf-8 -*-
"""
上行音频的 DSP 工具 + 按连接持有的帧级噪声门。

  rms        归一化 RMS（复用 app.audio.vad 的实现）
  resample   非整数倍重采样（scipy resample_poly 优先，numpy 线性插值兜底）
  frame_dbfs 一帧 PCM 的电平（dBFS）
  NoiseGate  带迟滞/拖尾的帧级静音门：低于阈值填零（防「幽灵」转写）

这里不 import 任何引擎 / 状态 / 网络。NoiseGate 有内部状态，但只属于一条
连接（Session 级），不共享；rms / resample / frame_dbfs 仍是纯函数。
"""

from __future__ import annotations

import numpy as np

from app.audio.vad import rms  # noqa: F401  归一化 RMS 的唯一实现

__all__ = ["rms", "resample", "frame_dbfs", "NoiseGate", "noise_gate"]


def resample(x, num, den):
    """采样率转换。必须支持非整数倍。

    24000→16000 是 1.5 倍，按整数倍硬分会把 24k 当 16k 送出去，转写结果就成乱码。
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
    if x.dtype == np.int16:
        # 插值/滤波会过冲，int16 直接 astype 会绕回反相（听感上是一声咔哒）
        y = np.clip(y, -32768, 32767)
    return y.astype(x.dtype)


def frame_dbfs(pcm: bytes) -> float:
    """一帧 16bit PCM 的 RMS 电平（dBFS）。空帧按 -120 处理。"""
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16)
    if not a.size:
        return -120.0
    return 20.0 * float(np.log10(max(rms(a), 1e-8)))


def noise_gate(pcm: bytes, threshold_db: float) -> tuple[bytes, bool]:
    """无状态噪声门：低于阈值的帧填零。返回 (处理后的 PCM, 是否被门控)。

    离线检查 / 一次性工具用这个；实时链路用 NoiseGate（带迟滞，防门槛抖动）。
    填零（而非丢帧）保住了本地 VAD 的静音检测和协议时序。
    """
    if frame_dbfs(pcm) < threshold_db:
        return bytes(len(pcm)), True
    return pcm, False


class NoiseGate:
    """帧级静音门，带 3 dB 回滞 + 5 帧拖尾。

    为什么不是「低于阈值就填零」：单阈值在门槛附近会一帧一帧地翻，
    把音节尾音切碎，也让「今天压掉了多少帧」这个指标忽高忽低。这里：

      · 关闭态：电平 ≥ threshold 才开；
      · 打开态：电平 ≥ threshold - hysteresis 继续开；
      · 打开态跌破下限后，再保持 hangover_frames 帧（约 100ms）才关。

    `gate_now` 是最近 5 帧（100ms）的填零占空比，给观测台画瞬时门控；
    `gated_ratio` 是连接开始以来的累计值，给体检用。
    """

    def __init__(self, threshold_db: float = -42.0, hysteresis_db: float = 3.0,
                 hangover_frames: int = 5) -> None:
        self.threshold_db = float(threshold_db)
        self.close_db = self.threshold_db - float(hysteresis_db)
        self.hangover = max(0, int(hangover_frames))
        self._open = False
        self._hold = 0
        self.frames = 0
        self.gated = 0
        self._ring: list[float] = []
        self._ring_n = 5

    @property
    def open(self) -> bool:
        return self._open

    def process(self, pcm: bytes) -> tuple[bytes, bool]:
        dbfs = frame_dbfs(pcm)
        self.frames += 1
        if dbfs >= self.threshold_db:
            self._open = True
            self._hold = self.hangover
        elif self._open and dbfs >= self.close_db:
            self._hold = self.hangover
        elif self._hold > 0:
            self._hold -= 1
        else:
            self._open = False
        gated = not self._open
        if gated:
            self.gated += 1
        self._ring.append(1.0 if gated else 0.0)
        if len(self._ring) > self._ring_n:
            self._ring.pop(0)
        return (bytes(len(pcm)), True) if gated else (pcm, False)

    @property
    def stats(self) -> dict:
        n = max(1, self.frames)
        return {
            "frames": self.frames,
            "gated": self.gated,
            "gated_ratio": round(self.gated / n, 3),
            "gate_now": (round(sum(self._ring) / len(self._ring), 3)
                         if self._ring else 0.0),
            "open": self._open,
            "threshold_db": self.threshold_db,
        }
