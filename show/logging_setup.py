# -*- coding: utf-8 -*-
"""
结构化日志。所有服务共用一个口径。

统一成可解析的 5 列：

    2026-11-29T16:45:12.345 INFO  agentic-rtc  -  msg
    2026-11-29T16:45:12.345 WARN  agentic-rtc  警  msg

列：时间 / 级别(INFO|WARN|ERROR) / 服务 / 类别(kind) / 消息。

· 级别：用真实 logging 级别；告警走 WARN/ERROR，不用文本前缀伪装级别。
· 类别(kind)：语义分类（听/视/警/导/话/会/委/流…），观测台据此渲染标签；
  无类别时占位 "-"。

同时写 stdout 和 state 目录下的 `<svc>.log`（默认 `.private/`；轮转，留 5 份，
每份 2MB）。
"""
from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class _Fmt(logging.Formatter):
    """kind 缺省时占位 "-"，避免空列导致对齐/解析漂移。"""
    def format(self, record):
        if not getattr(record, "kind", None):
            record.kind = "-"
        return super().format(record)


def setup(service: str) -> logging.Logger:
    logger = logging.getLogger("co-cast." + service)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    logger.propagate = False

    fmt = _Fmt(
        "%(asctime)s.%(msecs)03d %(levelname)-5s %(service)-7s %(kind)-6s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S")

    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    logger.addHandler(sh)

    try:
        # 日志跟 state_file 走：沙盒测试（LIVE_STATE_FILE 指到临时目录）
        # 就不会把"连接失败"这类预期日志写进真实服务的 .private/agentic-rtc.log。
        from app.config import cfg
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
    """注入 service 与默认 kind；调用方传的 extra（如 kind）覆盖默认。"""
    def process(self, msg, kwargs):
        extra = {"service": self.extra.get("service", ""), "kind": ""}
        extra.update(kwargs.pop("extra", {}) or {})
        kwargs["extra"] = extra
        return msg, kwargs


def clear(service: str = "agentic-rtc") -> None:
    """清空某个服务的日志文件（新场次用）。

    直接截断当前打开的文件，不换 inode —— RotatingFileHandler 的句柄继续写，
    不会出现空洞或丢行。写盘失败静默：清理日志不能影响直播。
    """
    lg = logging.getLogger("co-cast." + service)
    for h in list(lg.handlers):
        if isinstance(h, logging.handlers.RotatingFileHandler):
            try:
                h.acquire()
                try:
                    h.stream.seek(0)
                    h.stream.truncate(0)
                    h.stream.flush()
                finally:
                    h.release()
            except Exception:
                pass


def get(service: str) -> logging.Logger:
    base = setup(service)
    return _Svc(base, {"service": service})
