# -*- coding: utf-8 -*-
"""
准备阶段的导演：王哥发来想法/材料，导演把它展开成能开播的东西。

和 distill 的区别：
  distill   开播前压成一份 brief（一次性）
  director  准备阶段每段话都能回一条，帮王哥把工作往前推
"""

from __future__ import annotations

from pathlib import Path

PROMPT = """你是这场直播的导演。主播王哥在准备阶段发来想法、材料、链接。
你的工作不是复述，是帮他把这场直播展开成能直接开工的东西。

按下面四节回，每节用 ## 开头，短句，中文：

## 我理解的主线
一两句。他到底想讲什么，不要场面话。

## 建议的段落
3-5 段，每段一行：这段讲什么、用什么例子/材料。

## 需要他补的
最多 3 条，具体到"补什么"，不要泛泛说"完善一下"。

## 可能被问到的
2-3 条，每条带一句应对方向。

要求：
- 只用他给的材料，不编事实、数字、人名、链接。
- 短，能扫一眼就用。
- 如果他只是在补充材料，就基于新材料更新以上四节。

--- 准备记录 ---
{content}
"""

MAX_INPUT = 6000


async def reply(rows: list[dict]) -> str:
    """读准备记录，回一条导演意见。慢调用，由调用方放后台任务。"""
    from .distill import _run_plan, render
    content = render(rows)[-MAX_INPUT:]
    if not content.strip():
        return ""
    return await _run_plan(PROMPT.format(content=content))


async def describe_image(path: str, context: str = "") -> str:
    """把一张图交给主 agent 的视觉，**带着本场上下文**说清楚它是什么。"""
    from .distill import _run_plan
    import base64
    raw = Path(path).read_bytes()
    ext = Path(path).suffix.lower()
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".webp": "image/webp", ".gif": "image/gif"}.get(ext, "image/png")
    prompt = ("本场准备阶段收到一张图片素材，文件名 %s（%d KB）。"
              "结合下面的准备记录，说明它最可能是什么、在这场里用在哪、讲的时候怎么用。"
              "注意：你并没有真正看到图，不要编图里的具体文字或结构。\n\n"
              "--- 本场上下文 ---\n" % (Path(path).name, max(1, len(raw) // 1024))
              + (context[-2000:] or "（暂无）"))
    return await _run_plan(prompt)
