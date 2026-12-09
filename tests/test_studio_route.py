#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3D 演播室路由自测：默认前台和 /studio 别名都指向同一个构建页面。

不依赖真服务、不依赖前端构建产物：只查 make_app() 的路由表 + 源码语义。

  python3 tests/test_studio_route.py
"""
import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


def main():
    print("演播室路由")
    print("-" * 54)

    from server import make_app
    app = make_app()

    def handler_for(path):
        for route in app.router.routes():
            resource = getattr(route, "resource", None)
            if resource is not None and resource.canonical == path:
                return getattr(route, "handler", None)
        return None

    # /studio 和 /studio/ 必须命中 studio_page，而不是落到 /{name:.*} 的 static_file 兜底
    for path in ("/studio", "/studio/"):
        handler = handler_for(path)
        name = getattr(handler, "__name__", "") if handler else ""
        case("路由 %s 命中 studio_page" % path, name == "studio_page", name)

    case("默认 / 命中 stage_index", getattr(handler_for("/"), "__name__", "") == "stage_index")

    from app.http import stage as _stage
    for name in ("stage_index", "studio_page"):
        src = inspect.getsource(getattr(_stage, name))
        case("%s 托管 studio.html" % name, '_page("studio.html")' in src, src.strip())

    srv = (ROOT / "server.py").read_text(encoding="utf-8")
    case("启动横幅给出自动打开入口", "live.py open" in srv)
    case("启动检查使用 studio.html", '"dist" / "studio.html"' in srv)

    # 自检清单必须带上 studio_page，import 漏了当场拦
    case("自检清单含 studio_page", '"studio_page"' in srv)

    # 数字人模型是 .glb：静态白名单漏了它，avatar 加载失败就只剩名牌、没有形象。
    # 这条真实 HTTP 路径（/avatars/brunette.glb）单元测试覆盖不到，必须钉住白名单。
    from app.http.stage import _STATIC_EXT
    case("静态白名单放行 .glb（数字人模型）", ".glb" in _STATIC_EXT, str(_STATIC_EXT))

    print("-" * 56)
    print("%d/%d 通过" % (sum(OK), len(OK)))
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(main())
