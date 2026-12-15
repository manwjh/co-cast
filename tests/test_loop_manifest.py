#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""门禁清单防漂移：CI / opt_loop 裁判 / tests 目录三方对齐。

为什么需要它：方法论里的门禁曾被抄成三份（文档 6 条、opt_loop 9 条、
CI 40 条），升级后没人发现对不上。清单只留一份真源（tools/opt_loop.py），
CI 和文档都从它对；这个测试负责在有人加测试/改门禁时当场报警。
"""

from __future__ import annotations

import importlib.util
import inspect
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8")
TESTS = {p.stem for p in (ROOT / "tests").glob("test_*.py")}
CI_TESTS = set(re.findall(r"tests/(test_[A-Za-z0-9_]+)\.py", CI))

# 明确不进 CI 的测试：写清原因，别让它们悄悄烂掉。
# 规矩：豁免项必须能在「直播窗口外」手动跑，且每场直播前至少跑一次。
EXEMPT = {
    "test_ui": "真开 Chrome 渲染舞台页，CI 无浏览器",
    "test_console": "真开浏览器点控制台按钮",
    "test_browser_audio": "Chrome 假麦克风 → 真实舞台页，需浏览器",
    "test_clock_live_real": "接真 /rtc 网关，需真实 token（直播中共用会 busy）",
    "test_anim_acceptance": "真开 Chrome 量骨骼姿态与脚滑，需沙箱服务 + 浏览器",
    "test_anim_golden": "真开 Chrome 与重构前基准逐骨比对，需沙箱服务 + 浏览器",
}

fails: list[str] = []


def check(ok: bool, msg: str) -> None:
    print(("  ok   " if ok else "  FAIL ") + msg)
    if not ok:
        fails.append(msg)


def load_gates() -> tuple[dict, dict]:
    spec = importlib.util.spec_from_file_location("opt_loop", ROOT / "tools" / "opt_loop.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod.GATES_FAST, mod.GATES_FULL


def check_console_guard() -> None:
    """test_console 会写真实场次；默认不显式隔离时必须拒绝运行。"""
    spec = importlib.util.spec_from_file_location(
        "m4_test_console", ROOT / "tests" / "test_console.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    old = os.environ.copy()
    keys = ("LIVE_TEST_WRITE", "LIVE_STAGE", "LIVE_STAGE_PORT",
            "LIVE_SESSIONS_DIR", "LIVE_STATE_FILE", "LIVE_TEST_ALLOW_LIVE")
    try:
        for key in keys:
            os.environ.pop(key, None)
        check(bool(mod.isolation_error()), "test_console 默认拒绝打真实服务")
        with tempfile.TemporaryDirectory(prefix="console-guard-") as tmp:
            os.environ.update({
                "LIVE_TEST_WRITE": "1",
                "LIVE_STAGE": "http://127.0.0.1:8786",
                "LIVE_STAGE_PORT": "8786",
                "LIVE_SESSIONS_DIR": str(Path(tmp) / "sessions"),
                "LIVE_STATE_FILE": str(Path(tmp) / "state.json"),
            })
            check(mod.isolation_error() == "", "test_console 显式隔离参数通过")
            os.environ.update({
                "LIVE_STAGE": "http://127.0.0.1:8765",
                "LIVE_STAGE_PORT": "8765",
            })
            check(bool(mod.isolation_error()), "test_console 拒绝默认直播端口 8765")
            os.environ.update({
                "LIVE_STAGE": "http://127.0.0.1:8786",
                "LIVE_STAGE_PORT": "8786",
                "LIVE_STATE_FILE": str(ROOT / "state.json"),
            })
            check(bool(mod.isolation_error()), "test_console 拒绝仓库内真实状态文件")
        check("isolation_error()" in inspect.getsource(mod.main),
              "test_console 主流程调用隔离守卫")
    finally:
        os.environ.clear()
        os.environ.update(old)


def check_ui_guard() -> None:
    """test_ui 会连舞台页的语音 WS，默认不能指向直播端口 8765。"""
    spec = importlib.util.spec_from_file_location(
        "m4_test_ui", ROOT / "tests" / "test_ui.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    old = os.environ.copy()
    try:
        for key in ("LIVE_STAGE_PORT", "LIVE_UI_CDP_PORT", "LIVE_TEST_ALLOW_LIVE"):
            os.environ.pop(key, None)
        check(bool(mod.isolation_error()), "test_ui 默认拒绝指向真实服务")
        os.environ.update({"LIVE_STAGE_PORT": "8786", "LIVE_UI_CDP_PORT": "9793"})
        check(mod.isolation_error() == "", "test_ui 显式隔离端口通过")
        os.environ["LIVE_STAGE_PORT"] = "8765"
        check(bool(mod.isolation_error()), "test_ui 拒绝默认直播端口 8765")
    finally:
        os.environ.clear()
        os.environ.update(old)
    check("isolation_error()" in inspect.getsource(mod.main),
          "test_ui 主流程调用隔离守卫")


def check_prompt_case_accounting() -> None:
    """test_prompts 的 case 失败必须进 BAD，否则 CI 门永远绿。"""
    import contextlib
    import io

    spec = importlib.util.spec_from_file_location(
        "m4_test_prompts", ROOT / "tests" / "test_prompts.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    old_ok, old_bad = list(mod.OK), list(mod.BAD)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            mod.case("probe-failure", False)
        check(mod.BAD == old_bad + ["probe-failure"], "test_prompts 失败会计入 BAD")
    finally:
        mod.OK[:] = old_ok
        mod.BAD[:] = old_bad


def main() -> int:
    fast, full = load_gates()
    print("门禁清单：fast=%d full=%d" % (len(fast), len(full)))

    check(set(fast) <= set(full), "fast 是 full 的子集")
    check(len(fast) == len(set(fast)) and len(full) == len(set(full)),
          "门禁名不重复")

    for name, cmd in {**fast, **full}.items():
        script = Path(cmd[1])
        exists = (ROOT / script).is_file()
        check(exists, "门禁 %s 的脚本存在：%s" % (name, script))
        if exists:
            check(script.as_posix() in CI,
                  "门禁 %s 的脚本在 CI 里有对应步骤：%s" % (name, script))

    for t in sorted(TESTS - CI_TESTS - set(EXEMPT)):
        check(False, "测试 %s 既不在 CI 也没写豁免原因" % t)

    for t, why in EXEMPT.items():
        check(t in TESTS, "豁免 %s 仍存在（%s）" % (t, why))

    check_console_guard()
    check_ui_guard()
    check_prompt_case_accounting()

    print("\n%s（CI 覆盖 %d / 测试 %d，豁免 %d）" % (
        "通过" if not fails else "失败 %d 项" % len(fails),
        len(CI_TESTS & TESTS), len(TESTS), len(EXEMPT)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
