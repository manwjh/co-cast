# -*- coding: utf-8 -*-
"""
结构化日志。所有服务共用一个口径。

以前是 print + `time.time() % 1000`：那个时间戳每 1000 秒绕一圈，
日志根本对不上墙钟。这里统一成可解析的行：

    2026-11-29T16:45:12.345Z INFO  audio  msg

同时写 stdout 和 `.private/<svc>.log`（轮转，留 5 份，每份 2MB）。
"""
from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def setup(service: str) -> logging.Logger:
    logger = logging.getLogger("co-cast." + service)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    logger.propagate = False

    fmt = logging.Formatter(
        "%(asctime)s.%(msecs)03d %(levelname)-5s %(service)-7s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S")

    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    logger.addHandler(sh)

    try:
        # 日志跟 state_file 走：沙盒测试（LIVE_STATE_FILE 指到临时目录）
        # 就不会把"连接失败"这类预期日志写进真实服务的 .private/audio.log。
        from .config import cfg
        d = cfg.state_file.parent
        d.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(
            d / ("%s.log" % service), maxBytes=2 * 1024 * 1024, backupCount=5,
            encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except Exception:
        pass                    # 文件写不了不致命，stdout 还在

    return logger


class _Svc(logging.LoggerAdapter):
    def process(self, msg, kwargs):
        return msg, kwargs


def get(service: str) -> logging.Logger:
    base = setup(service)
    return logging.LoggerAdapter(base, {"service": service})
