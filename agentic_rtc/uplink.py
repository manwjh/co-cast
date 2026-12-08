# -*- coding: utf-8 -*-
"""上行编码的 v6 协商与本地降级（PCM ↔ Opus）。

连接前 ``prepare()`` 先建 Opus 编码器；本机没有 libopus 时明确改发 PCM。
握手后 ``on_created(session.created)`` 要求 ``capabilities.audio.uplink.codec``
与请求一致，不一致就报错。服务端因缺库拒绝 Opus 时，``note_reject`` 与
``retry_pcm`` 只允许一次 PCM 重连，避免无限重试。
"""

from __future__ import annotations

from typing import Optional

from .opus import FRAME_MS, OpusEncoder, OpusError
from .protocol import (
    CODEC_OPUS, CODEC_PCM, CODECS,
    FINISH_INVALID_INPUT, FINISH_SERVICE_ERROR,
)
from .v6 import audio_format


class UplinkCodec:
    """一条连接的编码状态：想要什么、服务端接受什么、PCM 怎么变成线上帧。"""

    def __init__(self, want: str = CODEC_OPUS, logger=None) -> None:
        self.want = want if want in CODECS else CODEC_OPUS
        self.codec = CODEC_PCM        # 协商后**实际**在发的编码
        self.server_codec = ""        # capabilities.audio.uplink.codec
        self.reason = ""              # 退回 PCM 的原因（health/日志用）
        self._log = logger
        self._encoder: Optional[OpusEncoder] = None
        self._retry = False

    # ---------------- 协商 ----------------

    def query(self) -> dict:
        """连接 query 里要带的那一项。"""
        return {"codec": self.want}

    def prepare(self) -> None:
        """连接前把编码器建好；建不成当场退回 PCM（见模块 docstring 第 1 步）。"""
        if self.want != CODEC_OPUS or self._encoder is not None:
            return
        try:
            self._encoder = OpusEncoder()
        except OpusError as exc:
            self.want = CODEC_PCM
            self.codec = CODEC_PCM
            self.reason = "本机没有可用的 libopus：%s" % exc
            self._warn("上行退回 PCM：%s", exc)

    def on_created(self, created: dict) -> str:
        """按 v6 ``capabilities.audio.uplink`` 定稿，返回实际编码。"""
        try:
            self.server_codec = str(audio_format(created, "uplink")["codec"])
        except ValueError as exc:
            raise OpusError(str(exc)) from exc
        if self.server_codec != self.want:
            raise OpusError(
                "上行编码协商不一致：请求 %s，服务端 %s" % (self.want, self.server_codec)
            )
        if self.server_codec == CODEC_OPUS:
            if self._encoder is None:
                self.prepare()
            if self._encoder is None:
                raise OpusError("服务端按 Opus 解，但本机编码器建不起来")
            self.codec = CODEC_OPUS
            self._info("上行编码 Opus（%d kHz / %d ms 一包）",
                       self._encoder.rate // 1000, FRAME_MS)
            return self.codec
        self._settle_pcm("")
        return self.codec

    def note_reject(self, message: dict) -> None:
        """握手前先收到 finish：记下「服务端不接受 Opus」，交给 retry_pcm()。"""
        if self.want != CODEC_OPUS:
            return
        code = str(message.get("code") or "")
        text = str(message.get("message") or "")
        if code in (FINISH_SERVICE_ERROR, FINISH_INVALID_INPUT) and \
                "opus" in text.lower():
            self._retry = True
            self.reason = "服务端拒绝 Opus 上行（%s: %s）" % (code, text)

    def retry_pcm(self) -> bool:
        """要不要用 PCM 重连一次（只给一次机会，避免握手死循环）。"""
        if not self._retry:
            return False
        self._retry = False
        # 这次重连必须真的带 codec=pcm，否则又是同一条被拒的路。
        self.want = CODEC_PCM
        self._settle_pcm(self.reason)
        self._warn("改用 PCM 重连：%s", self.reason)
        return True

    # ---------------- 送帧 ----------------

    def frames(self, pcm: bytes) -> list[bytes]:
        """把一块 PCM 变成要发的一个或多个二进制帧。

        PCM 模式原样返回（一个 WS 帧）；Opus 模式按 20 ms 切包，一包一帧。
        """
        if self.codec != CODEC_OPUS:
            return [pcm] if pcm else []
        if self._encoder is None:
            raise OpusError("Opus 编码器未就绪")
        return self._encoder.feed(pcm)

    def close(self) -> None:
        encoder, self._encoder = self._encoder, None
        if encoder is not None:
            encoder.close()
        self.codec = CODEC_PCM

    # ---------------- 内部 ----------------

    def _settle_pcm(self, reason: str) -> None:
        self.codec = CODEC_PCM
        self.reason = reason or self.reason
        self.close()

    def _warn(self, fmt: str, *args) -> None:
        if self._log is not None:
            self._log.warning("RTC " + fmt, *args)

    def _info(self, fmt: str, *args) -> None:
        if self._log is not None:
            self._log.info("RTC " + fmt, *args)
