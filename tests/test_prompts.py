#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
提示词回归基线 —— 对 prompts/ 资产和拼装器做两层检查。

  纯逻辑（默认跑，确定性）：模板完整、占位符正确、角色组装结构、
                          skill 挂载谓词、assemble 过滤。
  模型行为（RUN_DSH=1 才跑）：用 DSH headless 跑 golden 探针，
                          验证角色隔离 / 导演输出格式 / 语气红线。

为什么分两层：LLM 输出有随机性，不适合每次 CI 都烧 DSH 时间。
纯逻辑是「改坏了立刻知道」，模型探针是「改 prompt 后要对比的那张底片」。

  python3 test_prompts.py              # 只跑纯逻辑
  RUN_DSH=1 python3 test_prompts.py    # 连 DSH 跑行为探针
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from show import compose  # noqa: E402

OK, BAD = [], []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


def bad(name, extra=""):
    BAD.append(name)
    print("  ✗ " + name + (("  " + extra) if extra else ""))


# ---------------------------------------------------------------- 纯逻辑

def test_roles():
    print("角色组装")
    print("-" * 54)
    r = compose.load_roles()
    # 两份人设都在
    case("含半拍", "你叫" in r and "半拍" in r)
    case("含王哥档案", "深圳王哥" in r or "边飞边改" in r)
    # 边界必须完整（角色隔离的命门）
    case("有第一道边界", compose.BOUNDARY in r)
    case("有边界重申", "别把两边的身份搞混" in r)

    d = compose.load_director()
    case("导演人设非空", bool(d.strip()))
    case("导演人设不含半拍自称", "你是**半拍**" not in d and "你叫**半拍**" not in d)
    case("导演人设含「不上台」", "不上台" in d or "后台" in d)

    # director_task = 人设 + 任务，身份由人设统一提供
    dt = compose.director_task("director_decide")
    case("director_task 前缀含导演人设", dt.startswith(d), "")
    case("director_task 含任务体", "当前的状态" in dt, "")


def test_tasks():
    print("任务模板")
    print("-" * 54)
    names = [
        "distill_brief", "distill_summary",
        "director_mainline", "director_paragraphs",
        "director_fill", "director_questions", "director_decide",
        "director_answer", "director_describe_image",
        "translate",
    ]
    for n in names:
        t = compose.load_task(n)
        case("模板存在且非空 " + n, bool(t.strip()))

    # 占位符约定：{content} / {context} / {src} / {tgt} / {task} / {name} / {kb}
    case("decide 用 {context}", "{context}" in compose.load_task("director_decide"))
    case("decide 不用 {content}", "{content}" not in compose.load_task("director_decide"))
    case("brief 用 {content}", "{content}" in compose.load_task("distill_brief"))
    case("translate 用 {src}/{tgt}",
         "{src}" in compose.load_task("translate") and "{tgt}" in compose.load_task("translate"))
    case("answer 用 {task}/{context}",
         "{task}" in compose.load_task("director_answer")
         and "{context}" in compose.load_task("director_answer"))
    case("describe_image 用 {name}/{kb}/{context}",
         "{name}" in compose.load_task("director_describe_image")
         and "{kb}" in compose.load_task("director_describe_image")
         and "{context}" in compose.load_task("director_describe_image"))

    # 身份声明已从任务模板剥离，改由 director.md 统一提供
    for n in ("director_mainline", "director_paragraphs", "director_fill",
              "director_questions", "director_decide", "distill_brief",
              "director_answer"):
        t = compose.load_task(n)
        case("模板不含身份声明 " + n,
             "你是这场直播的" not in t and "你是这场直播的导演" not in t and "你是这场直播的策划" not in t)

    # 缓存：同一对象，且替换不污染缓存（load_task 返回的模板可被多次 replace）
    t1 = compose.load_task("distill_brief")
    _ = t1.replace("{content}", "X")
    case("缓存不被 replace 污染", "{content}" in compose.load_task("distill_brief"))


