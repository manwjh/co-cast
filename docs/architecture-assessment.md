# 架构评估（2026-12-12）

> 范围：`app/` `show/` `agentic_rtc/` `frontend/src/` `mcp/` `tools/` `tests/` `docs/`。
> 方法：仓库自带 `audit.py` + 静态路径核对 + 三路并行只读审查（后端 / 前端 / 文档）。
> 状态：`audit.py` 16/16、`test_geometry_contract.py` 12/12、`test_loop_manifest.py` 通过、
> `vue-tsc` / `vite build` / `tsc -p tsconfig.client.json` 全绿。
>
> 本文只写**结论与路线**；每条问题的证据行号见文末「核查方式」，不在此重复。

---

## 0. 一句话结论

这套系统的**协议设计是清楚的**（/rtc v6、lane、回合状态机有文档、有测试），
但**几何/配置/阶段切换三处存在多真源**，且**四个巨型文件承担了过多职责**，
导致「改一个数值要通读 3000 行」「同一动作走不同入口得到不同状态」。
本轮已修掉最危险的一处数值漂移并加了防漂移测试；结构性拆分列为后续。

---

## 1. 体量现状（决定重构顺序）

| 文件 | 行数 | 职责数 | 判断 |
| --- | --- | --- | --- |
| `frontend/src/views/console/ConsoleApp.vue` | 3262 | 7（阶段/历史/人设/音色/RTC/健康/对词） | 拆组件 + 抽 composable + CSS 出 SFC |
| `frontend/src/lib/studio-avatar.ts` | 2930 | 11（加载/材质/换装/片段/层栈/IK/状态机/调试） | 拆 model / look / anim / debug |
| `frontend/src/styles/studio.css` | 2900 | 全局单文件 | 按区域分文件或 CSS 变量化 |
| `frontend/src/views/studio/StudioApp.vue` | 2490 | 8（3D 接线/两块屏/焦点/舞蹈/形象/SSE） | 抽 `usePrepFeed` / `useAvatarLook` / `useFocusPointer` |
| `frontend/src/lib/studio-scene.ts` | 2080 | 7（房间/大屏/挂画/相机/拾取/玻璃屏/展台） | 拆 room / screens / camera / picking |
| `app/http/stage.py` | 1487 | 8（状态/素材/场次/人设/上传/SSE/静态/抓取） | 冻结中，新逻辑已按惯例开新模块 |
| `app/turn/rtc.py` | 1460 | 6（建流/时钟/泵/回合/委托/保活） | `rtc_loop` 单函数 919 行，按 5 个协程类拆 |

`tools/lint_gate.py` 已对部分文件做行数冻结——这挡住了增量，但没有倒逼拆分。

---

## 2. 三个「多真源」问题（本轮已修其一）

### 2.1 几何常量：三方手抄 → 已加护栏 ✅

`shared/capabilities.json`（后端/DSH 读）与 `frontend/src/lib/studio-capabilities.ts`
（前端渲染）是人工镜像。本轮把大屏底边从 1.69m 降到 0.8m 时，前端改成 `2.46`、
JSON 仍留 `3.35`，DSH 因此按高了 0.89m 的坐标指挥看屏。

**已修**：JSON 同步为 2.46；新增 `tests/test_geometry_contract.py`（12 项）强制两处一致，
并接入 CI。这是唯一自动拦截这类漂移的机制。

**遗留**：`ROOM_FLOOR_Y = -0.28` 只在 `studio-scene.ts` 定义，却被两处注释与
`app/turn/capabilities.py` 各手抄一份；`TARGETS.audience` 与 `TARGETS.camera` 完全相同。
建议把 `floorY / eyeHeight / faceHeight` 一并纳入 `capabilities.json`。

### 2.2 阶段切换：已收敛为唯一入口 ✅

原状：`live.py::cmd_phase` 走本地 `_st.update`（无校验/预连/复位），
`stage.post_state` 也允许带 `phase` 直写，`voice.phase_endpoint` 才是完整编排。

现状（本轮）：
- **唯一编排入口 = `POST /__phase`**（`phase_endpoint`：身份校验、开播提炼、引擎预连、
  cues/view 复位、过渡页）；
- CLI `live.py phase ...` 正常路径委托 HTTP，服务未起才走离线兜底（打印「预连/复位/过渡页未执行」）；
- `/__state` 携带 `phase` 一律 409，并给出 `python3 live.py phase <x>`；
- 契约由 `tests/test_identity.py` 断言。

**遗留**：`phase_endpoint` 仍是 143 行的长函数，可再抽 `_transition_live/_transition_end`。

### 2.3 状态写入：已收敛为 PATCH ✅

