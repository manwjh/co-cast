#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
全面自检。把"检查"固化成脚本，不靠记性。

  python3 audit.py

检查项：
  1 语法
  2 调用了但没定义（函数 / 全局）
  3 死函数、未用 import
  4 关键入口（缺一个就是半条命）
  5 重复分支
  6 端点矩阵
  7 运行时日志里的异常
"""
import ast, builtins, subprocess, sys, urllib.request, json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OK, BAD = [], []


def ok(msg, extra=""):
    OK.append(msg)
    print("  ✓ " + msg + (("  " + extra) if extra else ""))


def bad(msg, extra=""):
    BAD.append(msg)
    print("  ✗ " + msg + (("  " + extra) if extra else ""))


def section(t):
    print("\n" + t)
    print("-" * 56)


def pyfiles():
    return list(ROOT.glob("*.py")) + list((ROOT / "app").rglob("*.py")) + \
           list((ROOT / "show").glob("*.py")) + \
           list((ROOT / "voice").rglob("*.py")) + \
           list((ROOT / "tests").glob("*.py")) + \
           list((ROOT / "tools").glob("*.py"))


def defined_names(tree):
    d = set(dir(builtins))
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            d.add(n.name)
        elif isinstance(n, ast.arg):
            d.add(n.arg)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            d.add(n.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                d.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, ast.ExceptHandler) and n.name:
            d.add(n.name)
    return d


def main():
    # 1 语法
    section("1 语法")
    for f in pyfiles():
        try:
            ast.parse(f.read_text("utf-8"))
        except SyntaxError as e:
            bad("%s 语法" % f.name, "第 %s 行 %s" % (e.lineno, e.msg))
    if not BAD:
        ok("python 全部通过")
    for js in ("voice-client.js",):
        r = subprocess.run(["node", "--check", str(ROOT / js)], capture_output=True)
        (ok if r.returncode == 0 else bad)("%s 语法" % js)

    # 2 未定义
    section("2 调用了但没定义")
    for f in pyfiles():
        tree = ast.parse(f.read_text("utf-8"))
        d = defined_names(tree)
        miss = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id not in d:
                miss.setdefault(n.func.id, n.lineno)
        if miss:
            bad("%s" % f.name, str(miss))
    if not any(b.startswith(("audio", "serve", "live", "show/", "voice/")) or True for b in BAD):
        ok("没有未定义调用")

    # 3 死代码 / 未用 import
    section("3 死函数、未用 import")
    blob = "\n".join(p.read_text("utf-8", errors="replace") for p in pyfiles())
    blob += "\n".join(p.read_text("utf-8", errors="replace")
                      for p in ROOT.glob("*.js"))
    dead = []
    for f in pyfiles():
        src = f.read_text("utf-8")
        for n in ast.parse(src).body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("__"):
                if len(re.findall(r"\b%s\b" % re.escape(n.name), blob)) <= 1:
                    dead.append("%s:%s" % (f.name, n.name))
    (ok if not dead else bad)("死函数", ", ".join(dead) if dead else "")

    # re-export 兼容壳：import 的都是给外部 re-export 用的，不算未用
    REEXPORT = {"audio_server.py"}
    unused = []
    for f in pyfiles():
        if f.name in REEXPORT:
            continue
        src = f.read_text("utf-8")
        tree = ast.parse(src)
        imported = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    imported[(a.asname or a.name).split(".")[0]] = 1
            elif isinstance(n, ast.ImportFrom):
                for a in n.names:
                    if a.name != "*":
                        imported[a.asname or a.name] = 1
        for name in imported:
            if name == "annotations":
                continue
            if len(re.findall(r"\b%s\b" % re.escape(name), src)) <= 1:
                unused.append("%s:%s" % (f.name, name))
    (ok if not unused else bad)("未用 import", ", ".join(unused) if unused else "")

    # 4 关键入口
    section("4 关键入口")
    sys.path.insert(0, str(ROOT))
    import os
    os.environ.setdefault("VOICE_ENGINE", "xknot://wss://example.invalid/rtc?token=x")
    import audio_server as A
    need = ("SHOW", "ACT", "ENGINE", "Session", "current_phase", "set_phase",
            "is_filler", "is_muted", "rtc_loop", "ws_handler", "build_prompt",
            "handle_delegate", "get_show_engine", "_pump", "_broadcast",
            "_selfcheck")
    miss = [n for n in need if not hasattr(A, n)]
    (ok if not miss else bad)("audio_server 关键入口", ", ".join(miss) if miss else "")

    # 5 重复分支
    section("5 重复分支")
    for f in (ROOT / "audio_server.py",):
        src = f.read_text("utf-8")
        i = src.find("async def ws_handler")
        if i > 0:
            src = src[i:]
        for pat in ('elif name == "', 'if act == "', 'elif t == "'):
            hits = re.findall(re.escape(pat) + r'([a-z_.]+)"', src)
            dup = {x for x in hits if hits.count(x) > 1}
            (ok if not dup else bad)("%s 里 %s 重复" % (f.name, pat.strip()),
                                     str(dup) if dup else "")

    # 6 端点（只在服务活着时查 —— CI 里没有服务，跳过）
    section("6 端点")
    import socket as _sock
    def _up(port):
        try:
            with _sock.create_connection(("127.0.0.1", port), 0.5):
                return True
        except OSError:
            return False

    def code(url, method="GET", body=None):
        try:
            req = urllib.request.Request(url, method=method,
                                         data=json.dumps(body).encode() if body else None,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=3) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
        except Exception:
            return 0
    want = [("http://localhost:8765/__state", "GET", None, 200),
            ("http://localhost:8765/__prep", "GET", None, 200),
            ("http://localhost:8765/__work", "GET", None, 200),
            ("http://localhost:8765/console", "GET", None, 200),
            ("http://localhost:8765/__health", "GET", None, 200),
            ("http://localhost:8765/__phrases", "GET", None, 404)]
    if _up(8765):
        for url, m, b, expect in want:
            got = code(url, m, b)
            (ok if got == expect else bad)("%s %s" % (m, url.replace("http://localhost", "")),
                                           "→ %s（期望 %s）" % (got, expect))
    else:
        ok("服务没在跑，跳过端点检查（CI 里正常）")

    # 7 日志异常
    section("7 运行时日志")
    log = ROOT / ".private" / "audio.log"
    if log.exists():
        txt = log.read_text("utf-8", errors="replace").replace("\x00", "")
        # 只看最近一次启动之后
        idx = txt.rfind("已启动")
        tail = txt[idx:] if idx > 0 else txt
        # 只抓"代码坏了"：Traceback / 名字错误 / 自检失败。
        # "连接失败 / 预连失败 / 常开流异常退出"是网络抖动，会被 supervisor 重连救回来 —— 不算 bug。
        code_bad = ("Traceback", "NameError", "AttributeError", "TypeError",
                    "SyntaxError", "KeyError", "启动自检失败")
        errs = [l for l in tail.splitlines()
                if any(k in l for k in code_bad)]
        (ok if not errs else bad)("语音日志无异常", " | ".join(errs[:3]) if errs else "")

    print("\n" + "=" * 56)
    print("%d 项通过，%d 项失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(main())
