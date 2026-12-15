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
import urllib.error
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

    mock_env = dict(os.environ)
    mock_env["MOCK_ASSIST"] = "1"      # 每轮先发 assist.request，验证委托分支
    mock = subprocess.Popen([sys.executable, "-m", "agentic_rtc.mock_server", str(MOCK_PORT)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            cwd=str(ROOT), env=mock_env)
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
                "LIVE_ECHO": "0", "VAD_BACKEND": "energy"})

    # 假 DSH：一行 JSON，立刻返回。验证 assist 的结果能回到引擎，
    # 不走真模型、不花钱。
    dsh_dir = Path(sandbox) / "dsh"
    (dsh_dir / "lib").mkdir(parents=True, exist_ok=True)
    (dsh_dir / "lib" / "bin.js").write_text(
        "print('{\"final_response\": \"替身委托结果\"}')", "utf-8")
    env["DSH_NODE_EXECUTABLE"] = sys.executable
    env["DSH_INSTALL_DIR"] = str(dsh_dir)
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
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode() or "{}")
            except Exception:
                return e.code, {}
        except Exception as e:
            return 0, {"why": str(e)[:50]}

    st, d = post("/__restart", {})
    (ok if st == 400 and not d.get("ok") else bad)(
        "没有当前场次时 /__restart 拒绝", "%s %s" % (st, str(d)[:60]))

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

                # 1.2 秒"说话"（正弦波，能量够 VAD 判成语音）+ 1.6 秒静音（判端点）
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
                joined = "".join(text)
                ok("委托结果回到了引擎") if "替身委托结果" in joined \
                    else bad("委托结果回到了引擎", repr(joined[:60]))

                with urllib.request.urlopen(
                        "http://127.0.0.1:%d/__health" % SRV_PORT, timeout=5) as r:
                    health = json.loads(r.read().decode() or "{}")
                d = health.get("director")
                (ok if isinstance(d, dict) and d.get("calls") else bad)(
                    "health 暴露导演账本", repr(d)[:70])
                sid_before = ((health.get("engine_protocol") or {})
                              .get("session_request_id"))

            # 刷新页面：断开再用同一页连回来，**不能**换一条云端会话。
            # stream_ready() 必须认得 ws.state（websockets 13 起没有 .closed）；
            # 否则每刷一次就新拨一条，旧的那条谁也不关 —— 面板上一串
            # 「listening」僵尸会话。
            await asyncio.sleep(0.8)
            async with s.ws_connect("http://127.0.0.1:%d/ws?role=stage" % SRV_PORT) as ws2:
                async def drain2():
                    try:
                        async for _ in ws2:
                            pass
                    except Exception:
                        pass
                t2 = asyncio.create_task(drain2())
                await asyncio.sleep(1.5)
                with urllib.request.urlopen(
                        "http://127.0.0.1:%d/__health" % SRV_PORT, timeout=5) as r:
                    health2 = json.loads(r.read().decode() or "{}")
                sid_after = ((health2.get("engine_protocol") or {})
                             .get("session_request_id"))
                t2.cancel()

                # 直播中重开：换场次、日志清空、新流重建。
                # 必须**有页面连着**才重开：没人连就没有常开流可重建。
                st2, d2 = post("/__restart", {})
                (ok if st2 == 200 and d2.get("ok") else bad)(
                    "直播中重开", str(d2)[:80])
                await asyncio.sleep(3)
                with urllib.request.urlopen(
                        "http://127.0.0.1:%d/__health" % SRV_PORT, timeout=5) as r:
                    h2 = json.loads(r.read().decode() or "{}")
            (ok if sid_before and sid_before == sid_after else bad)(
                "刷新页面复用同一条引擎会话",
                "%s → %s" % (sid_before, sid_after))
            (ok if h2.get("stream") and h2.get("phase") == "live" else bad)(
                "重开后新流已建立", str({k: h2.get(k) for k in ("stream", "phase")}))
            txt = (Path(sandbox) / "agentic-rtc.log").read_text("utf-8", errors="replace")
            (ok if "=== 新场次" in txt and "上行前处理" not in txt else bad)(
                "重开清空了日志", "剩余 %d 行" % len(txt.splitlines()))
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
