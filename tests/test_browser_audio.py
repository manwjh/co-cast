#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""浏览器层冒烟：Chrome 假麦克风喂 WAV → 真实舞台页 → 服务端。

  python3 tests/test_browser_audio.py

需要本机 Chrome。CI 默认不跑；无 Chrome 时跳过（exit 0）。
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.e2e.audio import speech, silence, write_wav  # noqa: E402
from tests.e2e.support import free_port, wait_port  # noqa: E402

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
OK, BAD = [], []


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


def post(port, path, body):
    import urllib.request
    r = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (port, path), method="POST",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except Exception as e:
        return 0, {"why": str(e)[:60]}


def health(port):
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/__health" % port, timeout=3) as r:
            return json.loads(r.read().decode())
    except Exception:
        return {}


async def cdp(debug_port):
    import aiohttp
    sess = aiohttp.ClientSession()
    page = None
    for _ in range(40):
        try:
            t = await (await sess.get("http://127.0.0.1:%d/json" % debug_port)).json()
            cand = [x for x in t if x.get("type") == "page"]
            if cand:
                page = cand[0]
                break
        except Exception:
            pass
        await asyncio.sleep(0.4)
    if page is None:
        await sess.close()
        raise RuntimeError("连不上 Chrome")
    ws = await sess.ws_connect(page["webSocketDebuggerUrl"], max_msg_size=2 ** 24)
    n = [0]

    async def call(method, params=None):
        n[0] += 1
        mid = n[0]
        await ws.send_json({"id": mid, "method": method, "params": params or {}})
        while True:
            r = await ws.receive_json()
            if r.get("id") == mid:
                return r

    async def ev(expr):
        r = await call("Runtime.evaluate",
                       {"expression": expr, "returnByValue": True})
        res = r.get("result", {})
        if res.get("exceptionDetails"):
            return "EXC " + str(res["exceptionDetails"])[:120]
        return res.get("result", {}).get("value")

    return sess, ws, ev


async def main():
    if not Path(CHROME).exists():
        print("  - 没有 Chrome，跳过浏览器音频冒烟")
        return 0
    mock_port, srv_port, dbg_port = free_port(), free_port(), free_port()
    sandbox = Path(tempfile.mkdtemp(prefix="browser-audio-"))
    wav = sandbox / "mic.wav"
    pcm = np.concatenate([speech(1.8, amp=0.3), silence(1.2),
                          speech(1.8, amp=0.3), silence(2.0)])
    write_wav(wav, pcm)

    mock = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(mock_port)],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not wait_port(mock_port):
        bad("mock 引擎起来了")
        return 1
    ok("mock 引擎起来了", ":%d" % mock_port)

    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": str(sandbox / "state.json"),
        "LIVE_SESSIONS_DIR": str(sandbox / "sessions"),
        "LIVE_STAGE_PORT": str(srv_port),
        "VOICE_ENGINE": "xknot://ws://127.0.0.1:%d/v1/tools/rtc?token=x" % mock_port,
        "VAD_BACKEND": "energy",
        "LIVE_ECHO": "0",
        "LIVE_DECISION_GRACE": "1.0",
    })
    logf = open(sandbox / "server.out", "w")
    srv = subprocess.Popen([sys.executable, "server.py"], cwd=str(ROOT), env=env,
                           stdout=logf, stderr=subprocess.STDOUT)
    chrome = None
    udir = tempfile.mkdtemp(prefix="chrome-audio-")
    try:
        if not wait_port(srv_port):
            bad("舞台服务起来了")
            return 1
        ok("舞台服务起来了", ":%d" % srv_port)
        post(srv_port, "/__newshow", {"title": "浏览器音频", "subtitle": "假麦克风"})
        post(srv_port, "/__phase", {"phase": "live"})

        chrome = subprocess.Popen(
            # 与 test_ui 一致：演播室要真 WebGL，走 SwiftShader 软件渲染，
            # --disable-gpu 会让页面直接落到「3D 场景暂时无法启动」。
            [CHROME, "--headless=new", "--no-sandbox",
             "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
             "--ignore-gpu-blocklist",
             "--use-fake-ui-for-media-stream",
             "--use-fake-device-for-media-stream",
             "--use-file-for-fake-audio-capture=" + str(wav),
             "--autoplay-policy=no-user-gesture-required",
             "--user-data-dir=" + udir,
             "--remote-debugging-port=%d" % dbg_port,
             "http://127.0.0.1:%d/?debug" % srv_port],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        sess, ws, ev = await cdp(dbg_port)
        try:
            uplink = False
            pushed = 0
            for _ in range(50):
                dbg = await ev("!!(window.__voice && window.__voice.uplink)")
                uplink = bool(dbg)
                h = health(srv_port)
                pushed = int(((h.get("uplink") or {}).get("pushed")) or 0)
                if uplink and pushed > 0:
                    break
                await asyncio.sleep(0.4)
            (ok if uplink else bad)("页面已开麦", str(uplink))
            (ok if pushed > 0 else bad)("服务端收到上行帧", "pushed=%d" % pushed)

            got = 0
            for _ in range(50):
                b = await ev("window.__voice ? window.__voice.bytes().got : 0")
                got = int(b or 0)
                if got > 0:
                    break
                await asyncio.sleep(0.4)
            (ok if got > 0 else bad)("页面收到下行音频", "%s %d 字节" % (got > 0, got))
            h = health(srv_port)
            (ok if h.get("stream") else bad)("服务端已建流", str(bool(h.get("stream"))))
        finally:
            await ws.close()
            await sess.close()
    except Exception as e:
        bad("浏览器冒烟", "%s: %s" % (type(e).__name__, e))
    finally:
        for p in (chrome, srv, mock):
            if p is not None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except Exception:
                    p.kill()
        shutil.rmtree(sandbox, ignore_errors=True)
        shutil.rmtree(udir, ignore_errors=True)

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
