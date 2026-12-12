#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
跨仓契约测试：Live ↔ xknot_tools_api 的 /rtc wire 协议是否对齐。

纯静态，不联网、不开会话。两边各自有「协议真源」常量文件：
  · 云端：xknot_tools_api/{rtc/events.py, protocol.py}
  · Live：agentic_rtc/protocol.py
它们是人工镜像，靠人肉同步。这个测试就是那个「会报警的同步器」：

  1. 云端 /rtc **实际引用**的每个事件值，必须在 Live 有对应常量；
  2. 云端 /rtc **实际会发**的每个 finish code，必须在 Live 有对应常量；
  3. 反向报告 Live 独有常量（多为历史兼容死常量），供清理。

「实际引用面」而非「声明面」：从云端 session.py / routers/rtc.py /
wsutil.py / limiter.py 里 grep 真正用到的常量名，再解析值 —— 这样
DeepSeek TTS 门面专属的 delta / commit / content_filter 不会误报。

定位云端源码：默认取 Live 的兄弟目录 `../xknot_tools_api`，
可用 `XKNOT_SRC=/path/to/xknot_tools_api` 覆盖。
"""
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OK, BAD, NOTE = [], [], []


def ok(m, extra=""):
    OK.append(m)
    print("  ✓ " + m + (("  " + extra) if extra else ""))


def bad(m, extra=""):
    BAD.append(m)
    print("  ✗ " + m + (("  " + extra) if extra else ""))


def note(m, extra=""):
    NOTE.append(m)
    print("  · " + m + (("  " + extra) if extra else ""))


def const_values(src: str, prefix: str) -> dict:
    """返回 {常量名: 字符串值}，只匹配 `PREFIX_* = "..."` 形式。"""
    return dict(re.findall(rf'^\s*({prefix}_[A-Z0-9_]+)\s*=\s*"([^"]*)"', src, re.M))


def find_xknot() -> Path:
    env = os.environ.get("XKNOT_SRC", "").strip()
    src = Path(env) if env else ROOT.parent / "xknot_tools_api"
    return src / "src" / "xknot_tools_api"


def main():
    print("Live ↔ /rtc 跨仓契约")
    print("-" * 56)

    xknot = find_xknot()
    live_proto = ROOT / "agentic_rtc" / "protocol.py"

    needed = {
        "events.py": xknot / "rtc" / "events.py",
        "protocol.py": xknot / "protocol.py",
        "session.py": xknot / "rtc" / "session.py",
        "routers/rtc.py": xknot / "routers" / "rtc.py",
        "wsutil.py": xknot / "wsutil.py",
        "limiter.py": xknot / "limiter.py",
        "agentic_rtc/protocol.py": live_proto,
        "agentic_rtc/mock_server.py": ROOT / "agentic_rtc" / "mock_server.py",
        "session.created.schema.json": (
            xknot.parent.parent / "schema" / "rtc" / "v6" / "session.created.schema.json"
        ),
    }
    missing = [name for name, p in needed.items() if not p.is_file()]
    if missing:
        bad("定位两侧协议真源", "缺：" + ", ".join(missing))
        bad("（无法比对）", "设 XKNOT_SRC 指向 xknot_tools_api 仓库根")
        print("-" * 56)
        print("%d 通过，%d 失败" % (len(OK), len(BAD)))
        return 1

    def read(name: str) -> str:
        return (needed[name]).read_text(encoding="utf-8")

    events_py = read("events.py")
    proto_py = read("protocol.py")
    session_py = read("session.py")
    routers_py = read("routers/rtc.py")
    wsutil_py = read("wsutil.py")
    limiter_py = read("limiter.py")
    live_py = read("agentic_rtc/protocol.py")

    # 云端常量值表：事件 + finish code（两文件合并，events.py 优先同义）。
    cloud_ev = const_values(events_py, "EVENT")
    cloud_ev.update(const_values(proto_py, "EVENT"))
    cloud_fin = const_values(proto_py, "FINISH")

    # ---- 1. 事件对齐 ----
    # /rtc 实际引用面 = session.py + routers/rtc.py 里出现的 EVENT_* 常量名。
    referenced_ev = set(re.findall(r"\bEVENT_[A-Z0-9_]+", session_py))
    referenced_ev |= set(re.findall(r"\bEVENT_[A-Z0-9_]+", routers_py))
    rtc_events = {cloud_ev[n] for n in referenced_ev if n in cloud_ev}

    live_ev = const_values(live_py, "EV")
    live_events = set(live_ev.values())

    print("事件（云端 /rtc 实际引用 → Live 常量）")
    for v in sorted(rtc_events):
        (ok if v in live_events else bad)("Live 认识事件 %r" % v)
    ok("事件常量无缺失" if rtc_events <= live_events else "事件常量有缺失",
       "%d 个事件值" % len(rtc_events))

    # 反向：Live 独有事件常量（多为历史兼容死常量，供清理，不算失败）。
    live_only = sorted(live_events - rtc_events)
    if live_only:
        note("Live 独有事件常量（云端 /rtc 不再发）", ", ".join(repr(x) for x in live_only))

    known_match = re.search(r"KNOWN_EVENTS\s*=\s*frozenset\(\{(.*?)\}\)", live_py, re.S)
    known_names = set(re.findall(r"\bEV_[A-Z0-9_]+", known_match.group(1))) if known_match else set()
    known_events = {live_ev[name] for name in known_names if name in live_ev}
    for value in ("assist.fetch", "input.rejected", "session.injected"):
        (ok if value in known_events else bad)("探针认识下行事件 %r" % value)

    schema = json.loads(read("session.created.schema.json"))
    match = re.search(r"^PROTOCOL_VERSION\s*=\s*(\d+)", proto_py, re.M)
    cloud_version = int(match.group(1)) if match else None
    schema_version = schema.get("properties", {}).get("protocol_version", {}).get("const")
    (ok if schema_version == cloud_version else bad)(
        "握手 Schema 对齐 protocol_version", "%r / %r" % (schema_version, cloud_version))
    required = set(schema.get("required") or [])
    for field in ("capabilities", "rejected_features", "limits"):
        (ok if field in required else bad)("握手 Schema 必填 %s" % field)

    # ---- 2. finish code 对齐 ----
    # /rtc 实际发送面 = session/routers/wsutil/limiter 引用 + limiter 字面量。
    referenced_fin = set(re.findall(r"\bFINISH_[A-Z0-9_]+", session_py))
    referenced_fin |= set(re.findall(r"\bFINISH_[A-Z0-9_]+", routers_py))
    referenced_fin |= set(re.findall(r"\bFINISH_[A-Z0-9_]+", wsutil_py))
    referenced_fin |= set(re.findall(r"\bFINISH_[A-Z0-9_]+", limiter_py))
    rtc_finish = {cloud_fin[n] for n in referenced_fin if n in cloud_fin}
    # limiter.raise_if_busy 直接抛字符串 "rate_limited"，不走 FINISH_RATE_LIMITED 常量。
    if "rate_limited" in limiter_py or "rate_limited" in wsutil_py:
        rtc_finish.add("rate_limited")

    live_fin = const_values(live_py, "FINISH")
    live_finish = set(live_fin.values())

    print("finish code（云端 /rtc 实际会发 → Live 常量）")
    for v in sorted(rtc_finish):
        (ok if v in live_finish else bad)("Live 认识 finish code %r" % v)
    ok("finish code 无缺失" if rtc_finish <= live_finish else "finish code 有缺失",
       "%d 个 code" % len(rtc_finish))

    # 反向：Live 独有 finish code（供清理）。
    fin_only = sorted(live_finish - rtc_finish)
    if fin_only:
        note("Live 独有 finish code", ", ".join(repr(x) for x in fin_only))

    # 云端协议里还有 DeepSeek TTS 门面专属、/rtc 不发的（不算失败，仅提示）。
    declared_only = sorted(set(cloud_fin.values()) - rtc_finish)
    if declared_only:
        note("云端声明但 /rtc 不发（DeepSeek TTS 门面专属）",
             ", ".join(repr(x) for x in declared_only))

    # ---- 3. 编排模式与配置字段 ----
    # `mode` 是 0.9.0 起的字段（rtc.md §4.8）：端侧按 capabilities.modes 决定发不发，
    # 替身网关按同一份字段表收。两边任何一处漂移，直播里就是「发了个没人认的字段」
    # 或者「测试全绿、真网关不认」。
    print("编排模式（rtc.md §4.8）")
    cloud_modes = re.findall(r'"([a-z]+)"',
                             _literal(events_py, r"^MODES = ", "(", ")"))
    cloud_styles = re.findall(r'"([a-z]+)"',
                              _literal(events_py, r"^TRANSLATE_STYLES = ", "(", ")"))
    live_mode_vals = const_values(live_py, "MODE")
    live_style_vals = const_values(live_py, "TRANSLATE_STYLE")
    live_modes = [
        live_mode_vals[name]
        for name in re.findall(r"\bMODE_[A-Z0-9_]+",
                               _literal(live_py, r"^MODES = ", "(", ")"))
        if name in live_mode_vals
    ]
    live_styles = [
        live_style_vals[name]
        for name in re.findall(r"\bTRANSLATE_STYLE_[A-Z0-9_]+",
                               _literal(live_py, r"^TRANSLATE_STYLES = ", "(", ")"))
        if name in live_style_vals
    ]
    (ok if cloud_modes and live_modes == cloud_modes else bad)(
        "Live 的 MODES 与云端一致", "%s / %s" % (cloud_modes, live_modes))
    (ok if cloud_styles and live_styles == cloud_styles else bad)(
        "Live 的 TRANSLATE_STYLES 与云端一致", "%s / %s" % (cloud_styles, live_styles))
    schema_modes = (schema.get("$defs", {}).get("capabilities", {})
                    .get("properties", {}).get("modes", {}).get("items", {}).get("enum"))
    (ok if schema_modes == cloud_modes else bad)(
        "握手 Schema 的 capabilities.modes 与云端一致", "%s" % (schema_modes,))

    cloud_fields = set(re.findall(
        r'"([a-z_]+)"',
        _literal(events_py, r"^SESSION_CONFIG_FIELDS = ", "(", ")")))
    mock_fields = set(re.findall(
        r'"([a-z_]+)"',
        _literal(read("agentic_rtc/mock_server.py"), r"^_CFG_FIELDS = ", "{", "}")))
    missing = sorted(cloud_fields - mock_fields)
    extra = sorted(mock_fields - cloud_fields)
    (ok if not missing else bad)(
        "替身网关认全云端 session.configure 字段",
        ("缺 " + ", ".join(missing)) if missing else "%d 个字段" % len(cloud_fields))
    (ok if not extra else bad)(
        "替身网关没有云端不认的配置字段",
        ("多 " + ", ".join(extra)) if extra else "")

    print("-" * 56)
    print("%d 通过，%d 失败，%d 提示" % (len(OK), len(BAD), len(NOTE)))
    return 0 if not BAD else 1


def _literal(src: str, pattern: str, open_ch: str, close_ch: str) -> str:
    """取 `pattern` 匹配之后第一对配对的括号/花括号内容（解析常量字面量用）。

    pattern 是正则并且必须锚定行首（`^MODES = `）：`INPUT_MODES = ` 这类
    子串会让 find 误命中。
    """
    m = re.search(pattern, src, re.M)
    if not m:
        return ""
    i = src.find(open_ch, m.end())
    if i < 0:
        return ""
    depth = 0
    for j in range(i, len(src)):
        if src[j] == open_ch:
            depth += 1
        elif src[j] == close_ch:
            depth -= 1
            if depth == 0:
                return src[i + 1:j]
    return ""


if __name__ == "__main__":
    raise SystemExit(main())
