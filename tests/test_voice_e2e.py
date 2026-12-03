#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
端到端语音测试：**自己起一套**（模拟引擎 + 语音服务），不碰正在直播的那套。

  python3 test_voice_e2e.py

测的是那条最脆、也最没被自动验证过的链路：
    麦克风帧 → 常开流 → 端点 → 扣扳机 → 她的文字/音频 → 落记录

用模拟引擎而不是云端：要可重复、不花钱、不占那唯一的会话。
"""
import asyncio, json, os, shutil, socket, subprocess, sys, tempfile, time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MOCK_PORT = 8799
SRV_PORT = 8798
OK, BAD = [], []


def ok(m, e=""): OK.append(m); print("  ✓ " + m + (("  " + e) if e else ""))
def bad(m, e=""): BAD.append(m); print("  ✗ " + m + (("  " + e) if e else ""))


def wait_port(port, timeout=12):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.3):
                return True
        except OSError:
            time.sleep(0.2)
    return False


async def main():
    import aiohttp

    mock = subprocess.Popen([sys.executable, "-m", "voice.mock_server", str(MOCK_PORT)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            cwd=str(ROOT))
    if not wait_port(MOCK_PORT):
        bad("模拟引擎起来了")
        mock.terminate()
        return 1
    ok("模拟引擎起来了", ":%d" % MOCK_PORT)

    # 独立的沙盒：状态、场次都指到临时目录 ——
    # 否则一测就把正在直播的那场改成 live / 往真实记录里写脏数据。
    sandbox = tempfile.mkdtemp(prefix="e2e-")
    env = dict(os.environ)
    env.update({"LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
                "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
                "LIVE_STAGE_PORT": str(SRV_PORT),
                "VOICE_ENGINE": "xknot://ws://127.0.0.1:%d/v1/tools/rtc" % MOCK_PORT,
                "LIVE_ECHO": "0", "VAD_BACKEND": "energy",
                "LIVE_HANDOFF": "0"})
    logf = open("/tmp/e2e_srv.log", "w")
    srv = subprocess.Popen([sys.executable, "server.py"], env=env,
                           stdout=logf, stderr=subprocess.STDOUT, cwd=str(ROOT))
    if not wait_port(SRV_PORT):
        bad("语音服务起来了")
        for p in (mock, srv):
            p.terminate()
        return 1
    ok("语音服务起来了", ":%d" % SRV_PORT)

    # 准备阶段不开流（设计如此），所以先切到 live
    def post(path, body, port=SRV_PORT):
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                   method="POST", data=json.dumps(body).encode(),
                                   headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode() or "{}")
        except Exception as e:
            return 0, {"why": str(e)[:50]}

    subprocess.run([sys.executable, "live.py", "start", "端到端自测", "验证语音链路"],
                   env=env, capture_output=True, cwd=str(ROOT))
    st, d = post("/__phase", {"phase": "live"})
    (ok if st == 200 and d.get("ok") else bad)("切到 live", str(d)[:60])

    try:
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect("http://127.0.0.1:%d/ws?role=stage" % SRV_PORT) as ws:
                text, audio, done = [], [0], asyncio.Event()

                async def drain():
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.BINARY:
                            audio[0] += len(msg.data)
                        elif msg.type == aiohttp.WSMsgType.TEXT:
                            d = json.loads(msg.data)
                            t = d.get("type")
                            if t == "ai_text":
                                text.append(d.get("text") or "")
                            elif t == "ai_done":
                                done.set()

                task = asyncio.create_task(drain())
                await asyncio.sleep(1.0)

                # 1.2 秒"说话"（正弦波，能量够 VAD 判成语音）+ 1.2 秒静音（判端点）
                import numpy as np
                hot = (np.sin(np.arange(640) * 0.35) * 12000).astype(np.int16).tobytes()
                quiet = np.zeros(640, dtype=np.int16).tobytes()
                for _ in range(60):
                    await ws.send_bytes(hot)
                    await asyncio.sleep(0.02)
                for _ in range(80):
                    await ws.send_bytes(quiet)
                    await asyncio.sleep(0.02)

                try:
                    await asyncio.wait_for(done.wait(), 25)
                except asyncio.TimeoutError:
                    pass
                task.cancel()

                ok("收到了她的文字", repr("".join(text)[:40]) if text else "（空）") \
                    if text else bad("收到了她的文字")
                (ok if audio[0] > 0 else bad)("收到了她的音频", "%d 字节" % audio[0])
                # 这次线上问题（09:30）的回归：本地 VAD 已经扣过扳机后，
                # finish_text 不能再扣一次；回答期间也不能再把上行发出去被服务端丢。
                try:
                    logtxt = Path("/tmp/e2e_srv.log").read_text("utf-8", errors="replace")
                except Exception:
                    logtxt = ""
                (ok if "已扣过扳机" in logtxt else bad)("finish_text 不再重复 trigger")
                (ok if "引擎忽略了输入" not in logtxt else bad)("没有 input.ignored")
                (ok if "回答期间丢弃" not in logtxt else bad)("回答期间没有服务端丢弃")
    finally:
        for p in (srv, mock):
            p.terminate()
        time.sleep(0.5)
        shutil.rmtree(sandbox, ignore_errors=True)

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
