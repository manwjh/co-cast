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
PROMPTS = {
    "主线": """你是这场直播的导演。下面是主播王哥的准备记录。

只写一节，标题 ## 我理解的主线，一两句中文，说他到底想讲什么，不要场面话。
只用他给的材料，不编事实、数字、人名、链接。

--- 准备记录 ---
{content}
""",
    "段落": """你是这场直播的导演。下面是主播王哥的准备记录。

只写一节，标题 ## 建议的段落，最多 2 条，每条一行、尽量短（不超过40字）：
这段讲什么、用什么例子/材料。
只用他给的材料，不编事实、数字、人名、链接。

--- 准备记录 ---
{content}
""",
    "补料": """你是这场直播的导演。下面是主播王哥的准备记录。

只写一节，标题 ## 需要他补的，最多 3 条，具体到"补什么"，中文短句，不要泛泛说"完善一下"。

--- 准备记录 ---
{content}
""",
    "疑问": """你是这场直播的导演。下面是主播王哥的准备记录。

只写一节，标题 ## 可能被问到的，最多 2 条，每条带一句应对方向，中文短句。

--- 准备记录 ---
{content}
""",
}

MAX_INPUT = 6000


async def reply(rows: list[dict]) -> str:
    """读准备记录，分节问导演，避开单次 300 字上限。"""
    from .distill import _brain, render
    content = render(rows)[-MAX_INPUT:]
    if not content.strip():
        return ""
    out = []
    for key in ("主线", "段落", "补料", "疑问"):
        try:
            t = await _brain(PROMPTS[key].format(content=content))
            if t.strip():
                out.append(t.strip())
        except Exception:
            continue
    return "\n\n".join(out).strip()


async def describe_image(path: str, context: str = "") -> str:
    """把一张图交给主 agent 的视觉，**带着本场上下文**说清楚它是什么。"""
    raw = Path(path).read_bytes()
    ext = Path(path).suffix.lower()
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".webp": "image/webp", ".gif": "image/gif"}.get(ext, "image/png")
    prompt = ("本场准备阶段收到一张图片素材，文件名 %s（%d KB）。"
              "结合下面的准备记录，说明它最可能是什么、在这场里用在哪、讲的时候怎么用。"
              "注意：你并没有真正看到图，不要编图里的具体文字或结构。\n\n"
              "--- 本场上下文 ---\n" % (Path(path).name, max(1, len(raw) // 1024))
              + (context[-2000:] or "（暂无）"))
    return await _brain(prompt)


async def answer(task: str, context: str = "") -> str:
    """RTC 决策时的暗线：它在直播里问一个外部问题，导演给一段可直接转述的答复。"""
    from .distill import _brain
    prompt = ("你是这场直播的导演，也是主 agent。直播中的 RTC 在决策时向你请求外部答复，"
              "它问的是：\n" + (task or "") + "\n\n"
              "结合本场上下文，用中文给一段不超过 120 字的答复，直接可被它转述给观众。"
              "只用已有材料，不编事实；答不了就说不知道。\n\n"
              "--- 本场上下文 ---\n" + (context[-1500:] or "（暂无）"))
    return await _brain(prompt)


DECIDE_PROMPT = """你是这场直播的导演，此刻直播正在进行，你在后台观察。

下面是当前的状态与最近的对白（开头可能附有**本场主线**，用它判断是否跑题）。
你要判断：**此刻需不需要带外给搭档（AI 半拍）递一句话**，
让它接上话、纠偏或提醒主播。

什么时候该介入：
    - 冷场了（主播或搭档说完后长时间没人接）→ 让搭档补一句具体的
- 主播卡住、跑题、或把话说死了 → 给搭档一个提醒，让它把话接回来
- 有明确可补充的判断 / 数字 / 例子 → 让搭档说一个
- 状态里明确说搭档已经连续说了很久、可能跑题或卡壳 → 让它收住、拉回主线（这属于纠偏打断）

什么时候**不要**介入：
- 对话正在顺畅进行
- 搭档正在说、或刚说完主播马上要接
- 不确定该说什么

输出规则：
- 决定介入：只写一句**给搭档的中文指令**（它会照着这句话接话、收尾或提醒主播），不要解释、不要加引号。
- 决定不介入：只写一个「无」字。

--- 当前状态与最近对白 ---
{context}
"""


async def decide(context: str) -> str:
    """导演观察一次直播，决定是否带外介入。

    返回给搭档的指令；空串或「无」= 不介入。调用方据此走带外 inject 通道。
    """
    if not (context or "").strip():
        return ""
    text = await _brain(DECIDE_PROMPT.format(context=context))
    return (text or "").strip()
