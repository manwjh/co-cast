# -*- coding: utf-8 -*-
"""下行编码的 v6 协商与本地降级（PCM 24k ↔ Opus 48k）。

``response.audio_started`` 之后的每个二进制帧是一个完整 Opus 包或 PCM 切片。
连接前 ``prepare()`` 在本机缺 libopus 时改要 PCM；握手后
``capabilities.audio.downlink.codec`` 必须与请求一致，不一致就报错。
解包失败只丢这一包并计数，不终止本轮。
"""

from __future__ import annotations

from typing import Optional

from .opus import DECODE_RATE, OpusDecoder, OpusError, available
from .protocol import (
    CODEC_OPUS, CODEC_PCM, CODECS,
    FINISH_INVALID_INPUT, FINISH_SERVICE_ERROR,
)
from .v6 import audio_format

# 下行 PCM 的采样率（服务端 24 kHz s16le）。
PCM_RATE = 24000


class DownlinkCodec:
    """一条连接的下行解码状态：要什么、服务端给什么、线上帧怎么变 PCM。"""

    def __init__(self, want: str = CODEC_OPUS, logger=None) -> None:
        self.want = want if want in CODECS else CODEC_OPUS
        self.codec = CODEC_PCM        # 实际在收的编码
        self.server_codec = ""        # capabilities.audio.downlink.codec
        self.reason = ""              # 退回 PCM 的原因
        self.sr = PCM_RATE            # 交给上层的 PCM 采样率
        self.errors = 0               # 解不开的包数（只丢包，不中断）
        self._log = logger
        self._decoder: Optional[OpusDecoder] = None
        self._retry = False

    # ---------------- 协商 ----------------

    def query(self) -> dict:
        return {"output_codec": self.want}

    def prepare(self) -> None:
        """连接前确认本机解得了 Opus；解不了就只要 PCM。"""
        if self.want != CODEC_OPUS or self._decoder is not None:
            return
        if not available():
            self.want = CODEC_PCM
            self.codec = CODEC_PCM
            self.reason = "本机没有可用的 libopus：下行退回 PCM"
            self._warn("%s", self.reason)
            return
        try:
            self._decoder = OpusDecoder(DECODE_RATE)
        except OpusError as exc:
            self.want = CODEC_PCM
            self.codec = CODEC_PCM
            self.reason = "下行 Opus 解码器建不起来：%s" % exc
            self._warn("%s", self.reason)

    def on_created(self, created: dict) -> str:
        """按 v6 ``capabilities.audio.downlink`` 定稿，返回实际编码。"""
        try:
            self.server_codec = str(audio_format(created, "downlink")["codec"])
        except ValueError as exc:
            raise OpusError(str(exc)) from exc
        if self.server_codec != self.want:
            raise OpusError(
                "下行编码协商不一致：请求 %s，服务端 %s" % (self.want, self.server_codec)
            )
        if self.server_codec == CODEC_OPUS:
            if self._decoder is None:
                self.prepare()
            if self._decoder is None:
                raise OpusError("服务端按 Opus 发，但本机解码器建不起来")
            self.codec = CODEC_OPUS
            self.sr = DECODE_RATE
            self._info("下行编码 Opus（48 kHz / 20 ms 一包）")
            return self.codec
        self._settle_pcm("")
        return self.codec

    def note_reject(self, message: dict) -> None:
        """握手前先收到 finish：服务端装不上 libopus，下行也退回 PCM。

        上行的注记和重连由 ``uplink.note_reject`` / ``uplink.retry_pcm`` 负责；
        两个方向共用同一个 libopus，所以服务端报一次就两边一起退。
        """
        if self.want != CODEC_OPUS:
            return
        code = str(message.get("code") or "")
        text = str(message.get("message") or "")
        if code in (FINISH_SERVICE_ERROR, FINISH_INVALID_INPUT) and \
                "opus" in text.lower():
            self._retry = True
            self.reason = "服务端拒绝 Opus 下行（%s: %s）" % (code, text)

    def retry_pcm(self) -> bool:
        """要不要用 PCM 重连一次（和上行同一套，只给一次机会）。"""
        if not self._retry:
            return False
        self._retry = False
        self.want = CODEC_PCM
        self._settle_pcm(self.reason)
        self._warn("下行改用 PCM 重连：%s", self.reason)
        return True

    # ---------------- 收包 ----------------

    def pcm(self, raw: bytes) -> bytes:
        """一个下行二进制帧 → PCM。Opus 会话里解一包，PCM 会话里原样返回。"""
        if self.codec != CODEC_OPUS:
            return raw
        if self._decoder is None:
            raise OpusError("下行 Opus 解码器未就绪")
        return self._decoder.decode(raw)

    def close(self) -> None:
        decoder, self._decoder = self._decoder, None
        if decoder is not None:
            decoder.close()
        self.codec = CODEC_PCM
        self.sr = PCM_RATE

    # ---------------- 内部 ----------------

    def _settle_pcm(self, reason: str) -> None:
        self.codec = CODEC_PCM
        self.sr = PCM_RATE
        self.reason = reason or self.reason
        self.close()
        if reason:
            self._warn("%s", reason)

    def _warn(self, fmt: str, *args) -> None:
        if self._log is not None:
            self._log.warning("RTC " + fmt, *args)

    def _info(self, fmt: str, *args) -> None:
        if self._log is not None:
            self._log.info("RTC " + fmt, *args)
