#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
短时压测：跑 N 轮完整回合，看系统稳不稳。

  python3 soak.py            # 默认 20 轮
  python3 soak.py 40

用模拟引擎、独立沙盒 —— 不碰正在直播的那场。
量三件事：成功率、回合延迟、错误。
"""
import asyncio, json, os, socket, subprocess, sys, tempfile, time
import numpy as np
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MOCK, SRV = 8793, 8792


def wait_port(port, timeout=15):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.3):
                return True
        except OSError:
            time.sleep(0.2)
    return False


async def main(n, chaos=0):
    import aiohttp
    sandbox = tempfile.mkdtemp(prefix="soak-")

    def start_mock():
        p = subprocess.Popen(
            [sys.executable, "-m", "agentic_rtc.mock_server", str(MOCK)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(ROOT))
        wait_port(MOCK)
        return p

    mock = start_mock()
    env = dict(os.environ)
    env.update({"LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
                "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
                "LIVE_STAGE_PORT": str(SRV), "VAD_BACKEND": "energy",
                "VOICE_ENGINE": "xknot://ws://127.0.0.1:%d/v1/tools/rtc" % MOCK,
                "LIVE_ECHO": "0"})
    log = open("/tmp/soak_srv.log", "w")
    srv = subprocess.Popen([sys.executable, "server.py"], env=env,
                           stdout=log, stderr=subprocess.STDOUT, cwd=str(ROOT))
    wait_port(SRV)
    # 服务起来之后再开播：live.py start 要把身份写进正在运行的服务。
    subprocess.run([sys.executable, "live.py", "start", "压测", "稳定性"], env=env,
                   capture_output=True, cwd=str(ROOT))

    import urllib.request
    def post(p, b):
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (SRV, p), method="POST",
                                   data=json.dumps(b).encode(),
                                   headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(r, timeout=20) as resp:
            return json.loads(resp.read() or b"{}")
    post("/__phase", {"phase": "live"})
    await asyncio.sleep(0.6)

    ok = 0
    lat = []
    rss = []
    fails_after_chaos = []      # 每次重启引擎后，隔几个回合才恢复
    conv_fail = -1              # -1 = 当前不在「重启后恢复」区间

    def _rss_mb():
        try:
            with urllib.request.urlopen(
                    "http://127.0.0.1:%d/__health" % SRV, timeout=2) as r:
                return float(json.loads(r.read() or b"{}").get("mem_mb") or 0)
        except Exception:
            return 0.0

    rss.append(_rss_mb())
    try:
        async with aiohttp.ClientSession() as s:
            for i in range(n):
                if chaos and i and i % chaos == 0:
                    # 混沌：引擎整个重启，验证 supervisor 的重连与退避。
                    mock.terminate()
                    try:
                        mock.wait(timeout=5)
                    except Exception:
                        mock.kill()
                    time.sleep(0.4)
                    mock = start_mock()
                    conv_fail = 0
                # 只有舞台页（?role=stage）能接管 leader；脚本连接默认不抢，
                # 不带这个参数会一直「非舞台连接」，音频根本进不了回合。
                url = "http://127.0.0.1:%d/ws?role=stage&cid=soak-%d" % (SRV, i)
                async with s.ws_connect(url) as ws:
                    got = {"t": None, "text": 0}
                    async def drain():
                        async for msg in ws:
                            if msg.type == aiohttp.WSMsgType.BINARY and got["t"] is None:
                                got["t"] = time.perf_counter()
                            elif msg.type == aiohttp.WSMsgType.TEXT:
                                d = json.loads(msg.data)
                                if d.get("type") == "ai_text":
                                    got["text"] += 1
                    t = asyncio.create_task(drain())
                    await asyncio.sleep(0.6)
                    hot = (np.sin(np.arange(640) * 0.35) * 12000).astype(np.int16).tobytes()
                    quiet = np.zeros(640, dtype=np.int16).tobytes()
                    for _ in range(40):
                        await ws.send_bytes(hot); await asyncio.sleep(0.02)
                    t0 = time.perf_counter()
                    for _ in range(90):
                        await ws.send_bytes(quiet); await asyncio.sleep(0.02)
                    for _ in range(150):
                        if got["t"] is not None:
                            break
                        await asyncio.sleep(0.02)
                    t.cancel()
                    if got["t"] is not None and got["text"]:
                        ok += 1
                        lat.append((got["t"] - t0) * 1000)
                        if chaos and conv_fail >= 0:
                            fails_after_chaos.append(conv_fail)
                            conv_fail = -1
                    elif chaos and conv_fail >= 0:
                        conv_fail += 1
                rss.append(_rss_mb())
                await asyncio.sleep(0.3)
    finally:
        srv.terminate(); mock.terminate()
        await asyncio.sleep(0.4)

    lat.sort()
    print("  回合：%d 次，成功 %d 次（%.0f%%）" % (n, ok, 100.0 * ok / max(1, n)))
    if lat:
        print("  延迟：中位 %.0f ms  p90 %.0f ms  最快 %.0f  最慢 %.0f" % (
            lat[len(lat)//2], lat[int(len(lat)*0.9)], lat[0], lat[-1]))
    if chaos:
        real = [x for x in fails_after_chaos if x >= 0]
        print("  混沌：每 %d 回合重启引擎；断后恢复 %d 次，最多丢 %d 回合" % (
            chaos, len(real), max(real) if real else 0))
    if rss and rss[0]:
        rss_sorted = sorted(rss)
        print("  内存：起 %.0fMB  中位 %.0fMB  峰值 %.0fMB  末 %.0fMB" % (
            rss[0], rss_sorted[len(rss_sorted) // 2], max(rss), rss[-1]))
    errs = [l for l in open("/tmp/soak_srv.log", errors="replace").read().splitlines()
            if "失败" in l or "Traceback" in l or "Error" in l]
    print("  错误：%d 条" % len(errs))
    for e in errs[:3]:
        print("    ", e[:100])


if __name__ == "__main__":
    args = sys.argv[1:]
    n = int(args[0]) if args and args[0].isdigit() else 20
    chaos = 0
    if "--chaos" in args:
        chaos = int(args[args.index("--chaos") + 1])
    asyncio.run(main(n, chaos))
