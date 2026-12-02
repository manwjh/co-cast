# -*- coding: utf-8 -*-
"""
上行音频的纯 DSP 工具（无 IO、无状态）。

从 audio_server.py 抽出：
  - rms        复用 voice.vad 的实现，不在 app 层重复造轮子
  - resample   非整数倍重采样（scipy resample_poly 优先，numpy 线性插值兜底）
  - noise_gate 噪声门：低于阈值的帧填零（防「幽灵」转写）

这里不 import 任何引擎 / 状态 / 网络，纯函数。
"""

from __future__ import annotations

import numpy as np

from voice.vad import rms  # noqa: F401  归一化 RMS 的唯一实现

__all__ = ["rms", "resample", "noise_gate"]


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
    return y.astype(x.dtype)


def noise_gate(pcm: bytes, threshold_db: float) -> tuple[bytes, bool]:
    """低于阈值的帧填零。返回 (处理后的 PCM, 是否被门控)。

    填零（而非丢帧）保住了本地 VAD 的静音检测和协议时序。
    """
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16)
    if not a.size:
        return pcm, False
    dbfs = 20.0 * float(np.log10(max(rms(a), 1e-8)))
    if dbfs < threshold_db:
        return bytes(len(pcm)), True
    return pcm, False
