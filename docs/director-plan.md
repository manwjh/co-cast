# 导演 DSH 整体规划（草案 v0.1）

> 状态：待审 · v0.2（2026-12-07，已补实际接法）
> 关联：[architecture.md](architecture.md) · [prep-pack.md](prep-pack.md) · [rtc-protocol.md](rtc-protocol.md)

## 0. 实际接法（已核对，v0.2）

之前把 DSH 说得笼统了，这一节是读代码 + 真实会话日志后的准确描述：

1. **一次性 CLI**：`[Electron, bin.js, --profile headless, --json, 整个 prompt]`
   （`app/brain/dsh.py` `_cmd`）。prompt 是命令行参数，不是 stdin/文件。
2. **prompt 由我们拼**：`show/compose.director_task()` = `prompts/roles/director.md`
   人设 + `prompts/tasks/*.md` 模板 + 数据。DSH 不认识「导演」。
3. **HOME 隔离**：`DSH_HOME=.private/dsh-home`；profile 是 `dsh-base + dsh-headless`。
4. **每次调用一个新会话**：`sessions/<cwd-slug>/session-<uuid>/session.v4.jsonl.zstd`，
   已经积了几百个。**没有跨单记忆**——「记得」只来自我们喂的 KB 和现场切片。
5. **模型/工具由 profile 定**：`deepseek-flash`、`thinking disabled`、
   `web_search` 每单 `max_uses: 5`；实测还调 `bash`。
6. **沙箱**：`workspace-write` + `approval ask`。读文件可以，**写操作会被审批挡住**，
   headless 下等于不可用——所以预研/视图必须端侧写。
7. **输出**：只取 `--json` 最后一条带文本的事件，无流式；观测靠端侧记账。

两条由此得出的硬约束：

- 感知必须在端侧（SessionView），DSH 只吃切片；
- 后台动作（切图）不能挂在 DSH 上（一单 4.2–49 秒，中位 18.9 秒）。

## 1. 现状（代码事实，不是设想）

| 项 | 现状 | 位置 |
|---|---|---|
| 入口 | 两条：准备期 `reply()`、直播期 `answer()` | `show/director.py` |
| 委托生命周期 | `EV_ASSIST_REQUEST → _run_assist → handle_delegate → 摘要/落库` | `app/turn/rtc.py:746, 1328` |
| 查证顺序 | 预研 → 知识库 → 同问复用(600s) → DSH → 本地兜底 | `app/turn/rtc.py:198` |
| 上下文 | 任务 + KB(≤1800 字) + 准备记录尾段(≤1500 字) + 现场切片(≤600 字，v0.2 起) | `show/director.py:57` |
| 并发 | 8 槽，无队列，满则 busy；同 id 幂等；取消不杀 DSH | `app/turn/rtc.py:55` |
| 实测耗时 | 8 条 4.2–49.0s，中位 18.9s，均值 21.0s | `research.jsonl` |
| 预研 | `prepared.jsonl` 由 distill 的「## 预研」段产出；0009 为 0 条 | `show/prepared.py` |
| 观测 | 日志 `DSH[...] · X.Xs · N字` + `STATS.last_ms`；无分布 | `app/brain/dsh.py` |

## 2. 三条判断

1. **速度分层**：感知/切图是毫秒级，查证是十秒级，不能放在同一条路径上。DSH 只做后者。
2. **感知在端侧**：会话状态由端侧黑板维护，DSH 按任务取切片，不灌全量转写。
3. **一个队列**：被动委托和主动预取只是 `kind` 不同，优先级、去重、预算必须统一。

## 3. 目标 / 非目标

**目标**
- 导演能"看到"本场：当前段、当前图、最近几句、悬空问题、未决任务。
- 后台动作（切图、预取、提醒）由端侧决策并执行，DSH 只产出事实与意图。
- 委托/预取/准备编译/复盘走同一个队列，可观测、可关、可回放。

**非目标**
- 不做常驻盯场的"全能 agent"。
- 不让 DSH 直接改舞台状态（它慢、会挂、会乱序）。
- 不把整场对白写进 prompt。

## 4. 架构

