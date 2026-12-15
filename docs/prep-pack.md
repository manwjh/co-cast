# 准备阶段的本场包（prep package）

准备阶段的产物不是聊天记录，也不是一份 brief，而是一份**本场包**：
身份 / 叙事 / 弹药 / 呈现四层，加一份原始记录。`brief.md` 只负责进 `/rtc`
的那一小块；其余留在本地，按需拉。

## 四层

| 层 | 产物 | 内容 | 谁消费 | 状态 |
|---|---|---|---|---|
| 身份 | `meta.json` | 标题 / 副标题 / 话题 / 类目 / 人设 | 舞台、平台分发 | 已有 |
| 叙事 | `brief.md` / `outline.json` | 一句话主线、3–5 个必讲点、观众可能问、不要碰；3–6 段分段 | `/rtc` prompt / 舞台 | 已有 |
| 弹药 | `hotwords.json` / `claims.jsonl` / `research.jsonl` | 专名与误听、10–20 条观点、事实数据 | ASR、prompt、话题、assist | 已落盘，claims 已进委托知识库 |
| 呈现 | `cards.json` / `slides.json` | 舞台卡片、带 cue 的幻灯片与 PNG | 舞台、自动翻图 | 已有 |
| 原始 | `prep.jsonl` | 谁说了什么 | 复盘、重提炼、兜底 | 已有 |

## 文件与消费方

| 文件 | 写的人 | 读的人 |
|---|---|---|
| `sessions/<id>/meta.json` | `live.py start/title/topics` | 舞台、`/__meta`、分发 |
| `sessions/<id>/prep.jsonl` | 准备页 / `live.py reply` | 导演、`distill`、热词抽取 |
| `sessions/<id>/brief.md` | `distill` → `compile_brief` 补身份行 | `build_prompt` 的 `【本场简报】` |
| `sessions/<id>/hotwords.json` | `pack.save_entries`（自动抽取 + 手动合并） | ASR 归一、`【本场专名】`、`topics.suggest` |
| `sessions/<id>/hotwords.edits.json` | `/__hotwords` 手动增删 | `save_entries` 合并（added 优先，removed 是墓碑） |
| `sessions/<id>/outline.json` | `compile_brief` | 舞台分段 / 卡片 |
| `sessions/<id>/claims.jsonl` | `compile_brief` | `knowledge.block`（assist 先查） |
| `sessions/<id>/prepared.jsonl` | `pack.compile_brief` | `/rtc` prompt 的预研块、assist 预研命中 |
| `sessions/<id>/tradeoffs.json` | `pack.compile_brief` | `compile_pack`（进入 `pack.json` manifest） |
| `sessions/<id>/cards.json` | `compile_brief`（优先从 outline） | 舞台 |
| `sessions/<id>/slides.json` | `show/slides.py`（outline + 热词生成 cues） | 自动翻图、手动翻图 |
| `sessions/<id>/pack.json` | `compile_pack` | 观测台 / 排障 |
| `sessions/<id>/research.jsonl` | 委托 `knowledge.remember` | 导演先查库 |

`pack.json` 是这次冻结的清单：

```json
{"version": 1, "compiled_at": "...", "brief_chars": 812,
 "cards": 4, "slides": 4, "slides_registered": 4,
 "hotwords": 12, "outline": 4, "claims": 18, "prepared": 3,
 "tradeoffs": ["先查本场资料，再决定要不要联网"],
 "warnings": ["话题为空（平台分发没抓手）"]}
```

`slides` / `slides_registered` 仅在传入渲染结果时出现；`slides_error` 仅在渲染失败时出现。
`prepared` 是预研条数，`tradeoffs` 是取舍数组。

## 开播初始化实际顺序

`phase live`（按钮或 `live.py phase live`）走的是：

1. **身份校验**：`show/schema.py:problems` 查标题 / 副标题 / 话题，不合格 409。
2. **过渡页三步**：确认本场身份 → 生成本场简报与热词 → 连接引擎。
3. **`distill()`**：`prep.jsonl` → `brief.md` + `outline.json` + `claims.jsonl` + `cards.json`（分段/观点库从 brief 里剥出）；再由 `show/slides.py` 生成带 cue 的 `slides.json` 和 PNG，注册进素材带但不主动切画面。渲染失败只警告，不阻断开播。
4. **`compile_pack()`**：存 `hotwords.json` → 给 brief 补身份行 → 写 `pack.json`（含幻灯片数量与注册数）→ 警告。
5. **`prewarm_show_stream()`**：`build_prompt` 拼 prompt → `session.configure {prompt, input:"both"}`。
6. **`set_phase("live")`**：phase=live、scene=dual、live_at。
7. **`rtc_loop` 接管**：流在就复用（不重发 configure）；不在就重开；`conversation_id` 续接。