原状：CLI 每个命令都 `get_state()` → 改一个键 → 整包 `post_state()`，会把读取那一刻的
`scene/media/voice/...` 旧值一并写回，和页面并发时后写者覆盖前者。

现状（本轮）：`live.py` 全部改为 `patch_state(**kw)`，只提交变更键；服务端 `post_state`
本就只把白名单字段并入 `_st.update()`（flock 内 read-merge-write）。唯一保留的整包写入是
`cmd_start`——新场次重置，属有意为之。

**遗留**：`rev` 仍是单调递增、无 compare-and-set。当前所有写入方都已是「只写自己的键」，
CAS 的边际收益小；等前端统一走 `api/` 层时再加（`stores/stage.ts` 已有 rev 判据）。

---

## 3. 分层与边界的实际状态

文档声明：`http → turn → (audio, agentic_rtc, brain) → show/prompts`，不允许反向。

实际例外（`tools/lint-baseline.json` 已冻结，但冻结≠修好）：

- `agentic_rtc/registry.py`、`adapters/xknot_rtc.py` 读 `app.config`（装配点，可接受但要写明）；
- `show/slides.py` → `tools/slides.py`，而 `tools/slides.py` 又反向 import `show.slides`（**双向依赖**，必须修）；
- `tools/slides.py` 硬编码 `sessions/` 与 `.private`，无视 `cfg.sessions_dir`（沙盒下写真实目录）。

**建议**：把 `tools/slides.py` 的 render 搬进 `show/render_slides.py`，tools 只留 CLI 壳。

---

## 4. 前端「视图层零覆盖」

24 个前端测试全部在 `lib/`（纯逻辑），`views/` 的 7000+ 行编排没有任何自动化入口，
只能靠 `?debug` 手工验收。同时三页前端**没有任何共用层**：

- 准备对词逻辑两份（`StudioApp.vue` 与 `ConsoleApp.vue` 几乎逐行重复）；
- 滚到底逻辑四份；
- `api/http.ts` 建了 22 个方法，实际只用 `getState`，其余 21 个死；三个 view 里有 22 处裸 `fetch` 绕过它。

**建议**：先抽 `usePrepFeed` / `useStickyScroll`，再决定 `api/` 去留（要么全用，要么删）。

---

## 5. 事件循环里的同步 IO（直播体感风险）

以下都在协程里直接做磁盘操作，20ms 音频链路上任何抖动都会表现为「卡一下」：

- `app/state.py::update()`：`flock` + 整文件重写；
- `show/recorder.py::emit()`：同步追加写；
- `app/http/stage.py::_summary/_transcript`：整份 `read_text` 读 `audio.jsonl`。

**建议**：统一走 `asyncio.to_thread` 或批量写；长场次读取用 `recorder.tail_jsonl()`。

---

## 6. 自检机制本身在漂移

三处自检都「绿」，但覆盖不全：

- `server.py::_selfcheck` 的 `need` 清单漏 14 个已注册 handler；
- `audit.py` 的死函数检查只遍历 `tree.body`，看不到类方法（`packet_ms`、`session_interrupt` 两处真死码因此漏网）；
- `app/selfcheck.py` 漏得更多。

**建议**：`_selfcheck` 从 `app.router` 反推校验；`audit.py` 的死码检查改 `ast.walk`；
新增 `test_geometry_contract.py` 式的「机制护栏」而不是手写清单。

---

## 7. 优先级路线

**P0（本周，本轮已全部完成）**
1. ✅ 几何漂移修复 + `test_geometry_contract.py` 进 CI；
2. ✅ 阶段切换收敛：唯一编排入口 `/__phase`。CLI 正常路径改为委托 HTTP（离线才走本地兜底并打印警告）；
   `/__state` 带 `phase` 直接 409（给出 `live.py phase` 出口）；`test_identity.py` 增加契约断言；
3. ✅ `tools/slides.py` 解除与 `show/` 的双向依赖：渲染器迁入 `show/render_slides.py`，
   `tools/slides.py` 只剩 CLI（332 → 63 行），生产路径不再 import 脚本目录。

**P1（下一轮迭代，已完成 4/4.5）**
4. ✅ `state.json` 写入改 **PATCH 语义**：CLI 的 12 处「读全量→改一键→整包回推」全部改
   `patch_state(**kw)`（`live.py`），只提交变更键；`post_state` 本就按白名单合并。
   沙盒实测：`live.py scene solo` 后 `voice/rate/title` 全部保留。
   契约固化在 `tests/test_identity.py`（20/20）。
   **rev CAS 暂缓**：唯一整包写入是 `cmd_start`（新场次重置，属有意），其余已无整包写入；
   CAS 需要前端带 rev 重试，收益低于改动风险，留待前端统一走 `api/` 层时再做；
