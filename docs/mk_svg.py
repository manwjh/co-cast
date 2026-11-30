# -*- coding: utf-8 -*-
"""生成架构图：正交连线，三层（浏览器 / 本机 / 云端）+ 底部存储。"""

W, H = 1720, 1200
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
add(f'<text x="40" y="75" fill="{DIM}" font-size="13.5">One page, four phases. Two speakers, one voice channel, one source of truth on disk.</text>')

# ── 分栏标题 ─────────────────────────────────────────
tag(40, 118, "浏览器")
tag(560, 118, "本机进程")
tag(1250, 118, "云端")

# ── 左：浏览器 ───────────────────────────────────────
box(40, 132, 400, 236, "舞台页", [
    "#index.html + app.js",
    "voice-client.js  麦克风 / 播放 / 波形",
    "",
    "400ms  /__state       1.5s  /__prep",
    "",
    "prep  打字 → 导演",
    "live  说话 → 半拍",
    "pause 遮罩   end 总结",
], WARM, sub="被直播工具捕获的那一页")

box(40, 400, 400, 168, "控制台", [
    "打断 · 开始直播 · 暂停 · 结束",
    "只听不说 · 关我的麦 · 字幕",
    "场次历史（点开看总结）",
    "!所有请求走 serve 代理（同源）",
], COOL, sub="主播的手机 / 第二屏")

box(40, 600, 400, 108, "命令行  live.py", [
    "start · title · topics · phase",
    "reply · work · prune · retitle",
], GREY, sub="导演（我）用它")

# ── 中：本机服务 ─────────────────────────────────────
box(560, 132, 540, 330, "server.py   :8765", [
    "GET  /            舞台页",
    "GET  /console     控制台",
    "GET  /__state     状态（带 rev，防回推覆盖）",
    "GET  /__prep      准备记录（?since= 增量）",
    "GET  /__work      后台工作条",
    "GET  /__cards     本场卡片",
    "GET  /__summary   总结（?sid= 历史场次）",
    "GET  /__sessions  场次历史",
    "POST /__prep      写一条准备记录",
    "POST /__upload    文件 → 文本",
    "POST /__link      链接 → 正文",
    "!POST /__phase /__interrupt /__mute /__mic",
    "!        语音 WS + 状态 + 上传（单进程）",
], GREY, sub="页面与状态 · 只画不发声")

box(560, 500, 540, 384, "audio_server.py（库，被 server.py 复用）", [
    "WS  /ws      麦克风上行（二进制）/ 事件下行",
    "",
    "#rtc_loop   一条常开流（单会话，多开就踢断）",
    "  ├ 本地 VAD 判说完 ─┐",
    "  ├ 云端 finish_text ─┴→ 扣扳机 finish_audio",
    "  ├ llm.delta      → 文字",
    "  ├ AudioChunk     → 音频（她说话时闭麦）",
    "  └ tool_call      → 委托 → tool_result",
    "",
    "POST /__phase      切阶段（开播前提炼/下播前总结）",
    "POST /__interrupt  打断：停播 + 取消 + 开门",
    "POST /__mute       只听不说（转写，不出声）",
    "POST /__mic        关/开主播麦克风",
    "POST /__subtitle   字幕口径",
    "GET  /__health     leader/stream/audio/player",
], COOL, sub="声音的唯一入口与出口")

# ── 右：云端引擎 ─────────────────────────────────────
box(1250, 132, 430, 236, "RTC 引擎", [
    "+ASR  →  LLM  →  TTS",
    "",
    "收：session.config / PCMA 帧",
    "    finish_audio / cancel",
    "发：text(ASR) / finish_text / llm.delta",
    "    AudioChunk / response.done",
    "    response.tool_call",
    "",
    "-同一 token 只允许一条会话",
], GREEN, sub="wss://…/v1/tools/rtc")

# ── 底：磁盘 ─────────────────────────────────────────
tag(560, 918, "磁盘 · 唯一真源")
box(560, 932, 1120, 200, "文件", [
    "#.private/state.json        阶段 / 静音 / 工作条 / 标题",
    "sessions/<id>/meta.json     本场身份（标题、副标题、话题、开始时间）",
    "sessions/<id>/prep.jsonl    准备记录（王哥 / 导演 / 后台）",
    "sessions/<id>/audio.jsonl   对白（user.said / ai.said / ai.interrupted）",
    "sessions/<id>/brief.md     本场简报（live 阶段 prompt 读这个）",
    "sessions/<id>/summary.md   下播总结",
    "sessions/<id>/memory.md    本场记忆（下播时归档）",
    "-.private/memory.md          最后一场记忆指针 · rtc.json 凭据（0600）",
], WARM)

# ── 连线（正交）──────────────────────────────────────
# 舞台 → 语音：麦克风音频（走廊 x=492）
path([(440, 190), (492, 190), (492, 548), (556, 548)], WARM)
vlabel(492, 380, "麦克风音频 WS")

# 语音 → 舞台：事件（走廊 x=520）
path([(556, 640), (520, 640), (520, 240), (444, 240)], COOL)
vlabel(520, 470, "asr / 文本 / 音频")

# 舞台 ↔ 服务：轮询
path([(440, 300), (556, 300)], GREY, dash=True)
add(f'<rect x="448" y="288" width="66" height="18" rx="4" fill="{BG}" stroke="{LINE}"/>')
add(f'<text x="481" y="301.5" fill="{GREY}" font-size="11.5" text-anchor="middle">轮询</text>')

# 控制台 → 服务（代理）
path([(440, 470), (480, 470), (480, 420), (556, 420)], COOL)
add(f'<rect x="424" y="432" width="86" height="18" rx="4" fill="{BG}" stroke="{LINE}"/>')
add(f'<text x="467" y="445.5" fill="{COOL}" font-size="11.5" text-anchor="middle">按钮 → POST</text>')

# CLI → 服务 / 语音
path([(440, 648), (466, 648), (466, 386), (556, 386)], GREY, dash=True)
path([(440, 686), (506, 686), (506, 790), (556, 790)], GREY, dash=True)
vlabel(466, 520, "live.py")

# 语音 ↔ 引擎
path([(1100, 540), (1172, 540), (1172, 214), (1246, 214)], COOL)
vlabel(1172, 380, "WS 上行")
path([(1246, 286), (1208, 286), (1208, 640), (1100, 640)], GREEN)
vlabel(1208, 470, "事件下行")

# 委托闭环
path([(1246, 250), (1146, 250), (1146, 716), (1100, 716)], GREEN)
vlabel(1146, 830, "tool_call")

# 服务 → 磁盘（右侧绕行，不穿语音框）
path([(1082, 430), (1124, 430), (1124, 942)], GREY, dash=True)
# 语音 → 磁盘
path([(830, 886), (830, 932)], GREY)
add(f'<rect x="838" y="898" width="50" height="18" rx="4" fill="{BG}" stroke="{LINE}"/>')
add(f'<text x="863" y="911.5" fill="{GREY}" font-size="11.5" text-anchor="middle">落盘</text>')

add('</svg>')
from pathlib import Path as _P
_out = _P(__file__).resolve().parent / "architecture.svg"
_out.write_text("\n".join(o), encoding="utf-8")
print("  ok", len("\n".join(o)), "字节")
