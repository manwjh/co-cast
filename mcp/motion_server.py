#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一运动系统的 MCP stdio 服务：把 app/turn/motion_tools.py 的工具暴露给任何 MCP 客户端。

    python3 -m mcp.motion_server

协议：MCP stdio 传输 = 换行分隔的 JSON-RPC 2.0（stdin 读一行、stdout 写一行）。
只实现 initialize / tools/list / tools/call / ping，够驱动数字人就行。
工具调用转成 POST /__motion，交给正在跑的 co-cast 服务（默认 http://127.0.0.1:8765）。

`avatar_cue` 受理即返回；传 `wait: true`（或秒数）时本服务会放宽读超时，
一直等到舞台回报终态再返回，省掉调用方自己 sleep 猜时长。

环境变量：
  COCAST_URL       覆盖服务地址（默认 http://127.0.0.1:$LIVE_STAGE_PORT）
  LIVE_STAGE_PORT  舞台端口（默认 8765，与 server.py 一致）
"""

from __future__ import annotations

import json
import os
import socket
import sys
import urllib.error
import urllib.request

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "co-cast-motion", "version": "1.1.0"}


def _base_url() -> str:
    url = os.environ.get("COCAST_URL")
    if url:
        return url.rstrip("/")
    port = os.environ.get("LIVE_STAGE_PORT") or "8765"
    return "http://127.0.0.1:%s" % port


def _post_motion(tool: str, arguments: dict, timeout: float = 5.0) -> dict:
    """把工具调用交给舞台服务；服务没起来时返回可读的错误，不抛。

    timeout 由调用方按 `wait` 参数放宽：传了 wait 的 avatar_cue 会在服务端
    阻塞到终态，5 秒的默认超时会把它误判成"连不上"。
    """
    body = json.dumps({"tool": tool, "arguments": arguments}).encode("utf-8")
    req = urllib.request.Request(_base_url() + "/__motion", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            return {"ok": False, "error": "舞台服务返回 %s" % e.code}
    except (socket.timeout, TimeoutError):
        # 读超时 ≠ 没连上：指令很可能已经下发并在跑，别让调用方以为失败了。
        return {"ok": False,
                "error": "等 %.0f 秒还没回报终态：指令可能已下发，"
                         "用 avatar_status 查 turn 是否 settled" % timeout}
    except Exception as e:
        return {"ok": False, "error": "连不上舞台服务（%s）：%s" % (_base_url(), e)}


def _call_timeout(arguments: dict) -> float:
    """按 wait 参数放宽 /__motion 的读超时；不等待就保持 5 秒。"""
    from app.turn.motion_tools import wait_seconds
    return 5.0 + (wait_seconds(arguments.get("wait")) or 0.0)


def _get_status() -> dict:
    """读舞台的执行终态；服务没起来时返回可读错误，不抛。"""
    req = urllib.request.Request(_base_url() + "/__motion/status")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            return {"ok": False, "error": "舞台服务返回 %s" % e.code}
    except Exception as e:
        return {"ok": False, "error": "连不上舞台服务（%s）：%s" % (_base_url(), e)}


def _holo_call(name: str, arguments: dict) -> dict:
    """内层世界工具：按 holo_tools 给的 method/path/body 发一次请求。"""
    from app.turn.holo_tools import call_tool
    plan = call_tool(name, arguments)
    if not plan.get("ok"):
        return {"ok": False, "error": plan.get("error") or "非法调用"}
    url = _base_url() + plan["path"]
    try:
        if plan["method"] == "GET":
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=5) as resp:
                return json.loads(resp.read().decode("utf-8") or "{}")
        body = json.dumps(plan.get("body") or {}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        # 4xx 是校验失败，舞台已经把「为什么」写在 body 里了，原样交给调用方。
        try:
            return json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            return {"ok": False, "error": "舞台服务返回 %s" % e.code}
    except (socket.timeout, TimeoutError):
        return {"ok": False, "error": "等舞台服务超时：世界可能已经改好，用 list 确认一下"}
    except Exception as e:
        return {"ok": False, "error": "连不上舞台服务（%s）：%s" % (_base_url(), e)}


def _result(request_id, payload: dict) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "result": payload}


def _error(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def handle(message: dict) -> dict | None:
    """处理一条 JSON-RPC 消息；通知（没有 id）不返回响应。"""
    method = message.get("method")
    request_id = message.get("id")
    params = message.get("params") or {}
    if request_id is None:
        return None
    if method == "initialize":
        return _result(request_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        })
    if method == "ping":
        return _result(request_id, {})
    if method == "tools/list":
        from app.turn.holo_tools import list_tools as holo_tools
        from app.turn.motion_tools import list_tools
        return _result(request_id, {"tools": list_tools() + holo_tools()})
    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        # avatar_status 是只读 GET；avatar_* 都 POST 到 /__motion；
        # holo_world 走 /__holo（内层世界库），不能混进动作那条链路。
        if name == "avatar_status":
            result = _get_status()
        elif name == "holo_world":
            result = _holo_call(name, arguments)
        else:
            result = _post_motion(name, arguments, _call_timeout(arguments))
        text = json.dumps(result, ensure_ascii=False)
        return _result(request_id, {
            "content": [{"type": "text", "text": text}],
            "isError": not bool(result.get("ok")),
        })
    return _error(request_id, -32601, "未知方法：%s" % method)


def main() -> int:
    import threading

    out_lock = threading.Lock()

    def send(response: dict) -> None:
        with out_lock:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()

    def answer(message: dict) -> None:
        response = handle(message)
        if response is not None:
            send(response)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except Exception:
            send(_error(None, -32700, "不是 JSON"))
            continue
        if not isinstance(message, dict):
            continue
        if message.get("id") is None:
            continue
        threading.Thread(target=answer, args=(message,), daemon=True).start()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
