# -*- coding: utf-8 -*-
"""Opus 编解码：ctypes 直接调系统 ``libopus``。

``/rtc`` 自 0.6.0 起支持 ``?codec=opus`` 上行：**一个二进制帧 = 一个 Opus 包**
（常用 20 ms）。Live 的上行是 16 kHz s16le、20 ms 一帧，所以这里按 16 kHz 编码
（宽频带，正好覆盖 ASR 要的 16 kHz），网关用 ``libopus`` 解到 48 kHz 再重采样回
16 kHz 喂 ASR —— 编码这一侧不需要先升到 48 kHz，省一道重采样。

``libopus`` 懒加载：没装只意味着「Opus 不可用」，适配器据此退回 PCM，老网关、
没装库的机器上行为完全不变。解码器只给替身网关和测试用（验证端到端字节对齐），
生产上行不需要解码。

注意：**不要用 ``opus_encoder_ctl`` 调码率/信号**。它是 C 可变参数函数，
Apple silicon 上可变参数走栈而不是寄存器，ctypes 按固定参数传会读到垃圾值
（实测 ``OPUS_SET_BITRATE`` 一律返回 ``OPUS_BAD_ARG``，复杂度/VBR 偶尔"成功"
但设的是随机值）。默认参数已经够用：16 kHz 单声道 VOIP 在真机录音上实测
平均 34.8 B/包 ≈ **13.9 kbps**（PCM 16k 是 256 kbps）。
"""

from __future__ import annotations

import ctypes
import ctypes.util
from typing import List, Optional

# Live 上行：16 kHz 单声道，20 ms 一帧。
PCM_RATE = 16000
FRAME_MS = 20
CHANNELS = 1
FRAME_SAMPLES = PCM_RATE * FRAME_MS // 1000          # 320
FRAME_BYTES = FRAME_SAMPLES * CHANNELS * 2           # 640

# 解码统一按 48 kHz（和网关一致）；Opus 包的时长与编码采样率无关。
DECODE_RATE = 48000
# 120 ms 单声道 48 kHz 是 Opus 包的上限。
MAX_PACKET_SAMPLES = 5760

_APPLICATION_VOIP = 2048

_LIB: Optional[ctypes.CDLL] = None
_LIB_ERROR = ""


class OpusError(RuntimeError):
    """libopus 缺失，或编解码失败。"""


def _load() -> "ctypes.CDLL":
    """加载 libopus（只成功一次）。找不到就抛 OpusError。"""
    global _LIB, _LIB_ERROR
    if _LIB is not None:
        return _LIB
    if _LIB_ERROR:
        raise OpusError(_LIB_ERROR)
    name = ctypes.util.find_library("opus")
    candidates: List[str] = [name] if name else []
    candidates += [
        "libopus.so.0",
        "libopus.so",
        "libopus.dylib",
        "libopus.0.dylib",
        # Homebrew（Apple Silicon / Intel）不在默认 dyld 搜索路径里；
        # Linux 容器只需要 libopus.so.0。
        "/opt/homebrew/lib/libopus.0.dylib",
        "/opt/homebrew/lib/libopus.dylib",
        "/usr/local/lib/libopus.0.dylib",
        "/usr/local/lib/libopus.dylib",
    ]
    for candidate in candidates:
        if not candidate:
            continue
        try:
            lib = ctypes.CDLL(candidate)
        except OSError:
            continue
        _bind(lib)
        _LIB = lib
        return lib
    _LIB_ERROR = ("libopus 不可用（没装或不在搜索路径）：上行只能用 PCM。"
                  "macOS 可 `brew install opus`。")
    raise OpusError(_LIB_ERROR)


