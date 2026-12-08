#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RTC WebSocket 录音/回放代理（cassette）。

用途：
  · record：把 Live ↔ 云端 /rtc 的双向帧录成 JSONL；token 不落盘。
  · replay：离线重放真实会话，让 rtc_loop 以为在跟真引擎说话。
  · fault ：回放时注入 drop / close / finish(replaced|busy|service_error)。

  python3 tools/rtc_cassette.py record --listen-port 8890 \
      --upstream wss://host/v1/tools/rtc --out /tmp/rtc.jsonl
  python3 tools/rtc_cassette.py replay --listen-port 8890 \
      --cassette /tmp/rtc.jsonl [--speed 2.0] [--fault faults.json]

上游鉴权：record 时把客户端的 Authorization 头原样转发给云端，不写进 cassette。
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import sys
import time
from pathlib import Path
from typing import Optional

from aiohttp import WSMsgType, web

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentic_rtc.adapters.xknot_rtc import ws_connect  # noqa: E402
from agentic_rtc.v6 import note_command_id, rebind_command_id  # noqa: E402


# ---------------------------------------------------------------- cassette IO

def _frame(t: float, direction: str, kind: str, data) -> dict:
    if isinstance(data, (bytes, bytearray)):
        data = base64.b64encode(bytes(data)).decode("ascii")
    return {"t": round(t, 4), "dir": direction, "kind": kind, "data": data}


def load_cassette(path: Path) -> tuple[dict, list[dict]]:
    meta, frames = {}, []
    for line in path.read_text("utf-8").splitlines():
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("kind") == "meta":
            meta = d
            continue
        if d.get("dir") == "s2c":
            frames.append(d)
    return meta, frames


# ---------------------------------------------------------------- record

class Recorder:
    def __init__(self, out: Path, upstream: str):
        self.out = out
        self.upstream = upstream
        self.frames = 0
        self.t0 = 0.0
        self.meta: dict = {}
        self._fh = None

    def add(self, direction: str, kind: str, data) -> None:
        if not self.t0:
            self.t0 = time.monotonic()
        if self._fh is None:
            self.out.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(self.out, "w", encoding="utf-8")
            self._fh.write(json.dumps({"v": 1, "kind": "meta", **self.meta},
                                      ensure_ascii=False) + "\n")
        self._fh.write(json.dumps(
            _frame(time.monotonic() - self.t0, direction, kind, data),
            ensure_ascii=False) + "\n")
        self._fh.flush()
        self.frames += 1

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            except Exception:
                pass
            self._fh = None


