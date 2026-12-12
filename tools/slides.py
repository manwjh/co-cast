# -*- coding: utf-8 -*-
"""本场配图 CLI：渲成 1920×1080 PNG。

用法：
  python3 tools/slides.py --session 0009          # 有 slides.json 就按它出
  python3 tools/slides.py --session 0009 --only 2 # 只出第 2 张
  python3 tools/slides.py --session 0009 --html   # 只落 HTML，不截图

产物：
  .private/media/slides/<sid>-NN-<layout>.png     # 站内 /media/slides/... 直接可播
  .private/slides/build/<sid>-NN.html             # 中间稿，方便改

渲染实现已迁到 `show/render_slides.py`（生产侧 `show/slides.prepare` 直接 import），
这里只做参数解析 —— tools/ 不再被 show/ 反向依赖。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from show.recorder import SESSIONS          # noqa: E402
from show.slides import spec_from_cards     # noqa: E402
from show.render_slides import render       # noqa: E402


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
    spec = json.loads(sp.read_text("utf-8")) if sp.exists() else spec_from_cards(sid)
    files = render(sid, spec, only=a.only or None, html_only=a.html)

    if not a.html:
        print("\n上屏：")
        for f in files:
            print("  python3 live.py rundown add /media/slides/%s.png --title %s"
                  % (f.stem, f.stem))
        print("  python3 live.py rundown next")


if __name__ == "__main__":
    main()
