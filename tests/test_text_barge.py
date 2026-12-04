# -*- coding: utf-8 -*-
"""直播文字输入：空闲进主会话；回答中打字先抢占再回答。

用 mock 引擎 + 独立沙盒，不碰正在直播的那场。
"""
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import aiohttp
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
MOCK, SRV = 8797, 8796
OK, BAD = [], []


def ok(name, detail=""):
    OK.append(name)
    print("  ✓ " + name + ("  " + str(detail) if detail else ""))


def bad(name, detail=""):
    BAD.append(name)
    print("  ✗ " + name + ("  " + str(detail) if detail else ""))


def wait(port, timeout=15):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.3):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def post(path, body):
    req = urllib.request.Request(
        f"http://127.0.0.1:{SRV}{path}", method="POST",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read() or b"{}")


async def collect(ws, seconds=6.0):
    texts, audio, done, cuts = [], 0, 0, 0
    end = time.time() + seconds
    while time.time() < end:
        try:
            msg = await asyncio.wait_for(ws.receive(), 1.0)
        except asyncio.TimeoutError:
            continue
        if msg.type == aiohttp.WSMsgType.BINARY:
            audio += 1
            continue
        if msg.type != aiohttp.WSMsgType.TEXT:
            break
        d = json.loads(msg.data)
        if d.get("type") == "ai_text":
            texts.append(d.get("text", ""))
        elif d.get("type") == "ai_cut":
            cuts += 1
        elif d.get("type") == "ai_done":
            done += 1
            break
    return "".join(texts), audio, done, cuts


async def main():
    sandbox = tempfile.mkdtemp(prefix="text-")
    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
        "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
        "LIVE_STAGE_PORT": str(SRV),
        "VOICE_ENGINE": f"xknot://ws://127.0.0.1:{MOCK}/v1/tools/rtc",
        "VAD_BACKEND": "energy", "LIVE_ECHO": "0", "LIVE_HANDOFF": "0",
    })
    mock = subprocess.Popen([sys.executable, "-m", "agentic_rtc.mock_server", str(MOCK)],
                            cwd=str(ROOT), stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    log = open("/tmp/text_barge_srv.log", "w")
    srv = subprocess.Popen([sys.executable, "server.py"], env=env, cwd=str(ROOT),
                           stdout=log, stderr=subprocess.STDOUT)
    try:
        assert wait(MOCK) and wait(SRV)
        subprocess.run([sys.executable, "live.py", "start", "文字输入", "抢占"],
                       env=env, cwd=str(ROOT), capture_output=True)
        post("/__phase", {"phase": "live"})
        await asyncio.sleep(0.8)
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(f"http://127.0.0.1:{SRV}/ws?role=stage") as ws:
                await asyncio.sleep(0.8)
                await ws.send_str(json.dumps({
                    "type": "user_text", "text": "空闲时文字输入，请回答。"}))
                text, audio, done, _ = await collect(ws, 6)
                (ok if text else bad)("空闲文字进主会话", text[:30])
                (ok if audio > 0 else bad)("文字轮有音频", str(audio))
                (ok if done else bad)("文字轮有 ai_done")

                # 文字轮结束后必须切回 audio，语音还能正常进主会话。
                await asyncio.sleep(0.3)
                hot = (np.sin(np.arange(640) * 0.35) * 12000).astype(np.int16).tobytes()
                quiet = bytes(1280)
                for _ in range(35):
                    await ws.send_bytes(hot)
                    await asyncio.sleep(0.02)
                for _ in range(70):
                    await ws.send_bytes(quiet)
                    await asyncio.sleep(0.02)
                vtext, vaudio, vdone, _ = await collect(ws, 6)
                (ok if vtext else bad)("文字轮后语音恢复", vtext[:30])
                (ok if vaudio > 0 else bad)("文字轮后语音有音频", str(vaudio))

                # 文字轮进行中再打字：应先抢占，再完成第二轮。
                await ws.send_str(json.dumps({
                    "type": "user_text", "text": "第一句：先说着。"}))
                await asyncio.sleep(0.35)
                await ws.send_str(json.dumps({
                    "type": "user_text", "text": "第二句：打断，改说这个。"}))
                text2, audio2, done2, cuts2 = await collect(ws, 7)
                (ok if done2 else bad)("抢占后第二轮完成", str(done2))
                (ok if "文字抢占" in open("/tmp/text_barge_srv.log", errors="replace").read()
                 else bad)("日志有文字抢占")

                # 引擎中途死掉（service_error/断线）也必须把回合归位，
                # 否则 busy=True 会永久闭麦，观测台表现为“上行 0 帧/秒”。
                mock.terminate()
                await asyncio.sleep(2.2)
                h = json.loads(urllib.request.urlopen(
                    f"http://127.0.0.1:{SRV}/__health", timeout=3).read())
                u = h.get("uplink") or {}
                (ok if u.get("turn_state") == "listening" else bad)(
                    "引擎断开后回合归位", str(u.get("turn_state")))
                (ok if not u.get("busy") else bad)("引擎断开后 busy=False")
    finally:
        for p in (srv, mock):
            p.terminate()
        await asyncio.sleep(0.4)
        shutil.rmtree(sandbox, ignore_errors=True)

    print("-" * 52)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
