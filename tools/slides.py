# -*- coding: utf-8 -*-
"""本场配图：把一段话渲成 1920×1080 的图，色板/字/留白与舞台一致。

用法：
  python3 tools/slides.py --session 0009          # 有 slides.json 就按它出
  python3 tools/slides.py --session 0009 --only 2 # 只出第 2 张
  python3 tools/slides.py --session 0009 --html   # 只落 HTML，不截图

产物：
  .private/media/slides/<sid>-NN-<layout>.png     # 站内 /media/slides/... 直接可播
  .private/slides/build/<sid>-NN.html             # 中间稿，方便改

版面类型：
  statement  一句话压满画面
  bars       两根比例条（单价这类）
  ratio      两个数 + 比例条（参数/激活这类）
  gates      分级/门槛
  stack      成本堆叠
  three      三个并列
  simple     兜底：kicker + 标题 + 正文
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SESSIONS = ROOT / "sessions"
OUT_DIR = ROOT / ".private" / "media" / "slides"
BUILD_DIR = ROOT / ".private" / "slides" / "build"
PROFILE = ROOT / ".private" / "chrome-slides"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

W, H = 1920, 1080

CSS = """
*{box-sizing:border-box}
html,body{margin:0;padding:0;width:1920px;height:1080px;overflow:hidden}
body{background:#0B0B0C;color:#E3DACB;
  font-family:-apple-system,"PingFang SC","Hiragino Sans GB","Noto Sans CJK SC",sans-serif;
  -webkit-font-smoothing:antialiased}
