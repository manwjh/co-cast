# -*- coding: utf-8 -*-
"""场景断言：只做可判定的硬不变量，不猜 LLM 文风。"""

from __future__ import annotations


def _first(events, typ):
    for e in events:
        if e.get("type") == typ:
            return e
    return None


def _all(events, typ, **fields):
    return [e for e in events if e.get("type") == typ
            and all(e.get(k) == v for k, v in fields.items())]


def check(scenario: dict, client, health_before: dict, health_after: dict,
          log_text: str) -> list[dict]:
    exp = scenario.get("expect") or {}
    ev = client.events
    out = []

    def case(name, cond, detail=""):
        out.append({"name": name, "ok": bool(cond), "detail": str(detail)[:200]})

    turns = len(_all(ev, "turn", state="start"))
    if "turns" in exp:
        case("turn 数 = %s" % exp["turns"], turns == int(exp["turns"]), turns)
    if "turn_min" in exp:
        case("turn 数 >= %s" % exp["turn_min"], turns >= int(exp["turn_min"]), turns)

    done = _all(ev, "ai_done")
    if "ai_done_min" in exp:
        case("ai_done >= %s" % exp["ai_done_min"], len(done) >= int(exp["ai_done_min"]),
             len(done))
    if exp.get("canceled"):
        case("ai_done 带 canceled", any(d.get("canceled") for d in done), done[:3])

    joined = client.text()
    for needle in exp.get("ai_text_contains") or []:
        case("回答包含 %r" % needle, needle in joined, joined[:80])

    if "audio_bytes_min" in exp:
        case("下行音频 >= %s" % exp["audio_bytes_min"],
             len(client.down) >= int(exp["audio_bytes_min"]), len(client.down))
    if exp.get("no_audio"):
        case("没有下行音频", len(client.down) == 0, len(client.down))

    if exp.get("decide"):
        case("none 宽限后发 decide", any(e.get("type") == "decide" for e in ev), "")
    if exp.get("interrupted"):
        case("收到 interrupted", any(e.get("type") == "interrupted" for e in ev), "")
    if exp.get("no_interrupted"):
        case("没收到 interrupted", not any(e.get("type") == "interrupted" for e in ev), "")

    if exp.get("finish_text"):
        case("收到定稿转写", any(e.get("type") == "asr" and e.get("final") for e in ev), "")

    for typ in exp.get("events_include") or []:
        case("事件包含 %s" % typ, any(e.get("type") == typ for e in ev), "")

    # 应答延迟：定稿转写 -> 开轮
    max_ms = exp.get("max_asr_to_turn_ms")
    if max_ms is not None:
        a = next((e for e in ev if e.get("type") == "asr" and e.get("final")), None)
        t = _first(ev, "turn")
        if a is not None and t is not None:
            dt = (t["_t"] - a["_t"]) * 1000.0
            case("定稿→开轮 <= %sms" % max_ms, dt <= float(max_ms), "%.0fms" % dt)

    # 半双工/连接态
    up_after = (health_after or {}).get("uplink") or {}
    if exp.get("turn_state_after"):
        case("回合态回位 %s" % exp["turn_state_after"],
             up_after.get("turn_state") == exp["turn_state_after"],
             up_after.get("turn_state"))
    if exp.get("no_stream"):
        case("常开流未建立（符合预期）", not bool((health_after or {}).get("stream")),
             (health_after or {}).get("stream"))
    elif (health_after or {}).get("stream") is False:
        case("常开流仍在", False, health_after.get("stream"))
    if "uplink_pushed_min" in exp:
        case("上行确实送达引擎",
             int(up_after.get("pushed") or 0) >= int(exp["uplink_pushed_min"]),
             up_after.get("pushed"))

    for needle in exp.get("log_contains") or []:
        case("日志包含 %r" % needle, needle in log_text, "")
    for needle in exp.get("log_not_contains") or []:
        case("日志不含 %r" % needle, needle not in log_text, "")

    if exp.get("no_error_log", True):
        bad = [l for l in log_text.splitlines()
               if (" ERROR " in l or "Traceback" in l or "[ERROR]" in l)]
        case("日志无 ERROR", not bad, bad[:1])

    return out