def make_record_app(rec: Recorder) -> web.Application:
    app = web.Application()

    async def handler(request):
        from urllib.parse import urlsplit, urlencode, parse_qsl, urlunsplit
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=0)
        await ws.prepare(request)

        parts = urlsplit(rec.upstream)
        q = dict(parse_qsl(parts.query))
        q.update(dict(parse_qsl(request.query_string)))
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q), ""))
        headers = {}
        if request.headers.get("Authorization"):
            headers["Authorization"] = request.headers["Authorization"]
        rec.meta = {"protocol": 6, "query": {k: v for k, v in q.items()
                                             if k not in ("token", "api_key")}}
        if os.environ.get("CASSETTE_DEBUG"):
            print("[cassette] client connected, upstream=%s" % url, flush=True)
        try:
            try:
                up = await ws_connect(url, additional_headers=headers,
                                      max_size=None, open_timeout=20)
            except TypeError:      # 旧版 websockets 用 extra_headers
                up = await ws_connect(url, extra_headers=headers,
                                      max_size=None, open_timeout=20)
            if os.environ.get("CASSETTE_DEBUG"):
                print("[cassette] upstream open", flush=True)
        except Exception as e:
            await ws.close(code=1011, message=("upstream: %s" % e).encode()[:120])
            return ws

        async def c2s():
            try:
                async for msg in ws:
                    if msg.type == WSMsgType.TEXT:
                        rec.add("c2s", "text", msg.data)
                        await up.send(msg.data)
                    elif msg.type == WSMsgType.BINARY:
                        rec.add("c2s", "bin", msg.data)
                        await up.send(msg.data)
            except Exception as e:
                if os.environ.get("CASSETTE_DEBUG"):
                    print("[cassette] c2s end: %r" % (e,), flush=True)

        async def s2c():
            try:
                async for msg in up:      # websockets 直接给 str / bytes
                    if isinstance(msg, str):
                        rec.add("s2c", "text", msg)
                        await ws.send_str(msg)
                    else:
                        rec.add("s2c", "bin", msg)
                        await ws.send_bytes(msg)
            except Exception as e:
                if os.environ.get("CASSETTE_DEBUG"):
                    print("[cassette] s2c end: %r" % (e,), flush=True)

        tasks = [asyncio.create_task(c2s()), asyncio.create_task(s2c())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            for t in tasks:
                try:
                    await t
                except Exception:
                    pass
            try:
                await up.close()
            except Exception:
                pass
            try:
                await ws.close()
            except Exception:
                pass
            rec.close()
        return ws

    app.router.add_get("/{tail:.*}", handler)
    return app


# ---------------------------------------------------------------- replay

def _apply_faults(faults: list[dict], now: float, state: dict) -> Optional[dict]:
    """返回需要立刻执行的 fault（close/finish）；drop 只更新 state。"""
    for f in faults:
        if f.get("_done"):
            continue
        if now + 1e-6 < float(f.get("at", 0)):
            continue
        f["_done"] = True
        action = f.get("action")
        if action == "drop":
            state["drop"] = int(f.get("count", 1))
            state["drop_kind"] = f.get("kind") or "bin"
        elif action in ("close", "finish"):
            return f
    return None


def make_replay_app(frames: list[dict], speed: float,
                    faults: list[dict]) -> web.Application:
    app = web.Application()

    async def handler(request):
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=0)
        await ws.prepare(request)
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        state = {"drop": 0, "drop_kind": "bin"}
        command_ids = {}
        closed = asyncio.Event()
        async def drain():
            try:
                async for msg in ws:
                    if msg.type == WSMsgType.TEXT:
                        note_command_id(command_ids, msg.data)
            finally:
                closed.set()

        async def send():
            for fr in frames:
                dt = float(fr["t"]) / max(0.1, speed)
                delay = dt - (loop.time() - t0)
                if delay > 0:
                    await asyncio.sleep(delay)
                now = loop.time() - t0
                act = _apply_faults(faults, now, state)
                if act is not None:
                    if act["action"] == "close":
                        await ws.close(code=int(act.get("code", 1011)),
                                       message=b"cassette close")
                    else:
                        await ws.send_str(json.dumps({
                            "event": "finish", "code": act.get("code", "service_error"),
                            "message": "cassette fault",
                        }, ensure_ascii=False))
                        await ws.close(code=int(act.get("close_code", 1011)),
                                       message=b"cassette finish")
                    return
                if state["drop"] > 0 and fr["kind"] == state["drop_kind"]:
                    state["drop"] -= 1
                    continue
                data = fr["data"]
                if fr["kind"] == "bin":
                    await ws.send_bytes(base64.b64decode(data))
                else:
                    await ws.send_str(rebind_command_id(data, command_ids))
            # 不要主动关连接：服务端看到上游结束会立刻重连，
            # 同一份 cassette 会被再播一遍（回合翻倍）。保持到客户端自己断开。
            await closed.wait()

        d = asyncio.create_task(drain())
        s = asyncio.create_task(send())
        try:
            await asyncio.wait([d, s], return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (d, s):
                t.cancel()
            for t in (d, s):
                try:
                    await t
                except Exception:
                    pass
            try:
                await ws.close()
            except Exception:
                pass
        return ws

    app.router.add_get("/{tail:.*}", handler)
    return app


# ---------------------------------------------------------------- CLI

async def _serve(app: web.Application, port: int) -> None:
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    print("cassette 127.0.0.1:%d" % port, flush=True)
    await asyncio.Event().wait()


def main() -> int:
    ap = argparse.ArgumentParser(description="RTC cassette record/replay proxy")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record")
    rec.add_argument("--listen-port", type=int, required=True)
    rec.add_argument("--upstream", required=True)
    rec.add_argument("--out", required=True)
    rep = sub.add_parser("replay")
    rep.add_argument("--listen-port", type=int, required=True)
    rep.add_argument("--cassette", required=True)
    rep.add_argument("--speed", type=float, default=1.0)
    rep.add_argument("--fault", default="")
    a = ap.parse_args()

    if a.cmd == "record":
        rec_ = Recorder(Path(a.out), a.upstream)
        try:
            asyncio.run(_serve(make_record_app(rec_), a.listen_port))
        except KeyboardInterrupt:
            pass
        return 0

    meta, frames = load_cassette(Path(a.cassette))
    faults = []
    if a.fault and Path(a.fault).is_file():
        faults = json.loads(Path(a.fault).read_text("utf-8"))
    print("cassette：%d 帧 protocol=%s" % (len(frames), meta.get("protocol")), flush=True)
    try:
        asyncio.run(_serve(make_replay_app(frames, a.speed, faults), a.listen_port))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
