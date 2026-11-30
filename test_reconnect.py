#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
引擎断线恢复：模拟引擎中途挂掉，验证语音服务能重连并继续接下一轮。

  python3 test_reconnect.py

这是"系统稳定"里最该被自动验证、却一直没验的一段：
引擎掉线 → supervisor 退避重连 → 会话重建 → 下一轮照常。

用模拟引擎 + 独立沙盒，不碰正在直播的那场。
"""
import asyncio, json, os, shutil, socket, subprocess, sys, tempfile, time
import urllib.request
import numpy as np

MOCK_PORT, SRV_PORT = 8795, 8794
OK, BAD = [], []


def ok(m, e=""): OK.append(m); print("  ✓ " + m + (("  " + e) if e else ""))
def bad(m, e=""): BAD.append(m); print("  ✗ " + m + (("  " + e) if e else ""))


def wait_port(port, timeout=15):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.3):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def start_mock():
    return subprocess.Popen([sys.executable, "-m", "voice.mock_server", str(MOCK_PORT)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def health(port):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/__health" % port, timeout=3) as r:
            return json.loads(r.read())
    except Exception:
        return {}


def post(port, path, body):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method="POST",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read() or b"{}")


async def run_turn(ws, hot, quiet):
    """推一段语音+静音，等一次 ai_done。返回是否收到了回答。"""
    import aiohttp as _aiohttp
    got = {"audio": 0, "text": 0}

    async def drain():
        async for msg in ws:
            if msg.type == _aiohttp.WSMsgType.BINARY:
                got["audio"] += len(msg.data)
            elif msg.type == _aiohttp.WSMsgType.TEXT:
                d = json.loads(msg.data)
                if d.get("type") in ("ai_text", "ai_done"):
                    got["text"] += 1

    t = asyncio.create_task(drain())
    for _ in range(40):
        await ws.send_bytes(hot); await asyncio.sleep(0.02)
    for _ in range(90):
        await ws.send_bytes(quiet); await asyncio.sleep(0.02)
    for _ in range(150):
        if got["text"]:
            break
        await asyncio.sleep(0.02)
    t.cancel()
    return got["text"] > 0 and got["audio"] > 0


async def main():
    import aiohttp
    sandbox = tempfile.mkdtemp(prefix="reconnect-")
    mock = start_mock()
    if not wait_port(MOCK_PORT):
        bad("模拟引擎起来了"); mock.terminate(); return 1
    ok("模拟引擎起来了", ":%d" % MOCK_PORT)

    env = dict(os.environ)
    env.update({"LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
                "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
                "LIVE_STAGE_PORT": str(SRV_PORT), "VAD_BACKEND": "energy",
                "VOICE_ENGINE": "xknot://ws://127.0.0.1:%d/v1/tools/rtc" % MOCK_PORT,
                "LIVE_ECHO": "0", "LIVE_HANDOFF": "0"})
    subprocess.run([sys.executable, "live.py", "start", "断线自测", "恢复"], env=env,
                   capture_output=True)
    srvlog = open("/tmp/reconnect_srv.log", "w")
    srv = subprocess.Popen([sys.executable, "server.py"], env=env,
                           stdout=srvlog, stderr=subprocess.STDOUT)
    if not wait_port(SRV_PORT):
        bad("语音服务起来了"); srv.terminate(); mock.terminate(); return 1
    ok("语音服务起来了", ":%d" % SRV_PORT)
    post(SRV_PORT, "/__phase", {"phase": "live"})
    await asyncio.sleep(0.6)

    hot = (np.sin(np.arange(640) * 0.35) * 12000).astype(np.int16).tobytes()
    quiet = np.zeros(640, dtype=np.int16).tobytes()

    try:
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect("http://127.0.0.1:%d/ws?role=stage" % SRV_PORT) as ws:
                await asyncio.sleep(1.0)          # 让常开流开起来
                r1 = await run_turn(ws, hot, quiet)
                (ok if r1 else bad)("断线前第一轮正常", "")

                # 模拟引擎挂掉
                mock.terminate(); mock.wait()
                ok("模拟引擎被杀死", "")
                await asyncio.sleep(3.0)

                # 重启同一个端口的引擎
                mock = start_mock()
                if not wait_port(MOCK_PORT):
                    bad("引擎重启"); srv.terminate(); return 1
                ok("引擎在同一端口重启", "")

                # 等服务端退避重连真正成功：stream_age 变回很小的值
                # （reconnects 只说明"试过"，stream_age 才说明"流开了多久"）
                reconnected = False
                h = {}
                for _ in range(60):
                    h = health(SRV_PORT)
                    if h.get("stream_age") is not None and h["stream_age"] < 2.0:
                        reconnected = True
                        break
                    await asyncio.sleep(0.25)
                (ok if reconnected else bad)("服务端检测到断线并重连",
                    "reconnects=%s stream_age=%s" % (h.get("reconnects"), h.get("stream_age")))

                await asyncio.sleep(1.0)          # 让重建的流稳一稳
                r2 = await run_turn(ws, hot, quiet)
                (ok if r2 else bad)("重连后第二轮正常", "")
    finally:
        for p in (srv, mock):
            try:
                p.terminate()
            except Exception:
                pass
        time.sleep(0.3)
        shutil.rmtree(sandbox, ignore_errors=True)

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
