# -*- coding: utf-8 -*-
"""E2E 场景的进程/沙盒/HTTP 基础设施。"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def free_port() -> int:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def wait_port(port: int, timeout: float = 15.0, proc=None) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc is not None and proc.poll() is not None:
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), 0.25):
                return True
        except OSError:
            time.sleep(0.1)
    return False


class Services:
    """一套沙盒：可选 mock 引擎 + 舞台服务。"""

    def __init__(self, scenario: dict, outdir: Path, engine: str = "mock"):
        self.scenario = scenario
        self.outdir = outdir
        self.engine = engine
        self.sandbox = Path(tempfile.mkdtemp(prefix="audio-e2e-"))
        self.mock_port = free_port()
        self.srv_port = free_port()
        self.cassette_port = free_port()
        self.mock = None
        self.srv = None
        self.cassette = None
        self._sessions = None

    # ---------------- HTTP ----------------
    async def _request(self, method: str, path: str, body=None, timeout=10):
        import aiohttp
        if self._sessions is None or self._sessions.closed:
            self._sessions = aiohttp.ClientSession()
        url = "http://127.0.0.1:%d%s" % (self.srv_port, path)
        kwargs = {"timeout": aiohttp.ClientTimeout(total=timeout)}
        if body is not None:
            kwargs["json"] = body
        async with self._sessions.request(method, url, **kwargs) as r:
            try:
                return r.status, await r.json(content_type=None)
            except Exception:
                return r.status, {}

    async def post(self, path: str, body=None, timeout=10):
        return await self._request("POST", path, body or {}, timeout)

    async def health(self) -> dict:
        st, d = await self._request("GET", "/__health", timeout=3)
        return d if st == 200 and isinstance(d, dict) else {}

    async def get(self, path: str, timeout: float = 3) -> dict:
        st, d = await self._request("GET", path, timeout=timeout)
        return d if st == 200 and isinstance(d, dict) else {}

    # ---------------- 生命周期 ----------------
    def env(self) -> dict:
        env = dict(os.environ)
        env.update({
            "LIVE_STATE_FILE": str(self.sandbox / "state.json"),
            "LIVE_SESSIONS_DIR": str(self.sandbox / "sessions"),
            "LIVE_STAGE_PORT": str(self.srv_port),
            "VAD_BACKEND": "energy",
            "LIVE_ECHO": "0",
            # mock 可以压缩宽限；真实引擎必须用生产默认值，否则会把
            # 慢决策/委托误判成 none。
            "LIVE_DECISION_GRACE": ("2.5" if self.engine in ("real", "cassette") else "1.0"),
            "LIVE_IDLE_REFRESH": "600",
            "LIVE_TURN_TIMEOUT": ("25" if self.engine in ("real", "cassette") else "15"),
            "LIVE_TURN_STALL": ("12" if self.engine in ("real", "cassette") else "8"),
            "PYTHONPYCACHEPREFIX": "/tmp/live-e2e-pyc",
            # 假 DSH：真实引擎场景若触发 delegate，不要去打真模型/外网。
            "DSH_NODE_EXECUTABLE": sys.executable,
            "DSH_INSTALL_DIR": str(self.sandbox / "dsh"),
        })
        if self.engine == "mock":
            env["VOICE_ENGINE"] = "xknot://ws://127.0.0.1:%d/v1/tools/rtc?token=x" % self.mock_port
        elif self.engine == "cassette":
            env["VOICE_ENGINE"] = ("xknot://ws://127.0.0.1:%d/v1/tools/rtc?token=x"
                                   % self.cassette_port)
        else:
            from app.config import cfg
            base, tok = cfg._rtc_file()
            if not base or not tok:
                raise RuntimeError("真实引擎模式需要 .private/rtc.json 或 VOICE_URI/VOICE_TOKEN")
            env["VOICE_ENGINE"] = "xknot"
            env["VOICE_URI"] = base
            env["VOICE_TOKEN"] = tok
        env.update({k: str(v) for k, v in (self.scenario.get("env") or {}).items()})
        return env

    def start(self) -> None:
        self.sandbox.mkdir(parents=True, exist_ok=True)
        # 极简 DSH 替身：bin.js 是 Python，_cmd 用 sys.executable 执行它。
        dsh_lib = self.sandbox / "dsh" / "lib"
        dsh_lib.mkdir(parents=True, exist_ok=True)
        (dsh_lib / "bin.js").write_text(
            "import json, sys\n"
            "print(json.dumps({'final_response': '替身资料：深圳未来三天晴'}, ensure_ascii=False))\n",
            "utf-8")
        if self.engine == "mock":
            mock_env = dict(os.environ)
            mock_env.update({k: str(v) for k, v in (self.scenario.get("mock_env") or {}).items()})
            self._mock_log = open(self.sandbox / "mock.out", "w")
            self.mock = subprocess.Popen(
                [sys.executable, "-m", "agentic_rtc.mock_server", str(self.mock_port)],
                cwd=str(ROOT), env=mock_env,
                stdout=self._mock_log, stderr=subprocess.STDOUT)
            if not wait_port(self.mock_port, proc=self.mock):
                raise RuntimeError("mock 引擎没起来")
        if self.engine == "cassette":
            path = Path(self.scenario["cassette"])
            if not path.is_absolute():
                path = ROOT / path
            if not path.is_file():
                raise RuntimeError("cassette 不存在：%s" % path)
            self._cass_log = open(self.sandbox / "cassette.out", "w")
            cmd = [sys.executable, "tools/rtc_cassette.py", "replay",
                   "--listen-port", str(self.cassette_port), "--cassette", str(path)]
            if self.scenario.get("cassette_fault"):
                fp = Path(self.scenario["cassette_fault"])
                if not fp.is_absolute():
                    fp = ROOT / fp
                cmd += ["--fault", str(fp)]
            self.cassette = subprocess.Popen(
                cmd, cwd=str(ROOT), stdout=self._cass_log, stderr=subprocess.STDOUT)
            if not wait_port(self.cassette_port, proc=self.cassette):
                raise RuntimeError("cassette replay 没起来")
        self._srv_log = open(self.sandbox / "server.out", "w")
        self.srv = subprocess.Popen(
            [sys.executable, "server.py"], cwd=str(ROOT), env=self.env(),
            stdout=self._srv_log, stderr=subprocess.STDOUT)
        if not wait_port(self.srv_port, proc=self.srv):
            raise RuntimeError("舞台服务没起来")

    async def start_session(self, title: str = "音频回归", subtitle: str = "自动化场景") -> None:
        st, d = await self.post("/__newshow", {"title": title, "subtitle": subtitle})
        if st != 200 or not d.get("ok"):
            raise RuntimeError("建场失败：%s %s" % (st, d))
        st, d = await self.post("/__phase", {"phase": "live"})
        if st != 200 or not d.get("ok"):
            raise RuntimeError("切 live 失败：%s %s" % (st, d))

    async def wait_stream(self, timeout: float = 30.0) -> dict:
        t0 = time.time()
        last = {}
        while time.time() - t0 < timeout:
            last = await self.health()
            if last.get("stream"):
                return last
            await asyncio.sleep(0.25)
        raise RuntimeError("常开流未就绪：%s" % {k: last.get(k) for k in ("stream", "lanes", "uplink")})

    async def stop(self) -> None:
        if self._sessions is not None and not self._sessions.closed:
            await self._sessions.close()
        for p in (self.srv, self.mock, self.cassette):
            if p is None:
                continue
            p.terminate()
            try:
                p.wait(timeout=5)
            except Exception:
                p.kill()
        for f in (getattr(self, "_srv_log", None),
                  getattr(self, "_mock_log", None),
                  getattr(self, "_cass_log", None)):
            try:
                if f is not None:
                    f.close()
            except Exception:
                pass

    # ---------------- 取证 ----------------
    def log_text(self) -> str:
        p = self.sandbox / "agentic-rtc.log"
        return p.read_text("utf-8", errors="replace") if p.exists() else ""

    def server_out(self) -> str:
        p = self.sandbox / "server.out"
        return p.read_text("utf-8", errors="replace") if p.exists() else ""

    def write_json(self, name: str, obj) -> None:
        (self.outdir / name).write_text(
            json.dumps(obj, ensure_ascii=False, indent=2), "utf-8")

    def write_text(self, name: str, text: str) -> None:
        (self.outdir / name).write_text(text, "utf-8")
