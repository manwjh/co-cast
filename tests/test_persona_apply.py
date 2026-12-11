#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人设卡绑定的端到端行为：选了谁，音色/形象就跟着谁。

  python3 tests/test_persona_apply.py

沙盒只隔离 state / sessions，人设文件仍是仓库里的真文件 ——
测试用一张临时卡（probebinding），跑完删掉，包括绑定表里的那条。
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8899
OK, BAD = [], []
PROBE = "probebinding"


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


def wait_port(port, timeout=15):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), 0.3):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def req(path, body=None, timeout=10):
    url = "http://127.0.0.1:%d%s" % (PORT, path)
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(
        url, method="POST" if body is not None else "GET", data=data,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def st():
    return req("/__state?since=0")[1].get("state") or {}


def card(pid=PROBE):
    return next((x for x in req("/__personas")[1].get("personas") or []
                 if x["id"] == pid), {})


def main():
    sandbox = tempfile.mkdtemp(prefix="persona-apply-")
    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
        "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
        "LIVE_STAGE_PORT": str(PORT),
        "VOICE_ENGINE": "xknot://wss://example.invalid/rtc?token=x",
        "VAD_BACKEND": "energy",
        "PYTHONPYCACHEPREFIX": "/tmp/live-pyc",
    })
    logf = open(os.path.join(sandbox, "srv.out"), "w")
    srv = subprocess.Popen([sys.executable, "server.py"], env=env,
                           stdout=logf, stderr=subprocess.STDOUT, cwd=str(ROOT))
    try:
        if not wait_port(PORT):
            bad("沙盒服务起来了")
            return 1
        ok("沙盒服务起来了", ":%d" % PORT)

        # 上一轮如果中途挂了，先把残留的探针卡清掉
        req("/__personas/delete", {"id": PROBE})

        # 1 存一张带音色/语速/形象的卡
        st_, d = req("/__personas", {
            "id": PROBE,
            "content": "# 探针 · 测试\n\n- 建议 voice_id：nova\n\n> 我是探针。\n",
            "voice": "echo",
            "rate": 1.2,
            "avatar": {"body": "tall", "skin": "tan", "outfit": "formal"},
        })
        (ok if st_ == 200 and d.get("ok") else bad)("存人设卡（含绑定）", str(d)[:60])

        p = card()
        (ok if p.get("voice") == "echo" and abs(float(p.get("rate") or 0) - 1.2) < 0.001
         and p.get("avatar", {}).get("outfit") == "formal"
         else bad)("列表带出绑定字段", json.dumps(p.get("avatar"), ensure_ascii=False))
        (ok if p.get("voice_hint") == "nova" else bad)(
            "正文建议音色单独放 voice_hint", repr(p.get("voice_hint")))

        # 2 用这张卡开新场：音色/语速/形象整张落进本场
        st_, d = req("/__newshow", {"title": "绑定验证", "subtitle": "看音色和形象",
                                    "persona": PROBE})
        (ok if st_ == 200 and d.get("ok") else bad)("用探针卡开新场", str(d)[:60])
        s = st()
        (ok if s.get("voice") == "echo" else bad)("本场音色跟着卡", repr(s.get("voice")))
        (ok if abs(float(s.get("rate") or 0) - 1.2) < 0.001 else bad)(
            "本场语速跟着卡", repr(s.get("rate")))
        av = s.get("avatar") or {}
        (ok if av == {"model": "default", "body": "tall", "skin": "tan",
                      "outfit": "formal"} else bad)(
            "本场形象跟着卡", json.dumps(av, ensure_ascii=False))

        # 3 准备阶段换回默认「半拍」：绑定的东西一起退回去，不许残留
        st_, d = req("/__identity", {"title": "绑定验证", "subtitle": "换回默认",
                                     "persona": ""})
        (ok if st_ == 200 and d.get("ok") else bad)("换回默认人设", str(d)[:60])
        s = st()
        (ok if s.get("voice") == "" else bad)("旧音色不残留", repr(s.get("voice")))
        (ok if abs(float(s.get("rate") or 0) - 1.0) < 0.001 else bad)(
            "语速回默认", repr(s.get("rate")))
        (ok if (s.get("avatar") or {}).get("body") == "standard" else bad)(
            "形象回默认", json.dumps(s.get("avatar"), ensure_ascii=False))

        # 4 坏形象被拒，且不改原值
        before = st().get("avatar")
        st_, d = req("/__stage", {"avatar": {"body": "bad id!"}})
        (ok if st_ == 400 else bad)("坏形象参数被拒", str(st_))
        (ok if st().get("avatar") == before else bad)("被拒后形象不动")

        # 5 只改正文：旧绑定保留
        st_, d = req("/__personas", {"id": PROBE,
                                     "content": "# 探针 · 测试\n\n> 我是探针。\n"})
        (ok if st_ == 200 else bad)("只改正文", str(d)[:60])
        (ok if card().get("voice") == "echo" else bad)("旧绑定没被正文保存冲掉")

        # 6 删卡：绑定一起清
        st_, d = req("/__personas/delete", {"id": PROBE})
        (ok if st_ == 200 and d.get("ok") else bad)("删掉探针卡", str(d)[:60])
        (ok if not card() else bad)("确认探针卡已从列表消失")
    finally:
        try:
            req("/__personas/delete", {"id": PROBE})
        except Exception:
            pass
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except subprocess.TimeoutExpired:
            srv.kill()
        logf.close()

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 1 if BAD else 0


if __name__ == "__main__":
    sys.exit(main())
