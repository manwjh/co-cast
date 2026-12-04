#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回归：一场直播里每条 lane 只对应一个 conversation_id（/rtc §9.7 + 中台路由）。

问题现场（2026-12-04）：
  · 直播前台每刷新一次，云端看板就多一张「可续 59.9m」的会话卡片；
  · 原因是聆听/翻译那条会话**裸连**（没有 conversation_id），
    v5 又允许一把 key 同时跑多场，于是服务端每连一次就新建一个会话；
  · 主对话有 conversation_id，刷新是续接，不新建 —— 所以问题只在旁路。

本测试验证：
  · 聆听会话带 `-listen` 后缀的稳定 id（= 场次 conversation_id + "-listen"）；
  · 关掉页面再连（模拟刷新）用的还是同一个 id，且服务端回 resumed=true；
  · /__health.lanes 能看见这条 lane。

  python3 tests/test_lanes.py
"""

import asyncio
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MOCK_PORT = 8879
SRV_PORT = 8878
OK, BAD = [], []

CONV_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


def wait_port(port, timeout=12):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.3):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def get_json(url):
    with urllib.request.urlopen(url, timeout=3) as r:
        return json.loads(r.read().decode() or "{}")


def post(path, body):
    r = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (SRV_PORT, path), method="POST",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=20) as resp:
        return resp.status, json.loads(resp.read().decode() or "{}")


def handshakes():
    try:
        hs = get_json("http://127.0.0.1:%d/__handshakes" % MOCK_PORT).get(
            "handshakes") or []
    except Exception:
        return []
    return [h for h in hs if str(h.get("conversation_id") or "").endswith("-listen")]


async def wait_lanes(n, timeout=15.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        hs = handshakes()
        if len(hs) >= n:
            return hs
        await asyncio.sleep(0.4)
    return handshakes()


async def connect_and_wait(s, want):
    """连一页（role=stage），等到第 want 条 listen 握手，取一次 health 再断开。"""
    async with s.ws_connect("http://127.0.0.1:%d/ws?role=stage" % SRV_PORT) as ws:
        hs = await wait_lanes(want)
        await asyncio.sleep(0.3)
        health = get_json("http://127.0.0.1:%d/__health" % SRV_PORT)
        return hs, health


async def main():
    import aiohttp

    mock = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(MOCK_PORT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(ROOT))
    if not wait_port(MOCK_PORT):
        bad("模拟引擎起来了")
        mock.terminate()
        return 1
    ok("模拟引擎起来了", ":%d" % MOCK_PORT)

    sandbox = tempfile.mkdtemp(prefix="lanes-")
    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
        "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
        "LIVE_STAGE_PORT": str(SRV_PORT),
        "VOICE_ENGINE": "xknot://ws://127.0.0.1:%d/v1/tools/rtc?token=test" % MOCK_PORT,
        "LIVE_ECHO": "0",
        "VAD_BACKEND": "energy",
        "LIVE_HANDOFF": "0",
    })
    logf = open(os.path.join(sandbox, "srv.out"), "w")
    srv = subprocess.Popen([sys.executable, "server.py"], env=env,
                           stdout=logf, stderr=subprocess.STDOUT, cwd=str(ROOT))
    try:
        if not wait_port(SRV_PORT):
            bad("语音服务起来了")
            return 1
        ok("语音服务起来了", ":%d" % SRV_PORT)

        subprocess.run([sys.executable, "live.py", "start", "lane 回归", "多会话身份"],
                       env=env, capture_output=True, cwd=str(ROOT))
        st, d = post("/__phase", {"phase": "live"})
        (ok if st == 200 and d.get("ok") else bad)("切到 live", str(d)[:60])
        st, d = post("/__stage", {"studio": "listen", "translate": False})
        (ok if st == 200 else bad)("切到聆听（listen lane 才会开）", str(d)[:60])

        meta = json.loads((Path(sandbox) / "sessions" / ".current.json")
                          .read_text("utf-8"))
        base = meta.get("conversation_id") or ""

        async with aiohttp.ClientSession() as s:
            hs1, _ = await connect_and_wait(s, 1)
            (ok if hs1 else bad)("第一页开了聆听会话", "%d 条" % len(hs1))
            if not hs1:
                return 1
            first = hs1[0]["conversation_id"]

            # 刷新：旧连接断开，新连接重来。
            hs2, health = await connect_and_wait(s, 2)
            (ok if len(hs2) >= 2 else bad)("刷新后再次开会话", "%d 条" % len(hs2))
            if len(hs2) < 2:
                return 1
            second = hs2[1]["conversation_id"]

            (ok if first == base + "-listen" else bad)(
                "聆听会话用的是场次 id 的 -listen lane", repr(first))
            (ok if first == second else bad)(
                "刷新后还是同一个会话 id", "%r → %r" % (first, second))
            (ok if bool(hs2[1].get("resumed")) else bad)(
                "刷新是续接（resumed=true）", str(hs2[1].get("resumed")))
            (ok if CONV_RE.match(first) else bad)(
                "id 符合 /rtc 字符集", first)

            ids = {h["conversation_id"] for h in hs2}
            (ok if len(ids) == 1 else bad)(
                "两次刷新只产生一个聆听会话", "%d 个: %r" % (len(ids), sorted(ids)))

            lane = (health.get("lanes") or {}).get("listen") or {}
            (ok if lane.get("conversation_id") == first else bad)(
                "/__health.lanes 能看见这条 lane", str(lane)[:120])

        txt = (Path(sandbox) / "agentic-rtc.log").read_text("utf-8", errors="replace")
        (ok if "聆听会话已开" in txt else bad)("日志确认聆听会话确实开了")
    finally:
        for p in (srv, mock):
            p.terminate()
        time.sleep(0.4)
        shutil.rmtree(sandbox, ignore_errors=True)

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
