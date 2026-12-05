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


async def reply(rows: list[dict]) -> str:
    """读准备记录，分节问导演，避开单次 300 字上限。"""
    from .distill import render
    from .compose import director_task
    from app.brain import ask as _brain
    content = render(rows)
    if not content.strip():
        return ""
    out = []
    for key in ("主线", "段落", "补料", "疑问"):
        try:
            t = await _brain(director_task(_TASKS[key]).replace("{content}", content),
                             purpose="prep", brief="准备：%s" % key)
            if t.strip():
                out.append(t.strip())
        except Exception:
            continue
    return "\n\n".join(out).strip()


async def describe_image(path: str, context: str = "") -> str:
    """让导演根据文件名和本场上下文推断这张图是什么。

    模型看不到图片本身（prompt 里只给名字和大小），所以不要编图内的细节。
    """
    from app.brain import ask as _brain
    from .compose import director_task
    kb = max(1, Path(path).stat().st_size // 1024)
    prompt = (director_task("director_describe_image")
              .replace("{name}", Path(path).name)
              .replace("{kb}", str(kb))
              .replace("{context}", context[-2000:] or "（暂无）"))
    return await _brain(prompt, purpose="vision",
                        brief="看图：%s" % Path(path).name)


async def answer(task: str, context: str = "") -> str:
    """RTC 决策时的暗线：它在直播里问一个外部问题，导演给一段客观事实/数据。

    表达（说成对观众的话）归 RTC 的 Call 2，导演只反映情况，不组织话术。
    不设 deadline：查到为止。要收口由调用方取消，或在 prompt 里要求它尽快。
    """
    from app.brain import ask as _brain
    from .compose import director_task
    prompt = (director_task("director_answer")
              .replace("{task}", task or "")
              .replace("{context}", context[-1500:] or "（暂无）"))
    return await _brain(prompt, purpose="delegate", brief=task)