```
ASR / AI 发言 / 画面 / 委托回包
        │
        ▼
 SessionView（端侧内存 + 事件落盘）      ← 唯一事实源
        │
        ├── cues / rules ──▶ 意图：切图、预取、提醒
        │                        │
        ▼                        ▼
 JobQueue（delegate | prefetch | compile | review）  ≤8 槽
        │
        ▼
 DSH 执行器（app/brain.ask）──▶ 知识库 / 预研 / 委托库
        │
        ▼
 端侧执行：rundown advance / prompt 注入 / 观测事件
```

## 5. 模块

### 5.1 SessionView（新 `show/view.py`）

```json
{
  "sid": "0009", "t_ms": 123456, "phase": "live", "scene": "media",
  "slide": 2, "segment": "单价这把尺子",
  "recent": ["…", "…"],
  "open_questions": [{"q": "…", "asked_at": 1796631700}],
  "pending": ["job-id"]
}
```

- 写入点：`_emit_asr`、`ai.said`、`post_rundown`、`set_phase`
- 读取：`slice_for(task)` → ≤800 字（最近 5 句 + 当前段 + 悬空问题）
- 落盘：`sessions/<id>/view.json`，事件驱动 + 5s 节流
- 只存摘要（每句 ≤120 字），不存全文

### 5.2 JobQueue（新 `show/jobs.py`）

```python
Job(id, kind, sid, query, context="", priority=5,
    deadline_s=0, ttl_s=0, dedupe="")
```

- 优先级：live delegate > prefetch > compile > review
- 满 8 槽：prefetch 直接丢弃；delegate 回 busy（不排队，直播里排队只会更晚）
- 幂等：`dedupe = kind + normalized(query)`；同键在跑则复用
- 记账：`jobs.jsonl` 一行一单（kind/priority/ms/status）

### 5.3 切图（已实现 `show/cues.py`，端侧）

- `slides.json` 每张配 `cues: [...]`；图地址按生成约定推，也可显式 `src`
- 规则：只认王哥 + 只认定稿；只看下一张；强 cue（≥4 字或含数字）一个就翻、
  弱 cue 要两个；min_dwell 8s、cooldown 3s、手动接管 30s
- 翻页走 `app/state.show_media()`（与 HTTP 同一条路），并同步 `rundownIndex`
- 开关：`LIVE_AUTOCUE`（默认开）；四个参数见 `.env.example`
- 离线回放：`tools/cue_replay.py`

### 5.4 预取（新 `show/prefetch.py`）

- 触发：slide 前进、段落切换
- 内容：下一段的 3 个"可能被问"——从 outline/claims/slides 生成，**不是猜观众**
- 写入：`prepared.jsonl`（`source=prefetch`，TTL 30min）；KB 已有则跳过
- 预算：每场 ≤20 单，超出静默丢弃

### 5.5 委托改造（`handle_delegate`，已实现）

- `ctx` = 准备记录 + **末尾追加** `view.slice_for(task)`（当前图、最近几句、没答的问题）
- 放末尾是因为 `director.answer` 只截尾 1500 字；放前面会被截掉
- 结果晚到（轮次已结束）：`view.open_question()` 先记下，主动提留到 P2

## 6. 上下文与预算

| 输入 | 上限 | 理由 |
|---|---|---|
| 任务 | 500 字 | 半拍已经压过；再长是转嫁理解成本 |
| view 切片 | 800 字 | 覆盖"刚才说了什么 + 现在哪段" |
| 知识库 | 1800 字 | 现有 `MAX_BLOCK` |
| 输出 | 120 字 | 现有 prompt 约束，事实不是话术 |

样本 8 条 4.2–49s：输入越长越慢，且会稀释检索。**切片是性能手段，也是准确性手段。**

## 7. 可靠性与降级

| 故障 | 行为 |
|---|---|
| DSH 起不来/超时 | 本地兜底（已有），记 `jobs.jsonl` |
| 结果乱序 | 按 job `t0` 排序注入；同 `dedupe` 只留最新 |
| 重复委托 | 同 id 幂等 + 知识库去重（已有） |
| 引擎取消 | 不杀 DSH，结果照落库（已有） |
| 队列打满 | prefetch 丢弃；delegate 回 busy |
| 切图误判 | 人工 `next/prev` 接管 30s；只前进不回退 |

