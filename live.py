#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
同台 · 控制台客户端
把命令推给正在跑的 server.py，页面通过 SSE 推送即时跟上。

  python3 live.py open             # 自动打开 3D 演播室独立应用窗口（横屏 16:9）
  python3 live.py status
  python3 live.py scene dual        # intro solo dual ai card blank media
  python3 live.py media <url>       # 观看版面：主画面放视频/图片/嵌入（默认 AI 只看不说）
  python3 live.py media <url> --talk  # 同上，但允许 AI 接话讨论
  python3 live.py media off         # 收掉主画面，回经典
  python3 live.py slide 3           # 直接上第 3 张配图（0 起 vs 1 起见下）
  python3 live.py slide next|prev|off   # 手动翻图 / 收图
  python3 live.py dual              # 简写：intro / solo / dual / blank
  python3 live.py say "要显示的一句话"
  python3 live.py say --now "不要打字机效果"
  python3 live.py say -             # 从 stdin 读（多行文本用这个）
  python3 live.py think             # 思考中 · 计时
  python3 live.py reset             # 清场，回到开场（每场结束用）
  python3 live.py start "标题" "副标题"   # 开播（两个都必填）
  python3 live.py tail              # 看最近几轮对话（我和它说了什么）
  python3 live.py transcript        # 导出 transcript.md（下播后切片原料）
  python3 live.py tell "……"         # 带外插话：不改场景，直接给它一句指令
  python3 live.py hush              # 打断它正在说的话
  python3 live.py nudge             # 让它自己接一句（不经过你的话；直播中走 session.inject）
  python3 live.py prep "素材…"      # 开播前喂素材（可多次）
  python3 live.py prep --file 路径   # 从文件读素材
  python3 live.py brief             # 看已经喂了什么
  python3 live.py discard           # 丢掉暂存素材
  python3 live.py phase prep|live|pause|end   # 切换直播阶段
  python3 live.py distill           # 把准备阶段的对话提炼成本场简报
  python3 live.py hotwords          # 看/重建本场 ASR 热词表
  python3 live.py progress "…"      # 记一条后台工作进度（准备页可见）
  python3 live.py mute / unmute     # 让台上闭嘴 / 放开（准备期间用）
  python3 live.py reply "……"        # 以导演身份回一句（准备页可见）
  python3 live.py title "主标题" "副标题"   # 改本场标题
  python3 live.py retitle 0003 "主标题" "副标题"   # 给历史场次补标题
  python3 live.py prune             # 删掉空场次
  python3 live.py topics "A股,闲聊"  # 设话题标签（平台靠它分发）
  python3 live.py category "财经 · 闲聊"
  python3 live.py work "正在查…"     # 后台工作条（会走时间）  work --done 结束
  python3 live.py clear
  python3 live.py card 2            # 1 起
  python3 live.py next / prev
  python3 live.py toggle cam|ai|mirror|guides
  python3 live.py doctor           # 体检：依赖/端口/凭据/状态/磁盘，一眼看健康
  python3 live.py doctor --engine  # 同上，外加引擎连通性（语音服务必须停着）
