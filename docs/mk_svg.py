# -*- coding: utf-8 -*-
"""生成架构图：正交连线，三层（浏览器 / 本机 / 云端）+ 底部存储。

三个人：王哥（主播）、半拍（RTC 引擎）、导演（DSH）。
"""

W, H = 1720, 1360
BG, INK, DIM = "#0B0B0C", "#E3DACB", "#8A857A"
LINE = "rgba(227,218,203,.16)"
WARM, COOL, GREEN, RED, GREY = "#FF7A45", "#3FE0FF", "#D9FF43", "#FF4D3D", "#8A857A"

o = []
def add(s): o.append(s)
def esc(t): return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

def box(x, y, w, h, title, lines=(), accent=GREY, sub=""):
    add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="#131314" stroke="{accent}" stroke-opacity=".45"/>')
    add(f'<rect x="{x}" y="{y}" width="4" height="{h}" rx="2" fill="{accent}"/>')
    add(f'<text x="{x+18}" y="{y+28}" fill="{accent}" font-size="16" font-weight="600">{esc(title)}</text>')
    if sub:
        add(f'<text x="{x+18}" y="{y+47}" fill="{DIM}" font-size="12">{esc(sub)}</text>')
    yy = y + (68 if sub else 52)
    for ln in lines:
        c = DIM
        if ln.startswith("!"): c, ln = COOL, ln[1:]
        elif ln.startswith("+"): c, ln = GREEN, ln[1:]
        elif ln.startswith("-"): c, ln = WARM, ln[1:]
        elif ln.startswith("#"): c, ln = INK, ln[1:]
        add(f'<text x="{x+18}" y="{yy}" fill="{c}" font-size="12.5" '
            f'font-family="ui-monospace,Menlo,monospace">{esc(ln)}</text>')
        yy += 18.5