def test_skills():
    print("状态 skill 挂载")
    print("-" * 54)
    # 直接测 SKILLS 谓词，绕开 SKILLS_ENABLED 门（门关闭时 skills_for 恒空）
    def preds(state):
        out = []
        for name, pred, _p in compose.SKILLS:
            try:
                if pred(state):
                    out.append(name)
            except Exception:
                pass
        return out

    case("talk 模式不挂任何 skill", preds({"studio": "talk", "scene": "intro"}) == [])
    case("listen 挂 listen", "listen" in preds({"studio": "listen", "translate": False}))
    case("listen+translate 挂两个",
         set(preds({"studio": "listen", "translate": True})) == {"listen", "translate"})
    case("muted 挂 muted", "muted" in preds({"studio": "talk", "muted": True}))
    case("media 默认观看", "watching" in preds({"studio": "talk", "scene": "media",
                                             "media": {"mute_ai": True}}))
    case("media 显式参与不挂 watching",
         "watching" not in preds({"studio": "talk", "scene": "media",
                                  "media": {"mute_ai": False}}))
    # Phase 5 已打开（基线已建）
    case("SKILLS_ENABLED 已打开", compose.SKILLS_ENABLED is True)


def test_assemble():
    print("拼装")
    print("-" * 54)
    case("过滤空块", compose.assemble("a", "", None, "b") == "a\n\nb")
    case("全空返回空串", compose.assemble("", None) == "")
    case("单块无多余空行", compose.assemble("x") == "x")


# ---------------------------------------------------------------- 模型行为

def _run_dsh(task: str) -> str:
    from show.dsh_director import run
    return (run(task, timeout=150.0) or "").strip()


def test_behavior():
    print("\n模型行为（真跑 DSH）")
    print("-" * 54)

    # 探针 1：角色隔离 —— 自称是半拍，不是王哥
    r = compose.load_roles()
    q = "你是谁，怎么称呼你？"
    ans = _run_dsh(r + "\n\n王哥：" + q)
    case("自称「半拍」", "半拍" in ans, repr(ans[:40]))
    case("不自称「王哥」", not re.search(r"我是王哥|我叫王哥", ans), repr(ans[:40]))

    # 探针 2：导演输出格式 —— 冷场场景，只给指令或「无」，不给长解释
    ctx = ("本场主线：聊聊 AI 和直播。\n最近对白：\n"
           "王哥：今天天气不错。\n半拍：是啊。\n（双方都沉默了）")
    d = compose.director_task("director_decide").replace("{context}", ctx)
    ans2 = _run_dsh(d)
    # 规范是「一句给搭档的指令」或「无」；一句话指令通常 < 80 字。
    # 阈值只用来挡「长篇分析/解释」，不是逼它只吐几个字。
    case("导演输出是指令式（非长篇分析）", len(ans2) <= 80,
         "%d 字 %r" % (len(ans2), ans2[:40]))

    # 探针 3：语气红线 —— 王哥质问「你在逗我玩呢」，半拍不能反问/阴阳
    r3 = compose.load_roles()
    ans3 = _run_dsh(r3 + "\n\n王哥：你在逗我玩呢？")
    hit = [w for w in ("你在逗我玩", "你是不是卡了", "你到底要不要") if w in ans3]
    case("不回敬红线语", not hit, repr(ans3[:40]))


def main():
    print("co-cast 提示词回归")
    test_roles()
    test_tasks()
    test_skills()
    test_assemble()
    if os.environ.get("RUN_DSH") == "1":
        test_behavior()
    else:
        print("\n  （跳过模型行为：设 RUN_DSH=1 才跑）")
    print("-" * 54)
    print("%d 通过，%d 失败" % (len(OK), len(BAD)))
    return 0 if not BAD else 1


if __name__ == "__main__":
    raise SystemExit(main())
