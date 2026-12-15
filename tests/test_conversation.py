#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回归：conversation_id 会话续接（/rtc v6 §9.7）。

长直播里断线/刷新/NAT 超时是常态。服务端按 conversation_id 把 config/history
接上，客户端不必在 prompt 里补「最近几轮」：

  · 客户端每场直播生成一个稳定的 conversation_id（UUID，存场次 meta）；
  · 握手里带上去，服务端回 resumed/history_turns；
  · 客户端看到 resumed=true 就不再往 prompt 里补对话（避免重复）。

这里先在沙盒场次的 audio.jsonl 里放两条最近对白，再让 mock 在 configure
1.5s 后主动断链，验证第二次连上去：
  · conversation_id 与第一次相同（且等于场次 meta 里的那个）；
  · mock 回 resumed=true、history_turns=2；
  · 首次非 resumed 连接会把最近几轮补进 prompt；
  · resumed 后不再补 prompt（既不写补对话日志，也不发补对话 patch）。

  python3 tests/test_conversation.py
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.e2e.support import free_port, wait_port  # noqa: E402

MOCK_PORT = SRV_PORT = 0
RECENT_MARK = "最近几轮（重连补回）"
OK, BAD = [], []


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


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


def stop_proc(proc):
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def config_of(sid):
    try:
        sessions = get_json(
            "http://127.0.0.1:%d/__config" % MOCK_PORT).get("sessions") or {}
    except Exception:
        return {}
    return sessions.get(sid) or {}


async def wait_config(sid, pred, timeout=5.0):
    t0 = time.monotonic()
    cfg = config_of(sid)
    while time.monotonic() - t0 < timeout:
        if pred(cfg):
            return cfg
        await asyncio.sleep(0.2)
        cfg = config_of(sid)
    return cfg


def srv_log(sandbox):
    p = Path(sandbox) / "agentic-rtc.log"
    return p.read_text("utf-8", errors="replace") if p.exists() else ""


async def main():
    global MOCK_PORT, SRV_PORT
    import aiohttp

    MOCK_PORT, SRV_PORT = free_port(), free_port()
    while MOCK_PORT == SRV_PORT:
        SRV_PORT = free_port()

    mock_env = dict(os.environ)
    mock_env["MOCK_DROP_AFTER_MS"] = "1500"     # configure 后断一次链
    mock = subprocess.Popen(
        [sys.executable, "-m", "agentic_rtc.mock_server", str(MOCK_PORT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=str(ROOT), env=mock_env)
    if not wait_port(MOCK_PORT, proc=mock):
        bad("模拟引擎起来了")
        stop_proc(mock)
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
    })
    logf = open(os.path.join(sandbox, "srv.out"), "w")
    srv = subprocess.Popen([sys.executable, "server.py"], env=env,
                           stdout=logf, stderr=subprocess.STDOUT, cwd=str(ROOT))
    try:
        if not wait_port(SRV_PORT, proc=srv):
            bad("语音服务起来了")
            return 1
        ok("语音服务起来了", ":%d" % SRV_PORT)

        subprocess.run([sys.executable, "live.py", "start", "续接回归", "conversation_id"],
                       env=env, capture_output=True, cwd=str(ROOT))
        st, d = post("/__phase", {"phase": "live"})
        (ok if st == 200 and d.get("ok") else bad)("切到 live", str(d)[:60])

        # 预置可补的对白：只有当实现误在 resumed 后仍补 prompt 时，
        # 第二次连接才会出现「补最近几轮」的 patch/日志。
        meta = json.loads((Path(sandbox) / "sessions" / ".current.json")
                          .read_text("utf-8"))
        audio = (Path(sandbox) / "sessions" / meta["id"] / "audio.jsonl")
        audio.write_text(
            json.dumps({"t": 0.2, "type": "user.said", "text": "刚才问了什么",
                        "who": "王哥", "known": True}, ensure_ascii=False) + "\n"
            + json.dumps({"t": 1.2, "type": "ai.said", "text": "刚才答了什么",
                          "heard": "刚才问了什么"}, ensure_ascii=False) + "\n",
            "utf-8")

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
                    (ok if meta.get("conversation_id") == a.get("conversation_id")
                     else bad)("场次 meta 存了同一个 id",
                               repr(meta.get("conversation_id")))

                    sid_a = a.get("session_id") or ""
                    sid_b = b.get("session_id") or ""
                    # 首次非 resumed 连接会补最近几轮；第二次 resumed 不应再补。
                    await wait_config(
                        sid_a,
                        lambda c: RECENT_MARK in json.dumps(c, ensure_ascii=False))
                    await wait_config(
                        sid_b, lambda c: bool(c.get("configures")))
                    t0 = time.monotonic()
                    txt, lane = "", {}
                    while time.monotonic() - t0 < 5.0:
                        txt = srv_log(sandbox)
                        try:
                            lane = ((get_json(
                                "http://127.0.0.1:%d/__health" % SRV_PORT
                            ).get("lanes") or {}).get("talk") or {})
                        except Exception:
                            lane = {}
                        if ("服务端恢复了 2 轮历史" in txt
                                and lane.get("history_turns") == 2):
                            break
                        await asyncio.sleep(0.2)
                    await asyncio.sleep(0.3)
                    c1 = config_of(sid_a)
                    c2 = config_of(sid_b)
                    txt = srv_log(sandbox)
                    first_blob = json.dumps(c1, ensure_ascii=False)
                    second_blob = json.dumps(c2, ensure_ascii=False)
                    (ok if RECENT_MARK in first_blob else bad)(
                        "首次非 resumed 连接会补最近几轮（夹具生效）",
                        "" if RECENT_MARK in first_blob else "没有补对话 patch")
                    (ok if RECENT_MARK not in second_blob else bad)(
                        "resumed 后不再给 prompt 补最近几轮",
                        "" if RECENT_MARK not in second_blob
                        else "仍收到带最近几轮的 configure/patch")
                    (ok if txt.count("服务端没有可续历史，补最近几轮") == 1 else bad)(
                        "补 prompt 只发生在首次非 resumed 连接",
                        "出现 %d 次" % txt.count("服务端没有可续历史，补最近几轮"))
                    resumed_logged = ("会话续接" in txt
                                      and "服务端恢复了 2 轮历史" in txt)
                    (ok if resumed_logged else bad)(
                        "日志确认服务端恢复了 2 轮历史（不再补对话）",
                        "" if resumed_logged else "没有对应日志")
                    (ok if lane.get("resumed") and lane.get("history_turns") == 2
                     else bad)(
                        "/__health 报 resumed=true、history_turns=2", str(lane)[:120])
    finally:
        for p in (srv, mock):
            stop_proc(p)
        logf.close()
        shutil.rmtree(sandbox, ignore_errors=True)

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