def path(pts, color=DIM, label="", lx=None, ly=None, dash=False):
    d = "".join(f'{"M" if i==0 else "L"}{x},{y} ' for i, (x, y) in enumerate(pts))
    dash_s = ' stroke-dasharray="7 6"' if dash else ''
    add(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.7" '
        f'stroke-linejoin="round" marker-end="url(#m{color[1:]})"{dash_s}/>')
    if label:
        px, py = (lx, ly) if lx is not None else pts[len(pts)//2]
        w = len(label) * 6.9 + 14
        add(f'<rect x="{px-w/2}" y="{py-12}" width="{w}" height="18" rx="4" fill="{BG}" stroke="{LINE}"/>')
        add(f'<text x="{px}" y="{py+1.5}" fill="{color}" font-size="11.5" text-anchor="middle">{esc(label)}</text>')

def vlabel(x, y, text, color=DIM):
    w = len(text) * 6.9 + 14
    add(f'<g transform="translate({x},{y}) rotate(-90)">')
    add(f'<rect x="{-w/2}" y="-12" width="{w}" height="18" rx="4" fill="{BG}" stroke="{LINE}"/>')
    add(f'<text x="0" y="1.5" fill="{color}" font-size="11.5" text-anchor="middle">{esc(text)}</text>')
    add('</g>')

def tag(x, y, text, color=DIM, size=11):
    add(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" letter-spacing="3">{esc(text)}</text>')

add(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">')
add('<defs>')
for c in (WARM, COOL, GREEN, GREY, RED):
    add(f'<marker id="m{c[1:]}" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="7" '
        f'markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{c}"/></marker>')
add('</defs>')
add(f'<rect width="{W}" height="{H}" fill="{BG}"/>')

add(f'<text x="40" y="50" fill="{INK}" font-size="25" font-weight="600">co-cast · 架构与数据流</text>')
add(f'<text x="40" y="75" fill="{DIM}" font-size="13.5">Three people on screen: 王哥（主播）· 半拍（RTC 引擎）· 导演（DSH）。One source of truth on disk.</text>')

# ── 分栏标题 ─────────────────────────────────────────
tag(40, 118, "浏览器")
tag(560, 118, "本机进程")
tag(1250, 118, "云端")

# ── 左：浏览器 ───────────────────────────────────────
box(40, 132, 400, 210, "舞台页", [
    "#index.html + app.js + face.js",
    "voice-client.js  麦克风 / 播放 / 波形",
    "SSE /__events  推送状态（页面无副本）",
    "400ms /__state  兜底轮询",
    "prep 打字→导演 · live 说话→半拍",
    "pause 遮罩 · end 总结",
], WARM, sub="被直播工具捕获的那一页")

box(40, 372, 400, 180, "控制台", [
    "打断 · 开始直播 · 暂停 · 结束",
    "只听不说 · 话语权 · 翻译 · 声音",
    "版面 · 素材带 · 字幕",
    "场次历史（点开看总结）",
    "!所有请求走 serve 代理（同源）",
], COOL, sub="主播的手机 / 第二屏")

box(40, 582, 400, 110, "命令行  live.py", [
    "start · phase · scene · media",
    "reply · work · prune · retitle",
    "doctor 体检",
], GREY, sub="导演（我）用它")

# ── 中：本机服务 ─────────────────────────────────────
box(560, 132, 560, 210, "server.py   :8765", [
    "GET  / /console /media  页面与素材",
    "GET  /__state /__prep /__cards",
    "GET  /__summary /__sessions  历史",
    "POST /__upload /__link /__media",
    "POST /__phase /__interrupt /__mute /__mic",
    "!转发给 audio_server（同进程复用）",
], GREY, sub="页面与状态 · 只画不发声")

box(560, 372, 560, 250, "audio_server.py（库，被 server.py 复用）", [
    "WS /ws  麦克风上行 / 事件下行",
    "#rtc_loop  一条常开流（单会话，多开就踢断）",
    "端点：本地 VAD + 云端 finish_text → 扣扳机",
    "llm.delta→文字 · AudioChunk→音频（闭麦）",
    "assist.request → delegate 委托",
    "/__phase /__interrupt /__mute /__mic",
    "GET /__health  leader/stream/uplink",
    "GET /__mic.wav  最近 10 秒上行",
], COOL, sub="声音的唯一入口与出口")

box(560, 652, 560, 220, "show/  逻辑库", [
    "state 唯一真源（文件锁+rev）· runtime 活状态",
    "recorder 事件流 · schema 必填约束",
    "distill 简报/总结 · memory 跨场记忆",
    "director + dsh_director 导演 · delegate 委托",
    "hotwords 专名 · topics · notes · config · doctor",
], WARM, sub="纯逻辑，被 server / audio 复用")

box(560, 902, 560, 140, "voice/  引擎适配", [
    "ports  VoiceEngine 协议（Mode/Capabilities）",
    "registry  按 URI 选适配器",
    "adapters  xknot_rtc（云端）· local_say（兜底）",
    "vad  本地端点（可选）",
], GREY, sub="换引擎不动上层")

# ── 右：云端引擎 ─────────────────────────────────────
box(1250, 132, 430, 230, "RTC 引擎", [
    "+ASR  →  LLM  →  TTS",
    "",
    "收：session.configure / 音频帧 / 触发",
    "发：ASR 文本 / llm.delta / AudioChunk",
    "发：response.done / assist.request",
    "-同一 token 只允许一条会话",
], GREEN, sub="wss://…/v1/tools/rtc · 半拍")

box(1250, 652, 430, 160, "DSH 导演", [
    "准备阶段把想法展开成可开播的东西",
    "本机 headless CLI 调用，跑完退出",
    "回导演回复（live.py reply）",
    "-与半拍（RTC）两条独立会话",
], RED, sub="deepseek-flash · 三个人里的第三个")

# ── 底：磁盘 ─────────────────────────────────────────
tag(560, 1060, "磁盘 · 唯一真源")
box(560, 1074, 1120, 250, "文件", [
    "#.private/state.json        唯一真源：阶段/画面/静音/工作条/标题（rev 单调）",
    "sessions/<id>/meta.json     本场身份（标题·副标题·话题·开始时间）",
    "sessions/<id>/prep.jsonl    准备记录（王哥 / 导演 / 后台）",
    "sessions/<id>/audio.jsonl   对白（user.said / ai.said / interrupt）",
    "sessions/<id>/notes.jsonl   聆听素材（转录/静默，非对话）",
    "sessions/<id>/brief.md      本场简报（live 阶段 prompt 只读这个）",
    "sessions/<id>/summary.md    下播总结",
    "sessions/<id>/cards.json   卡片 · stage.jsonl 画面变化 · hotwords.json 专名",
    "-.private/memory.md          最后一场记忆指针 · rtc.json 凭据 · media/ 素材",
], WARM)

# ── 连线（正交）──────────────────────────────────────
# 舞台 → 语音：麦克风音频（走廊 x=500）
path([(440, 200), (500, 200), (500, 460), (556, 460)], WARM)
vlabel(500, 340, "麦克风音频 WS")

# 语音 → 舞台：事件（走廊 x=526）
path([(556, 560), (526, 560), (526, 235), (444, 235)], COOL)
vlabel(526, 410, "asr / 文本 / 音频")

# 舞台 ↔ 服务：状态推送
path([(440, 300), (556, 300)], GREY, dash=True)
add(f'<rect x="448" y="288" width="90" height="18" rx="4" fill="{BG}" stroke="{LINE}"/>')
add(f'<text x="493" y="301.5" fill="{GREY}" font-size="11.5" text-anchor="middle">SSE / 轮询</text>')

# 控制台 → 服务（代理）
path([(440, 470), (556, 470)], COOL)
add(f'<rect x="424" y="458" width="86" height="18" rx="4" fill="{BG}" stroke="{LINE}"/>')
add(f'<text x="467" y="471.5" fill="{COOL}" font-size="11.5" text-anchor="middle">按钮 → POST</text>')

# CLI → 服务
path([(440, 630), (556, 630)], GREY, dash=True)
add(f'<rect x="440" y="618" width="52" height="18" rx="4" fill="{BG}" stroke="{LINE}"/>')
add(f'<text x="466" y="631.5" fill="{GREY}" font-size="11.5" text-anchor="middle">live.py</text>')

# server → audio（复用）
path([(800, 342), (800, 372)], GREY)
add(f'<rect x="758" y="350" width="46" height="18" rx="4" fill="{BG}" stroke="{LINE}"/>')
add(f'<text x="781" y="363.5" fill="{GREY}" font-size="11.5" text-anchor="middle">复用</text>')

# audio → show
path([(700, 622), (700, 652)], GREY)
# audio → voice（右侧绕行，走廊 x=1150）
path([(1120, 600), (1150, 600), (1150, 940), (1120, 940)], GREY)

# voice → RTC（走廊 x=1170）
path([(1120, 1000), (1170, 1000), (1170, 250), (1246, 250)], COOL)
vlabel(1170, 620, "WS 上行")
# RTC → audio（事件下行，走廊 x=1200）
path([(1246, 300), (1200, 300), (1200, 580), (1120, 580)], GREEN)
vlabel(1200, 440, "事件下行")

# show → DSH（导演，headless CLI）
path([(1120, 720), (1250, 720)], RED, dash=True)
add(f'<rect x="1122" y="708" width="118" height="18" rx="4" fill="{BG}" stroke="{LINE}"/>')
add(f'<text x="1181" y="721.5" fill="{RED}" font-size="11.5" text-anchor="middle">headless CLI</text>')

# show → 磁盘（落盘）
path([(700, 872), (700, 1074)], GREY)
add(f'<rect x="708" y="950" width="50" height="18" rx="4" fill="{BG}" stroke="{LINE}"/>')
add(f'<text x="733" y="963.5" fill="{GREY}" font-size="11.5" text-anchor="middle">落盘</text>')

add('</svg>')
from pathlib import Path as _P
_out = _P(__file__).resolve().parent / "architecture.svg"
_out.write_text("\n".join(o), encoding="utf-8")
print("  ok", len("\n".join(o)), "字节")
