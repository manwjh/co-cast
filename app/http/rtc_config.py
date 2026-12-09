from __future__ import annotations

import asyncio
import os
import re
import sys
import tempfile
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from aiohttp import web

from app.config import ROOT, cfg

ENV_FILE = ROOT / ".env"
BOOT_ID = uuid.uuid4().hex


def _without_secrets(uri: str) -> tuple[str, str]:
    uri = uri.strip()
    embedded = re.search(r"[?&]token=([^&]+)", uri)
    embedded_token = unquote(embedded.group(1)) if embedded else ""
    try:
        parts = urlsplit(uri)
        query = parse_qsl(parts.query, keep_blank_values=True)
        token = next((v for k, v in query if k == "token"), "") or embedded_token
        query = [(k, v) for k, v in query
                 if "token" not in k.lower() and "token=" not in v.lower()]
        host = parts.netloc.rsplit("@", 1)[-1]
        clean = urlunsplit((parts.scheme, host, parts.path, urlencode(query), ""))
        return clean, token
    except (TypeError, ValueError):
        return re.sub(r"([?&]token=)[^&]+", r"\1", uri), embedded_token


def _current_uri() -> str:
    uri = cfg.uri
    if not uri and cfg.engine.startswith("xknot://"):
        uri = cfg.engine.split("://", 1)[1]
    return _without_secrets(uri)[0]


def get_rtc_config(request):
    return web.json_response({
        "ok": True,
        "uri": _current_uri(),
        "has_token": cfg.has_token(),
        "boot_id": BOOT_ID,
    })


def _validate(uri: str, token: str) -> tuple[str, str]:
    uri, embedded_token = _without_secrets(uri)
    token = token.strip() or embedded_token or cfg.token_or()
    if len(uri) > 2048 or len(token) > 4096:
        raise ValueError("地址或 Token 过长")
    if any(c.isspace() for c in uri) or any(c.isspace() for c in token):
        raise ValueError("地址和 Token 不能包含空白字符")
    parts = urlsplit(uri)
    if parts.scheme not in ("ws", "wss"):
        raise ValueError("RTC 地址必须以 ws:// 或 wss:// 开头，不能用 http/https")
    if not parts.hostname:
        raise ValueError("RTC 地址缺少主机名")
    if not parts.path or parts.path == "/":
        raise ValueError("RTC 地址缺少路径，例如 /v1/tools/rtc")
    try:
        parts.port
    except ValueError as e:
        raise ValueError("RTC 地址端口无效") from e
    if not token:
        raise ValueError("请填写 Token")
    return uri, token


def _write_env(uri: str, token: str) -> None:
    values = {"VOICE_ENGINE": "xknot", "VOICE_URI": uri, "VOICE_TOKEN": token}
    lines = ENV_FILE.read_text("utf-8").splitlines() if ENV_FILE.exists() else []
    seen = set()
    out = []
    for raw in lines:
        stripped = raw.strip()
        candidate = stripped[7:].strip() if stripped.startswith("export ") else stripped
        key = candidate.split("=", 1)[0].strip() if "=" in candidate else ""
        if key in values:
            if key not in seen:
                out.append("%s=%s" % (key, values[key]))
                seen.add(key)
        else:
            out.append(raw)
    for key, value in values.items():
        if key not in seen:
            out.append("%s=%s" % (key, value))
    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".env.", dir=str(ENV_FILE.parent), text=True)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(out).rstrip() + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, ENV_FILE)
    finally:
        if tmp.exists():
            tmp.unlink()


def _restart() -> None:
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable,
             [sys.executable, os.path.abspath(sys.argv[0]), *sys.argv[1:]])


async def post_rtc_config(request):
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False, "why": "请求不是有效 JSON"}, status=400)
    if not isinstance(data, dict):
        return web.json_response({"ok": False, "why": "请求格式错误"}, status=400)
    try:
        uri, token = _validate(str(data.get("uri") or ""), str(data.get("token") or ""))
        await asyncio.get_running_loop().run_in_executor(None, _write_env, uri, token)
    except ValueError as e:
        return web.json_response({"ok": False, "why": str(e)}, status=400)
    except OSError as e:
        return web.json_response({"ok": False, "why": "写配置失败：%s" % e}, status=500)
    asyncio.get_running_loop().call_later(0.6, _restart)
    return web.json_response({
        "ok": True,
        "restarting": True,
        "uri": uri,
        "boot_id": BOOT_ID,
    })
