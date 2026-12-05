#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
全面自检。把「检查」固化成脚本，不靠记性。

  python3 audit.py

检查项：
  1 语法
  2 调用了但没定义（函数 / 全局）
  3 死函数、未用 import
  4 关键入口（缺一个就是半条命）
  5 重复分支
  6 端点矩阵（服务在跑时才查）
  7 运行时日志里的异常
"""
import ast
import builtins
import json
import re
import socket
import subprocess
import sys
import urllib.error
import urllib.request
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
           list((ROOT / "agentic_rtc").rglob("*.py")) + \
           list((ROOT / "tests").rglob("*.py")) + \
           list((ROOT / "tools").glob("*.py"))


def defined_names(tree):
    d = set(dir(builtins))
    # 模块级 dunder 不是赋值语句，但运行时一定存在。
    d.update({"__file__", "__name__", "__doc__", "__package__", "__spec__",
              "__loader__", "__builtins__", "__annotations__", "__class__"})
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


def referenced_names(trees):
    """所有被引用的标识符 + 字符串常量。

    字符串常量单独收：有些入口是通过 getattr/清单字符串引用的
    （例如 server 的 need 列表），按纯 AST 引用会被误判成死代码。
    """
    used = set()
    for tree, _ in trees:
        for n in ast.walk(tree):
            if isinstance(n, ast.Name):
                used.add(n.id)
            elif isinstance(n, ast.Attribute):
                used.add(n.attr)
            elif isinstance(n, ast.Constant) and isinstance(n.value, str):
                used.add(n.value)
    return used


def main():
    sources = []
    for f in pyfiles():
        try:
            sources.append((ast.parse(f.read_text("utf-8")), f))
        except SyntaxError:
            sources.append((None, f))

    # 1 语法
    section("1 语法")
    before = len(BAD)
    for tree, f in sources:
        if tree is None:
            bad("%s 语法" % f.name)
    if len(BAD) == before:
        ok("python 全部通过")
    js_files = ["voice-client.js"]
    for js in js_files:
        r = subprocess.run(["node", "--check", str(ROOT / js)], capture_output=True)
        (ok if r.returncode == 0 else bad)("%s 语法" % js)

    # 2 未定义
    section("2 调用了但没定义")
    before = len(BAD)
    for tree, f in sources:
        if tree is None:
            continue
        d = defined_names(tree)
        # `Name` 的读取也要查：只查 Call 会漏掉「把拼错的名字当变量用」
        # （例如注释换行把赋值吞掉后，运行到那一行才 NameError）。
        miss = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id not in d:
                miss.setdefault(n.func.id, n.lineno)
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in d:
                miss.setdefault(n.id, n.lineno)
        if miss:
            bad("%s" % f.name, str(miss))
    if len(BAD) == before:
        ok("没有未定义调用")

    # 3 死代码 / 未用 import
    section("3 死函数、未用 import")
    trees = [(t, f) for t, f in sources if t is not None]
    used = referenced_names(trees)
    dead = []
    for tree, f in trees:
        for n in tree.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                    and not n.name.startswith("__") and n.name not in used:
                dead.append("%s:%s" % (f.name, n.name))
    (ok if not dead else bad)("死函数", ", ".join(dead) if dead else "")

    unused = []
    for tree, f in trees:
        own = referenced_names([(tree, f)])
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
            if name not in own:
                unused.append("%s:%s" % (f.name, name))
    (ok if not unused else bad)("未用 import", ", ".join(unused) if unused else "")

    # 4 关键入口
    section("4 关键入口")
    sys.path.insert(0, str(ROOT))
    import os
    os.environ.setdefault("VOICE_ENGINE", "xknot://wss://example.invalid/rtc?token=x")
    from app.selfcheck import missing as _missing_critical
    miss = _missing_critical()
    (ok if not miss else bad)("关键入口", ", ".join(miss) if miss else "")

    # 5 重复分支
    section("5 重复分支")
    for f in (ROOT / "app" / "turn" / "ws.py",):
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
    from app.config import cfg

    def _up(port):
        try:
            with socket.create_connection(("127.0.0.1", port), 0.5):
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

    port = cfg.stage_port
    base = "http://localhost:%d" % port
    want = [(base + "/__state", "GET", None, 200),
            (base + "/__prep", "GET", None, 200),
            (base + "/__work", "GET", None, 200),
            (base + "/console", "GET", None, 200),
            (base + "/__health", "GET", None, 200),
            (base + "/__phrases", "GET", None, 404)]
    if _up(port):
        for url, m, b, expect in want:
            got = code(url, m, b)
            (ok if got == expect else bad)("%s %s" % (m, url.replace("http://localhost", "")),
                                           "→ %s（期望 %s）" % (got, expect))
    else:
        ok("服务没在跑，跳过端点检查（CI 里正常）")

    # 7 日志异常
    section("7 运行时日志")
    log = cfg.state_file.parent / "agentic-rtc.log"
    if log.exists():
        txt = log.read_text("utf-8", errors="replace").replace("\x00", "")
        # 只看最近一次启动之后
        idx = txt.rfind("已启动")
        tail = txt[idx:] if idx > 0 else txt
        # 只抓「代码坏了」；网络抖动会被 supervisor 重连救回来，不算 bug。
        code_bad = ("Traceback", "NameError", "AttributeError", "TypeError",
                    "SyntaxError", "KeyError", "启动自检失败")
        errs = [l for l in tail.splitlines() if any(k in l for k in code_bad)]
        (ok if not errs else bad)("语音日志无异常", " | ".join(errs[:3]) if errs else "")

    print("\n" + "=" * 56)
    print("%d 项通过，%d 项失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(main())
