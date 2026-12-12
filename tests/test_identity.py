#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""准备阶段就地改标题 / 副标题 / 人设（POST /__identity）。

前台（舞台页）在准备阶段能直接改这三样，不用回导演台重开一场：
  · 没有场次        → 409，提示先开一场
  · 准备阶段        → 场次 meta / show.state / 准备页三处一起变
  · 标题空 / 占位词 → 400，原值不动
  · 未知人设        → 400，原值不动
  · 直播中          → 409，不许改（台上标题和 /rtc prompt 会错位）

  python3 tests/test_identity.py
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8898
OK, BAD = [], []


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


def req(path, body=None, timeout=8):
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


def main():
    sandbox = tempfile.mkdtemp(prefix="identity-")
    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": os.path.join(sandbox, "state.json"),
        "LIVE_SESSIONS_DIR": os.path.join(sandbox, "sessions"),
        "LIVE_STAGE_PORT": str(PORT),
        "VOICE_ENGINE": "xknot://wss://example.invalid/rtc?token=x",
        "VAD_BACKEND": "energy",
    })
    logf = open(os.path.join(sandbox, "srv.out"), "w")
    srv = subprocess.Popen([sys.executable, "server.py"], env=env,
                           stdout=logf, stderr=subprocess.STDOUT, cwd=str(ROOT))
    try:
        if not wait_port(PORT):
            bad("沙盒服务起来了")
            return 1
        ok("沙盒服务起来了", ":%d" % PORT)

        # 1 没有场次：拒绝，且提示先开一场
        st, d = req("/__identity", {"title": "x", "subtitle": "y"})
        (ok if st == 409 and "还没有场次" in (d.get("why") or "") else bad)(
            "没有场次时拒绝并提示", "%s %s" % (st, d.get("why")))

        # 2 开一场，准备阶段改
        st, d = req("/__newshow", {"title": "原标题", "subtitle": "原副标题"})
        (ok if st == 200 and d.get("ok") else bad)("新开一场", str(d)[:60])
        st, d = req("/__identity", {"title": "改后的标题", "subtitle": "改后的副标题"})
        (ok if st == 200 and d.get("ok") else bad)(
            "准备阶段改标题", "%s %s" % (st, d.get("why")))

        meta = req("/__meta")[1]
        (ok if meta.get("title") == "改后的标题"
         and meta.get("subtitle") == "改后的副标题" else bad)(
            "场次 meta 同步", "%r / %r" % (meta.get("title"), meta.get("subtitle")))
        state = (req("/__state?since=0")[1].get("state") or {})
        (ok if state.get("title") == "改后的标题"
         and state.get("subtitle") == "改后的副标题" else bad)(
            "运行状态同步", "%r / %r" % (state.get("title"), state.get("subtitle")))
        prep = req("/__prep")[1]
        (ok if prep.get("title") == "改后的标题"
         and prep.get("subtitle") == "改后的副标题" else bad)(
            "准备页同步", "%r / %r" % (prep.get("title"), prep.get("subtitle")))

        # 3 人设：选一个存在的预设
        pids = [x["id"] for x in (req("/__personas")[1].get("personas") or [])]
        pid = pids[0] if pids else "banpai"
        st, d = req("/__identity", {"title": "改后的标题",
                                    "subtitle": "改后的副标题", "persona": pid})
        (ok if st == 200 and d.get("ok") else bad)("换人设", "%s %s" % (st, d.get("why")))
        meta = req("/__meta")[1]
        (ok if meta.get("persona") == pid else bad)("meta 记下人设", repr(meta.get("persona")))
        cur = req("/__personas")[1].get("current")
        (ok if cur == pid else bad)("人设接口的 current 同步", repr(cur))

        # 4 坏输入：400，原值不动
        before = req("/__meta")[1]
        st, d = req("/__identity", {"title": "", "subtitle": "随便"})
        (ok if st == 400 and "标题" in (d.get("why") or "") else bad)(
            "空标题被拒", "%s %s" % (st, d.get("why")))
        st, d = req("/__identity", {"title": "未命名", "subtitle": "随便"})
        (ok if st == 400 else bad)("占位标题被拒", "%s %s" % (st, d.get("why")))
        st, d = req("/__identity", {"title": "试一试", "subtitle": "随便",
                                    "persona": "no-such-persona"})
        (ok if st == 400 and "未知 AI 主播" in (d.get("why") or "") else bad)(
            "未知人设被拒", "%s %s" % (st, d.get("why")))
        after = req("/__meta")[1]
        (ok if after == before else bad)(
            "被拒后原值不动", "%r → %r" % (before.get("title"), after.get("title")))

        # 4.5 /__state 是 PATCH：只写传入键，未提及的字段保留
        req("/__state", {"state": {"voice": "voice-x", "rate": 1.2}})
        req("/__state", {"state": {"scene": "solo"}})
        s2 = (req("/__state?since=0")[1].get("state") or {})
        (ok if s2.get("scene") == "solo" and s2.get("voice") == "voice-x"
         and abs(float(s2.get("rate") or 0) - 1.2) < 1e-6 else bad)(
            "/__state 是 PATCH 语义",
            "%r" % {k: s2.get(k) for k in ("scene", "voice", "rate")})

        # 5 直播中：409，不许改（阶段唯一入口是 /__phase）
        st, d = req("/__phase", {"phase": "live"})
        (ok if st == 200 and d.get("ok") else bad)("切到直播中", str(d)[:50])
        # /__state 直写 phase 会被拒（否则会绕过校验/提炼/预连/复位）
        st, d = req("/__state", {"state": {"phase": "end"}})
        (ok if st == 409 and "/__phase" in (d.get("why") or "") else bad)(
            "/__state 拒收 phase", "%s %s" % (st, d.get("why")))
        st, d = req("/__identity", {"title": "直播中改", "subtitle": "直播中改"})
        (ok if st == 409 and "准备阶段" in (d.get("why") or "") else bad)(
            "直播中拒绝改", "%s %s" % (st, d.get("why")))
        meta = req("/__meta")[1]
        (ok if meta.get("title") == "改后的标题" else bad)(
            "直播中标题没被改", repr(meta.get("title")))

        # 收尾：日志里留痕（日志按行刷盘，稍等一拍再读）
        time.sleep(0.3)
        txt = (Path(sandbox) / "agentic-rtc.log").read_text("utf-8", errors="replace")
        (ok if "准备阶段改标题" in txt else bad)(
            "日志留痕", "确认 log 里有「准备阶段改标题」")
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()
        time.sleep(0.2)
        shutil.rmtree(sandbox, ignore_errors=True)

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(main())
