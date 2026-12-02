# -*- coding: utf-8 -*-
"""
准备阶段的导演：王哥发来想法/材料，导演把它展开成能开播的东西。

和 distill 的区别：
  distill   开播前压成一份 brief（一次性）
  director  准备阶段每段话都能回一条，帮王哥把工作往前推
"""

from __future__ import annotations

from pathlib import Path

# 这条 PLAN 通道单次输出约 300 字就断，所以每节单独问一次。
# 模板外置到 prompts/tasks/*.md，占位符 {content}。
_TASKS = {
    "主线": "director_mainline",
    "段落": "director_paragraphs",
    "补料": "director_fill",
    "疑问": "director_questions",
}

MAX_INPUT = 6000


async def reply(rows: list[dict]) -> str:
    """读准备记录，分节问导演，避开单次 300 字上限。"""
    from .distill import render
    from .compose import director_task
    from app.brain import run as _brain
    content = render(rows)[-MAX_INPUT:]
    if not content.strip():
        return ""
    out = []
    for key in ("主线", "段落", "补料", "疑问"):
        try:
            t = await _brain(director_task(_TASKS[key]).replace("{content}", content))
            if t.strip():
                out.append(t.strip())
        except Exception:
            continue
    return "\n\n".join(out).strip()


async def describe_image(path: str, context: str = "") -> str:
    """把一张图交给主 agent 的视觉，**带着本场上下文**说清楚它是什么。"""
    from app.brain import run as _brain
    from .compose import director_task
    raw = Path(path).read_bytes()
    prompt = (director_task("director_describe_image")
              .replace("{name}", Path(path).name)
              .replace("{kb}", str(max(1, len(raw) // 1024)))
              .replace("{context}", context[-2000:] or "（暂无）"))
    return await _brain(prompt)


async def answer(task: str, context: str = "") -> str:
    """RTC 决策时的暗线：它在直播里问一个外部问题，导演给一段可直接转述的答复。"""
    from app.brain import run as _brain
    from .compose import director_task
    prompt = (director_task("director_answer")
              .replace("{task}", task or "")
              .replace("{context}", context[-1500:] or "（暂无）"))
    return await _brain(prompt)


async def decide(context: str) -> str:
    """导演观察一次直播，决定是否带外介入。

    返回给搭档的指令；空串或「无」= 不介入。调用方据此走带外 inject 通道。
    """
    if not (context or "").strip():
        return ""
    from .compose import director_task
    from app.brain import run as _brain
    text = await _brain(director_task("director_decide").replace("{context}", context))
    return (text or "").strip()
