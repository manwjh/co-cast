# -*- coding: utf-8 -*-
"""生成两张图（SVG）：

  docs/system-architecture.svg   运行时拓扑：浏览器 / 单进程 aiohttp / 云端
  docs/dataflow.svg              一轮语音 + 一次委托的端到端数据流

只依赖标准库。字体按 macOS 常见字体回退，渲染用：
  rsvg-convert -w 2400 -o docs/system-architecture.png docs/system-architecture.svg
"""

from pathlib import Path

BG, PANEL = "#0B0B0C", "#131314"
INK, DIM = "#E3DACB", "#8A857A"
WARM, COOL, GREEN, RED, GREY = "#FF7A45", "#3FE0FF", "#D9FF43", "#FF4D3D", "#8A857A"
LINE = "rgba(227,218,203,.14)"
FONT = "PingFang SC, Helvetica Neue, Helvetica, Arial, sans-serif"
MONO = "SF Mono, Menlo, PingFang SC, monospace"

OUT: list[str] = []


def add(s: str) -> None:
    OUT.append(s)


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def tw(s: str, size: float) -> float:
    """粗略估宽：CJK 1em，西文 0.6em（宁可高估）。"""
    return sum(size * (1.0 if ord(c) > 0x2E7F else 0.60) for c in s)


def text(x, y, s, size=12, fill=DIM, weight=None, anchor="start", mono=False, op=1.0):
    fam = MONO if mono else FONT
    w = f' font-weight="{weight}"' if weight else ""
    o = f' opacity="{op}"' if op != 1.0 else ""
    add(f'<text x="{x}" y="{y}" fill="{fill}" font-size="{size}"{w}{o} '
        f'text-anchor="{anchor}" font-family="{fam}">{esc(s)}</text>')


def box(x, y, w, h, title, lines=(), accent=GREY, sub="", title_size=15.5):
    add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{PANEL}" '
        f'stroke="{accent}" stroke-opacity=".42"/>')
    add(f'<rect x="{x}" y="{y}" width="4" height="{h}" rx="2" fill="{accent}"/>')
    text(x + 18, y + 26, title, title_size, accent, weight="600")
    if sub:
        text(x + 18, y + 44, sub, 11.5, DIM)
    yy = y + (64 if sub else 48)
    for ln in lines:
        c = DIM
        if ln.startswith("!"):
            c, ln = COOL, ln[1:]
        elif ln.startswith("+"):
            c, ln = GREEN, ln[1:]
        elif ln.startswith("-"):
            c, ln = WARM, ln[1:]
        elif ln.startswith("#"):
            c, ln = INK, ln[1:]
        text(x + 18, yy, ln, 11.6, c, mono=True)
        yy += 17.6


def label(x, y, s, color=DIM, size=11, anchor="middle"):
    w = tw(s, size) + 12
    if anchor == "middle":
        x0 = x - w / 2
    elif anchor == "end":
        x0 = x - w
    else:
        x0 = x
    add(f'<rect x="{x0}" y="{y - 11}" width="{w}" height="16" rx="4" fill="{BG}"/>')
    text(x, y + 1, s, size, color, anchor=anchor)


def arrow(pts, color=DIM, dash=False, head=True):
    d = "".join(f'{"M" if i == 0 else "L"}{x},{y} ' for i, (x, y) in enumerate(pts))
    dash_s = ' stroke-dasharray="6 5"' if dash else ""
    mk = f' marker-end="url(#m{color[1:]})"' if head else ""
    add(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.7" '
        f'stroke-linejoin="round"{mk}{dash_s}/>')


def note(cx, y, lines, color=COOL, w=280, size=11):
    h = len(lines) * 16 + 12
    add(f'<rect x="{cx - w / 2}" y="{y - h / 2}" width="{w}" height="{h}" rx="7" '
        f'fill="#16171A" stroke="{color}" stroke-opacity=".45"/>')
    yy = y - h / 2 + 17
    for ln in lines:
        text(cx, yy, ln, size, color, anchor="middle")
        yy += 16


def svg_open(w, h):
    OUT.clear()
    add(f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}">')
    add("<defs>")
    for c in (WARM, COOL, GREEN, GREY, RED, INK):
        add(f'<marker id="m{c[1:]}" viewBox="0 0 10 10" refX="9.2" refY="5" '
            f'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
            f'<path d="M0,0 L10,5 L0,10 z" fill="{c}"/></marker>')
    add("</defs>")
    add(f'<rect width="{w}" height="{h}" fill="{BG}"/>')


def svg_save(path: Path):
    add("</svg>")
    path.write_text("\n".join(OUT), encoding="utf-8")


