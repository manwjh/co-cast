# -*- coding: utf-8 -*-
"""
准备阶段的导演：王哥发来想法/材料，导演把它展开成能开播的东西。

和 distill 的区别：
  distill   开播前压成一份 brief（一次性）
  director  准备阶段每段话都能回一条，帮王哥把工作往前推
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

# 模板外置到 prompts/tasks/*.md，准备回复占位符 {now}/{title}/{subtitle}/{topics}/{content}。


async def reply(rows: list[dict]) -> str:
    """读准备记录，一次问出四节（主线/段落/补料/疑问）。

    曾经为了绕开 RTC PLAN 单次 ~300 字的上限拆成四次调用；导演换成 DSH 后
    主路径没有这个上限，四次串行只会把一条消息拖到 40–70 秒、多烧 4 倍 token。
    现在和直播委托同构：一次委托 = 一次 DSH。PLAN 兜底仍可能截断，但那是
    降级路径，值得为它保住主路径的 4 倍延迟。
    """
    from .distill import render
    from .compose import director_task
    from .recorder import current_session
    from app.brain import ask as _brain
    content = render(rows)
    if not content.strip():
        return ""
    meta = current_session()
    prompt = (director_task("director_prep")
              .replace("{now}", datetime.now().astimezone().isoformat(timespec="seconds"))
              .replace("{title}", meta.get("title") or "未命名")
              .replace("{subtitle}", meta.get("subtitle") or "")
              .replace("{topics}", "、".join(meta.get("topics") or []) or "（未设）")
              .replace("{content}", content))
    # 观测台/舞台要看到「这一轮在查什么」，brief 用王哥最后一条原话，不用泛标签。
    brief = "准备：展开"
    for r in reversed(rows):
        if (r.get("who") or "") == "王哥" and (r.get("text") or "").strip():
            brief = (r.get("text") or "").strip()[:120]
            break
    return (await _brain(prompt, purpose="prep", brief=brief)).strip()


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


async def answer(task: str, context: str = "", kb: str = "") -> str:
    """RTC 决策时的暗线：它在直播里问一个外部问题，导演给一段客观事实/数据。

    表达（说成对观众的话）归 RTC 的 Call 2，导演只反映情况，不组织话术。
    ``kb`` 是本轮知识库（show.knowledge.block 拼好的一段）：先给库，再让模型
    决定要不要联网——库里已有的，搜一次就是白花几十秒。
    不设 deadline：查到为止。要收口由调用方取消，或在 prompt 里要求它尽快。
    """
    from app.brain import ask as _brain
    from .compose import director_task
    prompt = (director_task("director_answer")
              .replace("{kb}", kb or "（本轮知识库还是空的）")
              .replace("{task}", task or "")
              .replace("{context}", context[-1500:] or "（暂无）"))
    return await _brain(prompt, purpose="delegate", brief=task)


async def motion(asr_text: str, ai_text: str, feedback: dict | None = None) -> str:
    """动作导演：由交互语音生成数字人动作指令（一行 JSON）。

    只在直播回合收尾后异步触发，不在热路径上阻塞；DSH 的延迟由 spawn
    （fire-and-forget）吞掉，结果晚到就晚一点上情绪。返回 DSH 原文，解析在
    app/turn/motion.py 里做，保持这里只负责「拼 prompt + 调大脑」。
    """
    from app.brain import ask as _brain
    from app.turn.capabilities import capabilities_json
    from .compose import director_task
    prompt = (director_task("director_motion")
              .replace("{asr}", (asr_text or "").strip()[:400] or "（王哥这段没说话）")
              .replace("{ai}", (ai_text or "").strip()[:600] or "（半拍这段没回话）")
              .replace("{capabilities}", capabilities_json())
              .replace("{feedback}", json.dumps(feedback or {}, ensure_ascii=False)))
    return await _brain(prompt, purpose="motion",
                        brief=(asr_text or "").strip()[:40] or "动作导演")
