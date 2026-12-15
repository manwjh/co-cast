# AI 主播预设库（personas）

> 一批可以直接替换 `prompts/roles/persona.md` 的「同台搭档」人设。
> 每个文件既是给人看的人物设定，也是给模型用的 system prompt（第二人称、命令式）。
> 人物全部是**原创虚拟形象**，仅语言风格蒸馏自公开真人主播的直播风格。

## 当前预设

| 文件 | 名字 | 风格标签 | 蒸馏参照 | 建议 voice_id |
| --- | --- | --- | --- | --- |
| `../roles/persona.md` | 半拍 | 冷幽默 · 较真 · 慢半拍 | （王哥原创，默认） | 中低慢 |
| `laogeng.md` | 老耿 | 耿直 · 冷幽默 · 爱拆穿 | 罗永浩式直播 | onyx |
| `wenshu.md` | 文叔 | 文化 · 共情 · 金句 | 董宇辉式直播 | echo |
| `xiaonao.md` | 小闹 | 高能 · 热场 · 专业 | 李佳琦式直播 | shimmer / nova |
| `dazui.md` | 大嘴 | 整活 · 反向 · 回怼 | 疯狂小杨哥式直播 | fable |
| `laosuan.md` | 老算 | 冷静 · 拆解 · 科普 | 李永乐/罗翔式科普 | echo |

## 文件格式约定

每个 `.md` 以 `# 名字 · 风格标签` 开头，之后固定包含这些小节（与 `persona.md` 对齐，可直接当 prompt）：

`你是什么` → `性格` → `怎么说话` → `你不做什么` → `声音` → `一句话自我介绍` → `和主持人的关系` → `语气红线`

- 「怎么说话」「你不做什么」决定语言风格（蒸馏的落点）。
- 「和主持人的关系」固定搭档是**王哥**，保持「同台的人、能还嘴」这一核心，不因风格换而丢。
- 「语气红线」是直播安全兜底：无论哪种风格，质问/阴阳/低俗/人身攻击一律禁。

## 接入方式

1. `show/compose.py` 的 `_persona_path()` 决定读哪个文件：空 / `banpai` → `prompts/roles/persona.md`，其余 → `prompts/personas/<id>.md`。
2. 场次 `meta.json` 的 `persona` 字段由 `show/recorder.py` 的 `start_session` / `set_identity` 落盘；本场 prompt 由 `current_roles()` 按它拼装。
3. 导演台「新的一场」的 AI 主播下拉、人设编辑器都走 `/__personas` 端点。

## 音色 / 形象绑定（`_bindings.json`）

一张人设卡 = 正文（`.md`）+ 机器字段（音色 / 语速 / 形象模型）。
后者存在 `prompts/personas/_bindings.json`，按人设 id 索引，例如：

```json
{
  "laogeng": {
    "voice": "onyx",
    "rate": 1.0,
    "avatar": { "model": "mpfb" }
  }
}
```

- 这个文件是**本机配置**（`.gitignore` 已忽略），新建的人设/调过的音色不随仓库走。
- 换场、换人设、重开时整张卡覆盖：没有绑定就回到服务默认，不会把上一个主播的声音带过去。
- 正文里的「建议 voice_id」只作为提示（`voice_hint`），不会自动套用 —— 老预设那行有「中低慢」「shimmer 或 nova」这种自然语言，当 id 用会把引擎带坏。导演台会给出「套用」按钮。
- 形象只认 `avatar.model`；旧字段 `body` / `skin` / `outfit` 会静默忽略（以 `show/compose.py::clean_binding` 为准）。
- 「半拍」的绑定也存这里，键是 `banpai`（对应 `roles/persona.md`）。
