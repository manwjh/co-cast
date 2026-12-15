#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phase 0 护栏：把「干净」变成可检查的硬指标。

  python3 tools/lint_gate.py            # 检查（CI / fast 门都用它）
  python3 tools/lint_gate.py --update-baseline   # 只在「有意改冻结文件」时用，
                                                 # 且提交信息里要写清为什么

规则（先冻结，不重写）：
  1. 文件行数：> 900 行失败（新文件）；老文件按基线冻结，只许减不许增；
     > 600 行告警。
  2. 函数长度：> 120 行失败；老的超长函数按「文件::函数」冻结，只许减不许增。
  3. except: pass：按文件冻结计数，新增一处就失败（豁免要写理由）。
  4. 导入边界：app 不依赖 tools/tests；show 不反向依赖 app.turn；
     agentic_rtc 是纯协议层，不依赖 app/show。
"""

from __future__ import annotations

import argparse
import ast
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tools" / "lint-baseline.json"

SCAN_DIRS = ("app", "show", "agentic_rtc", "tools")
SCAN_FILES = ("server.py", "live.py")

FAIL_LINES = 900
WARN_LINES = 600
FAIL_FUNC = 120

# 依赖方向：前缀 → (禁止的顶级模块, 说明)
IMPORT_RULES = (
    ("app/", {"tools", "tests"}, "app 不能依赖工具脚本/测试"),
    ("show/", {"app.turn"}, "show 不能反向依赖回合层（turn 依赖 show）"),
    ("agentic_rtc/", {"app", "show"}, "协议层必须零业务依赖"),
)


def pyfiles() -> list[Path]:
    out = [ROOT / f for f in SCAN_FILES if (ROOT / f).exists()]
    for d in SCAN_DIRS:
        out += sorted(p for p in (ROOT / d).rglob("*.py")
                      if "__pycache__" not in p.parts)
    return out


def scan() -> dict:
    files, funcs, passes, imports = {}, {}, {}, {}
    for p in pyfiles():
        rel = p.relative_to(ROOT).as_posix()
        src = p.read_text("utf-8", errors="replace")
        lines = src.count("\n") + 1
        files[rel] = lines
        try:
            tree = ast.parse(src)
        except SyntaxError as e:
            print("✗ 语法错误 %s:%s" % (rel, e))
            continue
        n_pass = 0
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                size = (n.end_lineno or n.lineno) - n.lineno + 1
                if size >= 80:
                    funcs["%s::%s" % (rel, n.name)] = size
            elif (isinstance(n, ast.ExceptHandler) and len(n.body) == 1
                  and isinstance(n.body[0], ast.Pass)):
                n_pass += 1
        if n_pass:
            passes[rel] = n_pass
        bad = []
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                names = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                if n.level:
                    continue
                names = [n.module or ""]
            else:
                continue
            for name in names:
                for prefix, banned, why in IMPORT_RULES:
                    if rel.startswith(prefix) and any(
                            name == b or name.startswith(b + ".") for b in banned):
                        bad.append("%s → %s（%s）" % (rel, name, why))
        if bad:
            imports[rel] = bad
    return {"files": files, "functions": funcs, "except_pass": passes,
            "imports": imports}


def load() -> dict:
    try:
        return json.loads(BASELINE.read_text("utf-8"))
    except Exception:
        return {}


def check(snap: dict, base: dict) -> int:
    fails, warns = [], []
    bf = base.get("files") or {}
    bfun = base.get("functions") or {}
    bpass = base.get("except_pass") or {}

    for f, n in sorted(snap["files"].items()):
        if n > FAIL_LINES and n > bf.get(f, 0):
            fails.append("%s 有 %d 行（> %d，且比基线 %d 还长）"
                         % (f, n, FAIL_LINES, bf.get(f, 0)))
        elif n > bf.get(f, 0):
            fails.append("%s 从 %d 行长到 %d 行（基线冻结，只许减）"
                         % (f, bf[f] if f in bf else 0, n))
        elif n > WARN_LINES:
            warns.append("%s 有 %d 行（> %d，建议拆）" % (f, n, WARN_LINES))

    for key, size in sorted(snap["functions"].items()):
        if size < FAIL_FUNC:
            continue
        if key not in bfun:
            fails.append("%s 是 %d 行函数（> %d）" % (key.replace("::", " "), size, FAIL_FUNC))
        elif size > bfun[key]:
            fails.append("%s 从 %d 行长到 %d 行" % (key.replace("::", " "), bfun[key], size))
        else:
            warns.append("%s 仍是 %d 行（已冻结，待拆）" % (key.replace("::", " "), size))

    # 允许「搬家」：总量不许涨；老文件按文件冻结，新文件靠总量兜住。
    total = sum(snap["except_pass"].values())
    base_total = sum(bpass.values())
    if total > base_total:
        fails.append("except: pass 总数从 %d 涨到 %d" % (base_total, total))
    for f, n in sorted(snap["except_pass"].items()):
        if f in bpass and n > bpass[f]:
            fails.append("%s 新增 except: pass（%d → %d）" % (f, bpass[f], n))

    bimp = base.get("imports") or {}
    for f, bad in sorted(snap["imports"].items()):
        for line in bad:
            if line in (bimp.get(f) or []):
                warns.append("%s（已冻结，Phase 2 修）" % line)
            else:
                fails.append(line)

    for w in warns[:20]:
        print("  ! " + w)
    for f in fails[:30]:
        print("  ✗ " + f)
    if len(fails) > 30:
        print("  … 另有 %d 条失败" % (len(fails) - 30))
    print("\n文件 %d / 门禁失败 %d / 告警 %d"
          % (len(snap["files"]), len(fails), len(warns)))
    return 1 if fails else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="结构护栏")
    ap.add_argument("--update-baseline", action="store_true",
                    help="重写基线（只允许在清理提交里用，会放宽当前违规）")
    a = ap.parse_args()
    snap = scan()
    if a.update_baseline:
        data = {"generated_at": datetime.now().isoformat(timespec="seconds"),
                "files": snap["files"], "functions": snap["functions"],
                "except_pass": snap["except_pass"],
                "except_pass_total": sum(snap["except_pass"].values()),
                "imports": snap["imports"]}
        BASELINE.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n",
                            "utf-8")
        print("已写基线：%s（%d 文件 / %d 超长函数 / %d 处 except pass）"
              % (BASELINE.relative_to(ROOT), len(snap["files"]),
                 len(snap["functions"]), sum(snap["except_pass"].values())))
        return 0
    return check(snap, load())


if __name__ == "__main__":
    raise SystemExit(main())