警告不拦开播，只落 `pack.json` + 日志：

- 本场简报为空
- 简报缺「本场主线」
- 热词为空
- 没有分段 / 没有观点库
- 话题为空
- 身份不全（正常在步骤 1 就被拦）

## `/rtc` 提示词 v1：8 个模块

| 能力 | 模块 | prompt 块 | 预算 | 何时变 |
|---|---|---|---|---|
| 角色隔离 | `compose.current_roles` | 半拍 + 王哥档案 | 常驻 | 不刷 |
| 本场语义 | `distill` → brief | `【本场简报】` | ≤1.5k 字 | phase live / patch |
| 专名 | `pack` / `hotwords` | `【本场专名】` | ≤40 条 | 30s 缓存 |
| 本场资料 | `research` | `【本场查到的资料（可以当作事实引用，不必再查一遍）】` | ≤1200 字 | 委托后下一轮 patch |
| 状态行为 | `compose.skills_for` | 听 / 译 / 看 / 静音 | 小 | state 变 |
| 上下文 | `_recent_block` / `notes` | 最近对白 / 笔记 | 小 | 续接 / 聆听 |
| 跨场记忆 | `show/memory.py` | 不进 prompt，delegate 召回 | — | 按需 |
| 热更新 / 续接 | `_refresh_prompt` / `conversation_id` | — | — | 断线 / 改动 |

**明确不给 `/rtc` 的**：原始 prep、`meta`、20 条 claims、outline、cards。
claims 走 `claims.jsonl`（`knowledge.block` 按相关度取），outline 走舞台，cards 走画面。

`show/knowledge.py` 的 `【本轮知识库 · 先查这里，再决定要不要联网】` 只用于导演
assist prompt（每次委托预算 ≤1800 字），不进 `/rtc` prompt。

## 热词格式

导演在准备回复末尾附一节：

```markdown
## 热词
AIDF｜AI Delivery Fellowship, AiDF｜课程｜5
XKnot｜xknot, X-not｜产品｜4
半双工｜半双攻｜术语｜3
```

格式：`正式写法｜误听/别名（逗号分隔）｜类别｜权重`。落盘 schema：

```json
[{"canonical": "XKnot", "variants": ["xknot", "X-not"],
  "kind": "产品", "weight": 4.0, "source": "explicit"}]
```

消费方：

- ASR 事后归一：显式 variants 精确替换；英文 canonical 大小写 / 差一字母；中文不做模糊匹配。
- `【本场专名】`：canonical，带前两个近音写法。
- `topics.suggest`：按权重取前 3 个干净词。
- 内容侧：claims / 卡片 / 检索统一用 canonical。

当前前端没有热词管理 UI（也没有 `/__hotwords` / `__identity` 调用）；`/` 已由舞台页
接管，准备阶段的对词入口在演播室的悬浮准备屏。手动增删仍可通过服务端 API
（`POST /__hotwords {action:"add"|"remove", canonical}`）；`hotwords.edits.json`
里 added 优先、removed 是墓碑，自动抽取和开播编译都不会把手动结果冲掉。

服务端目前没有热词配置接口（`session.config` 里塞 hotwords 会被忽略），
所以 v1 是“事后纠错 + prompt 理解”；有了接口，同一份 `hotwords.json` 直接喂。

## 不做

- 不把 20 条观点塞进 prompt：brief 只留 5 条必讲。
- 不让原始 prep 直接进 `/rtc`：只在 brief 缺失时兜底。
- 不把 `meta` / topics 单独发给 `/rtc`：身份由 brief 第一行携带。
- 不在热词里塞泛词：`AI`、`A股` 这类进 `STOP`。

## 下一步

- 统一两条 brief 入口（`live.py prep` 暂存区 vs `prep.jsonl`）。
- warning 上屏（现在只落 `pack.json` + 日志）。
- `live.py prep` 写准备记录后，是否自动触发导演。
