# -*- coding: utf-8 -*-
"""
主 agent = DSH 本体。

不另装 Python SDK，直接用 Desktop 自带的 dsh CLI 的 headless 模式：
跑一个任务、拿最终回答、退出。默认模型就是官方 deepseek-flash。

环境：
  - DSH_NODE_EXECUTABLE / DSH_INSTALL_DIR 优先用环境变量，否则用 Desktop 默认路径
  - key 从 ~/.dsh-cocast.env 读（不打印、不进仓库）
  - DSH_HOME 固定在 .private/dsh-home，不碰用户的 ~/.dsh
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent.parent
HOME = HERE / ".private" / "dsh-home"
KEY_FILE = Path.home() / ".dsh-cocast.env"

NODE = os.environ.get("DSH_NODE_EXECUTABLE") or \
    "/Applications/DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness"
INSTALL = os.environ.get("DSH_INSTALL_DIR") or \
    "/Applications/DeepSeek Harness.app/Contents/Resources/app.asar/dsh/node_modules/@deepseek-ai/dsh"


def _env() -> dict:
    env = dict(os.environ)
    env["ELECTRON_RUN_AS_NODE"] = "1"
    env["DSH_HOME"] = str(HOME)
    try:
        for line in KEY_FILE.read_text("utf-8").splitlines():
            line = line.strip()
            if line.startswith("export "):
                line = line[7:]
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    except Exception:
        pass
    return env


def _parse_json_events(out: str) -> str:
    """--json 输出：取最后一条带文本的事件。"""
    text = ""
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        if not isinstance(ev, dict):
            continue
        for k in ("final_response", "finalResponse", "text", "content", "message"):
            v = ev.get(k)
            if isinstance(v, str) and v.strip():
                text = v.strip()
    return text


def run(task: str, timeout: float = 150.0) -> str:
    """让 DSH（headless，deepseek-flash）跑一个任务，返回最终文本；失败返回空串。"""
    if not (task or "").strip():
        return ""
    HOME.mkdir(parents=True, exist_ok=True)
    cmd = [NODE, str(Path(INSTALL) / "lib" / "bin.js"),
           "--profile", "headless", "--json", task]
    try:
        p = subprocess.run(cmd, env=_env(), cwd=str(HERE),
                           capture_output=True, text=True, timeout=timeout)
        out = (p.stdout or "").strip()
        if p.returncode != 0 and not out:
            return ""
        return _parse_json_events(out) or out
    except Exception:
        return ""
