# -*- coding: utf-8 -*-
"""
提示词拼装器 —— 角色 × 状态 × 本场上下文的唯一入口。

三层，按固定顺序拼：
  1. roles/   常驻身份（半拍、王哥、导演），永不卸载
  2. skills/  状态行为（按 state.json 挂载），代码与提示词同源
  3. 本场动态块（简报 / 专名 / 笔记 / 镜头），由调用方传入

只产出文本，不绑定引擎：半拍走 RTC、导演走 DSH，都从这里拿组合好的文本。

设计约束（对王哥「解耦」原则的落实）：
  - 内容外置为纯 Markdown（人读得懂、模型也读），措辞改文件不碰代码
  - 挂载逻辑收在这一处，state.py 是状态的唯一真源，这里只做「读状态 → 选块」
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROMPTS = ROOT / "prompts"
ROLES_DIR = PROMPTS / "roles"
SKILLS_DIR = PROMPTS / "skills"
TASKS_DIR = PROMPTS / "tasks"
PERSONAS_DIR = PROMPTS / "personas"

# 「半拍」是默认人设，文件是 roles/persona.md；其它预设放在 prompts/personas/<id>.md。
DEFAULT_PERSONA = "banpai"

BOUNDARY = "===== 以上是你自己。以下是你对面那个人，不是你自己。 ====="


def _read(p: Path) -> str:
    try:
        return p.read_text("utf-8").strip()
    except Exception:
        return ""


# ---------------------------------------------------------------- 角色

def _persona_path(persona: str | None) -> Path:
    """人设 id → 文件路径。空 / 默认「banpai」→ roles/persona.md；其余 → personas/<id>.md。"""
    pid = (persona or "").strip()
    if not pid or pid == DEFAULT_PERSONA:
        return ROLES_DIR / "persona.md"
    if not re.fullmatch(r"[A-Za-z0-9_-]+", pid):
        return ROLES_DIR / "persona.md"
    return PERSONAS_DIR / (pid + ".md")


def _persona_name(content: str, fallback: str = "半拍") -> str:
    """从人设正文抽出名字：标题行 `# 名字 · 标签` 的「名字」段。"""
    for line in content.splitlines():
        s = line.strip()
        if s.startswith("# "):
            head = s[2:].strip()
            name = head.split("·")[0].strip()
            if name:
                return name
            break
    m = re.search(r"你叫\*\*(.+?)\*\*", content)
    return (m.group(1).strip() if m else fallback)


def load_roles(persona: str | None = None) -> str:
    """两份人设拼成一份角色 prompt，中间划清边界。

    不划线，模型会把自己和对面的人混成一个（实测：它自称「王哥」）。
    persona 为空 / 「banpai」时用默认「半拍」，否则读 prompts/personas/<id>.md。
    """
    me = _read(_persona_path(persona))
    him = _read(ROLES_DIR / "host.md")
    name = _persona_name(me) if me else "半拍"
    parts = []
    if me:
        parts.append(me)
    if him:
        parts.append(
            BOUNDARY + "\n\n"
            + him.replace("你是半拍", "你是" + name)
            + "\n\n===== 边界重申：你是" + name + "，他是王哥。别把两边的身份搞混。 ====="
        )
    return "\n\n".join(parts)


def _persona_info(pid: str, path: Path) -> dict:
    """人设元信息：给导演台下拉/编辑器用。直接解析 .md，无独立 manifest。"""
    content = _read(path)
    name = _persona_name(content, pid)
    tag, voice, intro = "", "", ""
    for line in content.splitlines():
        s = line.strip()
        if s.startswith("# ") and "·" in s:
            tag = s[2:].split("·", 1)[1].strip()
        elif "建议 voice_id" in s and "：" in s:
            voice = s.split("：", 1)[1].strip()
        elif s.startswith("> 我是"):
            intro = s[2:].strip()
    if pid == DEFAULT_PERSONA and not tag:
        tag = "冷幽默 · 较真 · 慢半拍"
    return {"id": pid, "name": name, "tag": tag, "voice": voice,
            "intro": intro, "chars": len(content), "builtin": pid == DEFAULT_PERSONA,
            "content": content}


def list_personas() -> list[dict]:
    """全部人设预设：默认「半拍」在前，随后是 prompts/personas/*.md。"""
    out = [_persona_info(DEFAULT_PERSONA, ROLES_DIR / "persona.md")]
    if PERSONAS_DIR.is_dir():
        for f in sorted(PERSONAS_DIR.glob("*.md")):
            if f.name == "README.md" or f.name.startswith("_"):
                continue
            out.append(_persona_info(f.stem, f))
    return out


def load_persona(pid: str) -> str:
    """读某个人设的原始正文（给编辑器）。"""
    return _read(_persona_path(pid))


def save_persona(pid: str, content: str) -> str:
    """保存/新建一个人设。pid 只允许安全文件名。返回落盘 id。"""
    pid = (pid or "").strip()
    if not pid:
        raise ValueError("人设 id 不能为空")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", pid):
        raise ValueError("人设 id 只能用字母、数字、下划线、中划线")
    path = _persona_path(pid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text((content or "").strip() + "\n", "utf-8")
    return pid


def delete_persona(pid: str) -> bool:
    """删一个人设（默认「半拍」不许删）。"""
    if not pid or pid == DEFAULT_PERSONA:
        return False
    if not re.fullmatch(r"[A-Za-z0-9_-]+", pid):
        return False
    path = PERSONAS_DIR / (pid + ".md")
    try:
        path.unlink()
        return True
    except Exception:
        return False


def current_roles() -> str:
    """本场人设 = 本场 meta.json 里的 persona（默认半拍）+ 王哥。"""
    persona = None
    try:
        from show.recorder import current_session
        persona = (current_session().get("persona") or "").strip() or None
    except Exception:
        pass
    return load_roles(persona)


def load_director() -> str:
    """导演的独立人设。与半拍完全隔离，用于 director_task。"""
    return _read(ROLES_DIR / "director.md")


def director_task(name: str) -> str:
    """导演类任务 = director.md 人设 + 任务指令。

    身份（你是谁、你怎么判断、你不上台）由人设统一提供，
    任务模板只给「这一件具体要做什么」。消除 director/distill/answer
    里各自手写「你是导演/策划」造成的身份分裂。
    """
    role = load_director()
    task = load_task(name)
    if role and task:
        return role + "\n\n" + task
    return task or role


# ---------------------------------------------------------------- 任务模板

_TASK_CACHE: dict[str, str] = {}


def load_task(name: str) -> str:
    """加载一个任务 prompt 模板（带缓存）。占位符统一用 {content} / {context}。

    措辞外置为 prompts/tasks/*.md，改话术不碰代码。
    """
    if name not in _TASK_CACHE:
        _TASK_CACHE[name] = _read(TASKS_DIR / (name + ".md"))
    return _TASK_CACHE[name]


# ---------------------------------------------------------------- 状态 skill

# 状态 → 行为 的声明式挂载表。谓词吃 state.json 的全量 dict（见 show/state.py）。
# 挂载顺序 = 预算优先级：角色永在 → 状态 skill → 本场动态块。
# 谓词用「最小、互斥」的状态判据，别在正常 talk 模式误挂。
SKILLS = [
    ("listen",    lambda s: (s.get("studio") or "talk") == "listen",
     SKILLS_DIR / "listen.md"),
    ("translate", lambda s: (s.get("studio") or "talk") == "listen" and bool(s.get("translate")),
     SKILLS_DIR / "translate.md"),
    ("watching",  lambda s: s.get("scene") == "media" and bool((s.get("media") or {}).get("mute_ai", True)),
     SKILLS_DIR / "watching.md"),
    ("muted",     lambda s: bool(s.get("muted")),
     SKILLS_DIR / "muted.md"),
]

# Phase 5 打开：基线已建（test_prompts.py，RUN_DSH=1）。状态 skill 按 state 挂载。
SKILLS_ENABLED = True


def skills_for(state: dict) -> list[str]:
    """按 state 决定挂哪些状态 skill。返回文本块（空文件/不存在 = 跳过）。"""
    if not SKILLS_ENABLED:
        return []
    out = []
    for _name, pred, path in SKILLS:
        try:
            if pred(state):
                t = _read(path)
                if t:
                    out.append(t)
        except Exception:
            continue
    return out


# ---------------------------------------------------------------- 拼装

def assemble(*blocks: str) -> str:
    """把非空块用空行拼成最终 prompt。"""
    return "\n\n".join(b for b in blocks if b)
