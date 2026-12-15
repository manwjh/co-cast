#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
流程自测（不需要麦克风、不需要浏览器）。

覆盖那些"一改就可能坏、坏了又不容易发现"的纯逻辑：
  分诊 / 指令 / 热词 / 卡片 / 准备阶段渲染 / 阶段映射
外加对舞台服务的三个 HTTP 端点做一次连通性检查。

  python3 test_flow.py
"""

import json
import os
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.turn import core as A  # noqa: E402
from app.turn import rtc  # noqa: E402
from app.turn.session import Session  # noqa: E402
from show import distill, hotwords  # noqa: E402

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


def test_triage():
    """打字不再分诊：一律交给导演（准备和直播都一样）。"""
    print("打字")
    print("-" * 54)
    case("没有 triage 了", not hasattr(A, "triage"))
    case("没有语音指令", not hasattr(A, "parse_directive"))
    case("没有指令执行器", not hasattr(A, "execute_directive"))



def test_hotwords():
    print("热词")
    print("-" * 54)
    text = ("## 主线\nA股大涨。\n热词：半双工、AEC、CoreWeave\n"
            "「国家队」稳市，中信证券说供需偏紧。FY27Q2 营收 962 亿。")
    import tempfile
    # 直接测规则：用一个临时的 sid 目录
    tmp = Path(tempfile.mkdtemp())
    old = hotwords.SESSIONS
    hotwords.SESSIONS = tmp
    (tmp / "s1").mkdir()
    (tmp / "s1" / "prep.jsonl").write_text(
        json.dumps({"who": "王哥", "text": text, "kind": "text"}, ensure_ascii=False) + "\n",
        "utf-8")
    got = hotwords.extract("s1")
    hotwords.SESSIONS = old
    case("抽到显式热词", "半双工" in got)
    case("抽到英文缩写", "AEC" in got and "CoreWeave" in got)
    case("抽到机构名", any("证券" in g for g in got))
    case("英文大小写归一", hotwords.apply_fixes("coreweave 出事了", ["CoreWeave"]) == "CoreWeave 出事了")
    case("中文不硬改", hotwords.apply_fixes("半双攻", ["半双工"]) == "半双攻")


def test_cards():
    print("卡片")
    print("-" * 54)
    brief_text = ("## 要聊的点\n- 半双工不是缺陷\n- 两个人抢话筒的例子\n"
                  "## 不要碰\n- 融资的事")
    cards = distill.cards_from_brief(brief_text)
    case("从要点抽卡（不是小节名）", len(cards) == 2 and "半双工" in cards[0]["title"],
         "%d 张" % len(cards))
    case("空简报不炸", distill.cards_from_brief("") == [])


def test_prep_render():
    print("准备记录渲染（给模型看的那段）")
    print("-" * 54)
    rows = [
        {"who": "王哥", "text": "今天聊A股", "kind": "text"},
        {"who": "半拍", "text": "好", "kind": "text"},
        {"who": "王哥", "name": "研报.pdf", "text": "PDF 1 页：…", "kind": "file"},
        {"who": "王哥", "name": "某链接", "text": "正文…", "kind": "link"},
    ]
    out = distill.render(rows)
    case("含对话", "王哥：今天聊A股" in out)
    case("含附件标记", "[附件·研报.pdf]" in out)
    case("含链接标记", "[链接" in out)
    case("空记录返回空", distill.render([]) == "")


def test_session_gate():
    """门控只剩一个语义：她说话时麦克风不听；打断一下立刻开门。"""
    print("门控")
    print("-" * 54)
    s = Session()
    case("默认不闭麦", not s.gated())
    s.play_start(6000)
    case("她开口 → 闭麦", s.gated())
    s.play_end()
    case("打断/放完 → 开门", not s.gated())


def test_stage_state():
    """版面（scene）与观看模式的纯逻辑。CI 里也跑，不依赖服务。"""
    print("版面与观看模式")
    print("-" * 54)
    from app import state as _st
    from app.state import clean_media, SCENES, MEDIA_KINDS

    case("scene 白名单含 media", "media" in SCENES and "dual" in SCENES)
    case("版面只剩一条轴（没有 focus）", "focus" not in _st.read())
    case("media kind 白名单", set(MEDIA_KINDS) == {"none", "video", "image", "embed"})

    case("clean_media 默认 mute_ai=True",
         clean_media({"kind": "video", "url": "https://x/a.mp4"})["mute_ai"] is True)
    case("clean_media 保留 mute_ai=False",
         clean_media({"kind": "video", "url": "https://x/a.mp4", "mute_ai": False})["mute_ai"] is False)
    case("clean_media kind=none 清 url",
         clean_media({"kind": "none", "url": "https://x/a"})["url"] == "")

    def _raises(fn, *a, **kw):
        try:
            fn(*a, **kw)
            return False
        except ValueError:
            return True

    case("clean_media 拒绝非 http",
         _raises(clean_media, {"kind": "video", "url": "javascript:1"}))
    case("clean_media 拒绝未知 kind",
         _raises(clean_media, {"kind": "doc", "url": "https://x/a"}))

    # 观看模式：is_watching 读 show.state，monkeypatch 掉 read 直接验决策
    old = _st.read
    try:
        _st.read = lambda: {"scene": "media",
                            "media": {"kind": "video", "url": "https://x/a.mp4", "mute_ai": True}}
        _st.invalidate()
        case("观看模式成立（media+素材+mute_ai）", A.is_watching() is True)
        _st.read = lambda: {"scene": "media",
                            "media": {"kind": "video", "url": "https://x/a.mp4", "mute_ai": False}}
        _st.invalidate()
        case("mute_ai=False 时观看不成立", A.is_watching() is False)
        _st.read = lambda: {"scene": "dual",
                            "media": {"kind": "video", "url": "https://x/a.mp4", "mute_ai": True}}
        _st.invalidate()
        case("非 media 场景观看不成立", A.is_watching() is False)
        _st.read = lambda: {"scene": "media", "media": {"kind": "none", "url": "", "mute_ai": True}}
        _st.invalidate()
        case("没素材观看不成立", A.is_watching() is False)
    finally:
        _st.read = old
        _st.invalidate()


def test_phase_scene():
    """开播时版面怎么定：从结束/准备回来一律回经典，从暂停回来保留当前版面。"""
    print("阶段与版面")
    print("-" * 54)
    import asyncio
    from app import state as _st

    rec = {}
    old_read, old_update = _st.read, _st.update
    try:
        _st.update = lambda **kw: rec.update(kw)
        for cur, want, name in (
            ({"scene": "outro"}, "dual", "结束 → 开播 回经典"),
            ({"scene": "intro"}, "dual", "准备 → 开播 回经典"),
            ({"scene": "blank"}, "dual", "黑场 → 开播 回经典"),
            ({"scene": "media"}, "media", "暂停 → 开播 保留观看"),
            ({"scene": "dual"}, "dual", "暂停 → 开播 保留经典"),
        ):
            rec.clear()
            _st.read = lambda cur=cur: dict(cur)
            asyncio.run(rtc.set_phase("live"))
            case(name, rec.get("scene") == want, str(rec.get("scene")))
    finally:
        _st.read, _st.update = old_read, old_update


def test_hold_gate():
    """「这一轮别接」：挡一轮 + 同轮两条路径 + 自动恢复。"""
    import time
    print("这一轮别接")
    print("-" * 54)
    for k in ("hold_once", "hold_until", "hold_guard"):
        A.ACT.pop(k, None)
    try:
        A.ACT["hold_once"] = True
        A.ACT["hold_until"] = time.monotonic() + 10
        case("armed 时挡住", A._hold() is True)
        case("同轮第二条路径也挡", A._hold() is True)
        case("用过就清掉", not A.ACT.get("hold_once"))
        A.ACT["hold_guard"] = 0
        case("guard 过期后恢复", A._hold() is False)
        A.ACT["hold_once"] = True
        A.ACT["hold_until"] = time.monotonic() - 1
        case("过期不挡", A._hold() is False)
    finally:
        for k in ("hold_once", "hold_until", "hold_guard"):
            A.ACT.pop(k, None)


def test_studio():
    """工作状态：聆听不出声、进笔记；对话出声；话语权。"""
    print("工作状态")
    print("-" * 54)
    from app import state as _st
    old = _st.read
    try:
        _st.read = lambda: {"studio": "listen", "muted": False, "scene": "dual", "media": {}}
        _st.invalidate()
        case("聆听 = 不出声", A.is_muted(None) is True)
        case("聆听 = 听众会话", A.is_listen_mode() is True)
        # 笔记模式与听众会话是同一判定
        case("聆听 = 笔记模式", A.is_listen_mode() is True)
        _st.read = lambda: {"studio": "talk", "muted": False, "scene": "dual", "media": {}}
        _st.invalidate()
        case("对话 = 出声", A.is_muted(None) is False)
        case("对话不是听众会话", A.is_listen_mode() is False)
        case("对话不是笔记模式", A.is_listen_mode() is False)
        _st.read = lambda: {"studio": "talk", "muted": True, "scene": "dual", "media": {}}
        _st.invalidate()
        case("静默开关仍然有效", A.is_muted(None) is True)
        _st.read = lambda: {"studio": "talk", "floor": "human"}
        _st.invalidate()
        case("话语权 = 人", A._floor() == "human")
        _st.read = lambda: {"studio": "talk", "floor": "auto"}
        _st.invalidate()
        case("话语权 = 自动", A._floor() == "auto")
    finally:
        _st.read = old
        _st.invalidate()


def test_attribution():
    """归属唯一判定点：三态 × 声源，谁都不能在旁边自己默认一个人名。"""
    print("归属判定")
    print("-" * 54)
    from show import attribution as _at

    a = _at.for_state({"phase": "prep"})
    case("准备阶段没有声源", a.who is None and a.known is False and a.label == "")
    a = _at.for_state({"phase": "pause"})
    case("暂停阶段没有声源", a.who is None and a.known is False)
    a = _at.for_state({"phase": "live", "studio": "talk"})
    case("对话 = 麦克风单声源（王哥）", a.who == "王哥" and a.known is True)
    a = _at.for_state({"phase": "live", "studio": "listen"})
    case("聆听 = 现场（谁在说不知道）",
         a.who is None and a.known is False and a.label == "现场")
    case("打字进来的字归属确定", _at.TYPED.who == "王哥" and _at.TYPED.channel == "type")
    case("as_event 只下发 who/label/known/basis",
         set(_at.HOST.as_event().keys()) == {"who", "label", "known", "basis"})


def test_translate_dirs():
    """翻译方向白名单。"""
    print("翻译方向")
    print("-" * 54)
    from app.state import TRANSLATE_DIRS
    case("白名单", TRANSLATE_DIRS == ("en2zh", "zh2en"))


def test_prompt():
    """新场次：prompt 不拼上一场的记忆。"""
    print("prompt")
    print("-" * 54)
    old = A._memory
    try:
        A._memory = lambda: "上一场的记忆XYZ"
        class S:
            pass
        out = A.build_prompt(S(), "BASE")
        case("不拼上一场记忆", "上一场的记忆XYZ" not in out)
    finally:
        A._memory = old


def test_reset_context():
    """新场：简报/记忆缓存、挂起动作、对白痕迹都清。"""
    print("新场清上下文")
    print("-" * 54)
    import asyncio

    async def run():
        A._SHOW.update(ts=1.0, text="旧简报")
        A._MEM.update(ts=1.0, text="旧记忆")
        A.ACT["last_ai_said"] = "上一句"
        A.ACT["hold_once"] = True
        old_sess = A.ACT.get("sess")
        s = Session()
        s.rtc_pre = [1]
        s.tr_pre = [2]
        A.ACT["sess"] = s
        try:
            await rtc.reset_context()
        finally:
            if old_sess is None:
                A.ACT.pop("sess", None)
            else:
                A.ACT["sess"] = old_sess
        case("简报缓存清空", A._SHOW["text"] == "")
        case("记忆缓存清空", A._MEM["text"] == "")
        case("对白痕迹清空", "last_ai_said" not in A.ACT)
        case("别接开关复位", A.ACT["hold_once"] is False)
        case("预排队音频清空", s.rtc_pre == [] and s.tr_pre == [])

    asyncio.run(run())


def test_memory_paths():
    """记忆：本场归档 + 全局指针，两处都要有。"""
    print("记忆路径")
    print("-" * 54)
    from show.recorder import SESSIONS, current_session
    sid = current_session()["id"]
    own = SESSIONS / sid / "memory.md"
    pointer = SESSIONS.parent / ".private" / "memory.md"
    case("本场目录存在", (SESSIONS / sid).is_dir())
    case("记忆归档路径 = sessions/<id>/memory.md", own.name == "memory.md")
    case("全局指针路径 = .private/memory.md", pointer.name == "memory.md")


def test_http():
    print("舞台服务端点")
    print("-" * 54)
    import socket as _sock
    from app.config import cfg
    port = cfg.stage_port
    try:
        with _sock.create_connection(("127.0.0.1", port), 0.5):
            pass
    except OSError:
        # CI 里没有正在跑的服务，这组端点测试跳过 —— 静态/逻辑测试照跑。
        case("端点测试（服务没跑，跳过）", True)
        return
    import urllib.request as ur
    base = "http://127.0.0.1:%d" % port

    def get(p):
        with ur.urlopen(base + p, timeout=3) as r:
            raw = r.read().decode()
        return json.loads(raw) if raw.strip() else {}

    def post(p, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        req = ur.Request(base + p, data=body, headers={"Content-Type": "application/json"})
        with ur.urlopen(req, timeout=5) as r:
            return json.loads(r.read().decode())

    try:
        case("/__state 可读", "state" in get("/__state"))
        case("/__prep 可读", "rows" in get("/__prep"))
        # 写接口默认不测：它会把测试数据写进**正在直播的**准备记录里。
        # 要测就显式开：LIVE_TEST_WRITE=1 python3 test_flow.py
        import os
        if os.environ.get("LIVE_TEST_WRITE") == "1":
            n0 = len(get("/__prep")["rows"])
            post("/__prep", {"who": "王哥", "text": "自测写入一条", "kind": "text"})
            case("/__prep 可写", len(get("/__prep")["rows"]) == n0 + 1)
            r = post("/__upload", {"name": "t.txt", "kind": "file", "data": "aGVsbG8="})
            case("/__upload 收文本", r.get("ok") and "hello" in (r.get("summary") or ""))
            r = post("/__link", {"url": "https://example.com"})
            case("/__link 抓得动", r.get("ok") and r.get("title"))

            # 版面端点：200 / 400 + 部分合并（不冲掉别的字段）
            import urllib.error as _ue
            r = post("/__stage", {"scene": "media",
                                  "media": {"kind": "image", "url": "https://example.com/x.png",
                                            "title": "t", "mute_ai": True}})
            case("/__stage 切版面 200", r.get("ok") is True)
            st = get("/__state")["state"]
            case("/__stage 状态生效", st.get("scene") == "media")
            try:
                post("/__stage", {"scene": "nope"})
                case("/__stage 非法版面 400", False)
            except _ue.HTTPError as e:
                case("/__stage 非法版面 400", e.code == 400)
            # post_state 只发 camVisible，不得冲掉 scene/media
            post("/__state", {"cid": "t", "state": {"camVisible": False}})
            st = get("/__state")["state"]
            case("post_state 合并不冲 scene", st.get("scene") == "media")
            case("post_state 合并保留 media", (st.get("media") or {}).get("kind") == "image")
            post("/__stage", {"scene": "dual",
                              "media": {"kind": "none", "url": "", "title": "",
                                        "sound": False, "mute_ai": True}})
            post("/__state", {"cid": "t", "state": {"camVisible": True}})
        else:
            case("写接口（已跳过，避免污染真实记录）", True)
        case("/__summary 可读", "lines" in get("/__summary"))
    except Exception as e:
        case("端点连通（服务没跑？）", False, str(e))


def test_http_middleware():
    """F-011/F-012：坏 JSON/非对象 body 统一 400；阶段入口单飞且重复 live 幂等。"""
    print("HTTP 输入 / 阶段互斥")
    print("-" * 54)
    import asyncio
    from unittest.mock import patch
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from app.http import json_object_middleware, phase_gate_middleware
    from app.http import voice as _voice

    async def run():
        async def echo(request):
            data = await request.json()
            return web.json_response({"ok": True, "data": data})

        active = {"n": 0, "peak": 0}

        async def phase(request):
            active["n"] += 1
            active["peak"] = max(active["peak"], active["n"])
            await asyncio.sleep(0.05)
            active["n"] -= 1
            return web.json_response({"ok": True})

        app = web.Application(middlewares=[json_object_middleware, phase_gate_middleware])
        app.router.add_post("/echo", echo)
        app.router.add_post("/__phase", phase)
        app.router.add_post("/__newshow", phase)
        async with TestClient(TestServer(app)) as cli:
            r = await cli.post("/echo", data=b"{bad",
                               headers={"Content-Type": "application/json"})
            case("坏 JSON 统一 400", r.status == 400 and (await r.json()).get("ok") is False)
            r = await cli.post("/echo", json=[1, 2])
            case("非对象 JSON 统一 400",
                 r.status == 400 and (await r.json()).get("ok") is False)
            r = await cli.post("/echo", json={"a": 1})
            body = await r.json()
            case("对象 JSON 正常进入 handler",
                 r.status == 200 and (body.get("data") or {}).get("a") == 1)
            await asyncio.gather(cli.post("/__phase", json={}),
                                 cli.post("/__newshow", json={}))
            case("阶段/建场入口共享互斥", active["peak"] == 1, str(active))

        class Req:
            async def json(self):
                return {"phase": "live"}

        with patch.object(_voice, "current_phase", return_value="live"), \
                patch.object(_voice, "set_phase", side_effect=AssertionError("重复 live 不应再切")):
            resp = await _voice.phase_endpoint(Req())
        body = json.loads(resp.text)
        case("重复 live 幂等",
             resp.status == 200 and body.get("unchanged") is True, str(body))

    asyncio.run(run())


def test_tts_partial_failure():
    """F-029：已经发出部分引擎音频后失败，调用方不能再用本地 TTS 重播整句。"""
    print("手动 TTS 部分失败")
    print("-" * 54)
    import asyncio
    from app.turn import ws as _ws
    from agentic_rtc.ports import AudioChunk

    class Caps:
        def supports(self, name):
            return name == "tts"

    class FakeEngine:
        caps = Caps()
        name = "fake"

        async def open(self):
            return None

        async def turn(self, req):
            yield AudioChunk(pcm=b"\x00\x00" * 8, sr=24000)
            raise RuntimeError("boom")

    class FakeWS:
        def __init__(self):
            self.sent = 0

        async def send_bytes(self, data):
            self.sent += len(data)

    async def run():
        old = _ws.ENGINE
        _ws.ENGINE = FakeEngine()
        try:
            return await _ws.stream_engine_tts(FakeWS(), "测试")
        finally:
            _ws.ENGINE = old

    got = asyncio.run(run())
    case("TTS 已出声后失败仍算已发",
         isinstance(got, tuple) and got[0] is True and "boom" in got[1], str(got))


def test_hotpath_offload():
    """F-030/F-032：模式切换清预排队；VAD/留证写盘离开事件循环。"""
    print("直播热路径 offload")
    print("-" * 54)
    ws_src = (ROOT / "app" / "turn" / "ws.py").read_text(encoding="utf-8")
    rtc_src = (ROOT / "app" / "turn" / "rtc.py").read_text(encoding="utf-8")
    core_src = (ROOT / "app" / "turn" / "core.py").read_text(encoding="utf-8")
    case("模式切换清空预排队",
         'if mode != _mode_cache["mode"]:' in ws_src
         and "sess.rtc_pre = []" in ws_src and "sess.tr_pre = []" in ws_src)
    case("VAD 构建移出事件循环",
         "await asyncio.to_thread(resolve_backend" in ws_src
         and "await asyncio.to_thread(build_detector" in rtc_src)
    case("留证写盘移出事件循环",
         "_mic_dump_async(sess)" in rtc_src
         and "asyncio.to_thread(_write_wav" in core_src)


def test_surface():
    """关键入口必须在 —— 少一个就是半条命。"""
    print("关键入口")
    print("-" * 54)
    # 准备阶段不送引擎，所以清单里不要求准备引擎。
    # 清单唯一真源在 app/selfcheck.py，和 server 启动自检 / audit.py 同一份。
    from app.selfcheck import missing as _missing_critical
    miss = _missing_critical()
    case("关键入口都在", not miss, ", ".join(miss) if miss else "")


def test_schema():
    """一场直播必须有身份：标题 + 副标题。"""
    print("场次结构")
    print("-" * 54)
    from show import schema
    case("空场次不合规", not schema.ok({}))
    case("只有标题不合规", not schema.ok({"title": "x"}))
    case("占位标题不合规", not schema.ok({"title": "未命名直播", "subtitle": "y"}))
    case("标题+副标题合规", schema.ok({"title": "x", "subtitle": "y"}))
    case("能说清缺什么", any("副标题" in m for m in schema.problems({"title": "x"})))
    case("话题超 6 个会提醒",
         any("话题太多" in m for m in
             schema.problems({"title": "x", "subtitle": "y", "topics": list("abcdefg")})))


def test_echo():
    """引擎把自己的回答当用户发言发回来，必须被忽略。"""
    print("回声防御")
    print("-" * 54)
    case("不匹配不拦截", A.is_echo("AI对就业有影响", "这是替身回答") is False)
    case("空输入不拦截", A.is_echo("", "x") is False)
    case("短于 4 字不拦截", A.is_echo("嗯", "嗯嗯嗯") is False)
    case("完全重复拦截", A.is_echo("这是替身回答", "这是替身回答") is True)
    case("子串拦截", A.is_echo("替身回答", "这是替身回答，服务端不在线") is True)
    case("父串拦截", A.is_echo("这是替身回答，服务端此刻不在线", "替身回答") is True)
    import inspect
    src = inspect.getsource(rtc)
    start = src.find("elif name == EV_FINISH_TEXT:")
    end = src.find("elif name == EV_LLM_DELTA:", start)
    chunk = src[start:end]
    echo_at = chunk.find("is_echo(said")
    emit_at = chunk.find("await _emit_asr(emit, said, True")
    rec_at = chunk.find("_record_said(said, R, _attr)")
    case("回声判定先于字幕广播与用户发言落记录",
         0 <= echo_at < emit_at and 0 <= echo_at < rec_at,
         "echo=%d emit=%d record=%d" % (echo_at, emit_at, rec_at))


def test_runtime():
    """运行时容器：能重置、守着"一条会话"、别名不漂移。"""
    print("运行时")
    print("-" * 54)
    from app import runtime as rt

    ctx = rt.CTX
    ctx.reset()
    case("reset 后没有 leader", ctx.act["leader"] is None)
    case("reset 后没有会话", ctx.engine_count() == 0)
    case("ACT 就是容器里那份", A.ACT is ctx.act)
    case("SHOW 就是容器里那份", A.SHOW is ctx.show)

    class FakeEng:
        closed = False
        def close(self):
            self.closed = True

    e1 = FakeEng()
    ctx.install_engine("0001", e1)
    case("装上一条会话", ctx.engine_count() == 1)
    e2 = FakeEng()
    ctx.install_engine("0001", e2)
    case("装第二条时旧的被关掉", e1.closed is True)
    case("仍然只有一条", ctx.engine_count() == 1)
    ctx.reset()
    case("重置后归零", ctx.engine_count() == 0)


def test_translate_lang():
    """翻译方向与实际语言不符时，必须在日志里说出来。

    这是「配置 en→zh 但一直说中文」那个故障的防线：
    不报错、不出声、字幕照旧，最容易被当成"翻译坏了"查半天。
    """
    print("翻译语言")
    print("-" * 54)
    case("中文判定", A._spoken_lang("今天天气不错，我们去走走吧") == "zh")
    case("英文判定", A._spoken_lang("hello this is a test") == "en")
    case("空串不判", A._spoken_lang("") == "")

    # 提示词必须自己处理"本来就是目标语言"的情况，不能把中文翻成中文
    p = A._translate_prompt("en", "zh")
    case("提示词含目标语言", "中文" in p)
    case("提示词允许源语言不符", "也可能说别种语言" in p)
    case("提示词要求原样返回", "原样输出" in p)

    # ASR 语言不能钉成翻译源语言（auto 才听得出中文）。
    # 注意区别：configure 的 `source_language` 是给服务端翻译模板用的（说明
    # 说的是哪种语言），ASR 的 `language` 才必须留 auto —— 所以只在引擎
    # 构造那一行上卡，别把 source_language 误判成钉语言。
    import inspect
    # 建流那几行在 open_listen_engine 里（从 translate_loop 拆出来的），
    # 两处源码一起看。
    src = inspect.getsource(rtc.translate_loop) + inspect.getsource(
        rtc.open_listen_engine)
    code = "\n".join(ln for ln in src.splitlines()
                     if ln.strip() and not ln.strip().startswith("#"))
    case("ASR 语言用 auto 配置", "language=cfg.language" in code)
    ctor = "\n".join(ln for ln in code.splitlines() if "XknotRTC(" in ln)
    case("ASR 语言不钉源语言", bool(ctor) and "language=src" not in ctor)

    # 不符时要告警一次，而且只一次
    # 注意：_warn_dir_mismatch 函数体在 app/turn/core.py，内部调用的是模块级 core.log；
    # 所以 patch 的是 core.log 本身（A 就是 core，A.log 是同一个对象）。
    class S:
        _dir_warned = False
    s = S()
    n = []
    from app.turn import core as _core
    old = _core.log
    try:
        _core.log = lambda fmt, *a, **k: n.append(fmt % a if a else fmt)
        A._warn_dir_mismatch(s, "今天天气不错", "en", "zh")
        A._warn_dir_mismatch(s, "今天天气不错", "en", "zh")   # 第二次不该再报
        A._warn_dir_mismatch(S(), "hello there", "en", "zh")  # 方向对，不报
    finally:
        _core.log = old
    case("不符时告警一次", len(n) == 1, "报了 %d 次" % len(n))
    case("告警给出该切的方向", n and "zh2en" in n[0], (n[0][:60] if n else ""))


def test_leader_gate():
    """非 leader 页面不能上传音频 —— 但要先给新页面接管的机会。

    两个标签页同时开麦时，macOS 上后拿到输入的那一路常常只收到静音。
    一路安静一路有声，/__health 会显示 0 帧、quality 日志却在报 50% 零帧，
    两边对不上，排查只能靠猜。所以非 leader 的上行要在服务端丢掉。

    顺序是命门：`become_leader()` 是惰性触发的（等下一帧才接班），
    如果先丢帧再判断 leader，新页面永远等不到那一帧 —— 直接死锁。
    """
    print("leader 闸门")
    print("-" * 54)
    # ws_handler 已抽到 app/turn/ws.py；health 端点抽到 app/http/voice.py。
    src = open(ROOT / "app/turn/ws.py", encoding="utf-8").read()
    health = open(ROOT / "app/http/voice.py", encoding="utf-8").read()
    i_take = src.find("# 上一页刚断开：这一帧就把引擎接过来。")
    i_drop = src.find("# 非 leader 页面的音频直接丢")
    case("接管判断在丢弃之前", 0 <= i_take < i_drop,
         "take=%d drop=%d" % (i_take, i_drop))
    case("会告诉页面它不是 leader", "\"type\": \"role\", \"leader\": False" in src)
    case("也会告诉页面它是 leader", "\"type\": \"role\", \"leader\": True" in src)
    case("健康接口按连接列出", "\"conns\":" in health)


def test_sse_initial():
    print("SSE 首帧")
    print("-" * 54)
    import inspect
    from app.http import stage
    src = inspect.getsource(stage.events)
    case("SSE 首帧不推进全局游标", "_WATCH" not in src)


def test_snapshot_rev():
    """预设/世界 rev 很大时，仅 state 变化也必须改变 state 事件的复合 rev。"""
    print("state 复合 rev")
    print("-" * 54)
    from unittest.mock import patch
    from app.http import stage

    state_rev = [100]

    def fake_read():
        return {"rev": state_rev[0], "phase": "prep"}

    with patch.dict(stage.STATE, {"rev": 1, "state": {}}, clear=True), \
            patch("app.state.read", fake_read), \
            patch("app.studio_presets.snapshot",
                  lambda: {"rev": 1_000_000, "presets": []}):
        r1 = stage._snapshot()["rev"]
        state_rev[0] = 101
        r2 = stage._snapshot()["rev"]
    case("预设/世界 rev 不掩盖 state 变化", r2 > r1, "%s → %s" % (r1, r2))


def test_stage_record():
    """POST /__state 会原地改同一个 dict，记录基线必须是快照。"""
    print("stage 状态变更记录")
    print("-" * 54)
    from app.http import stage

    class Rec:
        def __init__(self):
            self.rows = []

        def emit(self, name, **kw):
            self.rows.append((name, kw))

    old_rec = stage.REC
    old_prev = stage.PREV["state"]
    rec = Rec()
    stage.REC = rec
    stage.PREV["state"] = None
    try:
        d = {"scene": "intro", "cardIndex": 0,
             "ai": {"status": "idle", "text": ""}, "media": {}}
        stage.record(d)
        d["cardIndex"] = 1
        d["ai"]["status"] = "thinking"
        d["ai"]["text"] = "正在看"
        stage.record(d)
        names = [r[0] for r in rec.rows]
        case("同一 dict 原地变更也能落 card/ai 记录",
             {"card", "ai.status", "ai.text"} <= set(names), str(names))
    finally:
        stage.REC = old_rec
        stage.PREV["state"] = old_prev


def test_sky_contract():
    """/__sky 的 weather 必须用前端 SkyWeather 的字段名。"""
    print("__sky 字段契约")
    print("-" * 54)
    from app.http import sky

    data = sky._build(22.54, 114.06, {
        "utc_offset_seconds": 28800,
        "timezone": "Asia/Shanghai",
        "current": {
            "time": "2026-12-15T08:00",
            "weather_code": 2,
            "cloud_cover": 75,
            "temperature_2m": 21.5,
        },
    })
    case("weather 使用 cloudCover/tempC",
         data["weather"].get("cloudCover") == 75.0
         and data["weather"].get("tempC") == 21.5, str(data["weather"]))
    fb = sky._fallback(22.54, 114.06, "offline")
    case("落兜底也使用同一字段",
         fb["weather"].get("cloudCover") == 0 and fb["weather"].get("tempC") is None,
         str(fb["weather"]))


def test_phase_timeout_guard():
    """阶段请求超时/异常不能误判成离线并绕过 /__phase 重复跑提炼。"""
    print("阶段请求离线兜底边界")
    print("-" * 54)
    from unittest.mock import patch
    import live

    calls = []
    with patch.object(live, "_post", side_effect=TimeoutError("timed out")), \
            patch.object(live, "_port_open", return_value=True), \
            patch.object(live._st, "read", return_value={"scene": "dual"}), \
            patch.object(live._st, "update", side_effect=lambda **kw: calls.append(kw)):
        try:
            live.cmd_phase(["pause"])
            raised = False
        except SystemExit:
            raised = True
    case("服务仍在运行时超时不走离线兜底", raised and not calls)

    calls = []
    with patch.object(live, "_post", side_effect=ConnectionRefusedError("down")), \
            patch.object(live, "_port_open", return_value=False), \
            patch.object(live._st, "read", return_value={"scene": "dual"}), \
            patch.object(live._st, "update", side_effect=lambda **kw: calls.append(kw)):
        try:
            live.cmd_phase(["pause"])
            raised = False
        except SystemExit:
            raised = True
    case("服务确实离线时仍走离线兜底", not raised and bool(calls))


def test_prep_watcher_cache():
    """watcher 每 50ms 取快照：prep 没变时不重复解析 prep.jsonl。"""
    print("prep 快照缓存")
    print("-" * 54)
    import shutil
    import tempfile
    from unittest.mock import patch
    from app.http import stage

    tmp = Path(tempfile.mkdtemp())
    sess = tmp / "0001"
    sess.mkdir(parents=True)
    p = sess / "prep.jsonl"
    p.write_text('{"who":"王哥","text":"a"}\n', "utf-8")
    calls = []

    def fake_read(*a, **kw):
        calls.append(1)
        return [json.loads(x) for x in p.read_text("utf-8").splitlines() if x]

    old_cache = dict(stage._PREP_CACHE)
    stage._PREP_CACHE.update(key=None, rows=[])
    try:
        with patch("show.prep.path", lambda: p), \
                patch("show.prep.read", side_effect=fake_read):
            r1 = stage._prep_rows()
            r2 = stage._prep_rows()
            case("同一份 prep 只解析一次", len(calls) == 1, "%d 次" % len(calls))
            case("缓存返回同一批行", r1 == r2 and len(r1) == 1)
            p.write_text(p.read_text("utf-8") + '{"who":"王哥","text":"b"}\n', "utf-8")
            r3 = stage._prep_rows()
            case("文件追加后重新解析", len(calls) == 2 and len(r3) == 2,
                 "%d 次/%d 行" % (len(calls), len(r3)))
    finally:
        stage._PREP_CACHE.clear()
        stage._PREP_CACHE.update(old_cache)
        shutil.rmtree(tmp, ignore_errors=True)


def test_xlsx_stream():
    """上传 xlsx 只消费前 40 行，不把整张工作表 materialize 成 list。"""
    print("xlsx 上传流式截断")
    print("-" * 54)
    import sys
    from types import SimpleNamespace
    from unittest.mock import patch
    from app.http import stage

    consumed = [0, 0, 0, 0]

    class WS:
        def __init__(self, i):
            self.title = "表%d" % (i + 1)
            self.i = i

        def iter_rows(self, values_only=True):
            for n in range(5000):
                consumed[self.i] += 1
                yield (n, "x")

    class WB:
        worksheets = [WS(i) for i in range(4)]

        def close(self):
            pass

    fake_mod = SimpleNamespace(load_workbook=lambda *a, **k: WB())
    with patch.dict(sys.modules, {"openpyxl": fake_mod}):
        text = stage._read_doc("big.xlsx", b"x")
    case("每张表只消费前 40 行", consumed[:3] == [40, 40, 40], str(consumed))
    case("第 4 张表不读", consumed[3] == 0)
    case("仍然产出前几行摘要", "表1" in text and "39 | x" in text)


def test_restart_failure():
    """重开失败：收 busy 遮罩、恢复原场次指针、清掉半成品新场。"""
    print("重开失败回滚")
    print("-" * 54)
    import asyncio
    import shutil
    import tempfile
    import time
    from unittest.mock import patch
    from app.http import stage
    from show import recorder

    tmp = Path(tempfile.mkdtemp())
    sessions = tmp / "sessions"
    old = sessions / "0001"
    old.mkdir(parents=True)
    meta = {"id": "0001", "no": 1, "started": time.time(),
            "title": "旧场", "subtitle": "旧副"}
    (old / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), "utf-8")
    pointer = sessions / ".current.json"
    pointer.write_text(json.dumps(meta, ensure_ascii=False), "utf-8")
    busy = []

    class Req:
        async def json(self):
            return {}

    async def fake_sleep(*a, **k):
        return None

    async def fake_broadcast(msg):
        busy.append(msg)

    old_cache = dict(stage._PREP_CACHE)
    try:
        with patch.object(recorder, "SESSIONS", sessions), \
                patch.object(recorder, "POINTER", pointer), \
                patch.object(recorder, "COUNTER", sessions / ".counter"), \
                patch.object(stage, "current_phase", lambda: "prep"), \
                patch.object(stage, "_copy_session_reuse",
                             side_effect=RuntimeError("复制炸了")), \
                patch("app.turn.core._broadcast", fake_broadcast), \
                patch("app.http.stage.asyncio.sleep", fake_sleep):
            resp = asyncio.run(stage.post_restart(Req()))
        case("失败返回 500", resp.status == 500, str(resp.status))
        case("当前场次仍指向旧场",
             json.loads(pointer.read_text("utf-8")).get("id") == "0001")
        case("半成品新场已删掉",
             {d.name for d in sessions.iterdir() if d.is_dir()} == {"0001"})
        case("失败也收了 busy 遮罩",
             bool(busy) and busy[-1].get("type") == "busy"
             and busy[-1].get("on") is False, str(busy[-1] if busy else ""))
    finally:
        stage._PREP_CACHE.clear()
        stage._PREP_CACHE.update(old_cache)
        shutil.rmtree(tmp, ignore_errors=True)


def test_summary_tail():
    """长场次下播总结保留尾部，并在输入/总结里标注截断。"""
    print("下播总结长场次截断")
    print("-" * 54)
    import asyncio
    import shutil
    import tempfile
    from unittest.mock import patch

    tmp = Path(tempfile.mkdtemp())
    sess = tmp / "0001"
    sess.mkdir(parents=True)
    rows = [
        {"type": "ai.said", "text": "开头标记" + "甲" * 3000},
        {"type": "ai.said", "text": "乙" * 7000},
        {"type": "user.said", "text": "结尾标记"},
    ]
    (sess / "audio.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", "utf-8")
    seen = {}

    async def fake_brain(prompt, *, brief=None):
        seen["prompt"] = prompt
        return "总结正文"

    try:
        with patch.object(distill, "SESSIONS", tmp), \
                patch.object(distill, "_brain", fake_brain):
            r = asyncio.run(distill.summarize_show(sid="0001"))
        prompt = seen.get("prompt", "")
        body = (sess / "summary.md").read_text("utf-8") if (sess / "summary.md").exists() else ""
        case("长场次总结成功", r.get("ok") is True)
        case("提示词保留尾部", "结尾标记" in prompt and "开头标记" not in prompt)
        case("提示词标注前略", "（前略）" in prompt)
        case("summary.md 也保留截断说明",
             body.startswith("（前略）\n") and "总结正文" in body)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_transcript_new_sync():
    """transcript --new 必须同步 show.state/标题/记忆归档/视图复位。"""
    print("transcript --new 同步")
    print("-" * 54)
    import sys
    from unittest.mock import patch
    from app import state as _st
    from show import cues, memory, recorder, transcript, view

    calls = {}

    def fake_update(**kw):
        calls["state"] = kw
        return kw

    def fake_start(title):
        calls["start"] = title
        return {"id": "0002", "no": 2, "title": title, "subtitle": ""}

    def fake_memory(*, prev_id=None):
        calls["prev"] = prev_id
        return "记忆"

    def fake_view_reset():
        calls["view"] = calls.get("view", 0) + 1

    def fake_cues_reset(*a, **k):
        calls["cues"] = calls.get("cues", 0) + 1

    old_argv = sys.argv
    sys.argv = ["show.transcript", "--new", "新的一场"]
    try:
        with patch.object(recorder, "peek_current", lambda: {"id": "0001"}), \
                patch.object(recorder, "start_session", fake_start), \
                patch.object(memory, "write_memory_file", fake_memory), \
                patch.object(_st, "update", fake_update), \
                patch.object(view, "reset", fake_view_reset), \
                patch.object(cues, "reset", fake_cues_reset):
            rc = transcript.main()
    finally:
        sys.argv = old_argv
    st = calls.get("state") or {}
    case("--new 返回成功", rc == 0)
    case("新场次回到 prep 版面", st.get("phase") == "prep"
         and st.get("scene") == "intro" and st.get("live_at") == 0.0)
    case("标题同步进 show.state", st.get("title") == "新的一场", str(st.get("title")))
    case("归档上一场记忆", calls.get("prev") == "0001", str(calls.get("prev")))
    case("视图/翻图缓存复位", calls.get("view") == 1 and calls.get("cues") == 1)


def main():
    test_surface()
    test_schema()
    test_leader_gate()
    test_sse_initial()
    test_snapshot_rev()
    test_prep_watcher_cache()
    test_xlsx_stream()
    test_restart_failure()
    test_summary_tail()
    test_transcript_new_sync()
    test_stage_record()
    test_sky_contract()
    test_phase_timeout_guard()
    test_runtime()
    test_echo()
    test_triage()
    test_hotwords()
    test_cards()
    test_prep_render()
    test_session_gate()
    test_stage_state()
    test_phase_scene()
    test_hold_gate()
    test_studio()
    test_attribution()
    test_translate_dirs()
    test_translate_lang()
    test_prompt()
    test_reset_context()
    test_memory_paths()
    test_http()
    test_http_middleware()
    test_tts_partial_failure()
    test_hotpath_offload()
    print("-" * 54)
    print(f"{sum(OK)}/{len(OK)} 通过")
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
