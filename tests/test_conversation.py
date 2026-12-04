#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回归：conversation_id 会话续接（/rtc v5 §9.7）。

长直播里断线/刷新/NAT 超时是常态。以前重连只能靠 prompt 里补「最近几轮」，
现在服务端按 conversation_id 把 config/history 接上：

  · 客户端每场直播生成一个稳定的 conversation_id（UUID，存场次 meta）；
  · 握手里带上去，服务端回 resumed/history_turns；
  · 客户端看到 resumed=true 就不再往 prompt 里补对话（避免重复）。

这里让 mock 在 configure 1.5s 后主动断链，验证第二次连上去：
  · conversation_id 与第一次相同（且等于场次 meta 里的那个）；
  · mock 回 resumed=true、history_turns=2；
  · 客户端日志出现「会话续接」。

  python3 tests/test_conversation.py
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

ROOT = Path(__file__).resolve().parent.parent
MOCK_PORT = 8859
SRV_PORT = 8858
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


async def main():
    import aiohttp

    mock_env = dict(os.environ)
    mock_env["MOCK_DROP_AFTER_MS"] = "1500"     # configure 后断一次链
    mock = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(MOCK_PORT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=str(ROOT), env=mock_env)
    if not wait_port(MOCK_PORT):
        bad("模拟引擎起来了")
        mock.terminate()
        return 1
    ok("模拟引擎起来了（会主动断链）", ":%d" % MOCK_PORT)

    sandbox = tempfile.mkdtemp(prefix="conv-")
    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
        "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
        "LIVE_STAGE_PORT": str(SRV_PORT),
        "VOICE_ENGINE": "xknot://ws://127.0.0.1:%d/v1/tools/rtc" % MOCK_PORT,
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

        subprocess.run([sys.executable, "live.py", "start", "续接回归", "conversation_id"],
                       env=env, capture_output=True, cwd=str(ROOT))
        st, d = post("/__phase", {"phase": "live"})
        (ok if st == 200 and d.get("ok") else bad)("切到 live", str(d)[:60])

        # 页面连上（触发常开流），断链后 supervisor 会自己带同一 id 重连。
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect("http://127.0.0.1:%d/ws?role=stage" % SRV_PORT) as ws:
                hs = []
                for _ in range(40):
                    await asyncio.sleep(0.5)
                    try:
                        hs = get_json(
                            "http://127.0.0.1:%d/__handshakes" % MOCK_PORT
                        ).get("handshakes") or []
                    except Exception:
                        hs = []
                    if len(hs) >= 2:
                        break
                (ok if len(hs) >= 2 else bad)(
                    "断链后重连了一次", "%d 次握手" % len(hs))
                if len(hs) >= 2:
                    a, b = hs[0], hs[1]
                    (ok if a.get("conversation_id") else bad)(
                        "第一次握手带了 conversation_id",
                        repr(a.get("conversation_id")))
                    (ok if a.get("conversation_id") == b.get("conversation_id")
                     else bad)("重连用的是同一个 id",
                               "%r → %r" % (a.get("conversation_id"),
                                             b.get("conversation_id")))
                    (ok if not a.get("resumed") else bad)(
                        "第一次不是 resumed", str(a.get("resumed")))
                    (ok if b.get("resumed") else bad)(
                        "第二次 resumed=true", str(b.get("resumed")))

                    # 场次 meta 里的 id 就是客户端用的那个（重启也续得上）
                    meta = json.loads((Path(sandbox) / "sessions" / ".current.json")
                                      .read_text("utf-8"))
                    (ok if meta.get("conversation_id") == a.get("conversation_id")
                     else bad)("场次 meta 存了同一个 id",
                               repr(meta.get("conversation_id")))

        txt = (Path(sandbox) / "agentic-rtc.log").read_text("utf-8", errors="replace")
        (ok if "会话续接" in txt else bad)(
            "日志确认走了续接", "没有「会话续接」")
        (ok if "重连补上刚才的对话" not in txt else bad)(
            "续接后不再往 prompt 里补对话", "仍出现「重连补上刚才的对话」")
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
