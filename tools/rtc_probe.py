#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""空闲时抓一次 /rtc 协议：握手 + 一轮完整帧，落成 JSONL；可与旧版本 diff。

  python3 tools/rtc_probe.py                          # 抓一次，写 docs/rtc-golden-$(date).jsonl
  python3 tools/rtc_probe.py --out /tmp/new.jsonl
  python3 tools/rtc_probe.py --diff docs/rtc-golden-v5.jsonl

安全：
  · 直播会话在跑（/__health 的 stream=true）时**拒绝运行** —— 同一 token 只允许一条；
  · 只发一轮文本（input=text），不推麦克风；返回的音频只落文件，不播放。
  · 探测本身会占用一条会话几秒钟，请在下播/准备阶段跑。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import cfg                      # noqa: E402
from voice.adapters.xknot_rtc import ws_connect  # noqa: E402

# 适配器目前认识的事件。出现不在表里的 = 新协议线索。
KNOWN = {
    "session.created", "session.ready",
    "session.config.applied", "session.config.patched",
    "session.state", "response.created", "response.audio_started",
    "response.done", "response.canceled", "done", "text", "finish_text",
    "llm.delta", "agent.thinking", "assist.request", "assist.canceled",
    "cancel.ack", "input.ignored", "finish", "error", "failed", "exception",
}
SKIP_KEYS = {"seq", "request_id", "turn_id", "item_id", "content_index"}


async def live_is_busy() -> bool:
    """直播会话是否在跑。服务没起 = 不忙。"""
    import aiohttp
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get("http://127.0.0.1:8765/__health", timeout=3) as r:
                h = await r.json()
        return bool(h.get("stream"))
    except Exception:
        return False


async def probe(seconds: float, prompt: str) -> tuple[list[dict], dict]:
    uri = cfg.uri
    tok = cfg.token_or()
    if not uri or not tok:
        raise SystemExit("没有引擎凭据（VOICE_URI / VOICE_TOKEN）")

    frames: list[dict] = []
    t0 = time.monotonic()

    def rec(direction: str, **kw):
        frames.append({"t": round(time.monotonic() - t0, 3), "dir": direction, **kw})

    try:
        ws = await ws_connect(uri, additional_headers={"Authorization": "Bearer " + tok},
                              max_size=None, open_timeout=10)
    except TypeError:
        ws = await ws_connect(uri, extra_headers={"Authorization": "Bearer " + tok},
                              max_size=None, open_timeout=10)

    handshake: dict = {}
    try:
        raw = await asyncio.wait_for(ws.recv(), 10)
        m = json.loads(raw) if isinstance(raw, str) else {}
        rec("in", event=m.get("event"), raw=m)
        if m.get("event") != "session.created":
            print("⚠ 第一条不是 session.created，而是 %r" % m.get("event"))
        handshake = {k: m.get(k) for k in
                     ("event", "protocol_version", "features", "limits",
                      "configure_required", "session_id")}
        handshake["raw"] = m

        configure_required = bool(m.get("configure_required"))
        payload = {
            "event": "session.configure" if configure_required else "session.config",
            "language": "zh",
            "input": "text",
            "output": "audio+text",
            "prompt": prompt,
            "max_tokens": 64,
        }
        await ws.send(json.dumps(payload, ensure_ascii=False))
        rec("out", event=payload["event"], raw=payload)

        # 等 ready（最多 12s），把期间所有帧记下
        end = time.monotonic() + 12
        ready = not configure_required
        while time.monotonic() < end and not ready:
            try:
                raw = await asyncio.wait_for(ws.recv(), end - time.monotonic())
            except asyncio.TimeoutError:
                break
            if isinstance(raw, bytes):
                rec("in", binary=len(raw))
                continue
            m = json.loads(raw)
            rec("in", event=m.get("event"), raw=m)
            if m.get("event") == "session.ready":
                ready = True
            elif m.get("event") == "finish":
                break

        if ready:
            await ws.send(json.dumps({"event": "text", "text": "只回两个字：收到"},
                                     ensure_ascii=False))
            await ws.send(json.dumps({"event": "finish_text"}))
            rec("out", event="text+finish_text")

        # 收这一轮，直到终止帧或超时
        end = time.monotonic() + seconds
        done = False
        while time.monotonic() < end and not done:
            try:
                raw = await asyncio.wait_for(ws.recv(), end - time.monotonic())
            except asyncio.TimeoutError:
                break
            if isinstance(raw, bytes):
                rec("in", binary=len(raw))
                continue
            m = json.loads(raw)
            rec("in", event=m.get("event"), raw=m)
            if m.get("event") in ("response.done", "response.canceled", "done", "finish"):
                done = True
    finally:
        try:
            await ws.close()
        except Exception:
            pass

    return frames, handshake


def summarize(frames: list[dict], handshake: dict) -> dict:
    events = [f.get("event") for f in frames if f.get("dir") == "in" and f.get("event")]
    binary = [f for f in frames if f.get("binary")]
    unknown = sorted({e for e in events if e not in KNOWN})
    return {
        "protocol_version": handshake.get("protocol_version"),
        "features": handshake.get("features"),
        "limits": handshake.get("limits"),
        "configure_required": handshake.get("configure_required"),
        "events": events,
        "unknown_events": unknown,
        "binary_frames": len(binary),
        "binary_bytes": sum(f["binary"] for f in binary),
        "durations": [f["t"] for f in frames[:1]],
    }


def diff(old_path: Path, new: dict) -> None:
    old = json.loads(old_path.read_text("utf-8"))
    if isinstance(old, list):
        old = old[-1]
    print("\n== 对比 %s" % old_path.name)
    for k in ("protocol_version", "features", "limits", "configure_required"):
        a, b = old.get(k), new.get(k)
        if a != b:
            print("  变化 %-18s %r → %r" % (k, a, b))
    oe, ne = old.get("events") or [], new.get("events") or []
    if oe != ne:
        extra = [e for e in ne if e not in oe]
        missing = [e for e in oe if e not in ne]
        print("  事件序列不同；新增 %r；消失 %r" % (extra, missing))
    else:
        print("  事件序列一致")
    if new.get("unknown_events"):
        print("  ⚠ 适配器不认识的事件：%r" % new["unknown_events"])


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=8.0, help="收帧时长")
    ap.add_argument("--prompt", default="你是协议探测脚本，只回一句话。")
    ap.add_argument("--out", default="")
    ap.add_argument("--diff", default="", help="和旧 golden 对比")
    a = ap.parse_args()

    if await live_is_busy():
        print("拒绝：直播会话在跑（/__health stream=true）。同一 token 只允许一条，下播后再探。")
        return 2

    frames, handshake = await probe(a.seconds, a.prompt)
    summary = summarize(frames, handshake)

    out = Path(a.out) if a.out else ROOT / "docs" / (
        "rtc-golden-%s.jsonl" % time.strftime("%Y%m%d-%H%M%S"))
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(json.dumps(summary, ensure_ascii=False) + "\n")
        for fr in frames:
            f.write(json.dumps(fr, ensure_ascii=False) + "\n")

    print("protocol v%s  features=%s" % (summary["protocol_version"], summary["features"]))
    print("limits=%s  configure_required=%s" % (summary["limits"], summary["configure_required"]))
    print("事件：%s" % " → ".join(summary["events"]))
    print("音频：%d 帧 / %d 字节" % (summary["binary_frames"], summary["binary_bytes"]))
    if summary["unknown_events"]:
        print("⚠ 不认识的事件：%r" % summary["unknown_events"])
    print("写入 %s" % out)

    if a.diff:
        diff(Path(a.diff), summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
