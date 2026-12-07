# -*- coding: utf-8 -*-
"""上行编码的协商与降级（PCM ↔ Opus）。

一条连接分三步定稿：

1. **连接前** ``prepare()``：真想发 Opus 就先建编码器。没装 libopus 就当场把
   意愿改成 PCM —— 不能带着 ``codec=opus`` 去连、再用 PCM 发帧，那样网关会把
   PCM 当 Opus 解，整条会话直接 ``finish(service_error)``。
2. **握手** ``on_created(session.created)``：以服务端**回显**为准。回显 opus 才
   真的发 Opus；没回显（0.6.0 之前的老网关）或回显 pcm，就退回 PCM。
3. **被拒** ``note_reject(finish)`` + ``retry_pcm()``：服务端装不上 libopus 会在
   握手前就 ``finish(service_error)``。这一次降级重连用 PCM，避免无限重连。

老网关只认 PCM；端侧默认 opus 但每次都以回显为准，所以换网关不需要改配置。
"""

from __future__ import annotations

from typing import Optional

from .opus import FRAME_MS, OpusEncoder, OpusError
from .protocol import (
    CODEC_OPUS, CODEC_PCM, CODECS,
    FINISH_INVALID_INPUT, FINISH_SERVICE_ERROR,
)


class UplinkCodec:
    """一条连接的编码状态：想要什么、服务端接受什么、PCM 怎么变成线上帧。"""

    def __init__(self, want: str = CODEC_OPUS, logger=None) -> None:
        self.want = want if want in CODECS else CODEC_OPUS
        self.codec = CODEC_PCM        # 协商后**实际**在发的编码
        self.server_codec = ""        # 服务端回显（空 = 老网关没这个字段）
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
        """按 session.created 的回显定稿，返回实际编码。"""
        self.server_codec = str(created.get("codec") or "")
        if self.want != CODEC_OPUS:
            self._settle_pcm("")
            return self.codec
        if self.server_codec == CODEC_OPUS:
            if self._encoder is None:
                self.prepare()
            if self._encoder is None:
                # 服务端已经按 Opus 解了，这边绝不能改发 PCM；交给上层重连。
                raise OpusError("服务端按 Opus 解，但本机编码器建不起来")
            self.codec = CODEC_OPUS
            self._info("上行编码 Opus（%d kHz / %d ms 一包）",
                       self._encoder.rate // 1000, FRAME_MS)
            return self.codec
        # 没回显或回显 pcm：老网关只认 PCM，绝不能按 Opus 发。
        self._settle_pcm(
            "网关没有回显 codec=opus（回显 %r）" % (self.server_codec or None))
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