# ══════════════════════════════════════════════════════════════════
# 图 1 · 系统架构
# ══════════════════════════════════════════════════════════════════
def architecture() -> Path:
    W, H = 1780, 1040
    svg_open(W, H)
    text(36, 52, "co-cast · 系统架构", 25, INK, weight="600")
    text(36, 78, "浏览器 → 单进程 aiohttp → 云端引擎 / 导演。状态只有一个真源：磁盘。", 13, DIM)
    text(1700, 52, "v0.34.19", 12, DIM, anchor="end")

    for x, t in ((36, "浏览器"), (526, "本机 · 单进程"), (1396, "外部")):
        text(x, 122, t, 11, DIM)
        add(f'<line x1="{x}" y1="130" x2="{x + tw(t, 11) + 8}" y2="130" stroke="{LINE}"/>')

    # ── 左：三个页面 + CLI ──────────────────────────────
    box(36, 140, 380, 210, "舞台页", [
        "#Vue 3 · StageApp.vue（frontend/dist）",
        "voice-client.ts  麦克风 48k→16k / 播放",
        "canvas 摄像头帧，2.5s 一帧 → WS",
        "播放队列 AudioContext 48k · play 心跳 300ms",
        "SSE /__events · /__state 400ms 兜底",
        "快捷键 · 字幕 · 素材 · 卡片 · 波形",
        "-被直播工具（OBS / 录屏）捕获的就是这一页",
    ], WARM, sub="直播前台：被捕获的那一页")

    box(36, 366, 380, 154, "控制台", [
        "#ConsoleApp.vue",
        "阶段 · 打断 · 只听不说 · 话语权",
        "版面 · 素材带 · 声音 · 翻译",
        "场次历史（点开看总结）",
        "-同源请求，全走 :8765",
    ], COOL, sub="主播的手机 / 第二屏")

    box(36, 536, 380, 154, "观测台", [
        "#ObserveApp.vue（只读）",
        "/__health 1s：leader / stream / uplink",
        "/__tail 2s：audio.log 末 200 行",
        "SSE levels 100ms：波形 / 帧率 / 电平",
        "/__mic.wav 最近 10s 上行留证",
    ], GREY, sub="排障用：不碰主系统")

    box(36, 706, 380, 120, "live.py CLI", [
        "#start · phase · scene · media · reply",
        "tell · hush · nudge · prep · brief",
        "全部走 HTTP，不直连引擎",
    ], GREY, sub="导演 / 运维的命令行")

    # ── 中：进程容器 + 四层 ─────────────────────────────
    add(f'<rect x="526" y="132" width="770" height="724" rx="14" fill="#101011" '
        f'stroke="{GREY}" stroke-opacity=".35" stroke-dasharray="8 6"/>')
    text(544, 158, "server.py · aiohttp :8765", 15.5, INK, weight="600")
    text(544, 176, "单进程：页面 + 耳朵 + 嘴。没有跨进程代理，也没有第二条会话。", 11.5, DIM)

    box(542, 190, 738, 124, "接入层 · app/http/", [
        "#HTTP   /__state /__prep /__cards /__sessions /__upload …",
        "#WS     /ws → ws_handler（app/turn/ws.py）",
        "#SSE    /__events（状态推送）· /__health · /__tail",
        "#静态   frontend/dist（页面唯一源）",
    ], GREY)

    # 编排层：两列
    box(542, 330, 738, 190, "编排层 · app/turn/", [], COOL)
    text(560, 384, "ws.py · 接入与上下行", 12, COOL, weight="600")
    text(910, 384, "rtc.py · 回合与委托", 12, COOL, weight="600")
    add(f'<line x1="900" y1="374" x2="900" y2="500" stroke="{LINE}"/>')
    ws_lines = [
        "leader 选举（同 cid 直接接管）",
        "MicIngest 拆帧 / 体检",
        "AGC + 谱减 + 静音门 −42dB",
        "rtc_q 入队（满则记 drops）",
        "视觉帧 → vision.observe",
        "play / interrupt / speak",
    ]
    rtc_lines = [
        "rtc_loop：一条常开流",
        "pump：silero VAD 分段推流",
        "finish_audio 去重 / finish_text 判定",
        "看门狗 12s / 20s 强制收尾",
        "assist.request → 后台委托",
        "translate_loop：聆听 / 翻译",
    ]
    for i, (a, b) in enumerate(zip(ws_lines, rtc_lines)):
        text(560, 410 + i * 17.6, a, 11.6, DIM, mono=True)
        text(910, 410 + i * 17.6, b, 11.6, DIM, mono=True)

    # 能力层：两列
    box(542, 536, 738, 160, "能力层", [], GREEN)
    text(560, 590, "voice/ · 引擎适配", 12, GREEN, weight="600")
    text(910, 590, "app/brain + vision · 大脑", 12, GREEN, weight="600")
    add(f'<line x1="900" y1="580" x2="900" y2="686" stroke="{LINE}"/>')
    vo = [
        "ports / registry：换引擎不动上层",
        "adapters/xknot_rtc：protocol v5",
        "vad silero · enhance · mic · peaks",
        "peaks / pushtap：波形与逐帧留证",
    ]
    br = [
        "dsh → rtc_plan → local（三级兜底）",
        "vision：Haar + 去抖状态机",
        "show/distill · hotwords · compose",
        "show/prep · memory：本场材料 / 跨场记忆",
    ]
    for i, (a, b) in enumerate(zip(vo, br)):
        text(560, 616 + i * 17.6, a, 11.6, DIM, mono=True)
        text(910, 616 + i * 17.6, b, 11.6, DIM, mono=True)

    # 状态层
    box(542, 712, 738, 132, "状态 · 记录 · 调度", [
        "#app/state.py  .private/state.json（rev 单调，文件锁）",
        "#app/bus.py    SSE 订阅者队列（落后丢帧，不阻塞）",
        "#show/recorder  每场 JSONL：audio / prep / stage / notes",
        "#app/director/orchestrate  _director_reply（准备阶段）",
    ], WARM)

    # ── 右：引擎 / 导演 / 约束 ──────────────────────────
    box(1396, 140, 348, 260, "RTC 引擎", [
        "+wss://…/v1/tools/rtc?features=assist",
        "+ASR → LLM → TTS（半拍）",
        "收：session.config / 音频帧 / finish_audio",
        "收：cancel(played_ms) / assist.result",
        "发：text · llm.delta · AudioChunk",
        "发：response.done · assist.request",
        "发：session.state · cancel.ack · finish",
        "protocol v5：turn_id / seq / assist",
        "同一 token 只允许一条会话",
        "-实测 TTFB 3–4s；委托等 5–30s",
    ], GREEN, sub="云端 · 半拍")

    box(1396, 416, 348, 154, "DSH 导演", [
        "-headless CLI：每次冷启动，有预算",
        "自带网页搜索 / 抓取",
        "直播委托：15s 预算（可超时降级）",
        "准备阶段：回复 / 简报（120s）",
        "答不了 → 回落本地 brain",
    ], RED, sub="deepseek-flash · 三个人里的第三个")

    box(1396, 586, 348, 244, "四条硬约束", [
        "1  同一 token 只允许一条 RTC 会话",
        "",
        "2  本地 VAD 判「说完」",
        "    云端 finish_text 判「答不答」",
        "",
        "3  assist 期间引擎静音等结果，",
        "    等多久由 deadline_ms 说",
        "",
        "4  录音 / 状态写盘失败不影响直播",
    ], GREY)

    # ── 底层：磁盘 ─────────────────────────────────────
    text(36, 878, "磁盘 · 唯一真源", 11, DIM)
    box(36, 886, 1708, 115, "文件（append-only，写盘失败不影响直播）", [
        "#.private/   state.json（阶段/画面/静音，rev 单调）· audio.log · audio-quality.jsonl · last-mic.wav · rtc.json",
        "#sessions/<id>/   meta.json · prep.jsonl · audio.jsonl · notes.jsonl · stage.jsonl · cards.json · hotwords.json · brief.md · summary.md",
        "#frontend/dist  页面产物（唯一页面源）· .private/media/ 拖进来的素材",
    ], WARM)

    # ── 连线 ──────────────────────────────────────────
    arrow([(416, 250), (522, 250)], COOL)
    label(469, 242, "WS 音频上行", COOL)

    arrow([(522, 300), (420, 300)], GREEN)
    label(469, 292, "事件 / PCM", GREEN)

    arrow([(416, 440), (522, 440)], COOL)
    label(469, 432, "POST", COOL)

    arrow([(416, 610), (522, 610)], GREY, dash=True)
    label(469, 602, "GET · SSE", GREY)

    arrow([(416, 760), (522, 760)], GREY, dash=True)
    label(469, 752, "HTTP", GREY)

    arrow([(1296, 360), (1392, 360)], COOL)
    label(1344, 352, "wss 上行", COOL)

    arrow([(1392, 392), (1300, 392)], GREEN)
    label(1344, 384, "事件下行", GREEN)

    arrow([(1296, 545), (1392, 545)], RED)
    label(1344, 537, "CLI", RED)

    arrow([(900, 844), (900, 882)], WARM)
    label(912, 864, "落盘 / 回读", WARM, anchor="start")

    text(36, 1026, "生成：docs/mk_maps.py", 10.5, DIM, op=.6)
    p = Path(__file__).resolve().parent / "system-architecture.svg"
    svg_save(p)
    return p


