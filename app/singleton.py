# -*- coding: utf-8 -*-
"""单机单例守护：同一份状态目录（.private/）只允许一个 server.py。

为什么需要：历史上手动 `python3 server.py` 能起出多个实例——每个占一个端口，
`cocast --stop` 只管 8765 主进程，管不到那些随机端口的孤儿，越积越多成僵尸。
flock 文件锁让「同一份 .private」天然互斥：第二个实例直接起不来，进程退出/
崩溃后内核自动释放锁，不像 pid 文件会留 stale。

锁文件跟 state_file 同目录（默认 .private/server.lock）：测试沙盒把
LIVE_STATE_FILE 指到临时目录时自动隔离，不会挡住并行测试实例。
"""

from __future__ import annotations

import fcntl
import sys

from app.config import cfg


def acquire():
    """拿单例锁；拿不到就报错退出。返回锁文件句柄（进程存活期间保持打开）。

    返回的句柄**不要关**：关闭 = 释放锁。进程正常退出或被 kill 时，内核会
    自动释放，无需显式清理。
    """
    lock_path = cfg.state_file.parent / "server.lock"
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = lock_path.open("w")
    except OSError as e:
        # 锁目录都打不开（只读/权限）：降级放行，别让守护本身挡住启动。
        print("[warn] 打不开单例锁 %s：%s，跳过单机守护"
              % (lock_path, e), file=sys.stderr, flush=True)
        return None
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("✗ 已有 server.py 在跑（单机只允许一个实例）", file=sys.stderr)
        print("  先停掉旧的再启动：cocast --stop", file=sys.stderr)
        print("  锁文件：%s" % lock_path, file=sys.stderr)
        fh.close()
        raise SystemExit(1)
    return fh
