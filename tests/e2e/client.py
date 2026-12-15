# -*- coding: utf-8 -*-
"""虚拟舞台客户端：把 WAV 按 20ms 节奏推进 /ws，并收集下行事件与音频。

它模拟的是 voice-client.ts 的可测部分：
  · config 握手（启用帧头）
  · 20ms 一帧的上行（可选裸 PCM）
  · 播放回执（play start/end），否则服务端半双工时序会失真
"""

from __future__ import annotations

import asyncio
import json
import time
from urllib.parse import quote

import numpy as np

from .audio import FRAME_MS, SR, frames


class StageClient:
    def __init__(self, port: int, *, framed: bool = True, play_reports: bool = True,
                 drop_every: int = 0, dup_every: int = 0, mic_ver: int = 1):
        self.port = port
        self.framed = framed
        self.mic_ver = int(mic_ver or 1)    # 2 = 帧头带采集时刻（v2）
        self.play_reports = play_reports
        self.drop_every = int(drop_every or 0)
        self.dup_every = int(dup_every or 0)
        self.events: list[dict] = []
        self.down = bytearray()          # 下行 48k PCM
        self.sent = bytearray()          # 上行 16k PCM（剥帧头）
        self._ws = None
        self._session = None
        self._reader = None
        self._player = None
        self._send_lock = asyncio.Lock()
        self._closed = False
        self._play_until = 0.0
        self._play_sent = False
        self._last_start = 0.0

    async def connect(self, *, cid: str = "") -> None:
        import aiohttp
        self._session = aiohttp.ClientSession()
        url = "http://127.0.0.1:%d/ws?role=stage" % self.port
        if cid:
            url += "&cid=" + quote(cid, safe="")
        self._ws = await self._session.ws_connect(
            url,
            max_msg_size=2 ** 24)
        self._reader = asyncio.create_task(self._read_loop())
        await self._send_text({
            "type": "config",
            "mic": (self.mic_ver if self.framed else 0),
            "device": "e2e", "aec": False, "ns": False, "agc": False,
        })
        # 等 config_ack，确保后续帧按约定解析
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if any(e.get("type") == "config_ack" for e in self.events):
                break
            await asyncio.sleep(0.02)
        if self.play_reports:
            self._player = asyncio.create_task(self._play_loop())

    async def _send_text(self, obj: dict) -> None:
        async with self._send_lock:
            if self._ws is not None and not self._ws.closed:
                await self._ws.send_str(json.dumps(obj, ensure_ascii=False))

    async def _send_bytes(self, data: bytes) -> None:
        async with self._send_lock:
            if self._ws is not None and not self._ws.closed:
                await self._ws.send_bytes(data)

    async def _read_loop(self) -> None:
        import aiohttp
        try:
            async for msg in self._ws:
                if msg.type == aiohttp.WSMsgType.BINARY:
                    self.down.extend(msg.data)
                    self._note_audio(len(msg.data))
                elif msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        ev = json.loads(msg.data)
                    except Exception:
                        continue
                    ev["_t"] = time.monotonic()
                    self.events.append(ev)
        except Exception:
            pass

    def _note_audio(self, nbytes: int) -> None:
        if not self.play_reports or not nbytes:
            return
        ms = (nbytes / 2.0) / 48000.0 * 1000.0
        now = time.monotonic()
        self._play_until = max(self._play_until, now + ms / 1000.0 + 0.35)

    async def _play_loop(self) -> None:
        while not self._closed:
            now = time.monotonic()
            if now < self._play_until:
                if not self._play_sent or now - self._last_start > 0.3:
                    await self._send_text({
                        "type": "play", "state": "start",
                        "ms": int(max(0.0, self._play_until - now) * 1000) + 200,
                    })
                    self._play_sent = True
                    self._last_start = now
            elif self._play_sent:
                await self._send_text({"type": "play", "state": "end"})
                self._play_sent = False
                self._play_until = 0.0
            await asyncio.sleep(0.1)

    async def stream(self, pcm: np.ndarray, *, tail_ms: int = 0) -> None:
        """按真实时间推音频；tail_ms 追加静音，让 VAD 能判「说完」。"""
        pcm = np.asarray(pcm, dtype=np.int16)
        if tail_ms > 0:
            pcm = np.concatenate([pcm, np.zeros(int(SR * tail_ms / 1000), dtype=np.int16)])
        fs = frames(
            pcm, framed=self.framed,
            cap0_ms=(round(time.monotonic() * 1000) if self.mic_ver >= 2 else None),
        )
        if not fs:
            return
        t0 = time.monotonic()
        for i, f in enumerate(fs):
            if self.drop_every and i and i % self.drop_every == 0:
                continue
            body = f[4:] if self.framed else f
            self.sent.extend(body)
            target = t0 + i * (FRAME_MS / 1000.0)
            delay = target - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            await self._send_bytes(f)
            if self.dup_every and i and i % self.dup_every == 0:
                await self._send_bytes(f)

    async def wait_for(self, pred, timeout: float) -> bool:
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            if pred(self.events):
                return True
            await asyncio.sleep(0.02)
        return False

    def count(self, typ: str, **fields) -> int:
        n = 0
        for e in self.events:
            if e.get("type") != typ:
                continue
            if all(e.get(k) == v for k, v in fields.items()):
                n += 1
        return n

    def text(self) -> str:
        return "".join(e.get("text") or "" for e in self.events if e.get("type") == "ai_text")

    async def close(self) -> None:
        self._closed = True
        for t in (self._player, self._reader):
            if t is not None:
                t.cancel()
        for t in (self._player, self._reader):
            if t is not None:
                try:
                    await t
                except (asyncio.CancelledError, Exception):
                    pass
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
        if self._session is not None and not self._session.closed:
            await self._session.close()