"""

import copy
import json
import os
import sys
from pathlib import Path
import urllib.error
import urllib.request

from app.config import cfg
from app import state as _st
from app.state import SCENES, MEDIA_KINDS
PORT = str(cfg.stage_port)
BASE = "http://127.0.0.1:%s" % PORT

DEFAULT = {
    "scene": "intro",
    "media": {"kind": "none", "url": "", "title": "", "sound": False, "mute_ai": True},
    "camVisible": True,
    "aiVisible": True,
    "mirror": True,
    "guides": False,
    "cardIndex": 0,
    "ai": {"text": "", "status": "idle", "since": 0},
}

SHORTCUTS = ("intro", "solo", "dual", "blank")  # 不含 ai / card，避免和命令撞名
TEXT_LIMIT = 400


def die(msg, code=1):
    sys.stderr.write(msg + "\n")
    sys.exit(code)


def get_state():
    try:
        with urllib.request.urlopen(BASE + "/__state?since=0", timeout=3) as r:
            if r.status == 204:
                return copy.deepcopy(DEFAULT)
            data = json.loads(r.read().decode("utf-8"))
            return data.get("state") or copy.deepcopy(DEFAULT)
    except urllib.error.URLError:
        die("连不上 %s —— 先跑 python3 server.py" % BASE)
    except Exception as e:
        die("读状态失败：%s" % e)


def post_state(state):
    body = json.dumps({"cid": "cli", "state": state}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + "/__state", data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            r.read()
    except urllib.error.URLError:
        die("推送失败 —— server.py 还在跑吗？（%s）" % BASE)
    except Exception as e:
        die("推送失败：%s" % e)


def post_json(path, obj):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.URLError:
        die("推送失败 —— server.py 还在跑吗？（%s）" % BASE)
    except Exception as e:
        die("推送失败：%s" % e)


def brief(text):
    t = (text or "").replace("\n", " ⏎ ")
    return t if len(t) <= 24 else t[:24] + "…"


def _media_kind(url):
    """按扩展名猜主画面类型；猜不出当嵌入页。"""
    low = (url or "").lower().split("?")[0].split("#")[0]
    if low.endswith((".mp4", ".webm", ".mov", ".m4v")):
        return "video"
    if low.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif")):
        return "image"
    return "embed"


def cmd_media(args):
    if not args or args[0] in ("off", "stop", "clear"):
        patch_state(media={"kind": "none", "url": "", "title": "", "sound": False, "mute_ai": True},
                    scene="dual")
        print("✓ 主画面已收，回同台")
        return
    url = args[0].strip()
    if not url.startswith(("http://", "https://")):
        die("只接受 http(s) 链接")
    kind = _media_kind(url)
    title, sound, mute_ai = "", False, True
    rest = args[1:]
    i = 0
    while i < len(rest):
        a = rest[i]
        if a == "--kind" and i + 1 < len(rest):
            kind = rest[i + 1]; i += 2
        elif a == "--title" and i + 1 < len(rest):
            title = rest[i + 1]; i += 2
        elif a == "--sound":
            sound = True; i += 1
        elif a == "--talk":
            mute_ai = False; i += 1
        else:
            die("用法：live.py media <url> [--kind video|image|embed] "
                "[--title 标题] [--sound] [--talk]")
    if kind not in MEDIA_KINDS or kind == "none":
        die("未知素材类型：%s" % kind)
    patch_state(media={"kind": kind, "url": url, "title": title, "sound": sound,
                       "mute_ai": mute_ai},
                scene="media")
    print("✓ 版面 → 观看 · %s · %s%s" % (kind, brief(url), "" if mute_ai else "（AI 可接话）"))


def patch_state(**kw):
    """只提交被改的字段（PATCH 语义）。

    整包回推（get_state → 改一个键 → post_state）会把读取那一刻的
    scene/media/voice 等旧值一起写回去，和页面同时写时后写者覆盖前者。
    """
    post_state({k: v for k, v in kw.items() if v is not None})


def cmd_studio(args):
    """工作状态：talk（对话）/ listen（聆听）。"""
    if not args or args[0] not in ("talk", "listen"):
        die("用法：live.py studio talk|listen")
    patch_state(studio=args[0])
    print("✓ 工作状态 → %s" % {"talk": "对话", "listen": "聆听"}[args[0]])


def cmd_translate(args):
    """聆听时翻不翻：on|off。"""
    if not args or args[0] not in ("on", "off"):
        die("用法：live.py translate on|off")
    on = (args[0] == "on")
    patch_state(translate=on)
    print("✓ 聆听翻译 → %s" % ("开" if on else "关"))


def cmd_direction(args):
    """翻译方向：en2zh（默认）/ zh2en。"""
    if not args or args[0] not in ("en2zh", "zh2en"):
        die("用法：live.py direction en2zh|zh2en")
    patch_state(translateDir=args[0])
    print("✓ 翻译方向 → %s" % args[0])


def cmd_floor(args):
    """话语权：auto（自动）/ human（人）。"""
    if not args or args[0] not in ("auto", "human"):
        die("用法：live.py floor auto|human")
    patch_state(floor=args[0])
    print("✓ 话语权 → %s" % {"auto": "自动", "human": "人"}[args[0]])


def cmd_yield():
    """人拿话权时：说完了，让 AI 接。"""
    import urllib.request as ur
    try:
        req = ur.Request(BASE + "/__yield", data=b"{}", method="POST",
                         headers={"Content-Type": "application/json"})
        with ur.urlopen(req, timeout=10) as r:
            d = json.loads(r.read().decode())
        print("✓ 说完了" if d.get("ok") else "– " + (d.get("why") or "没接上"))
    except Exception as e:
        die("没接上：%s" % e)


def cmd_rundown(args):
    if not args:
        die("用法：live.py rundown add <url> [--kind video|image|embed] [--title 标题] "
            "[--no-show] | next | prev | close | clear | list")
    action = args[0]
    if action == "list":
        s = get_state()
        lst = s.get("rundown") or []
        idx = s.get("rundownIndex", -1)
        if not lst:
            print("（素材带是空的）")
            return
        for i, it in enumerate(lst):
            mark = "▶" if i == idx else " "
            print("%s %d. %s  %s" % (mark, i + 1, it.get("kind"), brief(it.get("url", ""))))
        return
    if action == "add":
        if len(args) < 2:
            die("用法：live.py rundown add <url> [--kind ...] [--title ...] [--no-show]")
        url = args[1].strip()
        if not (url.startswith(("http://", "https://")) or
                (url.startswith("/") and not url.startswith("//"))):
            die("只接受 http(s) 链接或站内路径")
        kind = _media_kind(url)
        title, show = "", True
        rest = args[2:]
        i = 0
        while i < len(rest):
            a = rest[i]
            if a == "--kind" and i + 1 < len(rest):
                kind = rest[i + 1]; i += 2
            elif a == "--title" and i + 1 < len(rest):
                title = rest[i + 1]; i += 2
            elif a == "--no-show":
                show = False; i += 1
            else:
                die("用法：live.py rundown add <url> [--kind ...] [--title ...] [--no-show]")
        if kind not in MEDIA_KINDS or kind == "none":
            die("未知素材类型：%s" % kind)
        d = post_json("/__rundown", {"action": "add", "show": show,
                                     "media": {"kind": kind, "url": url, "title": title,
                                               "sound": False, "mute_ai": True}})
        n = len(d.get("rundown") or [])
        if show:
            print("✓ 加入素材带 %d/%d · 已上屏" % (d.get("index", n - 1) + 1, n))
        else:
            print("✓ 加入素材带 第 %d 个 · 待用" % n)
        return
    if action in ("next", "prev", "close", "clear"):
        d = post_json("/__rundown", {"action": action})
        names = {"next": "下一个", "prev": "上一个", "close": "收主画面", "clear": "清空素材带"}
        extra = ""
        if action in ("next", "prev"):
            extra = "（%d/%d）" % (d.get("index", 0) + 1, len(d.get("rundown") or []))
        print("✓ %s%s" % (names[action], extra))
        return
    die("未知操作：%s（add/next/prev/close/clear/list）" % action)


def cmd_slide(args):
    """手动翻图：序号从 1 数（人看的），接口里从 0 数。"""
    if not args:
        die("用法：live.py slide <序号>|next|prev|off")
    act = args[0].strip().lower()
    if act in ("next", "prev"):
        body = {"action": act}
    elif act in ("off", "close"):
        body = {"action": "off"}
    else:
        try:
            body = {"index": int(act) - 1}
        except ValueError:
            die("用法：live.py slide <序号>|next|prev|off")
    d = post_json("/__slide", body)
    if not d.get("ok"):
        die(d.get("why") or "翻图失败（这一场有 slides.json 吗）")
    if d.get("off"):
        print("✓ 收图，回同台")
        return
    print("✓ 第 %d/%d 张 · %s" % (d["index"] + 1, d.get("total", 0),
                                  d.get("title") or ""))


def read_text(args):
    """--now 之后的文本，或从 stdin 读"""
    instant = False
    if "--now" in args:
        instant = True
        args.remove("--now")
    if args == ["-"] or args == []:
        text = sys.stdin.read()
    else:
        text = " ".join(args)
    return text.strip(), instant


def _port_open(port, timeout=1.0):
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def _page_alive():
    """页面在吗：看服务端有没有已接管的 WS 连接。"""
    try:
        with urllib.request.urlopen(BASE + "/__health", timeout=2) as r:
            h = json.loads(r.read().decode("utf-8"))
        return bool(h.get("leader") or (h.get("clients") or 0) > 0)
    except Exception:
        return False


def cmd_doctor(args):
    """体检：依赖、端口、凭据、状态、磁盘。不碰正在直播的那场。"""
    from show.doctor import report
    raise SystemExit(report(engine_check="--engine" in args))


def cmd_start(args):
    """开一场。标题和副标题都是必填 —— 没有它们，这场在历史里就是个编号。"""
    if not args:
        die('用法：live.py start "主标题" "副标题"\n'
            '  副标题就是这一期一句话的说明。')
    title = (args[0] if args else "").strip()
    subtitle = " ".join(args[1:]).strip()
    if not subtitle:
        die('还缺副标题。一场直播必须能一句话说清聊什么：\n'
            '  python3 live.py start "%s" "AI 对就业的影响"' % title)

    # 开播 = 一套固定动作。先自检，任何一项不过就先说清楚，
    # 别让直播带着病上线。
    from show import brief as _brief
    from show.recorder import label as _label
    from show.recorder import peek_current, set_identity, start_session

    problems = []
    if not _port_open(cfg.stage_port):
        problems.append("服务没跑（%d）—— 画面和声音都出不来" % cfg.stage_port)
    if not _page_alive():
        problems.append("浏览器还没打开页面（听不到你说话，你也看不到画面更新）")

    # 先记下上一场（只读指针，不创建），再开新场 ——
    # 顺序反了会顺手创建出一个空场次，编号白白跳一号。
    prev = peek_current()

    meta = start_session(title)
    if subtitle:
        meta = set_identity(title, subtitle)

    # 新场次必须从「准备」开始：不重置的话，阶段会停上一场的 end，
    # 耳朵开着它就会乱搭话。
    _st.update(phase="prep", scene="intro", muted=False,
               work={"label": "", "started": 0.0, "steps": []},
               rundown=[], rundownIndex=-1, live_at=0.0,
               studio="talk", translate=True, floor="auto",
               media={"kind": "none", "url": "", "title": "", "sound": False, "mute_ai": True}, title=title, subtitle=subtitle)

    # 拿上一场的记录做跨场记忆
    try:
        from show.memory import write_memory_file
        m = write_memory_file(prev_id=(prev or {}).get("id"))
        if m:
            print("✓ 已接上上一场的记忆（%d 字）" % len(m))
    except Exception as e:
        print("  ! 记忆提炼失败（不影响开播）：%s" % e)

    try:
        consumed = _brief.consume(meta["id"])
        if consumed["chars"]:
            print("✓ 本场素材 %d 字，编成 %d 张卡" % (consumed["chars"], len(consumed["cards"])))
    except Exception as e:
        print("  ! 素材处理失败：%s" % e)
    s = {**copy.deepcopy(DEFAULT), "scene": "intro"}
    post_state(s)

    print("✓ 开播  %s" % _label(meta))
    if problems:
        for p in problems:
            print("  ! " + p)
    else:
        print("  ✓ 页面在线  ✓ 服务 %d（舞台 + 语音同进程）" % cfg.stage_port)
    print("  记录 %s" % (meta["id"]))
    return 0 if not problems else 1


def _creds():
    """带外凭据：优先读服务写下的本机私有文件。"""
    p = cfg.state_file.parent / "rtc.json"
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        if d.get("token") and d.get("base"):
            return d["token"], d["base"]
    except Exception:
        pass
    tok = cfg.token_or()
    return tok, ""


def cmd_prep(args):
    from show import brief
    if args and args[0] == "--file":
        if len(args) < 2:
            die("用法：live.py prep --file 路径")
        n = brief.add_file(args[1])
        print("✓ 已读入素材（累计 %d 字）" % n)
        return
    if args and args[0] == "--title":
        title = " ".join(args[1:]) or "未命名直播"
        brief.set_title(title)
        print("✓ 本场标题：%s" % title)
        return
    if not args:
        die('用法：live.py prep "素材"  /  prep --file 路径  /  prep --title "标题"')
    n = brief.add(" ".join(args))
    print("✓ 已记下（累计 %d 字）" % n)


def cmd_brief():
    from show import brief
    text = brief.read()
    meta = brief.get_meta()
    if not text and not meta:
        print("还没有喂素材（这一场就是空手发挥）")
        return
    if meta.get("title"):
        print("标题：%s" % meta["title"])
    if text:
        cards = brief.build_cards(text)
        print("素材 %d 字，能编成 %d 张卡：" % (len(text), len(cards)))
        for c in cards:
            print("  %s  %s" % (c["kicker"], c["title"]))


PHASES = {"prep": "blank", "live": "dual", "pause": "pause", "end": "outro"}


def cmd_work(args):
    import urllib.request as ur
    if args and args[0] == "--done":
        body = {"label": "", "done": True}
    elif args and args[0] == "--step":
        body = {"step": " ".join(args[1:])}
    else:
        text = " ".join(args).strip()
        if not text:
            die('用法：live.py work "正在查 A股细节"  |  work --step "板块回来了"  |  work --done')
        body = {"label": text}
    from app import state as _st
    if body.get("done"):
        _st.set_work()
        print("· 已结束")
    else:
        _st.set_work(label=body.get("label", ""), step=body.get("step", ""))
        print("· %s" % (body.get("step") or body.get("label")))


def cmd_title(args):
    from show.recorder import set_identity, label
    if not args:
        die('用法：live.py title "主标题" "副标题"')
    t = args[0]
    sub = " ".join(args[1:]) if len(args) > 1 else None
    try:
        m = set_identity(t, sub)
    except ValueError as e:
        die(str(e))
    _st.update(title=m.get("title") or t, subtitle=m.get("subtitle") or "")
    print("✓ %s" % label(m))
    if m.get("subtitle"):
        print("  副标题：%s" % m["subtitle"])


def cmd_prune(args):
    """删空场次（读状态时不再顺手建场次，这里只清理历史遗留）。"""
    from show.recorder import prune_empty, peek_current
    keep = (peek_current() or {}).get("id", "")
    gone = prune_empty(keep=keep)
    if not gone:
        print("✓ 没有空场次")
        return
    print("✓ 删掉 %d 个空场次：%s" % (len(gone), " ".join(gone)))


def cmd_retitle(args):
    """给历史场次补标题。"""
    if len(args) < 2:
        die('用法：live.py retitle 0003 "主标题" "副标题"')
    sid = args[0].strip()
    title = args[1].strip()
    subtitle = " ".join(args[2:]).strip()
    from show.recorder import SESSIONS, _write_meta
    import json as _j
    f = SESSIONS / sid / "meta.json"
    if not f.exists():
        die("没有这一场：%s" % sid)
    m = _j.loads(f.read_text("utf-8"))
    m["title"] = title
    if subtitle:
        m["subtitle"] = subtitle
    _write_meta(m)
    from show import schema
    left = schema.problems(m)
    print("✓ 第 %s 场 → %s" % (sid, title))
    if left:
        print("  还缺：%s" % "；".join(left))


def cmd_topics(args):
    from show import topics as _tp
    from show.recorder import set_taxonomy
    try:
        if not args:
            t, c = _tp.suggest()
            m = set_taxonomy(topics=t, category=c)
            print("✓ 自动提了话题：%s   分类：%s" % ("、".join(m["topics"]), m["category"]))
            return
        items = [x.strip() for x in " ".join(args).replace("，", ",").split(",") if x.strip()]
        m = set_taxonomy(topics=items)
    except ValueError as e:
        die(str(e))
    print("✓ 话题：%s" % "、".join(m["topics"]))


def cmd_category(args):
    from show.recorder import set_taxonomy
    if not args:
        die('用法：live.py category "财经 · 闲聊"')
    try:
        m = set_taxonomy(category=" ".join(args))
    except ValueError as e:
        die(str(e))
    print("✓ 分类：%s" % m["category"])


def cmd_open(args=None):
    """自动打开 3D 演播室独立应用窗口，无地址栏、无标签页。"""
    import subprocess
    chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if not os.path.exists(chrome):
        die("没找到 Chrome")
    subprocess.Popen([chrome, "--app=%s/" % BASE,
                      "--window-size=1280,720",
                      "--user-data-dir=" + os.path.expanduser("~/.live-app")],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("✓ 已自动打开 3D 演播室独立应用窗口（无地址栏、无标签页，横屏 16:9）")
    print("  共享这个窗口，不要共享整个屏幕")


def cmd_reply(args):
    """导演（我）往准备记录里回一句。准备阶段只有王哥和导演两个人。"""
    import urllib.request as ur
    text = " ".join(args).strip()
    if not text:
        die('用法：live.py reply "……"')
    body = json.dumps({"text": text, "kind": "text"}, ensure_ascii=False).encode()
    req = ur.Request(BASE + "/__reply", data=body,
                     headers={"Content-Type": "application/json"})
    try:
        with ur.urlopen(req, timeout=5) as r:
            r.read()
        print("· 导演：%s" % text[:40])
    except Exception as e:
        die("失败：%s" % e)


def cmd_mute(on):
    from app import state as _st
    _st.set_muted(on)
    print("✓ 已%s" % ("静音" if on else "放开"))


def cmd_progress(args):
    """后台干了什么，落一条。准备页会显示，开播前提炼也会读进去。"""
    import urllib.request as ur
    text = " ".join(args).strip()
    if not text:
        die('用法：live.py progress "正在查日股"')
    done = text.startswith("✓")
    body = json.dumps({"who": "后台", "text": text.lstrip("✓ "), "kind": "work",
                       "done": done}, ensure_ascii=False).encode()
    req = ur.Request(BASE + "/__prep", data=body, headers={"Content-Type": "application/json"})
    try:
        with ur.urlopen(req, timeout=5) as r:
            r.read()
        print("· %s" % text)
    except Exception as e:
        die("写入失败：%s" % e)


def cmd_hotwords(args):
    """从准备材料里抽专名，给 ASR/prompt 用。"""
    from show.hotwords import save, load
    if args and args[0] == "--show":
        terms = load()
        print("热词表 %d 条：" % len(terms))
        for i in range(0, len(terms), 6):
            print("  " + "  ".join(terms[i:i+6]))
        return
    terms = save()
    if not terms:
        print("– 准备材料里没抽到专名（可以在材料里写一行「热词：A、B、C」）")
        return
    print("✓ 热词 %d 条：" % len(terms))
    for i in range(0, len(terms), 6):
        print("  " + "  ".join(terms[i:i+6]))


def cmd_distill():
    """准备阶段的对话 → 一次 LLM 提炼 → 开播用的简报。"""
    import asyncio
    from show.distill import distill
    r = asyncio.run(distill())
    if not r.get("ok"):
        print("– 没有提炼：%s" % r.get("why", ""))
        return
    print("✓ 提炼完成 %d 字，%d 张卡" % (r["chars"], r["cards"]))
    print("  已写入 sessions/<id>/brief.md（live 阶段读这个）")


def _post(path, body, timeout=20):
    """给本地服务发一个 JSON POST，回解析后的 dict。"""
    import urllib.request as ur
    req = ur.Request(BASE + path, data=json.dumps(body).encode(),
                     headers={"Content-Type": "application/json"})
    with ur.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode() or "{}")


def _busy(on, text=""):
    """让台上那页弹/收遮罩。CLI 触发时，浏览器里也该看得见。"""
    import urllib.request as ur
    try:
        body = json.dumps({"on": on, "text": text}).encode()
        req = ur.Request(BASE + "/__busy", data=body,
                         headers={"Content-Type": "application/json"})
        ur.urlopen(req, timeout=3).read()
    except Exception:
        pass


def cmd_phase(args):
    """
    四个阶段，不是四个页面 —— 同一个页面，四种状态。

      prep   准备：标题页，你们俩在对词
      live   直播：同台
      pause  暂停：同台 + 暂停提示
      end    结束：总结滚动 + 素材引流
    """
    if not args or args[0] not in PHASES:
        die("用法：live.py phase prep|live|pause|end")
    ph = args[0]

    # 阶段是单向的：准备只属于"新建场次"，已经开始就不能退回去。
    if ph == "prep":
        try:
            cur = (get_state() or {}).get("phase") or "prep"
        except Exception:
            cur = "prep"
        if cur in ("live", "pause", "end"):
            die("这一场已经在「%s」，回不到准备阶段。\n"
                "  要重新准备，就新建一场：python3 live.py start \"标题\"" % cur)
    # 正常路径：/__phase 统一编排（身份校验、开播提炼、引擎预连、cues/view 复位、过渡页）；CLI 只传参。
    try:
        r = _post("/__phase", {"phase": ph}, timeout=180)
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            body = {}
        die("切阶段失败：%s" % (body.get("why") or "HTTP %s" % e.code))
    except Exception as e:
        if _port_open(cfg.stage_port): die("切阶段失败（服务仍在运行，请求异常）：%s" % e)
        print("  ! 服务未就绪（%s），走离线兜底：只写状态，跳过提炼/预连/复位" % e)
    else:
        if not r.get("ok"):
            die("切阶段失败：%s" % (r.get("why") or r))
        print("✓ 阶段 → %s%s" % (ph, "（总结已生成）" if ph == "end" else ""))
        return

    # —— 离线兜底（服务没起）：保持旧行为，只落状态，供下次启动读取。
    if ph == "live":
        # 准备阶段有内容，就先提炼一次再开播。提炼要十几秒，台上得看得见"在忙"。
        _busy(True, "正在提炼本场简报")
        try:
            from show.distill import prep_rows
            from show.recorder import current_session
            if len(prep_rows(current_session()["id"])) >= 2:
                cmd_distill()
        except Exception as e:
            print("  ! 提炼失败（不影响开播）：%s" % e)
        finally:
            _busy(False)
    if ph == "end":
        try:
            import asyncio as _aio
            from show.distill import summarize_show
            r = _aio.run(summarize_show())
            if r.get("ok"):
                print("✓ 离线总结 %d 字" % r["chars"])
            else:
                print("– 未生成总结：%s" % r.get("why", ""))
        except Exception as e:
            print("  ! 总结失败（不影响下播）：%s" % e)
    # 先读当前状态再合并：update 只覆盖传入字段，但 scene 的默认值
    # 依赖当前版面（暂停要保留原画面）。
    import time as _t
    from app import state as _st
    cur = _st.read()
    kw = {"phase": ph}
    if ph == "live":
        now = (cur.get("scene") or "").strip()
        scene = "dual" if now in ("", "intro", "blank", "outro") else now
        if not cur.get("live_at"):
            kw["live_at"] = _t.time()   # 第一次开播；暂停/恢复不重置
    else:
        scene = PHASES[ph] if ph != "pause" else cur.get("scene")
    kw["scene"] = scene
    _st.update(**kw)
    print("⚠ 离线写状态：阶段 → %s（%s）；预连/复位/过渡页未执行" % (ph, scene))


def cmd_discard():
    from show import brief
    brief.discard()
    print("✓ 暂存素材已清空")


def _rtc():
    """从舞台服务拿引擎的会话信息和 HTTP 基地址。"""
    try:
        with urllib.request.urlopen(BASE + "/__session", timeout=3) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        die("拿不到引擎会话 —— 服务没跑？")


def cmd_tell(text):
    """带外注入：不经过场景通道，直接进它正在跑的那一轮。"""
    import urllib.request as ur
    info = _rtc()
    sid, base = info.get("session_id"), info.get("base")
    if not sid or not base:
        die("引擎还没建立会话（先说一句让它连上）")
    token, _b = _creds()
    if not token:
        die("没有 token（音频服务没跑过？它会在 .private/rtc.json 里留一份）")
    body = json.dumps({"text": text}).encode()
    req = ur.Request(f"{base}/sessions/{sid}/inject", data=body,
                     headers={"Authorization": "Bearer " + token,
                              "Content-Type": "application/json"})
    try:
        with ur.urlopen(req, timeout=15) as r:
            ok = json.loads(r.read().decode())
        print("✓ 已插话 · " + text[:40])
    except Exception as e:
        die("插话失败：%s" % e)


def cmd_hush():
    import urllib.request as ur
    info = _rtc()
    sid, base = info.get("session_id"), info.get("base")
    token, _b = _creds()
    if not token:
        die("没有 token")
    req = ur.Request(f"{base}/sessions/{sid}/interrupt", data=b"",
                     headers={"Authorization": "Bearer " + token})
    try:
        ur.urlopen(req, timeout=10).read()
        print("✓ 已打断")
    except Exception as e:
        die("打断失败：%s" % e)


def cmd_nudge():
    import urllib.request as ur
    req = ur.Request(BASE + "/__nudge", data=b"", method="POST")
    try:
        with ur.urlopen(req, timeout=30) as r:
            d = json.loads(r.read().decode())
        print("✓ 它接了一句" if d.get("ok") else "– 它选择不说")
    except Exception as e:
        die("触发失败：%s" % e)


def cmd_tail(n=8):
    """最近几轮对话。直播中他说"你看看"就跑这个。"""
    from show.recorder import SESSIONS, current_session
    p = SESSIONS / current_session()["id"] / "audio.jsonl"
    if not p.exists():
        print("本场还没有对话")
        return
    rows = []
    for line in p.read_text("utf-8", errors="replace").splitlines():
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("type") in ("user.said", "ai.said"):
            rows.append(d)
    for d in rows[-n:]:
        t = int(d.get("t", 0))
        who = "你" if d["type"] == "user.said" else "半拍"
        print("%02d:%02d  %s：%s" % (t // 60, t % 60, who, (d.get("text") or "")[:70]))


def cmd_transcript(args):
    import subprocess
    r = subprocess.run([sys.executable, "-m", "show.transcript"] + list(args),
                       cwd=str(Path(__file__).resolve().parent),
                       capture_output=True, text=True)
    sys.stdout.write((r.stdout or "") + (r.stderr or ""))
    raise SystemExit(r.returncode)


def main():
    if len(sys.argv) < 2:
        sys.stdout.write(__doc__.strip() + "\n")
        return

    cmd = sys.argv[1]
    args = sys.argv[2:]

    if cmd == "prep":
        cmd_prep(args)
        return

    if cmd == "brief":
        cmd_brief()
        return

    if cmd == "work":
        cmd_work(args)
        return

    if cmd == "title":
        cmd_title(args)
        return

    if cmd == "prune":
        cmd_prune(args)
        return

    if cmd == "retitle":
        cmd_retitle(args)
        return

    if cmd == "topics":
        cmd_topics(args)
        return

    if cmd == "category":
        cmd_category(args)
        return

    if cmd == "reply":
        cmd_reply(args)
        return

    if cmd == "mute":
        cmd_mute(True)
        return

    if cmd == "unmute":
        cmd_mute(False)
        return

    if cmd == "progress":
        cmd_progress(args)
        return

    if cmd == "hotwords":
        cmd_hotwords(args)
        return

    if cmd == "distill":
        cmd_distill()
        return

    if cmd == "phase":
        cmd_phase(args)
        return

    if cmd == "discard":
        cmd_discard()
        return

    if cmd == "transcript":
        cmd_transcript(args)

    if cmd == "tail":
        cmd_tail(int(args[0]) if args else 8)
        return

    if cmd == "tell":
        if not args:
            die("用法：live.py tell \"要对它说的话\"")
        cmd_tell(" ".join(args))
        return

    if cmd == "nudge":
        cmd_nudge()
        return

    if cmd == "hush":
        cmd_hush()
        return

    if cmd == "doctor":
        cmd_doctor(args)
        return

    if cmd == "start":
        raise SystemExit(cmd_start(args))

    if cmd == "open":
        cmd_open(args)
        return

    if cmd == "status":
        s = get_state()
        ai = s.get("ai") or {}
        secs = ""
        if ai.get("status") == "thinking" and ai.get("since"):
            import time

            secs = " %.0fs" % (time.time() - ai["since"] / 1000.0)
        media = s.get("media") or {}
        print(
            "scene=%-5s cam=%s panel=%s mute=%s card=%d  media=%s  ai=%s%s %r"
            % (
                s.get("scene"),
                "on" if s.get("camVisible") else "off",
                "on" if s.get("aiVisible") else "off",
                "on" if s.get("muted") else "off", s.get("cardIndex", 0) + 1,
                (media.get("kind") or "none") if media.get("url") else "none",
                ai.get("status", "idle"),
                secs,
                brief(ai.get("text", "")),
            )
        )
        return

    s = get_state()

    if cmd == "rundown":
        cmd_rundown(args)
        return

    if cmd == "slide":
        cmd_slide(args)
        return

    if cmd == "media":
        cmd_media(args)
        return

    if cmd == "studio":
        cmd_studio(args)
        return

    if cmd == "translate":
        cmd_translate(args)
        return

    if cmd == "direction":
        cmd_direction(args)
        return

    if cmd == "floor":
        cmd_floor(args)
        return

    if cmd == "yield":
        cmd_yield()
        return

    if cmd in SHORTCUTS or cmd == "scene":
        if cmd == "scene":
            if not args:
                die("用法：live.py scene %s" % "|".join(SCENES))
            target = args[0]
        else:
            target = cmd
        if target not in SCENES:
            die("未知场景：%s（可用 %s）" % (target, "/".join(SCENES)))
        patch_state(scene=target)
        print("✓ 场景 → %s" % target)
        return

    if cmd == "say":
        text, instant = read_text(args)
        if not text:
            die("没有文本")
        ai = {
            "text": text[:TEXT_LIMIT],
            "status": "done" if instant else "typing",
            "since": 0 if instant else int(__import__("time").time() * 1000),
        }
        patch = {"ai": ai}
        if s.get("scene") not in ("dual", "ai", "media"):
            patch["scene"] = "dual"
        patch_state(**patch)
        print("✓ 已推送%s · %s" % ("（瞬现）" if instant else "", brief(text)))
        return

    if cmd == "reset":
        patch_state(scene="intro",
                    media={"kind": "none", "url": "", "title": "", "sound": False},
                    ai={"text": "", "status": "idle", "since": 0})
        print("✓ 已回到开场（清空 AI 面板与主画面）")
        return

    if cmd == "think":
        import time

        # 保留上一句：清空会让面板看起来断了
        ai = {"text": (s.get("ai") or {}).get("text", ""),
              "status": "thinking", "since": int(time.time() * 1000)}
        patch = {"ai": ai}
        if s.get("scene") not in ("dual", "ai", "media"):
            patch["scene"] = "dual"
        patch_state(**patch)
        print("✓ 思考中 · 计时开始")
        return

    if cmd == "clear":
        patch_state(ai={"text": "", "status": "idle", "since": 0})
        print("✓ AI 面板已清空")
        return

    if cmd == "card":
        if not args:
            die("用法：live.py card <n>")
        try:
            n = int(args[0]) - 1
        except ValueError:
            die("卡片序号要是数字")
        idx = max(0, n)
        patch_state(cardIndex=idx, scene="card")
        print("✓ 卡片 %d" % (idx + 1))
        return

    if cmd in ("next", "prev"):
        idx = max(0, s.get("cardIndex", 0) + (1 if cmd == "next" else -1))
        patch_state(cardIndex=idx, scene="card")
        print("✓ 卡片 %d" % (idx + 1))
        return

    if cmd == "toggle":
        key = {"cam": "camVisible", "ai": "aiVisible", "mirror": "mirror", "guides": "guides"}
        if not args or args[0] not in key:
            die("用法：live.py toggle cam|ai|mirror|guides")
        k = key[args[0]]
        val = not s.get(k)
        patch_state(**{k: val})
        print("✓ %s → %s" % (args[0], "on" if val else "off"))
        return

    die("未知命令：%s（scene/say/think/clear/card/next/prev/toggle/status）" % cmd)


if __name__ == "__main__":
    main()
