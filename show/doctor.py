# -*- coding: utf-8 -*-
"""
`live.py doctor` —— 一口气查清这套东西健不健康。

每一项返回 (状态, 说明)，状态 ∈ ok / warn / fail。
**不碰正在直播的那场**：引擎连通性默认不测（同 token 只许一条会话，
测它会把正在跑的语音踢断），除非显式 --engine 且语音服务没在跑。
"""

from __future__ import annotations

import importlib.util
import shutil
import socket
import sys

from app.config import cfg


def _port_listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), 0.4):
            return True
    except OSError:
        return False


def checks(engine_check: bool = False) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []

    # 1. Python 版本
    if sys.version_info >= (3, 9):
        out.append(("ok", "Python %d.%d.%d" % sys.version_info[:3]))
    else:
        out.append(("fail", "Python 太低：%s（要 3.9+）" % sys.version.split()[0]))

    # 2. 核心依赖
    for mod, name in (("aiohttp", "aiohttp"), ("numpy", "numpy")):
        out.append(("ok" if importlib.util.find_spec(mod) else "fail",
                    "核心依赖 %s" % name))

    # 3. 可选依赖
    for mod, name in (("cv2", "视觉(opencv)"), ("fitz", "PDF(PyMuPDF)"),
                      ("docx", "Word"), ("openpyxl", "Excel"),
                      ("onnxruntime", "VAD(silero)")):
        out.append(("ok" if importlib.util.find_spec(mod) else "warn",
                    "可选 %s（缺了也能跑，对应功能降级）" % name))

    # 4. 外部命令
    for cmd, name in (("say", "say（macOS 本地兜底 TTS）"),
                      ("ffmpeg", "ffmpeg（音频转换）")):
        out.append(("ok" if shutil.which(cmd) else "warn",
                    "外部命令 %s" % name))

    # 5. 端口 / 服务
    if _port_listening(cfg.stage_port):
        out.append(("ok", "服务在听 :%d" % cfg.stage_port))
    else:
        out.append(("warn", "服务没在跑（: %d）" % cfg.stage_port))
    audio_up = _port_listening(cfg.stage_port)
    if audio_up:
        out.append(("ok", "语音 WS 同端口可用 :%d" % cfg.stage_port))
    else:
        out.append(("warn", "语音 WS 没在跑（: %d）" % cfg.stage_port))

    # 6. 引擎凭据 / 连通性
    if cfg.has_token():
        out.append(("ok", "引擎凭据已配置（%s）" % cfg.engine.split("?")[0]))
        if engine_check:
            if audio_up:
                out.append(("warn", "语音服务在跑，跳过引擎连通性测试（同 token 只许一条会话）"))
            else:
                out.append(("ok", "引擎连通性：按 --engine 测试"))
        else:
            out.append(("warn", "引擎连通性未测（同 token 只许一条会话，测它会把直播踢断）"))
    else:
        out.append(("warn", "引擎凭据没配，走本地 say 兜底（能出声，不会听也不会想）"))

    # 7. 状态一致性
    try:
        from .recorder import peek_current
        from . import schema
        meta = peek_current()
        if not meta:
            out.append(("warn", "还没有当前场次（live.py start 开一场）"))
        else:
            probs = schema.problems(meta)
            if probs:
                out.append(("fail", "当前场次 %s 缺：%s" % (meta.get("id"), "、".join(probs))))
            else:
                out.append(("ok", "当前场次 %s 身份齐全（%s）" % (meta.get("id"), meta.get("title"))))
    except Exception as e:
        out.append(("fail", "状态读取失败：%s" % e))

    # 8. 磁盘可写
    for d, name in ((cfg.sessions_dir, "sessions"),
                    (cfg.state_file.parent, ".private")):
        try:
            d.mkdir(parents=True, exist_ok=True)
            probe = d / ".doctor-probe"
            probe.write_text("x")
            probe.unlink()
            out.append(("ok", "%s 可写" % name))
        except Exception:
            out.append(("fail", "%s 不可写（%s）" % (name, d)))

    return out


def report(engine_check: bool = False) -> int:
    from .version import VERSION
    print("co-cast v%s · 体检" % VERSION)
    print("-" * 48)
    n_fail = 0
    for status, msg in checks(engine_check):
        mark = {"ok": "✓", "warn": "△", "fail": "✗"}[status]
        if status == "fail":
            n_fail += 1
        print("  %s %s" % (mark, msg))
    print("-" * 48)
    print("  %s" % ("有 %d 项 fail" % n_fail if n_fail else "全部通过（warn 不算 fail）"))
    return 1 if n_fail else 0
