# -*- coding: utf-8 -*-
"""本地视觉感知（Cactus Mirage）。

依赖方向：http → vision（纯本地调用，不 import turn/audio）。
Cactus 推理在独立 worker 进程（tools/vision_worker.py）里跑，
这里只是它的客户端 + 结果拼成半拍可读的英文观察。
"""
