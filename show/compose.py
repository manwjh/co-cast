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

import json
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

# 人设卡的绑定：音色 / 语速 / 形象。和 .md 分开存 —— 正文是给人写、给模型读的
# prompt，绑定是机器字段。写在一个 json 里而不是每份 md 旁边挂一个文件：
# 预设目录是拿来「一眼看全」的，别让 sidecar 把目录塞满。
BINDINGS = PERSONAS_DIR / "_bindings.json"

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

    不划线，模型会把自己和对面的人混成一个（它会自称「王哥」）。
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


def _read_bindings() -> dict:
    """读绑定表。文件不在 / 坏了都当空表：预设本身还能用，别让人设页打不开。"""
    try:
        d = json.loads(BINDINGS.read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _write_bindings(d: dict) -> None:
    """原子写：先写 .tmp 再 replace，导演台保存时不会读到半截 json。"""
    BINDINGS.parent.mkdir(parents=True, exist_ok=True)
    tmp = BINDINGS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                   "utf-8")
    tmp.replace(BINDINGS)


def clean_binding(raw) -> dict:
    """校验一张人设卡的声音/形象绑定。坏字段丢掉，不整张拒 —— 能存多少算多少。"""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    v = str(raw.get("voice") or "").strip()
    if v and re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", v):
        out["voice"] = v
    if "rate" in raw:
        try:
            r = float(raw["rate"])
        except (TypeError, ValueError):
            r = 1.0
        out["rate"] = round(max(0.75, min(1.4, r)), 2)
    a = raw.get("avatar")
    if isinstance(a, dict):
        av = {}
        for k in ("body", "skin", "outfit"):
            val = str(a.get(k) or "").strip()
            if val and re.fullmatch(r"[A-Za-z0-9_-]{1,32}", val):
                av[k] = val
        if av:
            out["avatar"] = av
    return out


def persona_binding(pid: str | None) -> dict:
    """这张人设卡绑定的音色/语速/形象。空 id 视为默认「半拍」。"""
    key = (pid or "").strip() or DEFAULT_PERSONA
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        return {}
    return clean_binding(_read_bindings().get(key))


def _persona_info(pid: str, path: Path, binding: dict | None = None) -> dict:
    """人设元信息：给导演台下拉/编辑器用。直接解析 .md，无独立 manifest。

    voice / rate / avatar 来自绑定表（人设卡上存的那份）；voice_hint 是正文里
    写的「建议 voice_id」，只当提示，不自动套用 —— 老预设里那行是自然语言
    （「中低慢」「shimmer 或 nova」），当 id 用会把引擎带坏。
    """
    content = _read(path)
    name = _persona_name(content, pid)
    tag, voice_hint, intro = "", "", ""
    for line in content.splitlines():
        s = line.strip()
        if s.startswith("# ") and "·" in s:
            tag = s[2:].split("·", 1)[1].strip()
        elif "建议 voice_id" in s and "：" in s:
            voice_hint = s.split("：", 1)[1].strip()
        elif s.startswith("> 我是"):
            intro = s[2:].strip()
    if pid == DEFAULT_PERSONA and tag in ("", "人设"):
        tag = "冷幽默 · 较真 · 慢半拍"
    b = clean_binding(binding or {})
    return {"id": pid, "name": name, "tag": tag,
            "voice": b.get("voice", ""), "voice_hint": voice_hint,
            "rate": b.get("rate", 1.0), "avatar": b.get("avatar", {}),
            "intro": intro, "chars": len(content), "builtin": pid == DEFAULT_PERSONA,
            "content": content}


def list_personas() -> list[dict]:
    """全部人设预设：默认「半拍」在前，随后是 prompts/personas/*.md。"""
    binds = _read_bindings()
    out = [_persona_info(DEFAULT_PERSONA, ROLES_DIR / "persona.md",
                         binds.get(DEFAULT_PERSONA))]
    if PERSONAS_DIR.is_dir():
        for f in sorted(PERSONAS_DIR.glob("*.md")):
            if f.name == "README.md" or f.name.startswith("_"):
                continue
            out.append(_persona_info(f.stem, f, binds.get(f.stem)))
    return out


def save_persona(pid: str, content: str, binding: dict | None = None) -> str:
    """保存/新建一个人设。pid 只允许安全文件名。返回落盘 id。

    binding 为 None 时不动绑定（老调用方只存正文）；传了才整张覆盖，
    空值会从表里删掉这条，避免「清了音色还留着旧绑定」。
    """
    pid = (pid or "").strip()
    if not pid:
        raise ValueError("人设 id 不能为空")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", pid):
        raise ValueError("人设 id 只能用字母、数字、下划线、中划线")
    path = _persona_path(pid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text((content or "").strip() + "\n", "utf-8")
    if binding is not None:
        allb = _read_bindings()
        cb = clean_binding(binding)
        if cb:
            allb[pid] = cb
        else:
            allb.pop(pid, None)
        _write_bindings(allb)
    return pid


def delete_persona(pid: str) -> bool:
    """删一个人设（默认「半拍」不许删）。绑定跟着一起清。"""
    if not pid or pid == DEFAULT_PERSONA:
        return False
    if not re.fullmatch(r"[A-Za-z0-9_-]+", pid):
        return False
    path = PERSONAS_DIR / (pid + ".md")
    try:
        path.unlink()
    except Exception:
        return False
    allb = _read_bindings()
    if pid in allb:
        allb.pop(pid)
        try:
            _write_bindings(allb)
        except Exception:
            pass
    return True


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
    任务模板只给「这一件具体要做什么」。
    """
    role = load_director()
    task = load_task(name)
    if role and task:
        return role + "\n\n" + task
    return task or role


# ---------------------------------------------------------------- 任务模板

def load_task(name: str) -> str:
    """加载一个任务 prompt 模板。

    占位符：{now} / {content} / {context} / {task} / {name} / {kb} / {src} / {tgt}。
    措辞外置为 prompts/tasks/*.md，改话术不碰代码。不缓存：几 KB 的模板
    读盘可忽略；缓存反而让改完提示词必须重启服务。
    """
    return _read(TASKS_DIR / (name + ".md"))


# ---------------------------------------------------------------- 状态 skill

# 状态 → 行为 的声明式挂载表。谓词吃 state.json 的全量 dict（见 app/state.py）。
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

# 状态 skill 默认挂载；置 False 可整体停用（排查用）。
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