.frame{position:relative;width:1920px;height:1080px;padding:84px 120px 0;display:flex;flex-direction:column}
.head{display:flex;align-items:baseline;justify-content:space-between}
.kicker{font-size:25px;letter-spacing:.22em;color:#D9FF43;font-weight:500}
.show{font-size:21px;color:#8A857A;letter-spacing:.05em}
.hr{height:1px;background:rgba(227,218,203,.14);margin-top:26px}
.main{flex:1;display:flex;flex-direction:column;justify-content:center;min-height:0;padding:24px 0 40px}
.foot{position:absolute;left:120px;right:120px;bottom:50px;display:flex;justify-content:space-between;
  align-items:baseline;font-size:20px;color:#8A857A;letter-spacing:.06em}
.pg{font-family:ui-monospace,"SF Mono",Menlo,monospace;font-variant-numeric:tabular-nums}
.hi{color:#D9FF43}
.dim{color:#8A857A}
.note{font-size:30px;color:#8A857A;line-height:1.65;border-left:2px solid #D9FF43;
  padding-left:26px;max-width:1340px;margin:0}
/* statement */
.q{font-size:108px;font-weight:600;line-height:1.18;letter-spacing:-.01em;margin:0}
.q + .note{margin-top:58px}
/* bars */
.b-title{font-size:76px;font-weight:600;margin:0 0 64px;display:flex;align-items:baseline;gap:26px}
.b-unit{font-size:24px;color:#8A857A;letter-spacing:.12em;font-weight:400}
.b-note{margin-top:52px}
.bar-row{display:flex;align-items:center;gap:34px;margin-bottom:34px}
.bar-label{width:96px;font-size:28px;color:#8A857A;flex:none}
.bar-track{height:58px;background:rgba(227,218,203,.07);border-radius:2px;flex:1;max-width:1180px}
.bar-fill{height:100%;background:#D9FF43;border-radius:2px}
.bar-val{font-size:58px;font-weight:600;font-variant-numeric:tabular-nums;width:150px;text-align:right;flex:none}
.b-times{font-size:26px;color:#D9FF43;letter-spacing:.08em;margin-left:8px}
/* ratio */
.r-title{font-size:76px;font-weight:600;margin:0 0 30px}
.r-big{display:flex;align-items:flex-end;gap:56px;margin-top:8px}
.r-v{font-size:150px;font-weight:600;line-height:1;font-variant-numeric:tabular-nums}
.r-u{font-size:34px;color:#8A857A;margin-left:8px;font-weight:400}
.r-k{font-size:22px;letter-spacing:.18em;color:#8A857A;margin-top:16px}
.r-slash{font-size:90px;color:#3A3A38;line-height:1;padding-bottom:10px}
.r-times{font-size:40px;color:#D9FF43;margin-left:auto;padding-bottom:18px;letter-spacing:.04em}
.r-track{position:relative;height:54px;background:rgba(227,218,203,.07);margin-top:56px;border-radius:2px}
.r-sliver{position:absolute;left:0;top:0;height:100%;width:2.4%;
  background:#D9FF43;border-radius:2px}
.r-cap{font-size:26px;color:#8A857A;margin-top:20px;letter-spacing:.04em}
/* gates */
.g-title{font-size:76px;font-weight:600;margin:0 0 26px}
.g-row{display:flex;align-items:center;gap:34px;padding:26px 0;border-bottom:1px solid rgba(227,218,203,.12)}
.g-row:first-of-type{border-top:1px solid rgba(227,218,203,.12)}
.gk{font-size:34px;letter-spacing:.14em;font-variant-numeric:tabular-nums;width:90px;
  color:#8A857A;flex:none}
.g-line{flex:1;height:1px;background:rgba(227,218,203,.16)}
.gd{font-size:32px;color:#8A857A;width:340px;text-align:right;flex:none}
.g-row.on .gk{color:#D9FF43}
.g-row.on .gd{color:#E3DACB}
.g-row.on .g-line{background:rgba(217,255,67,.42)}
/* stack */
.s-title{font-size:76px;font-weight:600;margin:0 0 24px}
.stack{display:flex;width:100%;height:190px;margin-top:44px;gap:4px}
.seg{display:flex;flex-direction:column;justify-content:center;padding:0 26px;border-radius:2px;
  min-width:0;overflow:hidden}
.seg .sk{font-size:26px;letter-spacing:.1em}
.seg .sv{font-size:34px;font-weight:600;margin-top:8px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.seg .sn{font-size:21px;margin-top:6px;opacity:.65}
.seg.zero{border:1px dashed rgba(227,218,203,.34);color:#8A857A;flex:0 0 170px}
.seg.a{background:#D9FF43;color:#0B0B0C}
.seg.b{background:rgba(217,255,67,.55);color:#0B0B0C}
.seg.c{background:rgba(217,255,67,.28);color:#E3DACB}
.s-note{margin-top:46px}
/* three */
.t-title{font-size:76px;font-weight:600;margin:0 0 20px}
.three{display:grid;grid-template-columns:repeat(3,1fr);gap:60px;margin-top:24px}
.item{padding-top:26px;border-top:2px solid rgba(227,218,203,.16)}
.item .n{font-size:26px;color:#D9FF43;letter-spacing:.2em;font-variant-numeric:tabular-nums}
.item .t{font-size:54px;font-weight:600;margin-top:20px;line-height:1.28}
.t-note{margin-top:56px;font-size:26px;color:#8A857A;letter-spacing:.06em}
/* simple */
.sm-title{font-size:68px;font-weight:600;line-height:1.25;margin:0 0 34px}
.sm-body{font-size:32px;color:#8A857A;line-height:1.7;margin:0;max-width:1300px}
"""


def _page(kicker: str, show: str, inner: str, no: int, total: int) -> str:
    return (
        '<div class="frame">'
        f'<div class="head"><div class="kicker">{kicker}</div>'
        f'<div class="show">{show}</div></div>'
        '<div class="hr"></div>'
        f'<div class="main">{inner}</div>'
        f'<div class="foot"><div>本场配图</div>'
        f'<div class="pg">{no:02d} / {total:02d}</div></div>'
        '</div>'
    )


def _statement(s: dict) -> str:
    lines = "<br>".join(s.get("lines") or [s.get("title", "")])
    note = s.get("note")
    return f'<h1 class="q">{lines}</h1>' + (f'<p class="note">{note}</p>' if note else "")


def _bars(s: dict) -> str:
    rows = s.get("rows") or []
    top = max([r.get("w", 0) for r in rows] + [1])
    body = []
    for r in rows:
        pct = max(2.0, float(r.get("w", 0)) / top * 100.0)
        body.append(
            '<div class="bar-row">'
            f'<div class="bar-label">{r.get("label","")}</div>'
            f'<div class="bar-track"><div class="bar-fill" style="width:{pct:.1f}%"></div></div>'
            f'<div class="bar-val">{r.get("value","")}</div>'
            '</div>'
        )
    times = f'<span class="b-times">{s["times"]}</span>' if s.get("times") else ""
    head = (f'<h1 class="b-title">{s.get("title","")}'
            f'<span class="b-unit">{s.get("unit","")}</span>{times}</h1>')
    note = f'<p class="note b-note">{s["note"]}</p>' if s.get("note") else ""
    return head + "".join(body) + note


def _ratio(s: dict) -> str:
    big = s.get("big") or []
    parts = []
    for i, b in enumerate(big):
        if i:
            parts.append('<div class="r-slash">/</div>')
        parts.append(
            '<div><div class="r-v">%s<span class="r-u">%s</span></div>'
            '<div class="r-k">%s</div></div>' % (b.get("v", ""), b.get("u", ""), b.get("k", ""))
        )
    times = f'<div class="r-times">{s.get("times","")}</div>' if s.get("times") else ""
    cap = s.get("cap")
    sliver = s.get("sliver", 2.4)
    track = (
        f'<div class="r-track"><div class="r-sliver" style="width:{sliver}%"></div></div>'
        f'<div class="r-cap">{cap}</div>' if cap else ""
    )
    note = f'<p class="note" style="margin-top:46px">{s["note"]}</p>' if s.get("note") else ""
    return (f'<h1 class="r-title">{s.get("title","")}</h1>'
            f'<div class="r-big">{"".join(parts)}{times}</div>'
            f'{track}{note}')


def _gates(s: dict) -> str:
    rows = []
    for g in s.get("gates") or []:
        on = " on" if g.get("on") else ""
        rows.append(
            f'<div class="g-row{on}"><div class="gk">{g.get("k","")}</div>'
            f'<div class="g-line"></div><div class="gd">{g.get("d","")}</div></div>'
        )
    note = f'<p class="note" style="margin-top:44px">{s["note"]}</p>' if s.get("note") else ""
    return f'<h1 class="g-title">{s.get("title","")}</h1>' + "".join(rows) + note


def _stack(s: dict) -> str:
    segs = []
    for g in s.get("segs") or []:
        cls = g.get("cls", "")
        style = "" if "zero" in cls else ' style="flex:%s 1 0"' % g.get("w", 1)
        segs.append(
            f'<div class="seg {cls}"{style}><div class="sk">{g.get("k","")}</div>'
            f'<div class="sv">{g.get("v","")}</div>'
            f'<div class="sn">{g.get("note","")}</div></div>'
        )
    note = f'<p class="note s-note">{s["note"]}</p>' if s.get("note") else ""
    return f'<h1 class="s-title">{s.get("title","")}</h1><div class="stack">{"".join(segs)}</div>{note}'


def _three(s: dict) -> str:
    items = []
    for it in s.get("items") or []:
        items.append(
            f'<div class="item"><div class="n">{it.get("n","")}</div>'
            f'<div class="t">{it.get("t","")}</div></div>'
        )
    note = f'<div class="t-note">{s["note"]}</div>' if s.get("note") else ""
    return f'<h1 class="t-title">{s.get("title","")}</h1><div class="three">{"".join(items)}</div>{note}'


def _simple(s: dict) -> str:
    body = s.get("body") or ""
    return (f'<h1 class="sm-title">{s.get("title","")}</h1>'
            + (f'<p class="sm-body">{body}</p>' if body else ""))


LAYOUTS = {
    "statement": _statement,
    "bars": _bars,
    "ratio": _ratio,
    "gates": _gates,
    "stack": _stack,
    "three": _three,
    "simple": _simple,
}


def _show_name(sid: str, spec: dict) -> str:
    if spec.get("show"):
        return spec["show"]
    try:
        m = json.loads((SESSIONS / sid / "meta.json").read_text("utf-8"))
        t, sub = m.get("title", ""), m.get("subtitle", "")
        return " · ".join(x for x in (t, sub) if x)
    except Exception:
        return sid


def _spec_from_cards(sid: str) -> dict:
    """没有 slides.json：按 cards.json 出简版，标题 + 正文。"""
    try:
        cards = json.loads((SESSIONS / sid / "cards.json").read_text("utf-8"))
    except Exception:
        cards = []
    return {
        "show": _show_name(sid, {}),
        "slides": [{"layout": "simple", "kicker": c.get("kicker", ""),
                    "title": c.get("title", ""), "body": c.get("body", "")}
                   for c in cards if c.get("title")],
    }


def render(sid: str, spec: dict, only: int | None = None, html_only: bool = False) -> list[Path]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    PROFILE.mkdir(parents=True, exist_ok=True)
    slides = spec.get("slides") or []
    show = _show_name(sid, spec)
    total = len(slides)
    out: list[Path] = []
    for i, s in enumerate(slides, 1):
        if only and i != only:
            continue
        layout = s.get("layout") or "simple"
        fn = LAYOUTS.get(layout, _simple)
        inner = fn(s)
        html = (
            '<!doctype html><html><head><meta charset="utf-8">'
            f'<title>{sid} · {i}</title><style>{CSS}</style></head><body>'
            f'{_page(s.get("kicker", ""), show, inner, i, total)}'
            '</body></html>'
        )
        slug = f"{sid}-{i:02d}-{layout}"
        hp = BUILD_DIR / f"{slug}.html"
        hp.write_text(html, "utf-8")
        if html_only:
            out.append(hp)
            continue
        png = OUT_DIR / f"{slug}.png"
        _shot(hp, png)
        out.append(png)
        print("✓ %s" % png.relative_to(ROOT))
    return out


def _shot(html: Path, png: Path) -> None:
    if not Path(CHROME).exists():
        raise SystemExit("找不到 Chrome：%s" % CHROME)
    cmd = [
        CHROME, "--headless=new", "--disable-gpu", "--no-sandbox",
        "--hide-scrollbars", "--force-device-scale-factor=1",
        "--user-data-dir=" + str(PROFILE),
        "--window-size=%d,%d" % (W, H),
        "--screenshot=" + str(png),
        "file://" + str(html),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if not png.exists():
        raise SystemExit("截图失败：%s\n%s" % (png, (r.stderr or "")[-800:]))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", "-s", default="")
    ap.add_argument("--only", type=int, default=0)
    ap.add_argument("--html", action="store_true")
    a = ap.parse_args()

    sid = a.session
    if not sid:
        try:
            sid = json.loads((SESSIONS / ".current.json").read_text("utf-8"))["id"]
        except Exception:
            raise SystemExit("没有当前场次，用 --session 指定")
    d = SESSIONS / sid
    if not d.is_dir():
        raise SystemExit("没有这一场：%s" % sid)
    sp = d / "slides.json"
    spec = json.loads(sp.read_text("utf-8")) if sp.exists() else _spec_from_cards(sid)
    files = render(sid, spec, only=a.only or None, html_only=a.html)

    if not a.html:
        print("\n上屏：")
        for f in files:
            print("  python3 live.py rundown add /media/slides/%s.png --title %s"
                  % (f.stem, f.stem))
        print("  python3 live.py rundown next")


if __name__ == "__main__":
    main()