## 8. 观测与指标

- `jobs.jsonl`：kind / priority / ms / status / dedupe
- 观测台「导演」栏：队列深度、在跑 job、最近命中 cue
- 指标：委托 p50/p95、切图人工回退次数/场、预取命中率（被后续委托或 KB 引用）、晚到结果引用次数

## 9. 分期与验收

**P0（1–2 天）**：cue 切图 + 预研落库 + `jobs.jsonl`
- 验收：一场内 6 张图按 cue 翻，人工回退 ≤1 次；`prepared.jsonl` 非空

**P1（3–5 天）**：SessionView + 队列 + 委托上下文改造
- 验收：委托切片含最近 3 句；同时 3 单互不阻塞；p95 能算出来

**P2（约 1 周）**：分段预取 + 悬空问题 + 复盘归档
- 验收：预取命中率 ≥30%；晚到结果每场至少被引用 1 次

## 10. 改动清单

| 文件 | 动作 |
|---|---|
| `show/view.py` | 新增 SessionView |
| `show/jobs.py` | 新增队列与记账 |
| `show/cues.py` | 新增 cue 匹配 |
| `show/prefetch.py` | 新增预取 |
| `app/turn/rtc.py` | `_run_assist` 接入队列；`handle_delegate` 换 ctx |
| `app/turn/core.py` | `_emit_asr` 调 view/cues |
| `app/state.py` | 抽 `advance_rundown()`；加 `director` 键 |
| `app/http/stage.py` | 白名单加 `director`；`post_rundown` 调 `hold()` |
| `tools/slides.py` / `slides.json` | 增 `cues` 字段 |
| `tests/` | `test_cues.py` `test_jobs.py` `test_view.py` |

## 11. 风险

- **预测质量**：观众问题不可预测；所以预取做"段落资料"，命中率靠段落可预期性。
- **规则误切**：只前进 + 人工接管；宁停不错。
- **资源**：8 进程 × 搜索会吃 CPU/网络；预取设配额。
- **切片丢信息**：任务里保留一句"详见知识库"，让 DSH 能回查。

## 12. 本轮已拍板

1. 预取预算：**先不做**，等 P0 跑两场看误切率；预算暂定 20 单/场。
2. 切图：**默认开**（只对有 cues 的场次生效），可 `LIVE_AUTOCUE=0` 关。
3. 晚到结果：**静默进库 + 记 open_question**，不主动打断。
4. DSH 不读 `audio.jsonl`：只给 `view.slice_for()` 切片。

## 13. 本轮已落地（P0 前半）

| 文件 | 内容 |
|---|---|
| `show/view.py` | SessionView：最近 8 句、当前图、悬空问题；节流落 `view.json` |
| `show/cues.py` | cue 匹配 + 单向推进 + 停留/冷却/人工接管 |
| `app/state.py` | `show_media()`：自动与控制台共用的上屏入口 |
| `app/config.py` | `LIVE_AUTOCUE*` 四个开关 |
| `app/turn/core.py` | `_emit_asr` 末尾接感知与翻图（定稿、非语气词） |
| `app/turn/rtc.py` | `ai.said` 记半拍的话；`set_phase` 重置/对齐；委托 ctx 加现场切片 |
| `app/http/stage.py` | 手动翻素材带/切版面 → `cues.hold()`；换场重置 |
| `tools/cue_replay.py` | 离线回放，不改真实场次 |
| `show/jobs.py` | DSH 调用账本：每次一单一行，按 kind 算 p50/p95 |
| `GET /__jobs` | 账本查询（观测台/运维） |
| `POST /__slide` · `live.py slide` | 手动翻图：序号 / next / prev / off |
| `tests/test_view.py` / `test_cues.py` / `test_jobs.py` | 13 + 25 + 10 条用例 |

验收：0009 六段台词回放，六张全部按 cue 翻对（见 `tools/cue_replay.py` 输出）。
`audit.py` 0 失败；`test_state_cache` / `test_flow` 无回归。

**未做**：统一队列（`_run_assist` 的准入/优先级重排）——先把账本跑一段，
有了真实 p95 再决定队列参数；预取与悬空问题的主动提示（P2）。