def _bind(lib: "ctypes.CDLL") -> None:
    lib.opus_encoder_create.argtypes = [
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    lib.opus_encoder_create.restype = ctypes.c_void_p
    lib.opus_encoder_destroy.argtypes = [ctypes.c_void_p]
    lib.opus_encoder_destroy.restype = None
    lib.opus_encode.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_short), ctypes.c_int,
        ctypes.c_char_p, ctypes.c_int]
    lib.opus_encode.restype = ctypes.c_int
    lib.opus_decoder_create.argtypes = [
        ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    lib.opus_decoder_create.restype = ctypes.c_void_p
    lib.opus_decoder_destroy.argtypes = [ctypes.c_void_p]
    lib.opus_decoder_destroy.restype = None
    lib.opus_packet_get_nb_samples.argtypes = [
        ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
    lib.opus_packet_get_nb_samples.restype = ctypes.c_int
    lib.opus_decode.argtypes = [
        ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int,
        ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_int]
    lib.opus_decode.restype = ctypes.c_int


def available() -> bool:
    """本机有没有能用的 libopus（结果缓存，失败不抛）。"""
    try:
        _load()
        return True
    except OpusError:
        return False


class OpusEncoder:
    """一条上行流的编码器（16 kHz 单声道）。"""

    def __init__(self, rate: int = PCM_RATE) -> None:
        self._lib = _load()
        self.rate = int(rate)
        self._encoder: Optional[int] = None
        error = ctypes.c_int(0)
        self._encoder = self._lib.opus_encoder_create(
            self.rate, CHANNELS, _APPLICATION_VOIP, ctypes.byref(error))
        if not self._encoder or error.value != 0:
            self._encoder = None
            raise OpusError("opus_encoder_create failed (error %d)" % error.value)
        self._buffer = bytearray()
        self.frame_bytes = self.rate * FRAME_MS // 1000 * CHANNELS * 2

    def encode(self, frame: bytes) -> bytes:
        """编码**一个** Opus 帧（2.5/5/10/20/40/60 ms）。"""
        if self._encoder is None:
            raise OpusError("编码器已关闭")
        if len(frame) % (2 * CHANNELS):
            raise OpusError("帧字节数必须是 %d 的倍数" % (2 * CHANNELS))
        samples = len(frame) // (2 * CHANNELS)
        # Opus 只接受 2.5/5/10/20/40/60 ms；按 2.5 ms 为单位折算。
        units, rest = divmod(samples * 400, self.rate)
        if rest or units not in (1, 2, 4, 8, 16, 24):
            raise OpusError("不支持的 Opus 帧长：%d 样本 @%d Hz" % (samples, self.rate))
        pcm = (ctypes.c_short * samples).from_buffer_copy(frame)
        out = ctypes.create_string_buffer(max(len(frame), 4000))
        written = self._lib.opus_encode(
            self._encoder, pcm, samples, out, len(out))
        if written < 0:
            raise OpusError("opus_encode failed (error %d)" % written)
        return out.raw[:written]

    def feed(self, pcm: bytes) -> List[bytes]:
        """把任意长度的 PCM 按 20 ms 切帧编码；不足一帧的先攒着。"""
        if not pcm:
            return []
        if len(pcm) % 2:
            pcm = pcm[:-1]
        self._buffer.extend(pcm)
        packets: List[bytes] = []
        while len(self._buffer) >= self.frame_bytes:
            frame = bytes(self._buffer[:self.frame_bytes])
            del self._buffer[:self.frame_bytes]
            packets.append(self.encode(frame))
        return packets

    def reset(self) -> None:
        """丢掉缓冲里不足一帧的 PCM（取消的回答不把尾包带进下一轮）。"""
        self._buffer.clear()

    def flush(self) -> List[bytes]:
        """把最后不足一帧的 PCM 补零编成一包（收尾用；正常流式不必调）。"""
        if not self._buffer:
            return []
        frame = bytes(self._buffer)
        self._buffer.clear()
        frame += b"\x00" * (self.frame_bytes - len(frame))
        return [self.encode(frame)]

    def close(self) -> None:
        encoder, self._encoder = self._encoder, None
        self._buffer.clear()
        if encoder:
            self._lib.opus_encoder_destroy(encoder)

class OpusDecoder:
    """一条流的解码器（48 kHz 输出，给替身网关/测试用）。"""

    def __init__(self, rate: int = DECODE_RATE) -> None:
        self._lib = _load()
        self.rate = int(rate)
        self._decoder: Optional[int] = None
        error = ctypes.c_int(0)
        self._decoder = self._lib.opus_decoder_create(
            self.rate, CHANNELS, ctypes.byref(error))
        if not self._decoder or error.value != 0:
            self._decoder = None
            raise OpusError("opus_decoder_create failed (error %d)" % error.value)

    def packet_ms(self, packet: bytes) -> float:
        """一个 Opus 包的时长（毫秒）；非法包抛 OpusError。"""
        if not packet:
            return 0.0
        nb = self._lib.opus_packet_get_nb_samples(packet, len(packet), self.rate)
        if nb <= 0 or nb > MAX_PACKET_SAMPLES:
            raise OpusError("非法 Opus 包（nb_samples=%d）" % nb)
        return nb * 1000.0 / self.rate

    def decode(self, packet: bytes) -> bytes:
        """解一个包成 s16le 单声道 PCM（48 kHz）。"""
        if not packet:
            return b""
        nb = self._lib.opus_packet_get_nb_samples(packet, len(packet), self.rate)
        if nb <= 0 or nb > MAX_PACKET_SAMPLES:
            raise OpusError("非法 Opus 包（nb_samples=%d）" % nb)
        pcm = (ctypes.c_short * nb)()
        got = self._lib.opus_decode(
            self._decoder, packet, len(packet), pcm, nb, 0)
        if got < 0:
            raise OpusError("opus_decode failed (error %d)" % got)
        return ctypes.string_at(pcm, got * CHANNELS * 2)

    def close(self) -> None:
        decoder, self._decoder = self._decoder, None
        if decoder:
            self._lib.opus_decoder_destroy(decoder)

