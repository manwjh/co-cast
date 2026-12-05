#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回归：委托到点没查完 → 先回「还在查」；被打断 → 进程也不杀；查到照样入库。

约定：
  · 不设任何 deadline：DSH 查到为止，结果直接回传；
  · 用户打断/引擎取消 → 只是把委托从这一轮摘下来，**不杀进程**；
  · 查完写进 sessions/<id>/research.jsonl，并补进下一轮的提示。

  python3 tests/test_delegate_detach.py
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
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OK, BAD = [], []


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


def post(path, body, port):
    import urllib.request
    r = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (port, path), method="POST",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except Exception as e:
        return 0, {"why": str(e)[:50]}


async def speak(ws):
    import numpy as np
    hot = (np.sin(np.arange(640) * 0.35) * 12000).astype(np.int16).tobytes()
    quiet = np.zeros(640, dtype=np.int16).tobytes()
    await asyncio.sleep(0.8)
    for _ in range(60):
        await ws.send_bytes(hot)
        await asyncio.sleep(0.02)
    for _ in range(80):
        await ws.send_bytes(quiet)
        await asyncio.sleep(0.02)


async def run_case(name, mock_port, srv_port, interrupt):
    import aiohttp

    print("== " + name)
    mock_env = dict(os.environ)
    mock_env["MOCK_ASSIST"] = "1"
    if interrupt:
        # 语义 barge-in：reply 启动 1s 后引擎主动打断，
        # 不再由客户端发 interrupt 命令 —— 打断决策已收敛到云端。
        mock_env["MOCK_AUTO_CANCEL_MS"] = "1000"
    mock = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(mock_port)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=str(ROOT), env=mock_env)
    if not wait_port(mock_port):
        bad("%s：模拟引擎起来了" % name)
        mock.terminate()
        return
    ok("%s：模拟引擎起来了（assist）" % name, ":%d" % mock_port)

    sandbox = tempfile.mkdtemp(prefix="detach-")
    # 假 DSH：5 秒后才返回；窗口内的这一轮等不到它。
    dsh_dir = Path(sandbox) / "dsh"
    (dsh_dir / "lib").mkdir(parents=True, exist_ok=True)
    (dsh_dir / "lib" / "bin.js").write_text(
        "import time\n"
        "time.sleep(5)\n"
        "print('{\"final_response\": \"替身补查结果：深圳未来三天晴\"}')\n",
        "utf-8")

    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
        "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
        "LIVE_STAGE_PORT": str(srv_port),
        "VOICE_ENGINE": "xknot://ws://127.0.0.1:%d/v1/tools/rtc" % mock_port,
        "LIVE_ECHO": "0",
        "VAD_BACKEND": "energy",
        "LIVE_KEEPALIVE": "1",     # 1s 顶一帧静音，验证长委托不被 60s 踢线
        "DSH_NODE_EXECUTABLE": sys.executable,
        "DSH_INSTALL_DIR": str(dsh_dir),
    })
    logf = open(os.path.join(sandbox, "srv.out"), "w")
    srv = subprocess.Popen([sys.executable, "server.py"], env=env,
                           stdout=logf, stderr=subprocess.STDOUT, cwd=str(ROOT))
    try:
        if not wait_port(srv_port):
            bad("%s：语音服务起来了" % name)
            return
        ok("%s：语音服务起来了" % name, ":%d" % srv_port)

        subprocess.run([sys.executable, "live.py", "start", "补查回归", name],
                       env=env, capture_output=True, cwd=str(ROOT))
        st, d = post("/__phase", {"phase": "live"}, srv_port)
        if st == 200 and d.get("ok"):
            ok("%s：切到 live" % name)
        else:
            bad("%s：切到 live" % name, str(d)[:60])

        text, done = [], asyncio.Event()
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(
                    "http://127.0.0.1:%d/ws?role=stage" % srv_port) as ws:
                async def drain():
                    async for msg in ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            continue
                        m = json.loads(msg.data)
                        if m.get("type") == "ai_text":
                            text.append(m.get("text") or "")
                        elif m.get("type") == "ai_done":
                            done.set()

                task = asyncio.create_task(drain())
                await speak(ws)
                try:
                    await asyncio.wait_for(done.wait(), 20)
                except asyncio.TimeoutError:
                    pass
                task.cancel()

        if not interrupt:
            joined = "".join(text)
            if "替身补查结果" in joined:
                ok("%s：慢委托也照常回传了" % name)
            else:
                bad("%s：慢委托也照常回传了" % name, repr(joined[-80:]))

        # 等后台那 5 秒的 DSH 跑完，结果应该已经落盘。
        cur = json.loads((Path(sandbox) / "sessions" / ".current.json")
                         .read_text("utf-8"))
        rp = Path(sandbox) / "sessions" / cur["id"] / "research.jsonl"
        got = ""
        for _ in range(40):
            if rp.exists() and "替身补查结果" in rp.read_text("utf-8",
                                                             errors="replace"):
                got = rp.read_text("utf-8", errors="replace")
                break
            await asyncio.sleep(0.5)
        if got:
            ok("%s：补查结果落盘 research.jsonl" % name)
        else:
            bad("%s：补查结果落盘 research.jsonl" % name,
                "没有写进 %s" % rp)

        log = Path(sandbox) / "agentic-rtc.log"
        txt = log.read_text("utf-8", errors="replace") if log.exists() else ""
        if interrupt:
            # 打断后结果属于「晚到」：入库 + 补提示，不进被打断的那一轮。
            if "委托结果已存" in txt or "委托补查完成" in txt:
                ok("%s：日志记了结果入库" % name)
            else:
                bad("%s：日志记了结果入库" % name, "没有入库日志")
            _m = re.search(r"委托结果已存[^\n]*", txt)
            if _m and "深圳未来三天晴" in _m.group(0):
                ok("%s：入库日志带回了正文" % name)
            elif _m:
                bad("%s：入库日志带回了正文" % name,
                    "只有耗时没有内容：%s" % _m.group(0)[:60])
            if "本场资料已补进提示" in txt:
                ok("%s：补查结果进了下一轮提示" % name)
            else:
                bad("%s：补查结果进了下一轮提示" % name, "没有 patch 日志")
        else:
            # 没打断：结果直接回传给这一轮，提示不重复补。
            _m = re.search(r"委托结果：[^\n]*", txt)
            if _m:
                ok("%s：结果回传给了引擎" % name)
                if "深圳未来三天晴" in _m.group(0):
                    ok("%s：委托结果日志带回了正文" % name)
                else:
                    bad("%s：委托结果日志带回了正文" % name,
                        "只有耗时没有内容：%s" % _m.group(0)[:60])
            else:
                bad("%s：结果回传给了引擎" % name, "没有「委托结果」日志")
            if "静音保活" in txt:
                ok("%s：委托等待期顶住了会话" % name)
            else:
                bad("%s：委托等待期顶住了会话" % name, "没有「静音保活」日志")
        if "被取消，进程已杀" not in txt:
            ok("%s：没有杀掉 DSH 进程" % name)
        else:
            bad("%s：没有杀掉 DSH 进程" % name, "仍出现「被取消，进程已杀」")
        if interrupt and "委托转后台" not in txt:
            bad("%s：打断时转后台" % name, "没有「委托转后台」")
        elif interrupt:
            ok("%s：打断时转后台" % name)
    finally:
        for p in (srv, mock):
            p.terminate()
        time.sleep(0.4)
        shutil.rmtree(sandbox, ignore_errors=True)


async def main():
    await run_case("慢委托", 8839, 8838, False)
    await run_case("中途打断", 8849, 8848, True)

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
