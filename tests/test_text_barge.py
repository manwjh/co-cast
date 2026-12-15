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


def check_playback_gate():
    """打断闸门：cancel 之后服务端开的新轮必须恢复播放。

    回归：``response.canceled`` 曾把 ``sess.cut`` 置 True，而 barge-in 的新轮
    是服务端在同一个决策里直接开的 —— 不经过 ``finish_text`` / ``_start_text``
    （那两处才会复位 cut）。于是新轮的每个 AudioChunk 都被 rtc_loop 当成
    「上一轮还没放完的尾音」丢掉，页面只剩 llm.delta 的文字，没有声音。
    """
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from app.turn.session import Session

    s = Session()
    s.cut = True                      # 客户端刚请求打断 / 服务端回 canceled
    s.begin_turn()                    # 服务端开新轮
    (ok if not s.cut else bad)("打断后新轮恢复播放", "cut=%s" % s.cut)
    s.end_turn()
    s.begin_turn()
    (ok if not s.cut else bad)("正常轮结束再开轮不受影响", "cut=%s" % s.cut)


async def check_safe_lock_timeout():
    """锁超时不能静默进入临界区并发使用引擎。"""
    from unittest.mock import patch
    from app.turn.core import _SafeLock
    lock = asyncio.Lock()
    await lock.acquire()
    real_wait_for = asyncio.wait_for

    async def short_wait(aw, timeout, *a, **k):
        return await real_wait_for(aw, 0.01, *a, **k)

    entered = False
    timed_out = False
    try:
        with patch("app.turn.core.asyncio.wait_for", short_wait):
            try:
                async with _SafeLock(lock, "回归锁"):
                    entered = True
            except asyncio.TimeoutError:
                timed_out = True
    finally:
        lock.release()
    (ok if not entered and timed_out else bad)(
        "_SafeLock 超时不会进入临界区",
        "entered=%s timed_out=%s" % (entered, timed_out))


def check_stale_terminal_filter():
    """旧轮终态事件必须按 turn_id 过滤。"""
    from app.turn.rtc import _terminal_event_is_stale
    ok("旧轮 canceled 不属于当前轮",
       _terminal_event_is_stale("old", "new", set()))
    ok("废弃轮的 created/done 不带当前轮",
       _terminal_event_is_stale("old", "", {"old"}))
    bad_case = _terminal_event_is_stale("new", "new", set())
    (ok if not bad_case else bad)("当前轮终态不被误过滤")
    (ok if not _terminal_event_is_stale("", "new", set())
     else bad)("无 turn_id 的兜底事件不额外过滤")


async def main():
    check_playback_gate()
    await check_safe_lock_timeout()
    check_stale_terminal_filter()
    sandbox = tempfile.mkdtemp(prefix="text-")
    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
        "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
        "LIVE_STAGE_PORT": str(SRV),
        "VOICE_ENGINE": f"xknot://ws://127.0.0.1:{MOCK}/v1/tools/rtc",
        "VAD_BACKEND": "energy", "LIVE_ECHO": "0",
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
                # 平台：input=audio / text / both。直播常开流必须是 both，
                # 键盘和麦克风并行 —— 否则文字轮要切模式，麦克风会聋一段。
                h = json.loads(urllib.request.urlopen(
                    f"http://127.0.0.1:{SRV}/__health", timeout=3).read())
                ep = h.get("engine_protocol") or {}
                (ok if (ep.get("configure") or {}).get("input") == "both"
                 else bad)("常开流用 input=both 建", str((ep.get("configure") or {}).get("input")))
                (ok if (ep.get("applied") or {}).get("input") == "both"
                 else bad)("引擎接受了 input=both", str((ep.get("applied") or {}).get("input")))
                await ws.send_str(json.dumps({
                    "type": "user_text", "text": "空闲时文字输入，请回答。"}))
                text, audio, done, _ = await collect(ws, 6)
                (ok if text else bad)("空闲文字进主会话", text[:30])
                (ok if audio > 0 else bad)("文字轮有音频", str(audio))
                (ok if done else bad)("文字轮有 ai_done")

                # 文字轮结束后必须切回 audio，语音还能正常进主会话。
                await asyncio.sleep(0.3)
                # 模拟上一轮还在播放尾音时用户开口：新轮不能被本地播放态挡掉。
                await ws.send_str(json.dumps({
                    "type": "play", "state": "start", "ms": 3000}))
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
