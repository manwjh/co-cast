#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
控制台自测：每个按钮都必须真的接到东西上。

  python3 test_console.py

测什么：
  1 页面本身（按钮都在、能加载）
  2 每个按钮 → 端点 → 状态真的变了
  3 拒绝路径（身份不全不许开播、没有直播不能只听不说）

这个测试会新建/删除场次、切阶段，默认拒绝运行；只能在显式隔离的
服务上跑（见 tools/manual_gates.sh）：

  LIVE_TEST_WRITE=1 LIVE_STAGE=http://127.0.0.1:<port> \
  LIVE_STAGE_PORT=<port> LIVE_SESSIONS_DIR=/tmp/.../sessions \
  LIVE_STATE_FILE=/tmp/.../state.json python3 tests/test_console.py
"""
import json, os, re, shutil, subprocess, sys, time, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from urllib.parse import urlsplit

AUDIO = os.environ.get("LIVE_STAGE", "")
STAGE = AUDIO
OK, BAD = [], []


def ok(m, extra=""): OK.append(m); print("  ✓ " + m + (("  " + extra) if extra else ""))
def bad(m, extra=""): BAD.append(m); print("  ✗ " + m + (("  " + extra) if extra else ""))


def isolation_error() -> str:
    """空串表示显式指向仓库外的临时沙盒；否则返回拒绝原因。"""
    stage = os.environ.get("LIVE_STAGE", "")
    sessions = os.environ.get("LIVE_SESSIONS_DIR", "")
    state_file = os.environ.get("LIVE_STATE_FILE", "")
    port_text = os.environ.get("LIVE_STAGE_PORT", "")
    missing = []
    if os.environ.get("LIVE_TEST_WRITE") != "1":
        missing.append("LIVE_TEST_WRITE=1")
    for name, value in (("LIVE_STAGE", stage), ("LIVE_STAGE_PORT", port_text),
                        ("LIVE_SESSIONS_DIR", sessions), ("LIVE_STATE_FILE", state_file)):
        if not value:
            missing.append(name)
    if missing:
        return "缺少隔离参数：" + "、".join(missing)
    if not port_text.isdigit():
        return "LIVE_STAGE_PORT 必须是端口号"
    try:
        port = urlsplit(stage).port
    except ValueError:
        port = None
    if port != int(port_text):
        return "LIVE_STAGE 的端口必须等于 LIVE_STAGE_PORT"
    if port == 8765 and os.environ.get("LIVE_TEST_ALLOW_LIVE") != "1":
        return "默认直播端口 8765 上通常有真实服务；确需带外测试请显式设置 LIVE_TEST_ALLOW_LIVE=1"
    for name, value in (("LIVE_SESSIONS_DIR", sessions), ("LIVE_STATE_FILE", state_file)):
        try:
            inside = Path(value).resolve().is_relative_to(ROOT.resolve())
        except (OSError, ValueError):
            inside = False
        if inside:
            return "%s 指向仓库目录，必须用临时沙盒" % name
    return ""


def req(url, method="GET", body=None, timeout=25):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, method=method, data=data,
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read().decode() or "{}"
            try:
                return resp.status, json.loads(raw)
            except Exception:
                return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode() or "{}"
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw
    except Exception as e:
        return 0, {"why": str(e)[:60]}


def state():
    _, d = req(STAGE + "/__state")
    return (d.get("state") or {}) if isinstance(d, dict) else {}


def main():
    err = isolation_error()
    if err:
        print("拒绝运行 test_console（会写入/删除场次并切阶段）：%s" % err)
        print("请用 tools/manual_gates.sh 的隔离服务，或自行起临时服务后带全上述环境变量。")
        return 2

    print("控制台信号")
    print("-" * 56)

    # 1 页面
    st, _ = req(STAGE + "/console")
    ok("控制台页面可访问", "") if st == 200 else bad("控制台页面可访问", str(st))
    st, _ = req(STAGE + "/studio")
    ok("演播室页面可访问", "") if st == 200 else bad("演播室页面可访问", str(st))
    # 按钮在 Vue 组件源码里（运行时 HTML 只是 Vue 壳），直接查源码确认按钮没丢。
    _vue = Path(ROOT, "frontend", "src", "views", "console", "ConsoleApp.vue")
    _vue_src = _vue.read_text(encoding="utf-8") if _vue.is_file() else ""
    for btn in ("新开一场", "暂停", "结束", "聆听", "对话", "说完了",
                "音频", "采集", "识别", "翻译", "试听", "存到这张卡",
                "AI 只看不说", "静音半拍", "放开半拍", "导演", "自动增益", "删除",
                "人设", "音色", "形象", "复制", "用这套开新场"):
        (ok if btn in _vue_src else bad)("按钮存在：%s" % btn)

    # 控制台 F1 批次源码回归（不依赖真实服务）：只钉住换场/保存/人设删除的接线，
    # 行为由隔离服务上的手动走查确认。
    def _fn_body(name):
        m = re.search(r"(?:async )?function %s\([^)]*\) \{(.*?)\n\}" % name,
                      _vue_src, re.S)
        return m.group(1) if m else ""

    _reset = _fn_body("resetSessionUi")
    for token in ("prepLines.value = []", "prepLast = 0", "prepPending.value = false",
                  "prepCnt.value = '0'", "lastAsr.text = ''",
                  "lastAsr.final = false", "lastAsr.at = 0"):
        (ok if token in _reset else bad)("F1-01 换场重置场次级界面态：%s" % token)
    _newshow = _fn_body("newShow")
    (ok if "resetSessionUi()" in _newshow and "loadPrep()" in _newshow
     else bad)("F1-01 新开一场成功后重置并重拉准备")
    _sse_prep = re.search(r"prep: \(p\) => \{(.*?)\n    \},", _vue_src, re.S)
    _prep_body = _sse_prep.group(1) if _sse_prep else ""
    (ok if "count === 0" in _prep_body
     and "count < prepLines.value.length" in _prep_body
     and "resetSessionUi()" in _prep_body
     else bad)("F1-01 SSE prep count=0/计数回退会重置准备面板")
    _load_prep = _fn_body("loadPrep")
    (ok if "d.sid" in _load_prep and "resetSessionUi()" in _load_prep
     else bad)("F1-01 /__prep 场次 id 变化会重置")
    _save = _fn_body("savePersona")
    (ok if "if (personaSaving.value) return" in _save
     and "JSON.stringify(personaCardBody(id)) === snapshot" in _save
     else bad)("F1-02 保存串行化且只回灌本次提交快照")
    (ok if _vue_src.count(':disabled="personaSaving"') >= 2
     else bad)("F1-02 保存按钮保存期间禁用")
    _newp = _fn_body("newPersona")
    (ok if "id === 'banpai'" in _newp and "personaById(id)" in _newp
     and _newp.index("personaById(id)") < _newp.index("personaEditId.value = id")
     else bad)("F1-03 新建人设拒绝重复 id 与 banpai")
    _remove = _fn_body("removePersona")
    (ok if "isCurrentPersona(id)" in _remove
     and "personaDelArm.value !== id" in _remove
     and "再按一次确认" in _remove
     else bad)("F1-04 删除人设二次确认并拦当前场")
    _rm_btn = re.search(r'<button[^>]*@click="removePersona"[^>]*>', _vue_src, re.S)
    (ok if _rm_btn and "isCurrentPersona(personaEditId)" in _rm_btn.group(0)
     and "personaDelArm === personaEditId" in _rm_btn.group(0)
     else bad)("F1-04 当前场人设删除按钮禁用且二次确认文案")

    _stu = Path(ROOT, "frontend", "src", "views", "studio", "StudioApp.vue")
    _stu_src = _stu.read_text(encoding="utf-8") if _stu.is_file() else ""
    for ui in ("人物接入", "手动机位", "设置", "演播室设置"):
        (ok if ui in _stu_src else bad)("演播室界面存在：%s" % ui)
    # 准备阶段的开播入口在演播室悬浮屏上，不在导演台；别让导演台那句提示文案把检查骗过去。
    for ui in ("开始直播", "prep-screen", "setGlassScreen", "getGlassScreenQuad"):
        (ok if ui in _stu_src else bad)("演播室准备屏存在：%s" % ui)
    _scene = Path(ROOT, "frontend", "src", "lib", "studio-scene.ts")
    _scene_src = _scene.read_text(encoding="utf-8") if _scene.is_file() else ""
    for ui in ("setGlassScreen", "getGlassScreenQuad"):
        (ok if ui in _scene_src else bad)("场景准备屏接口存在：%s" % ui)

    # 2 版面：观看 + 主画面，全部只改传入字段
    st, d = req(STAGE + "/__stage", "POST", {
        "scene": "media",
        "media": {"kind": "video", "url": "https://example.com/demo.mp4",
                  "title": "演示", "sound": False},
    })
    (ok if st == 200 and d.get("ok") else bad)("切到观看版面", str(d)[:60])
    s = state()
    (ok if s.get("scene") == "media" else bad)("状态 scene=media", str(s.get("scene")))
    (ok if "focus" not in s else bad)("状态里已没有 focus", str(s.get("focus")))
    (ok if (s.get("media") or {}).get("url") == "https://example.com/demo.mp4"
     else bad)("状态 media.url", str((s.get("media") or {}).get("url")))
    (ok if (s.get("media") or {}).get("mute_ai") is True
     else bad)("状态 media.mute_ai 默认开", str((s.get("media") or {}).get("mute_ai")))
    st, d = req(STAGE + "/__stage", "POST", {"scene": "nope"})
    (ok if st == 400 else bad)("未知版面被拒", str(st))

    # 2.3 工作状态 / 翻译 / 话语权
    for sv in ("listen", "talk"):
        st, d = req(STAGE + "/__stage", "POST", {"studio": sv})
        (ok if st == 200 and state().get("studio") == sv else bad)(
            "工作状态 %s" % sv, str(st))
    st, d = req(STAGE + "/__stage", "POST", {"studio": "nope"})
    (ok if st == 400 else bad)("未知工作状态被拒", str(st))
    for on in (True, False):
        st, d = req(STAGE + "/__stage", "POST", {"translate": on})
        (ok if st == 200 and state().get("translate") is on else bad)(
            "翻译 %s" % ("开" if on else "关"), str(st))
    for fl in ("auto", "human"):
        st, d = req(STAGE + "/__stage", "POST", {"floor": fl})
        (ok if st == 200 and state().get("floor") == fl else bad)(
            "话语权 %s" % fl, str(st))
    st, d = req(STAGE + "/__stage", "POST", {"floor": "nope"})
    (ok if st == 400 else bad)("未知话语权被拒", str(st))
    for tdir in ("en2zh", "zh2en"):
        st, d = req(STAGE + "/__stage", "POST", {"translateDir": tdir})
        (ok if st == 200 and state().get("translateDir") == tdir else bad)(
            "翻译方向 %s" % tdir, str(st))
    st, d = req(STAGE + "/__stage", "POST", {"translateDir": "nope"})
    (ok if st == 400 else bad)("未知翻译方向被拒", str(st))
    for on in (True, False):
        st, d = req(STAGE + "/__stage", "POST", {"agc": on})
        (ok if st == 200 and state().get("agc") is on else bad)(
            "自动增益 %s" % ("开" if on else "关"), str(st))
    st, d = req(STAGE + "/__yield", "POST", {})
    (ok if st in (200, 409) else bad)("说完了", str(st))

    # 2.35 声音：音色 / 语速 / 试听
    for voice, rate in (("alloy", 0.9), ("", 1.0)):
        st, d = req(STAGE + "/__stage", "POST", {"voice": voice, "rate": rate})
        cur = state()
        (ok if st == 200 and cur.get("voice") == voice
         and abs(float(cur.get("rate") or 0) - rate) < 0.001 else bad)(
            "声音 %s/%.2f" % (voice or "默认", rate), str(st))
    st, d = req(STAGE + "/__stage", "POST", {"voice": "bad id!"})
    (ok if st == 400 else bad)("坏音色被拒", str(st))
    st, d = req(STAGE + "/__stage", "POST", {"rate": "abc"})
    (ok if st == 400 else bad)("坏语速被拒", str(st))
    try:
        rq = urllib.request.Request(
            STAGE + "/__voice/preview", data=b'{"voice":"alloy"}', method="POST",
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(rq, timeout=40) as r:
            body = r.read()
            ctype = r.headers.get("Content-Type")
        good = ctype == "audio/wav" and body[:4] == b"RIFF"
    except urllib.error.HTTPError as e:
        good = e.code == 503
    (ok if good else bad)("试听 alloy", "wav" if good else "no")

    req(STAGE + "/__stage", "POST", {"studio": "talk", "translate": True,
                                     "floor": "auto", "translateDir": "en2zh",
                                     "voice": "", "rate": 1.0})

    # 2.4 坏状态被拒：版面/素材都只认白名单
    for bad_state in ({"state": {"scene": "nope"}},
                      {"state": {"studio": "nope"}},
                      {"state": {"media": {"kind": "image", "url": "file:///x"}}}):
        st, d = req(STAGE + "/__state", "POST", bad_state)
        (ok if st == 400 else bad)("坏状态被拒 %s" % list(bad_state["state"])[0], str(st))

    # 2.5 舞台拖素材：上传 + 播放 + 站内路径能上主画面
    png = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
           "z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
    st, d = req(STAGE + "/__media", "POST",
                {"name": "t.png", "type": "image/png", "data": png})
    (ok if st == 200 and d.get("ok") and str(d.get("url", "")).startswith("/media/")
     else bad)("素材上传 /__media", str(d)[:60])
    if d.get("url"):
        try:
            with urllib.request.urlopen(STAGE + d["url"], timeout=5) as r:
                raw = r.read()
            (ok if r.status == 200 and raw else bad)("素材可播放 /media", str(r.status))
        except Exception as e:
            bad("素材可播放 /media", str(e)[:40])
        st, d2 = req(STAGE + "/__stage", "POST",
                     {"media": {"kind": "image", "url": d["url"], "title": "t"}})
        (ok if st == 200 and (state().get("media") or {}).get("url") == d["url"]
         else bad)("站内路径可上主画面", str(d2)[:60])

    # 2.6 素材带：add → add 待用 → next → close → clear
    st, d = req(STAGE + "/__rundown", "POST", {
        "action": "add", "show": True,
        "media": {"kind": "image", "url": "/media/a.png", "title": "a"}})
    (ok if st == 200 and d.get("index") == 0 and len(d.get("rundown") or []) == 1
     else bad)("素材带 add", str(d)[:60])
    st, d = req(STAGE + "/__rundown", "POST", {
        "action": "add", "show": False,
        "media": {"kind": "image", "url": "/media/b.png", "title": "b"}})
    (ok if st == 200 and len(d.get("rundown") or []) == 2 else bad)("素材带 add 待用", str(d)[:60])
    st, d = req(STAGE + "/__rundown", "POST", {"action": "next"})
    (ok if st == 200 and d.get("index") == 1 else bad)("素材带 next", str(d)[:60])
    st, d = req(STAGE + "/__rundown", "POST", {"action": "close"})
    (ok if st == 200 and d.get("scene") == "dual" else bad)("素材带 close", str(d)[:60])
    st, d = req(STAGE + "/__rundown", "POST", {"action": "clear"})
    (ok if st == 200 and not d.get("rundown") else bad)("素材带 clear", str(d)[:60])

    # 3 历史
    st, d = req(STAGE + "/__sessions")
    ok("场次历史有数据") if st == 200 and isinstance(d, dict) and "sessions" in d \
        else bad("场次历史有数据", str(st))

    # 3.1 删除场次：当前场拒绝；替身历史目录能删干净（走真服务端）
    from show import recorder as _RD
    _, d = req(STAGE + "/__sessions")
    cur = (d or {}).get("current") or ""
    if cur:
        st, d = req(STAGE + "/__sessions/delete", "POST", {"sid": cur})
        (ok if st == 409 else bad)("当前场不许删", str(st))
    ghost = _RD.SESSIONS / "999999"
    ghost.mkdir(parents=True, exist_ok=True)
    (ghost / "meta.json").write_text(
        json.dumps({"id": "999999", "title": "待删"}, ensure_ascii=False), "utf-8")
    st, d = req(STAGE + "/__sessions/delete", "POST", {"sid": "999999"})
    gone = not ghost.exists()
    (ok if st == 200 and d.get("ok") and gone else bad)("删除历史场次", str(d)[:60])
    shutil.rmtree(ghost, ignore_errors=True)
    st, d = req(STAGE + "/__sessions/delete", "POST", {"sid": "999998"})
    (ok if st == 404 else bad)("删不存在的场次被拒", str(st))

    # 记住测试前的现场，测完还原 —— 这个测试会切阶段、开新场次，
    # 不收拾的话，正在直播的那场就被它改成了 end。
    import show.recorder as _R
    from app import state as _st
    before_phase = _st.phase()
    before = _R.peek_current()
    before_ids = {d.name for d in _R.SESSIONS.iterdir() if d.is_dir() and d.name.isdigit()}

    # 2.7 开新场：空标题被拒；直播中 409；非直播中能建
    st, d = req(STAGE + "/__newshow", "POST", {"title": "", "subtitle": "x"})
    (ok if st == 400 else bad)("新场空标题被拒", str(st))
    if before_phase in ("live", "pause"):
        st, d = req(STAGE + "/__newshow", "POST", {"title": "x", "subtitle": "y"})
        (ok if st == 409 else bad)("直播中开新场被拒", str(st))
    else:
        st, d = req(STAGE + "/__newshow", "POST", {"title": "新场测试", "subtitle": "换一场"})
        (ok if st == 200 and d.get("ok") else bad)("开新场", str(d)[:60])
        if st == 200:
            s = state()
            (ok if s.get("phase") == "prep" and s.get("title") == "新场测试" else bad)(
                "新场身份就位", "%s/%s" % (s.get("phase"), s.get("title")))

    # 先开一场身份齐全的（测试会切阶段，得有自己的场次）
    subprocess.run([sys.executable, "live.py", "start",
                    "控制台自测", "按顺序点一遍每个按钮"], capture_output=True,
                   cwd=str(ROOT))

    # 3 拒绝路径：身份不全不许开播
    import show.recorder as R
    m = R.current_session()
    meta_file = R.SESSIONS / m["id"] / "meta.json"
    keep = json.loads(meta_file.read_text())
    broken = dict(keep); broken["subtitle"] = ""
    meta_file.write_text(json.dumps(broken, ensure_ascii=False))
    st, d = req(AUDIO + "/__phase", "POST", {"phase": "live"})
    (ok if st == 409 and "副标题" in json.dumps(d, ensure_ascii=False) else bad)(
        "身份不全 → 开播被拒", str(st))
    meta_file.write_text(json.dumps(keep, ensure_ascii=False))

    # 4 开播
    st, d = req(AUDIO + "/__phase", "POST", {"phase": "live"})
    (ok if st == 200 and d.get("ok") else bad)("开始直播", str(d)[:60])
    time.sleep(0.4)
    (ok if state().get("phase") == "live" else bad)("阶段真的变成 live",
                                                    state().get("phase"))

    # 5 只听不说
    st, d = req(AUDIO + "/__mute", "POST", {"on": True})
    (ok if st == 200 and d.get("muted") else bad)("只听不说 开", str(d)[:50])
    (ok if state().get("muted") is True else bad)("状态 muted=true",
                                                  str(state().get("muted")))
    st, d = req(AUDIO + "/__mute", "POST", {"on": False})
    (ok if state().get("muted") is False else bad)("只听不说 关")

    # 6 字幕
    st, d = req(AUDIO + "/__subtitle", "POST", {"on": False})
    (ok if st == 200 and d.get("subtitle") is False else bad)("字幕 关", str(d)[:40])

    # 6.5 这一轮别接
    st, d = req(STAGE + "/__hold", "POST", {"on": True})
    (ok if st == 200 and d.get("hold") is True else bad)("别接 armed", str(d)[:40])
    (ok if state().get("hold") is True else bad)("状态 hold=true", str(state().get("hold")))
    st, d = req(STAGE + "/__hold", "POST", {"on": False})
    (ok if st == 200 and state().get("hold") is False else bad)("别接 取消", str(st))

    # 7 关我的麦 / 开
    for on in (False, True):
        st, d = req(AUDIO + "/__mic", "POST", {"on": on})
        (ok if st == 200 else bad)("麦克风 %s" % ("开" if on else "关"), str(d)[:40])

    # 8 暂停
    st, d = req(AUDIO + "/__phase", "POST", {"phase": "pause"})
    (ok if st == 200 and state().get("phase") == "pause" else bad)("暂停", str(d)[:40])

    # 10 回到 live，再结束
    req(AUDIO + "/__phase", "POST", {"phase": "live"})
    st, d = req(AUDIO + "/__phase", "POST", {"phase": "end"}, timeout=60)
    (ok if st == 200 and state().get("phase") == "end" else bad)("结束", str(d)[:40])

    # 11 回不到准备
    st, d = req(AUDIO + "/__phase", "POST", {"phase": "prep"})
    (ok if st == 409 else bad)("结束后不能回准备", str(st))

    # 还原现场
    req(STAGE + "/__stage", "POST", {
        "scene": "blank" if before_phase == "prep" else "dual",
        "media": {"kind": "none", "url": "", "title": "", "sound": False},
    })
    _st.update(phase=before_phase if before_phase != "prep" else "prep",
               scene="blank" if before_phase == "prep" else None,
               muted=False, work={"label": "", "started": 0.0, "steps": []})
    if before:
        _R.POINTER.write_text(json.dumps(before, ensure_ascii=False, indent=2))
    for d in _R.SESSIONS.iterdir():
        if d.is_dir() and d.name.isdigit() and d.name not in before_ids:
            shutil.rmtree(d, ignore_errors=True)
    print("  （已还原：场次 %s，阶段 %s）" % ((before or {}).get("id", "?"), _st.phase()))

    print("-" * 56)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(main())
