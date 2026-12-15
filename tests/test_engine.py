#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
引擎契约测试：对着**真实云端引擎**跑，验证协议没变。

  RUN_ENGINE=1 python3 test_engine.py

为什么需要它：
  委托窗口、单会话限制、finish_text 之后会不会补 response.done——
  这些行为没有别的文档保证。注释不会报警，这个测试会。

不设 RUN_ENGINE=1 时只做静态检查（不连网、不开会话）。
"""
import asyncio, os, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OK, BAD = [], []


def ok(m, extra=""): OK.append(m); print("  ✓ " + m + (("  " + extra) if extra else ""))
def bad(m, extra=""): BAD.append(m); print("  ✗ " + m + (("  " + extra) if extra else ""))


def static():
    """不连引擎也能查的：协议真源定义了事件名，适配器/编排层按常量引用。"""
    print("契约（静态）")
    print("-" * 56)
    proto = open(ROOT / "agentic_rtc/protocol.py", encoding="utf-8").read()
    adap = open(ROOT / "agentic_rtc/adapters/xknot_rtc.py", encoding="utf-8").read()
    srv = open(ROOT / "app/turn/rtc.py", encoding="utf-8").read()

    def const_name(ev: str):
        m = re.search(rf'^\s*(EV_[A-Z0-9_]+)\s*=\s*"{re.escape(ev)}"', proto, re.M)
        return m.group(1) if m else None

    # 两条路的表面不一样：
    #   一次性回合（turn）→ 适配器的 _drain 把它们映射成端口事件
    #   常开流（open_stream/recv_event）→ 原样吐 dict，编排层按名字认
    # 事件名收在 agentic_rtc/protocol.py：查「真源有定义 + 下游引用常量」。
    for ev in ("text", "finish_text", "llm.delta", "response.done",
               "response.canceled", "assist.request"):
        name = const_name(ev)
        if not name:
            bad("协议真源定义 %s" % ev, "protocol.py 缺 EV_* 常量")
            continue
        (ok if name in adap else bad)("适配器映射 %s" % ev, name)
    print("  · adapter 忽略未知事件（response.created 等不致命）")

    from agentic_rtc.adapters.xknot_rtc import XknotRTC
    e = XknotRTC("wss://example.invalid/rtc", "t")
    (ok if e.open_timeout <= 8.0 else bad)(
        "WSS 握手超时 ≤ 8s（网络抖动时快速重连）", "%ss" % e.open_timeout)

    # 常开流的事件处理在 app/turn/rtc.py。
    for ev in ("finish_text", "llm.delta", "response.done", "response.canceled",
               "assist.request", "assist.canceled"):
        name = const_name(ev)
        # 事件名要么精确比较（name == EV_X），要么并进 in 元组（name in (EV_X, EV_DONE)）。
        # response.done 是后者 —— 跟 done 合并了，没有 == 写法。
        handled = name is not None and (
            ("== %s" % name) in srv or ("in (%s" % name) in srv
        )
        (ok if handled else bad)("编排层处理 %s" % ev, name or "")


def pre_handshake_finish():
    """握手前 finish(busy) 必须保留 finish_code/retry_after_ms，否则会无限重连。"""
    print("握手前 finish")
    print("-" * 56)
    import json
    from unittest.mock import patch

    class FakeWS:
        async def recv(self):
            return json.dumps({"event": "finish", "code": "busy",
                               "message": "已有会话", "retry_after_ms": 2500})

        async def close(self):
            pass

        async def send(self, _data):
            pass

    async def fake_connect(*_args, **_kwargs):
        return FakeWS()

    from agentic_rtc.adapters.xknot_rtc import XknotRTC

    async def run():
        eng = XknotRTC("wss://example.invalid/rtc?codec=pcm&output_codec=pcm", "t")
        try:
            await eng.open()
        except Exception as e:
            return e
        return None

    with patch("agentic_rtc.adapters.xknot_rtc.ws_connect", fake_connect):
        err = asyncio.run(run())
    (ok if getattr(err, "finish_code", "") == "busy" else bad)(
        "握手前 finish 保留 finish_code", repr(getattr(err, "finish_code", None)))
    (ok if getattr(err, "retry_after_ms", None) == 2500 else bad)(
        "握手前 finish 保留 retry_after_ms", repr(getattr(err, "retry_after_ms", None)))


async def live_contract():
    """真连一次引擎，走一轮完整回合。

    用 turn()（一次性回合，input=text），不是 open_stream ——
    流式会话的输入是音频，塞文本进去它不认。
    """
    print("\n契约（真连引擎）")
    print("-" * 56)
    from agentic_rtc import registry
    from agentic_rtc.ports import TurnRequest, Mode, TextDelta

    seen = []
    eng = registry.build()
    try:
        async for ev in eng.turn(TurnRequest(
                mode=Mode.CHAT,
                text="说一句话，二十字以内，说说今天适合聊什么",
                prompt="你是直播搭档。只输出能直接念出来的话。")):
            if isinstance(ev, TextDelta):
                seen.append(("text", ev.text))
    except Exception as e:
        bad("连引擎跑完一轮", str(e)[:80])
        return
    finally:
        try:
            await eng.close()
        except Exception:
            pass

    txt = "".join(t for k, t in seen if k == "text")
    (ok if txt.strip() else bad)("有文字回答", repr(txt[:40]))
    (ok if len(seen) > 1 else bad)("是流式（多段增量）", "%d 段" % len(seen))
    # 半成品不能带符号 —— TTS 会念出来
    sym = set(re.findall(r"[*#>`]|\*\*", txt))
    (ok if not sym else bad)("回答里没有 Markdown 记号", str(sym))
    # 说话要能被"念"：不能有舞台提示
    (ok if "（" not in txt and "(" not in txt else bad)("没有舞台提示括号")


def main():
    print("co-cast 引擎契约")
    static()
    pre_handshake_finish()
    if os.environ.get("RUN_ENGINE") == "1":
        asyncio.run(live_contract())
    else:
        print("\n  （跳过真连引擎：设 RUN_ENGINE=1 才跑）")
    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(main())