5. ✅ 运行时健壮性两处：
   - **后台任务强引用**：新增 `app/runtime.spawn()`（`_BG` 集合 + done 回调自清），
     替换 5 处「发了就不管」的 `create_task`（`server.py` 两个常驻循环、`core.py` 广播、
     `motion.py` 动作事件、`rtc.py` replay_done、`_close_soon`）。asyncio 只持弱引用，
     不保存引用可能在执行中途被 GC。
   - **事件循环不再整份读盘**：`/__summary`、`/__transcript` 改走 `asyncio.to_thread`
     （原实现直接 `read_text(audio.jsonl)`，长场次会卡住音频链路）；
   抽 `usePrepFeed` / `useStickyScroll`，收口或删除 `api/http.ts`；
6. ◐ 回合状态收敛到 `TurnState`（**本轮已完成，`rtc_loop` 拆分未做**）：
   把 4 处手写复位改为 `turn.reset()` / `turn.begin(now)`（看门狗判卡住、
   扣扳机开轮、ASR 在途作废、等待中无回答）。其余 3 处（`response.canceled` /
   `response.done` / `finally`）**刻意保留手写**——它们要保持 `turn.id` 供在看门狗
   与「已播前缀」对账，换成 `reset()` 会清 id，属于行为改变。
   拆分 `rtc_loop`（919 行）仍未做，需要一次真机开播回归。

**P2（结构性，需专门排期）**
7. 拆 `studio-avatar.ts`（2930）与 `studio-scene.ts`（2080）；
8. 拆 `ConsoleApp.vue`（3262），CSS 出 SFC 并加作用域前缀；
9. 把 `capabilities.json` 作为前端唯一几何源（构建期生成常量），移除手抄。

---

## 8. 本轮已执行的清理

- 几何：`shared/capabilities.json` 的 `screenCenterY` → 2.46；新增护栏测试 + CI 步骤。
- 配置：`.env.example` 的 `LIVE_TURN_STALL` 12 → 6（与代码默认一致）；删除死开关 `LIVE_ECHO`（代码里无门控，回声防御始终开启）。
- 前端死代码：`studio-math.ts::easeOutBack`、`anim/pose.ts::conjugateAt`、`baseClips.clear()` 重复调用、`.preview-human` / `.preview-content` / `.performance-launch` / `.page` 等失效 CSS。
- 注释纠错：`studio-scene.ts` 「不支持热切」、`StudioApp.vue` 重复 doc、`tuning.ts` 行数、`vite.config.ts` 入口说明。
- 运行时：新增 `runtime.spawn()`，替换 5 处弱引用后台任务；`/__summary`、`/__transcript` 的整份读盘移入线程池。
- 文档：删除已不存在的 `vision.py`、`face.ts` / `audio-display.ts` / `mic-dot.ts` 相关章节（§5.7/5.8 改为「历史」）；`ownership.ts` 改为「已内联为 `ownershipAudit()`」；§1.6 点击焦点改为「准备只转头 / 直播走位站住」；修正 `/rtc v5→v6`、音频帧头 v2/648B、测试数 29→20 / 24→28、门禁 13/22→17/27；补全 §6 文档索引；`frontend/README.md` 与 `wall-art/README.md` 重写为现状。

---

## 8.5 审查中发现的既有红测（未修完）

`tests/test_busy.py` 在 **HEAD 上就失败**（用 `git checkout HEAD -- app/turn/rtc.py` 复现过），
不是本轮引入的。根因已定位：

- `agentic_rtc/v6.py` 要求 `protocol_version == 6`；
- 但 `tests/e2e/fixtures/cassette/*.jsonl` 的 meta 与 `session.created` 仍写 `5`，
  握手在第一帧就被拒，`finish(code=busy)` 永远不会被处理，于是
  「本页停止自动重连」这行日志不会出现。

本轮已把夹具升到 v6（`test_cassette` 10/10 通过），但 `test_busy` 仍失败：
回放器把帧发出去后，客户端没有产生任何引擎事件日志；要彻底修好需要**用真实 v6 会话
重新录制 cassette**（需要网关 token）或修 `tools/rtc_cassette.py` 的回放时序。
在此之前，`test_busy` 保持红，不要误判为本轮回归。

## 9. 核查方式（复现）

```bash
python3 audit.py                                  # 16 项
python3 tests/test_geometry_contract.py           # 12 项（本轮新增）
python3 tests/test_loop_manifest.py               # CI/门禁/测试三方对齐
cd frontend && npx vue-tsc -b && npx vite build   # 类型 + 构建
node tests/test_studio_performance.cjs            # 20/20
python3 tests/test_motion.py                      # 28 tests
```