# ══════════════════════════════════════════════════════════════════
# 图 2 · 一轮语音 + 一次委托的数据流
# ══════════════════════════════════════════════════════════════════
def dataflow() -> Path:
    W, H = 1780, 1010
    svg_open(W, H)
    text(36, 52, "co-cast · 一轮对话的数据流", 25, INK, weight="600")
    text(36, 78, "从麦克风到扬声器，再到磁盘。⑩–⑬ 是引擎要外部信息时才走的分支。", 13, DIM)
    text(1700, 52, "v0.34.19", 12, DIM, anchor="end")

    lanes = [
        (210, "舞台页", "Vue · voice-client.ts", WARM),
        (550, "ws.py", "接入 · 前处理", COOL),
        (890, "rtc.py", "回合 · 看门狗", COOL),
        (1230, "RTC 引擎", "云端 · 半拍", GREEN),
        (1570, "DSH 导演", "headless · 子进程", RED),
    ]
    top, bot = 190, 856
    for cx, title, sub, color in lanes:
        x = cx - 150
        add(f'<rect x="{x}" y="118" width="300" height="64" rx="9" fill="{PANEL}" '
            f'stroke="{color}" stroke-opacity=".42"/>')
        add(f'<rect x="{x}" y="118" width="4" height="64" rx="2" fill="{color}"/>')
        text(cx, 144, title, 14.5, color, weight="600", anchor="middle")
        text(cx, 164, sub, 11, DIM, anchor="middle")
        add(f'<line x1="{cx}" y1="{top}" x2="{cx}" y2="{bot}" stroke="{LINE}" '
            f'stroke-dasharray="3 5"/>')

    def step(y, x1, x2, s, color, dash=False):
        arrow([(x1, y), (x2, y)], color, dash=dash)
        label((x1 + x2) / 2, y - 8, s, color)

    step(230, 210, 550, "① 20ms PCM 帧（16k / 640B）", COOL)
    note(550, 274, ["② 拆帧 / 体检 → AGC + 谱减", "静音门 −42dBFS（填零不丢帧）"], COOL)
    step(318, 550, 890, "③ rtc_q 入队", COOL)
    note(890, 360, ["④ silero VAD 判端点",
                    "speech_started → 补 pre-roll",
                    "speech_stopped → finish_audio"], COOL)
    step(416, 890, 1230, "⑤ push_audio 逐帧 + finish_audio", COOL)
    step(458, 1230, 890, "⑥ ASR：text / finish_text", GREEN)
    step(500, 890, 210, "⑦ asr 字幕 + 端点判定", GREEN)
    step(542, 1230, 890, "⑧ llm.delta → 文字；AudioChunk → PCM", GREEN)
    step(584, 890, 210, "⑨ PCM 下行（麦克风关）", GREEN)
    step(626, 1230, 890, "⑩ assist.request（可选分支）", RED)
    step(668, 890, 1570, "⑪ 后台任务（不阻塞 recv）", RED)
    step(710, 1570, 890, "⑫ 答复（预算 15s）", RED)
    step(752, 890, 1230, "⑬ assist.result（轮次活着才回传）", RED)
    step(794, 1230, 890, "⑭ response.done / canceled", GREEN)
    step(836, 890, 210, "⑮ ai_done → 开门，等下一句", GREEN)

    # 底部说明
    add(f'<rect x="36" y="872" width="1708" height="100" rx="10" fill="#101011" '
        f'stroke="{LINE}"/>')
    for i, (c, t) in enumerate(((COOL, "上行"), (GREEN, "下行"), (RED, "委托"))):
        x = 56 + i * 92
        add(f'<line x1="{x}" y1="896" x2="{x + 26}" y2="896" stroke="{c}" stroke-width="2"/>')
        text(x + 34, 900, t, 11, c)
    text(380, 900, "落盘：show/recorder → sessions/<id>/audio.jsonl（user.said / ai.said / ai.interrupted）", 11, DIM)
    text(56, 928, "委托不再堵循环：⑪ 起后台任务，assist 期间看门狗豁免；超出预算（默认 15s）立刻落本地兜底，并把结果回传。",
         11.5, GREEN)
    text(56, 952, "旁路：摄像头 2.5s/帧 → vision.observe → 去抖 → 写进 prompt；观测台 /__health 1s、/__tail 2s；状态推送走 SSE /__events。",
         11.5, DIM)

    p = Path(__file__).resolve().parent / "dataflow.svg"
    svg_save(p)
    return p


if __name__ == "__main__":
    a = architecture()
    b = dataflow()
    print("  ok", a.name, len(a.read_text("utf-8")), "字节")
    print("  ok", b.name, len(b.read_text("utf-8")), "字节")
