# -*- coding: utf-8 -*-
"""
启动自检：关键入口清单的唯一真源。

原来这些检查散在 `audio_server.py` 的 re-export 壳里（`audio_server as A`
再 `hasattr(A, ...)`）。壳删掉后，检查收敛到这里：一份「模块路径 → 关键名字」
清单，用 importlib 惰性 import —— 不 import 厂商 SDK，也不参与
http → turn → core 的单向依赖，避免循环。

`server.py` 启动自检、`audit.py` 第 4 节、`tests/test_flow.py` 的 `test_surface`
三处都调 `missing()`，不再各自维护一份清单。
"""

from __future__ import annotations

# 模块路径 → 关键入口。检查时惰性 import，谁调用谁承担加载副作用。
CRITICAL: dict[str, tuple[str, ...]] = {
    "app.turn.core": (
        "SHOW", "ACT", "ENGINE",
        "current_phase", "is_filler", "is_muted", "build_prompt", "_broadcast",
    ),
    "app.turn.engine": (
        "get_show_engine", "build_secondary",
    ),
    "app.turn.rtc": (
        "set_phase", "rtc_loop", "handle_delegate", "_pump",
    ),
    "app.turn.session": (
        "Session",
    ),
    "app.turn.ws": (
        "ws_handler",
    ),
    "app.http.voice": (
        "health_endpoint", "interrupt_endpoint", "phase_endpoint",
        "mute_endpoint", "hold_endpoint", "mic_endpoint", "subtitle_endpoint",
        "busy_endpoint", "nudge_endpoint", "mic_wav_endpoint",
    ),
}


def missing() -> list[str]:
    """返回缺失的「模块.名字」；空列表 = 全部就位。"""
    import importlib
    miss: list[str] = []
    for mod_path, names in CRITICAL.items():
        try:
            mod = importlib.import_module(mod_path)
        except Exception as e:
            miss.append("%s (import 失败: %s)" % (mod_path, e))
            continue
        for n in names:
            if not hasattr(mod, n):
                miss.append("%s.%s" % (mod_path, n))
    return miss
