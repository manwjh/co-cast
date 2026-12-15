#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人设卡绑定的端到端行为：选了谁，音色/形象就跟着谁。

  python3 tests/test_persona_apply.py

沙盒隔离 state / sessions，人设卡与绑定表也只写在沙盒目录里，
测试不碰真实 prompts/personas。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.e2e.support import free_port, wait_port  # noqa: E402

PORT = 0
OK, BAD = [], []
PROBE = "probebinding"


def ok(m, e=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + e) if e else ""))


def bad(m, e=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + e) if e else ""))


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


def write_launcher(sandbox: Path):
    """server 进程里把 show.compose 的人设目录指向沙盒（不改生产代码）。"""
    personas = sandbox / "personas"
    personas.mkdir(parents=True, exist_ok=True)
    launcher = sandbox / "serve_with_sandbox_personas.py"
    launcher.write_text(
        "import runpy, sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, %r)\n"
        "import show.compose as compose\n"
        "compose.PERSONAS_DIR = Path(%r)\n"
        "compose.BINDINGS = compose.PERSONAS_DIR / '_bindings.json'\n"
        "runpy.run_path(%r, run_name='__main__')\n"
        % (str(ROOT), str(personas), str(ROOT / "server.py")),
        "utf-8")
    return launcher, personas


def main():
    global PORT
    sandbox = Path(tempfile.mkdtemp(prefix="persona-apply-"))
    PORT = free_port()
    env = dict(os.environ)
    env.update({
        "LIVE_STATE_FILE": str(sandbox / "state.json"),
        "LIVE_SESSIONS_DIR": str(sandbox / "sessions"),
        "LIVE_STAGE_PORT": str(PORT),
        "VOICE_ENGINE": "xknot://wss://example.invalid/rtc?token=x",
        "VAD_BACKEND": "energy",
        "PYTHONPYCACHEPREFIX": "/tmp/live-pyc",
    })
    launcher, personas = write_launcher(sandbox)
    logf = open(os.path.join(sandbox, "srv.out"), "w")
    srv = subprocess.Popen([sys.executable, str(launcher)], env=env,
                           stdout=logf, stderr=subprocess.STDOUT, cwd=str(ROOT))
    try:
        if not wait_port(PORT, proc=srv):
            bad("沙盒服务起来了")
            return 1
        ok("沙盒服务起来了", ":%d" % PORT)

        # 1 存一张带音色/语速/形象的卡
        st_, d = req("/__personas", {
            "id": PROBE,
            "content": "# 探针 · 测试\n\n- 建议 voice_id：nova\n\n> 我是探针。\n",
            "voice": "echo",
            "rate": 1.2,
            "avatar": {"model": "mpfb"},
        })
        (ok if st_ == 200 and d.get("ok") else bad)("存人设卡（含绑定）", str(d)[:60])
        (ok if (personas / (PROBE + ".md")).is_file()
         and (personas / "_bindings.json").is_file() else bad)(
            "探针卡与绑定写入沙盒人设库", str(personas))

        p = card()
        (ok if p.get("voice") == "echo" and abs(float(p.get("rate") or 0) - 1.2) < 0.001
         and p.get("avatar", {}).get("model") == "mpfb"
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
        (ok if av == {"model": "mpfb"} else bad)(
            "本场形象跟着卡", json.dumps(av, ensure_ascii=False))

        # 3 准备阶段换回默认「半拍」：绑定的音色/语速退回去；默认人设没绑 model，
        #    形象沿用台上当前这个（不解耦会在导演台挑好人后一换人设就被打回默认）
        st_, d = req("/__identity", {"title": "绑定验证", "subtitle": "换回默认",
                                     "persona": ""})
        (ok if st_ == 200 and d.get("ok") else bad)("换回默认人设", str(d)[:60])
        s = st()
        (ok if s.get("voice") == "" else bad)("旧音色不残留", repr(s.get("voice")))
        (ok if abs(float(s.get("rate") or 0) - 1.0) < 0.001 else bad)(
            "语速回默认", repr(s.get("rate")))
        (ok if (s.get("avatar") or {}).get("model") == "mpfb" else bad)(
            "形象沿用当前（默认人设没绑 model）", json.dumps(s.get("avatar"), ensure_ascii=False))

        # 4 坏形象被拒，且不改原值
        before = st().get("avatar")
        st_, d = req("/__stage", {"avatar": {"model": "bad id!"}})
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
        stop_proc(srv)
        logf.close()
        shutil.rmtree(sandbox, ignore_errors=True)

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 1 if BAD else 0


if __name__ == "__main__":
    sys.exit(main())
