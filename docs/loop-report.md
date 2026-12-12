# Loop 执行记录

> 方法论见 [`loop-methodology.md`](loop-methodology.md)。
> 自动裁判：`tools/opt_loop.py`；指标：`tools/bench_hotpath.py`。

---

## 迭代 1 · 热路径 state 读缓存

**日期**：2026-12-05  
**假设**：`rtc_loop` 每块音频都会调 `is_muted()` 与 `is_watching()`，每次都
`state.read()` 解析 JSON；加 100ms 只读快照后，磁盘读应降一个数量级，且不改变
静音/观看/阶段语义。

**改动范围**：`app/state.py`、`app/turn/core.py`；不碰协议、UI、状态文件格式。

### 指标（30s 音频 / 1500 帧，3 次中位数）

| 指标 | 基线 | 候选 | 变化 |
| --- | --- | --- | --- |
| `wall_s` | 0.1667 | 0.1098 | **−34.1%** |
| `reads` | 3000 | 257 | **−91.4%** |
| `reads_per_s` | 100.0 | 8.6 | −91.4% |
| `rtf` | 0.0056 | 0.0037 | −34% |
| `frame_ms` | 0.1111 | 0.0732 | −34% |

> 基准使用虚拟音频时钟：音频按 20ms 推进，100ms 缓存才会像真实直播一样过期；
> 否则 30s 音频在 0.1s 内跑完，缓存永远命中，读数会失真。

### 质量门

`audit` / `test_flow` / `audio_l1` / `audio_cassette` / `cassette_selftest` /
`state_cache` 全部通过；另跑了 21 个 Python 回归套件（见 `docs/audio-e2e.md`），无失败。

### 评审

- **语义**：只缓存 `muted` / `scene` / `media` / `phase`；本进程 `update()` 立即
  `invalidate`，HTTP 控制台操作无延迟；外部 CLI 写最多晚 100ms，直播语义可接受。
- **测试性**：`cached()` 检测 `read` 被 monkeypatch（测试替换）时强制失效，
  避免单测读到上一份状态；`test_flow` 的观看/静音用例已覆盖。
- **只读约束**：缓存对象只给 `is_muted` / `is_watching` / `current_phase` 读取，
  不就地修改；已在 docstring 标注。
- **回滚**：删除 `state.py` 的 `_CACHE/cached/invalidate` 与 `core.py` 的
  `_st.cached()` 调用即可，无数据迁移。

### 复审后的架构调整

初版为让 `test_flow` 的 monkeypatch 生效，在 `cached()` 里加了「read 身份变化就失效」
的测试感知分支。复审认为这是**特例化**，已移除：

- `cached()` 回归纯 TTL；测试改用公开的 `state.invalidate()` 清理缓存；
- `cached()` 返回顶层副本，保持 `read()` 的「独立 dict」接口语义；
- `current_phase()` 属于控制面，不用热路径缓存，保持直读；
- 缓存仍只放在 `app/state.py`，写入统一失效，不散到调用点。

调整后复测：wall 0.1073s / reads 8.6/s，无回归；`test_flow` 99/99。

### 结论

**接受**。`state-cache` 报告存于 `.private/opt-loop/state-cache.json`。

### 收敛判断

热路径耗时已降到 ~0.07ms/帧，主要成本是 numpy FFT/VAD/AGC，不再是磁盘读；
继续优化需要改音频算法（会影响音质/ASR），不满足「最小、可逆、无语义变化」，
本轮到此收敛。下一次优化应换目标（例如真实引擎首包延迟或故障恢复），
重新 `baseline --force` 后开新 loop。

---

## 复现

```sh
python3 tools/opt_loop.py baseline --force     # 新基线（接受后）
python3 tools/bench_hotpath.py --seconds 30
python3 tools/opt_loop.py evaluate --name <候选名>
```

---

## 迭代 2 · busy 故障恢复

**日期**：2026-12-05  
**假设**：`replaced` 已能停止自动重连，但 `busy`（同 token 已有别的会话/并发上限）
仍会按退避无限重试，既违背 `rtc-protocol.md §4.3`「busy：不自动重连」，也会放大负载。

**证据**：cassette `finish{busy}` 场景在修复前反复出现 `常开流重连`（第 1、2 次…）。

**改动**：`app/turn/rtc.py` 的 finish 分支把 `busy` 与 `replaced` 同等对待——置
`rtc_stop`、发一条明确日志、不再重连。只动会话生命周期判断，不改协议/接口/引擎。

**质量门**：`audit` / `test_flow` / `audio_l1` / `audio_cassette`（含 `cassette_busy`）/
`cassette_selftest` / `state_cache` / `multi_client` / `busy_stop` 全过。

**结论**：接受。新增 `tests/test_busy.py`（6/6）与 `cassette_busy` 场景，纳入 CI 与
`opt_loop` 质量门。

---

## 迭代 3 · 长场次 JSONL 尾部读取

**日期**：2026-12-05  
**假设**：`_recent_block`（重连/刷新补上下文）每次 `read_text().splitlines()[-80:]`，
长场次整读整个 `audio.jsonl`；`notes.rows` 同理。应该只读尾部。

**改动**：`show/recorder.py` 新增通用 `tail_jsonl(path, limit)`（从文件尾分块回读，
最多 64KB 级）；`app/turn/rtc.py:_recent_block` 与 `show/notes.py:rows` 改用它。
只动有界读取点（后 N 行）；需要全量的 `list_sessions`（数 turns）、`memory.digest`
（整场归纳）、`research.rows`（查询与结果交错、量小）保持原样，避免为省读而改语义。

**指标**：合成 20MB / 20 万行 JSONL，整读取尾 24.71ms vs `tail_jsonl` 0.10ms，
**约 247×**；长场次收益随行数线性放大。

**质量门**：`audit` / `test_flow` / `audio_l1` / `audio_cassette` / `cassette_selftest` /
`state_cache` / `multi_client` / `busy_stop` / `jsonl_tail` 全过。

**结论**：接受。新增 `tests/test_jsonl_tail.py`（6/6），纳入 CI 与 `opt_loop` 质量门。

---

## 迭代 4 · 真实引擎首包延迟 / 握手恢复（测量结论）

**日期**：2026-12-05  
**目标**：真实引擎首包延迟与握手恢复是否有本地可优化项。

**证据**：
- real 场景 3/3、`--preflight` 1/1，`max_asr_to_turn_ms=4000` 断言通过；
- 运行日志「会话续接：服务端恢复了 N 轮历史」「复用现有流（不重发配置）」正常；
- 首包延迟由云端 ASR/LLM/TTS 主导，本地链路的每帧耗时已 ~0.07ms（迭代 1），
  不是瓶颈；本地可做的「握手恢复」已具备：退避 + `retry_after_ms` + 复用流。

**结论**：**不引入代码改动**。继续压本地不改变首包；若要做，需改协议（如
`response.audio_started` 前预取 TTS），超出「不动骨架」范围。记录为测量停止项。

**运维约束（本轮发现）**：real 场景与正在直播共用同一 token，直播中跑
`--engine real` 会触发 `busy` 或互相抢。已把该警告写进 `docs/audio-e2e.md`。

---

## 迭代 5 · 升级后重建基线：规则 v2 + L2 基线（不改业务代码）

**日期**：2026-12-05  
**类型**：基线 / 工具轮。服务端 `/rtc v5` 与 Live 侧（clock、`audio.meta`、
会话续接、委托 pull）升级后，重新审方法论并重建基线。

**假设**：升级没有给本地热路径增加每帧工作，L1 结论仍成立；用户感知的瓶颈
已经从「本地每帧」转到「回合延迟」，应该建 L2 基线再选题，而不是继续压 L1。

**证据**：

- full 门禁 **15/15**（含 9 场景音频 E2E、cassette 回放、multi_client、
  clock_protocol、audio_clock、assist_pull、reconnect、identity）；
- L1（5 次中位数）：`wall` 0.1060s / 30s 音频、`reads` 8.6/s、`frame` 0.070ms、
  sigma 1.1%；与迭代 1 接受后的 0.1073s 一致，**无回归**；
- L2（2 场 41 个 AI 回合）：`ttfb_ms` p50 **2267** / p90 **3327** /
  p99 **16383**；`audio.meta` 开口延迟全部 3ms；丢上行 0；
  被打断 33 次 / 41 回合（用户继续说，属产品语义）。

**负对照**：不改任何代码，直接跑 `evaluate --name control-noop` 两次，
wall_gain 分别 +0.5%、+1.4%，都被门槛否决（bar 5%）。旧规则（固定 5%）
在 +1.4% 时同样否决，但换成 range 噪声（26.5%）时会误杀真改善；新规则用
稳健 sigma + 「小改善要赢过基线最慢一次」，两头都收住了。

**改动**：

- `docs/loop-methodology.md` → v2：两条 loop、选题三问、三层门禁、
  清单唯一真源、噪声地板、牺牲项记录；
- `tools/opt_loop.py`：fast/full 分层、5 次中位数、稳健 sigma、负对照口径；
- `tools/bench_turns.py`：新增 L2 回合延迟基线（只读历史场次）；
- `tests/test_loop_manifest.py`：CI / opt_loop / tests 三方防漂移，已进 CI；
- `.github/workflows/ci.yml`：加 manifest 门禁步骤。

**结论**：接受（规则 + 基线），无业务代码改动。

**牺牲了什么**：把 L1 小改善的通过门槛提高了——以后「快 6%」的候选会被否。
宁可漏掉小优化，也不收假阳性；L1 本已收敛，代价可接受。

**回滚点**：`git checkout -- docs/loop-methodology.md tools/opt_loop.py
.github/workflows/ci.yml`；删除 `tools/bench_turns.py`、`tests/test_loop_manifest.py`。

### 下一轮候选（待评审选）

| # | 目标 | 本地杠杆 | 风险 |
| --- | --- | --- | --- |
| A | VAD 收尾 `min_silence_ms` 550 → 400 | 固定节省 ~150ms/回合（p50 的 6.6%） | 短停顿被当成说完；属语义调整，要 cassette + 真机对照 |
| B | 研究/委托回合的 TTFB 尾部（16.4s） | 无（联网/工具在云端） | 只能产品层即时反馈，本地不做 |
| C | 被打断 33/41 | 无（v5 barge-in 语义） | 列观察项，不当性能问题处理 |

A 是唯一「本地有杠杆、可回滚、量得出来」的候选；它改的是产品语义，
按 §4 第 0 步要求由评审拍板后再进 loop。

---

## 迭代 6 · 端点收尾 550 → 400ms（A 阶段：本地 A/B，未改默认）

**日期**：2026-12-05  
**假设**：`speech_stopped` 直接触发 `eng.trigger()`，`min_silence_ms` 是本地唯一
较大的固定成本；550 → 400 可省 ~150ms/回合，代价是更短的停顿会被切成两段。

**方法**：`tools/probe_vad_endpoint.py` 用真实麦克风录音（`.private/last-mic.wav`，
4.92s 人声）拼「一句 → 停顿 P → 半句 → 长静音」，跑实际后端（silero，hop 32ms），
对比 550 / 400 两档。

| 停顿 P | 550 | 400 |
| --- | --- | --- |
| 250–400ms | 不切 / 尾延迟 580–610ms | 不切 / 尾延迟 420–450ms |
| 450–550ms | 不切 | **切** / 420–440ms |
| 600ms+ | **切** / 600ms | 切 / 440ms |

**结论**：

- 收益真实：尾延迟 585 → 430ms，**省 ~155ms/回合**，约 p50 TTFB 的 **6.8%**；
- 风险量化：400 会把 **450–600ms 的句中停顿**切成两段（550 只切 600ms 以上）；
  这类停顿在自然口语里很常见，切了等于把半句话单独交给服务端判定；
- 因此**不改默认值**。A 阶段到此为止，进入 B 阶段：真机一场对照。

**B 阶段怎么跑**（不改代码，用环境变量）：

```sh
# 一场直播，收尾改 400ms
VAD_MIN_SILENCE_MS=400 python3 server.py
# 播完对比这两场的 ttfb p50 与「被打断 / 用户话轮」比例
python3 tools/bench_turns.py
```

判定：ttfb p50 应下降 ~150ms；若用户话轮明显变碎（同一句话被拆成两条
`user.said`）或打断率上升，则回退到 550。默认值保持 550 直到 B 阶段通过。

**回滚点**：无代码改动；B 阶段不设环境变量即回退。

---

## 迭代 7 · 顺手清理（行为中性，按 §4.9）

**日期**：2026-12-06  
**类型**：清理轮，不带优化假设。loop 过程中记下的死代码/过期注释集中处理。

**判定依据**：全仓零引用（含字符串、`getattr`、路由表核对）；注释描述的进程/
命令/依赖已不存在。拿不准的一律不删。

**清理清单**：

| 位置 | 处置 | 证据 |
| --- | --- | --- |
| `app/state.py` | 删 `scene()` / `muted()` / `media()` | 全仓零调用；调用方都走 `read()` / `cached()` |
| `app/turn/hub.py` | 删 `release_all()` | 零调用（关闭走逐 lane `release`） |
| `app/audio/peaks.py` | 删 `add_pcm()` + 因此不再用的 `numpy` import | 零调用；`add_array` 才是入口 |
| `app/turn/session.py`、`turn/__init__.py`、`turn/ws.py` | 「半双工门控」→ 回合门控 / 全双工 | `b85381b` 已去半双工门控，注释没跟上 |
| `show/doctor.py` | 去掉 `cv2`「视觉」可选项 | 视觉链路 `c2c3571` 已拆，不再对应任何降级功能 |
| `.dsh/skills/live-console/SKILL.md`（本地 skill，不进 git） | `serve.py`/`audio_server.py`/`index.html` → `server.py` + `/` `/console` `/observe`；日志路径改 `.private/server.log`；`fresh` → `reset`；删 `live.py feed` 行；外部音源改「已移除」 | 进程/命令在旧重构里换了名或删除，照着做的 agent 会扑空 |

**验证**：`audit` 16/16、fast 7/7、full 15/15；无接口、日志字段、状态文件格式变化。

**结论**：接受。行为中性，回滚点：`git checkout -- app/state.py app/turn/hub.py
app/audio/peaks.py app/turn/session.py app/turn/__init__.py app/turn/ws.py
show/doctor.py`。

**清理规则落地**：本轮同时把 §4.9 写进方法论——以后 loop 里发现的死代码/
过期注释记进清单，单独一轮、行为中性、过门禁再提交，不混进优化候选。

---

## 迭代 8 · 稳定性压测判据修复 + 基线（L2）

**日期**：2026-12-06  
**发现**：`tools/soak.py 20` 报「成功 0%（0 条错误）」。不是系统不稳，是脚本
过期：v5 里只有舞台页（`?role=stage`）能接管 leader，脚本裸连 `/ws`
被服务端判成「非舞台连接」，音频根本没进回合。

**改动**：`tools/soak.py` 连接加 `?role=stage&cid=soak-<i>`，与真实舞台页一致。
只改压测脚本，不碰产品代码。

**基线（20 回合，mock 引擎，独立沙盒）**：

| 指标 | 值 |
| --- | --- |
| 成功率 | **20/20（100%）** |
| 延迟 | 中位 355ms / p90 358ms / 最慢 720ms |
| 错误 | 0 |

**结论**：接受。稳定性从此有可比基线；后续改回合生命周期/重连，用这个
20 回合压测做回归（成功率先看，再看 p90）。

**回滚点**：`git checkout -- tools/soak.py`。

**清理项**：无。

---

## 迭代 9 · 告警降噪：零帧率不再报警（诊断轮）

**日期**：2026-12-06  
**发现**：一场直播的日志 1317 行里 **820 条 WARNING**，其中 **804 条是
`zero_ratio`**（上行零帧率 ≥35%）；真正的异常只有 4 条低电平、3 条「引擎自己
开口」、2 条「这一轮卡住」。告警被自己淹没了。

**根因**：5 秒窗口里零帧率 ≥0.35 就报。正常对话本来就有一半时间没人说话
（日志样本 `zeros=137/250`，且 137 帧全是 `client_zero`，即用户安静），
于是每 10 秒（节流）报一次。安静不是异常。

**改动**（只动诊断，不动音频）：

- 删掉 `zero_ratio` 事件；零帧率仍保留在 `stats` / `report`，给 `/__health`
  和控制台看，但不再进告警流；
- 新增 `long_silence`：**连续 500 帧（10 秒）全零**才报一次，同一个静默段
  只报一次（`_silence_reported` 去重），恢复说话后重新计数；
- `_emit` 支持按 kind 传 `gap`，静默告警不再被 10 秒节流挡住；
- fast 门新增 `mic`（`tests/test_mic.py`）。

**验证**：`test_mic` 34 项通过（含新增「连续 10 秒才报」「新静默段再报」）；
`audit` 16/16；fast **8/8**。

**预期**：同类日志从每场几百条降到「每段静默 1 条」；真正的低电平/卡住/
意外开口不再被埋。

**回滚点**：`git checkout -- app/audio/mic.py app/turn/core.py tests/test_mic.py
tools/opt_loop.py`。

---

## 迭代 10 · 卡住看门狗：13.6s 死声 → 6s 收尾

**日期**：2026-12-06  
**证据**：0001 场两次「这一轮卡住（音频停了 13.6s / 13.0s），重开：20.0s /
16.0s」。现场是用户说「请从一数到五十」：引擎回了 `speech.text` 全文，但 TTS
只出了 1.7s 音频就停了，剩下 13.6 秒全是死声，最后靠看门狗收尾。

**根因**：

1. `TURN_STALL = 12s` 太长：流式 TTS 的正常块间隔远小于 1s；
2. 看门狗只看 `last_audio`，把「用户自己在说话、服务端 hold 下行」也算成停顿
   —— 所以不能简单调小，否则用户插话会被误杀。

**改动**：

- `rtc_loop` 泵里记录 `ACT["last_user_speech"]`（本地 VAD 判定在说话就刷新）；
- `_watch_turn` 的停顿基准改为 `max(last_audio, last_user_speech)`；
- `TURN_STALL` 默认 **12 → 6s**（`LIVE_TURN_STALL` 可调）；
- mock 引擎新增 `MOCK_STALL_AFTER_MS`（发到该毫秒数停住，不发 `response.done`）；
- 新增 `tests/e2e/scenarios/engine_stall.json`：音频 200ms 后卡住，断言看门狗
  收尾、收到 `ai_done(timeout)`、日志有「这一轮卡住 / 重开」。

**验证**：`engine_stall` 通过；`audio_l1` **10/10**；`audio_cassette` 3/3；
full 门禁 **16/16**。

**效果**：同类事故的死声从 13.6s 降到约 6–8s；用户插话期间不再误判。

**牺牲**：极慢网络下 TTS 块间隔超过 6s 会被误判（概率低，可
`LIVE_TURN_STALL=12` 调回）。

**回滚点**：`git checkout -- app/turn/rtc.py app/config.py
agentic_rtc/mock_server.py tests/e2e/scenarios/engine_stall.json`。

---

## 迭代 11 · 音频质量：门控到底切掉了什么（测量轮，不改代码）

**日期**：2026-12-06  
**背景**：热路径 bench 里 `gate_ratio≈27%`，怀疑静音门把说话也填零了。
手上两段麦克风录音经 silero 判定只有 2 帧是语音——**不是人声**，不能用。
改用本地 TTS（`say`）生成 8.0s 真人语音，跑真实链路（AGC + 谱减 + 门控）。

| 阈值 | 语音帧 | 被填零 | 最长连续填零 |
| --- | --- | --- | --- |
| **-42 dBFS（默认）** | 395 | 28（7.1%） | 220ms |
| -50 | 395 | 26 | 220ms |
| -55 | 395 | 24 | 180ms |

**结论**：

- 切掉的是**词间近静音**（3 段，140–220ms），不是音节；降到 -50 只少 2 帧，
  改阈值没有收益，不动；
- 27% 的 bench 数字来自合成音频（40% 静音），不代表真实语音；
- 真机噪声环境（空调/键盘/回声）仍未测——需要一场真人说话的录音才能下结论。
  记录为测量停止项，不引入代码改动。

**清理项**：无。

---

## 迭代 12 · 40 回合稳定性与内存基线

**日期**：2026-12-06  
**假设**：升级后的回合生命周期（看门狗、委托、时钟）没有明显泄漏，
40 回合压测应保持 100% 且内存进入平台期。

**改动**：`/__health` 增加 `mem_mb`（`ru_maxrss`，只读观测）；`soak.py` 每回合
采样它并打印起始/中位/峰值。

**结果**（mock 引擎，独立沙盒，40 回合）：

| 指标 | 值 |
| --- | --- |
| 成功率 | **40/40** |
| 延迟 | p50 352ms / p90 358ms / 最慢 703ms |
| 内存 | 48MB（起）→ 99MB（第 6 回合）→ **40 回合仍是 99MB** |
| 错误 | 0 |

**结论**：接受（观测增强）。40 回合内无泄漏证据：48→99MB 是一次性预热
（导入/缓冲），之后完全平台。后续长场次（>200 回合）用同一命令复查。

**回滚点**：`git checkout -- app/http/voice.py tools/soak.py`。

---

## 迭代 13 · 记录流静默失败：写不进去就丢整场，且没人知道

**日期**：2026-12-06  
**发现**：`show/recorder.py` 的 `emit` 写失败时只把 `broken=True` 然后**永久闭嘴**：
不抛异常（对直播是对的），但没有日志、没有恢复、`/__health` 也看不到。磁盘满
或权限抖动一次，这一场的 `audio.jsonl` / `research.jsonl` 就静默丢到结束。

**改动**（行为可回滚）：

- 写失败：置 `broken`，**30s 后重试**（`BROKEN_RETRY_S`），每段故障只告警一次；
- 写成功：自动恢复，记一条「记录流已恢复」；
- 新增 `recorder.status()`，`/__health` 输出 `recorders`（哪条流断了、写了多少行）；
- 新增 `tests/test_recorder.py`（8 项），进 CI 与 fast 门。

**验证**：`test_recorder` 8/8；fast **9/9**；manifest 通过（CI 覆盖 42 / 测试 47）。

**牺牲**：坏路径会每 30s 试一次 open（开销可忽略）；日志多一行恢复记录。

**回滚点**：`git checkout -- show/recorder.py app/http/voice.py
.github/workflows/ci.yml tools/opt_loop.py` 并删除 `tests/test_recorder.py`。

---

## 迭代 14 · 委托链路：65s 里本地占多少（测量轮）

**日期**：2026-12-06  
**证据**：日志里同一条委托的收尾时间戳完全重合：

```
23:10:59.145 DSH[delegate] 查询深圳当前天气… · 79.9s · 108字
23:10:59.145 导演查得 · 库 1 条 · 108 字
```

`DSH[...] ... 79.9s` 已经包含进程启动、prompt 拼接、JSON 解析，和上层「导演
查得」在同一毫秒收尾——**本地开销 < 1ms 量级，占 65s 中位延迟不到 0.1%**。

**结论**：委托延迟 100% 在 DSH 的 LLM+联网侧，本地无可优化项。唯一的本地
杠杆是「知识库命中就直接答、不再委托」，但那等于用旧事实回答，是产品口径
（数据可能过期），需要人拍板，不进 loop。记录为测量停止项。

**清理项**：无。

---

## 迭代 15 · 长场次：200 回合稳定性与内存

**日期**：2026-12-06  
**假设**：40 回合的平台期不是偶然；200 回合（约 3 小时的回合量）仍应 100%
成功、内存不涨、延迟不漂。

**结果**（mock 引擎，独立沙盒）：

| 指标 | 40 回合 | 200 回合 |
| --- | --- | --- |
| 成功率 | 40/40 | **200/200** |
| 延迟 p50 / p90 | 352 / 358ms | **353 / 356ms** |
| 内存峰值 | 99MB | **99MB（起 48MB，第 6 回合后平台）** |
| 错误 | 0 | 0 |

**结论**：接受，无代码改动。长场次的回合生命周期、JSONL 追加、委托/时钟
路径都没有可见泄漏；延迟不随回合数漂移。后续如果加了每回合累积的结构
（缓存、任务集合），用同一条命令复测 200 回合。

**清理项**：无。

---

## 迭代 16 · 手动门禁可执行化：浏览器层三条不再靠记性

**日期**：2026-12-06  
**背景**：`test_ui` / `test_console` / `test_browser_audio` 因为要真浏览器，
一直豁免在 CI 之外；方法论要求「直播前跑一遍」，但没人真的去记。

**改动**：新增 `tools/manual_gates.sh`：起沙盒服务（默认 8786）+ 临时状态/场次，
依次跑三条测试；**不碰 8765 正在播的那一场**（舞台页会抢 leader）。退出码
非 0 即有失败，可直接挂在开播前检查里。

**结果**（沙盒，本次实跑）：

| 测试 | 结果 |
| --- | --- |
| `test_ui`（舞台页渲染/波形/环境声） | **18/18** |
| `test_console`（控制台按钮与接口） | **73/73** |
| `test_browser_audio`（Chrome 假麦克风上行） | **6/6** |

**结论**：接受。方法论 §2.2 已改为引用这个脚本，而不是「记得跑」。

**回滚点**：删除 `tools/manual_gates.sh`，还原 `docs/loop-methodology.md`。

**清理项**：无。

---

## 迭代 17 · 静默失败清理：开轮失败、状态落盘失败必须留痕

**日期**：2026-12-06  
**盘点**：全仓 138 处 `except ...: pass`（rtc 32、stage 13、core 9、ws 8…）。
逐处看后分两类：**有意的最佳努力**（cancel/play_end/mic 留证/波形统计）和
**吞掉后用户可见**的失败。后者改了三处：

| 位置 | 原来 | 现在 |
| --- | --- | --- |
| `rtc.py` 语音说完 `eng.trigger()` | 失败静默，且 `answering` 仍为 True → 麦克风永久卡住 | 告警 + `answering=False`，下一句还能重试 |
| `rtc.py` 文本转写 `eng.trigger()` | 同上 | 告警（不重置，文本路径有既定状态机） |
| `stage.py` 版面/页面状态落盘（5 处） | 页面显示已保存，重启后丢了 | 30s 节流告警：「重启后会丢」 |

**刻意不改**：`cancel` / `play_end` / `_mic_dump` / `down_peaks` / 单客户端
广播失败——它们失败时要么有上层重连兜底，要么只是少一条观测，加日志只会刷屏。

**验证**：audit 16/16、fast 9/9、full 16/16。

**回滚点**：`git checkout -- app/turn/rtc.py app/http/stage.py`。

---

## 迭代 18 · 同问复用：一场里 3 次逐字重复，白花 247 秒

**日期**：2026-12-06  
**证据**：0001 场 14 次委托中有 3 次与之前**逐字相同**，仍然重新联网：

| 重复任务 | 首次耗时 | 重复耗时 |
| --- | --- | --- |
| 李飞飞人形机器人采访 | 92s | **147s** |
| 国产 GPU 上市公司 | 45s | **25s** |
| 壁仞科技港股 | 90s | **55s** |

知识库只在 prompt 里当上下文、并在导演失败时兜底，**不阻止重复委托**。

**改动**：

- `knowledge.recent(task, within, min_score)`：窗口内（默认 **600s**）、词覆盖
  ≥0.9、至少 2 个词重合才算同问；
- `handle_delegate` 先查同问，命中直接返回，来源标 `cache`，日志写「同问复用」；
- `LIVE_RESEARCH_REUSE_S=0` 可整体关闭。

**预期**：重复问从 45–147s 降到 <50ms。

**牺牲**：窗口内会复用几分钟前的时效数据（天气/股价）；窗口外仍重新查。
如果现场要「再查一次最新的」，把窗口调小或关掉即可。

**验证**：`test_knowledge` **36/36**（新增同问可复用/不同问题不复用/窗口外不复用）；
fast **10/10**；full **18/18**。

**回滚点**：`git checkout -- show/knowledge.py app/turn/rtc.py app/config.py
tests/test_knowledge.py tools/opt_loop.py`。

---

## 迭代 19 · 混沌压测：引擎整个重启，回合还能不能自己爬回来

**日期**：2026-12-06  
**假设**：supervisor 对「连接断开」有退避重连，但对「引擎进程直接重启」也要
能在一个回合内恢复，不能把用户卡在静音里。

**改动**：`tools/soak.py` 新增 `--chaos N`：每 N 回合杀掉 mock 引擎并原地重启
（模拟云端网关重启），统计重启后丢几个回合。

**结果**（24 回合，每 8 回合重启一次）：

| 指标 | 值 |
| --- | --- |
| 成功率 | **24/24** |
| 重启后丢失回合 | **0**（第一回合就恢复） |
| 延迟 | p50 353ms / p90 357ms |
| 内存 | 99MB 平台 |

**顺带修的自测 bug**：恢复计数初值是 0，会把「混沌前的正常回合」误算成一次
恢复；改成 -1 后计数才准。这类计数错误会让压测报告说谎，必须修。

**结论**：接受。引擎重启类故障可在 1 回合内自愈；以后改 supervisor/退避，
用 `python3 tools/soak.py 24 --chaos 8` 做回归。

**回滚点**：`git checkout -- tools/soak.py`。

---

## 迭代 20 · 同问复用的端到端回归

**日期**：2026-12-06  
**背景**：迭代 18 的同问复用只有单测（`knowledge.recent`）和日志推断，
没有验证「两轮真实委托」里第二轮确实不再走 DSH。

**做法**：新增 `tests/test_reuse_e2e.py`：mock 引擎每轮发**同一条** assist
请求，客户端连跑两轮；断言第二轮日志出现「同问复用」，且两轮都正常收尾。

**结果**：**4/4 通过**（两个回合完成、第一轮走委托、第二轮命中复用）。
已进 CI 与 full 门禁（现 **19 条**，≈2min）。

**结论**：接受。同问复用从单测走到端到端，行为可回归。

**回滚点**：删除 `tests/test_reuse_e2e.py`，还原 CI 与 `tools/opt_loop.py`。

---

## 迭代 21 · 前端长场次：40 回合后页面有没有越跑越重

**日期**：2026-12-06  
**假设**：舞台页在长场次里会累积转录/DOM，导致越跑越卡（这类问题后端压测
看不出来）。

**做法**：`tools/ui_longrun.py`——沙盒起 mock+server，驱动连接先接管 leader，
headless Chrome 以跟随者身份开舞台页，连跑 40 回合；每 5/10/21/40 回合用 CDP
采 DOM 节点数和 `Performance.getMetrics` 的 JS 堆。

| 回合 | DOM 节点 | JS 堆 |
| --- | --- | --- |
| 5 | 327 | 1845 KB |
| 10 | 327 | 1866 KB |
| 21 | 327 | 1784 KB |
| 40 | 327 | 2004 KB |

节点 **+0**；堆 **+159 KB**（1.8MB → 2.0MB，含事件字符串），页面累计收到文本
16 字（证明事件确实到了页面，不是空跑）。

**结论**：接受，不改代码。转录数组在页面侧有 40 条上限，DOM 不随回合增长；
40 回合内没有可见的前端泄漏。真机浏览器（非 headless）的波形/摄像头帧
另算，不在本测范围。

**回滚点**：删除 `tools/ui_longrun.py`。

---

## 覆盖矩阵（本轮 goal 收口）

| 领域 | 迭代 | 结论 |
| --- | --- | --- |
| 告警/诊断 | 9 | 804 条假告警 → 只在连续 10s 全零时报 |
| 可靠性 | 10, 19 | 卡住 13.6s→6s；引擎重启 0 丢回合 |
| 音频质量 | 11 | TTS 实测：门控只切词间静音，不改阈值 |
| 资源/长场次 | 12, 15, 21 | 200 回合 200/200、内存平台；前端 40 回合 DOM 不涨 |
| 静默失败 | 13, 17 | 记录流自愈；开轮/落盘失败留痕 |
| 委托链路 | 14, 18, 20 | 本地 <1ms；同问复用省 247s/场，已有 e2e |

---

## 迭代 22 · Phase 0 结构护栏 + 死文件清理 + 文档合并

**日期**：2026-12-06  
**背景**：`rtc.py` 1944 行、`rtc_loop` 单函数 1337 行；靠自觉守不住「干净」，
先把边界变成机器可检查的，再谈拆。

### 22.1 结构护栏（`tools/lint_gate.py`）

| 规则 | 处置 |
| --- | --- |
| 文件行数 | >900 行新文件失败；老文件按基线冻结（只许减不许增）；>600 告警 |
| 函数长度 | >120 行失败；23 个超长函数按「文件::函数」冻结 |
| `except: pass` | 按文件冻结 134 处，新增一处就失败 |
| 导入方向 | app 不依赖 tools/tests；show 不反向依赖 app.turn；agentic_rtc 不依赖 app/show（5 处既有违规冻结，Phase 2 修） |

自我验证：临时加一处 `except: pass`、临时建一个 902 行文件，门禁都按预期失败；
恢复后通过。已进 CI 与 fast 门（fast **11 条**、full **20 条**）。

### 22.2 死文件清理

- `vision.py` + `tests/test_vision.py`：摄像头链路 `c2c3571` 已拆，模块只剩自己的
  测试在引用，生产零调用；`opencv-python` 一并从 requirements 移除。
- 顺带修正三处过期描述：`architecture.md` 目录树、`audio-pipeline.md` 的
  「Live 是半双工」、`session.py` 的「麦克风不听」——v5 已是全双工。

### 22.3 文档合并（两篇 → 两节）

| 原文件 | 去处 |
| --- | --- |
| `audio-timestamps.md` | `rtc-protocol.md` §9（全局时间 features=clock,hold） |
| `sessions-and-state.md` | `architecture.md` §5（会话 lane 与状态机，含 5.1–5.6） |

合并时丢掉过期的「半双工门控」整节，其余内容保留；文档相对链接全量检查，无坏链。

**验证**：audit 16/16、fast **11/11**、full **20/20**、manifest 通过（CI 覆盖 42 / 测试 47）。

**回滚点**：`git checkout -- tools/opt_loop.py .github/workflows/ci.yml
docs/loop-methodology.md docs/architecture.md docs/rtc-protocol.md docs/audio-pipeline.md
app/turn/session.py requirements.txt`；`git checkout HEAD~1 -- vision.py
tests/test_vision.py docs/audio-timestamps.md docs/sessions-and-state.md`。

---

## 迭代 23 · Phase 1 第一块：音频泵从 rtc_loop 里搬出来

**日期**：2026-12-06  
**目标**：`rtc_loop` 1337 行，先搬最独立的一块——音频泵（VAD 段、预卷、
`audio.meta`、`finish_audio`）。纯移动，不改行为。

**改动**：

- 新增 `app/turn/pump.py`：`AudioPump`，依赖通过构造参数传入
  （队列/VAD/引擎/会话 + `note_speech`、`get_answering`、`set_finish_sent`），
  泵只读 `answering`、只写 `finish_sent`，状态机仍留在 `rtc_loop`；
- `rtc.py` 删掉内联 `_close_seg` + `pump()`（约 140 行），改为创建
  `AudioPump(...).run()`；
- `_next_seg`/`_SEG_SEQ` 一并搬进 `pump.py`（段号语义不变：进程内单调）；
- 目录树文档补 `pump.py`。

**结构护栏顺带修的一处**：`except: pass` 原来按文件计数，搬代码时 rtc 减少、
pump 新增会被误判成「新增静默失败」。改成：**总量不许涨** + 老文件按文件冻结，
搬家和真新增就分得开了。

**验证**（行为等价）：

- 音频 E2E **10/10**（含 frame_loss/dup、muted、none、stall）
- fast **11/11**、full **20/20**
- `rtc.py` 1944 → **1804** 行；`pump.py` 180 行；`rtc_loop` 单函数减少约 140 行

**回滚点**：`git revert` 本次提交即可（pump.py 与 rtc.py 一起回退）。

---

## 迭代 24 · Phase 1 第二块：看门狗判定抽成纯函数

**日期**：2026-12-06  
**目标**：看门狗的三条计时规则（assist 等待、没出声按 delta 起算、出声后按
音频/用户说话起算）是整段 rtc_loop 里最容易改错的地方；把它变成可单测的纯函数。

**改动**：

- 新增 `app/turn/watchdog.py`：`TICK_S` + `stall_reason(...) -> str | None`；
- `rtc_loop` 只保留轮询、快照与收尾动作（cancel/end_turn/emit 仍在这里，因为
  它要改 `answering/_turn_*`）；
- 新增 `tests/test_watchdog.py` 10 条：正常出声、停 10s、用户插话豁免、说完后
  仍停、等委托/等引擎写结果、长句 delta、边界 6s、`last_audio=0` 回退。

**结果**：

- `rtc.py` 1804 → 1798 行（**行数收益很小**，这一块的价值是「规则可测」，
  不是「函数变短」）；
- 判定从 3 层嵌套分支变成 10 条单测；以后调 `TURN_STALL` 或加 hold 语义，
  改的是纯函数，跑的是单测；
- 音频 E2E **10/10**、fast **12/12**、full **21/21**。

**判断**：下一块要选**体量大**的（委托子系统约 200 行），否则行数收益抵不过
间接层带来的阅读成本。看门狗这类小逻辑只做「可测化」，不再拆。

**回滚点**：`git revert` 本次提交。

---

## 迭代 25 · Phase 1 收口判断：委托子系统不再硬拆

**日期**：2026-12-06  
**背景**：按计划评估「把委托子系统搬出 rtc_loop」。先量再定，不凭手感。

**数据**（当前代码）：

| 项 | 值 |
| --- | --- |
| 委托相关代码 | `rtc_loop` 内 541–834 行，约 **294 行** |
| 调用点 | 15 处（看门狗、打断、本轮结束、会话退出、assist.request/fetch/canceled 分发） |
| 共享的回合变量 | `answering`、`_turn_t0`、`_turn_first_audio`、`_turn_id`、`_awaiting_engine` 共 5 个 |
| 模块级状态 | `_PULL_TASKS`、`_PULL_ACTIVE` |
| 需要的回调 | 回合快照、重置回合时钟、刷提示、委托执行器、preview 等 ≥5 个 |

**判断：不拆。** 理由不是「难」，是**拆了不减复杂度**：

- 294 行搬进 `assist.py` 会变成一个 ~300 行、带 5 个回调的类——总行数不变，
  耦合从「闭包共享变量」变成「构造参数 + 回调」，阅读成本反而上升；
- 委托与回合状态（answering/turn_id/时钟重置）是**真耦合**，不是偶然耦合；
- 泵能拆是因为它只依赖 3 个回调、且边界是数据流；看门狗能拆是因为判定是纯函数。
  委托两者都不满足。

**真正的前置**：先把回合状态收成一个 `TurnState` 对象（`answering/_turn_*`
一处读写），委托与看门狗都持引用，那时再拆才是减复杂度。这属于 Phase 2
（单一真源）的设计变更，需要评审，不在 Phase 1 里顺手做。

**Phase 1 结论**：停在「泵 + 看门狗」两块。`rtc.py` 1944 → 1798 行，
`rtc_loop` 减约 160 行；新增两个模块、两个测试文件；行为由 10 个音频场景、
委托三条测试与 chaos soak 兜底。

**事件分发同样不拆**：`if name == EV_*` 的长链直接改 `answering`、`_ans`、
`_turn_*`、`sess`、`ACT` 等十几处状态，拆成 handler 表要先有 `TurnState`
承接这些写操作；否则只是把 if 链搬进另一个文件。

**下一步（待评审）**：`TurnState` + 合并 `stage.STATE` 与 `app.state`，
再评估委托与事件分发拆分。

---

## 迭代 26 · Phase 2 前置：回合状态收成一个 TurnState

**日期**：2026-12-06  
**目标**：`answering` / `_turn_id` / `_turn_t0` / `_turn_first_audio` /
`_turn_last_delta` / `_turn_seq` / `_awaiting_engine` 七个字段散在 `rtc_loop` 里，
靠 11 处 `nonlocal` 传递——这是委托和事件分发拆不动的真正原因。

**改动**：

- 新增 `app/turn/turnstate.py`：`TurnState`，带 `begin/reset/rearm` 三个语义化动作；
- `rtc_loop` 的 117 处字段引用迁到 `turn.*`；`nonlocal` 从 11 处降到 4 处；
- 聆听 lane（`translate_loop`）有自己独立的回合状态，与主对话互不影响；
- 新增 `tests/test_turnstate.py`（14 条：开轮/收轮/重新计时的不变量），进 CI 与 fast 门。

**过程中抓到的一个真 bug**：全局替换把 `translate_loop` 里**同名但独立**的
`answering` 也换成了 `turn.answering`，而那个函数里没有 `turn` → 聆听会话起不来。
`test_lanes` 当场报 2 条失败（`/__health.lanes` 为空）。这正好说明：这类字段
搬迁不能靠肉眼，必须靠回归套件；也给聆听 lane 建了自己的 `TurnState`。

**结果**：

| 指标 | 之前 | 现在 |
| --- | --- | --- |
| `rtc.py` | 1798 行 | **1784 行** |
| `nonlocal` 声明 | 11 | **4** |
| 回合相关回归套件 | — | 12 套全过（text_barge/none/lanes/idle/delta/assist/delegation/detach/busy/replaced/conversation/multi_client） |
| 门禁 | fast 12 / full 21 | fast **13** / full **22** |

**判断**：状态统一完成。委托拆分现在**技术上解除了阻塞**（可以直接拿 `turn`），
但仍然是「300 行搬到另一个文件」的横向移动；没有产品驱动时不做，避免为整洁而
冒行为风险。

**回滚点**：`git revert` 本次提交。

---

## 迭代 27 · 部署 v0.34.23 与验证

**日期**：2026-12-06  
**方式**：`cocast --stop` → `cocast --start`（不清历史，未用 `reset.sh`；
部署前确认 8765 无 client、无 stream，处于空闲）。

**部署前**：8765 跑的是 **0.34.22**，`/__health` 里没有 `mem_mb`、`recorders`
——旧代码。

**部署后**：

- `/__health` version **0.34.23**，`mem_mb=72.2`，`recorders={"stage":{"broken":false,"rows":0}}`
  ——新代码的两个观测点都在；
- 8 个入口全部 200：`/`、`/console`、`/observe`、`/__state`、`/__session`、
  `/__prep`、`/__work`、`/__health`；
- 启动后日志无 `Traceback/ERROR/失败`（历史日志里的引擎握手超时在重启前，已确认行号分界）；
- 场次状态保留：phase=live、sessions/0002 未被清。

**验证（沙盒，同一份代码）**：

- full 门禁 **22/22**（含 10 个音频场景、cassette、assist pull、reuse e2e）
- 手动门禁：舞台页 **18/18**、控制台 **73/73**、Chrome 假麦克风上行 **6/6**

**回滚**：`git revert 29c83fb` 后 `cocast --stop/--start` 回到 0.34.22 行为。

---

## 迭代 28 · 实体跑测：真实引擎冒烟与插话

**日期**：2026-12-06  
**方式**：真实 `/rtc`（llmworld.net）+ 部署实例 8765，系统 TTS 提问，不依赖外放。

### 结果

| 场景 | 结果 |
| --- | --- |
| 真实引擎 E2E（沙盒） | 6 次跑测：**4 通过、2 次卡在 WSS 握手 45s+**；重跑即过 |
| 部署实例冒烟（8765） | 常开流 0.6s 就绪；ASR 正确（「你好，半拍，请用一句话介绍你自己。」）；回答「我是半拍，慢半拍那个半拍。」；下行 256KB；记录 `ai.said ttfb=773ms` |
| 真实插话（barge-in） | 数数中途插话，`interrupted` 1 次、`ai_done` 2 次；第二答「好，那我不数了。晚安。」；下行 332KB |

### 发现的问题

**握手偶发卡死且无日志**：两次 45s 内没有任何建流/重连日志，`/__health` 的 lane
只有 conversation_id、ready=false。看门狗 `LIVE_RTC_SETUP_DEADLINE=90s` 比
E2E 的等待（45s）还长，所以外部只能看到「没声」，日志里查不到卡在哪。

### 处置（只加观测，不改行为）

- `_rtc_supervisor` 每次建流打一行「建流：第 N 次尝试」；
- 建流超过 **15s** 仍未就绪，打一条告警「可能卡在 WSS 握手」；
- 版本 **0.34.24**。

这样下次再卡住，日志能直接区分「没开始建流」「握手卡住」「服务端没 ready」。

**未做**：没有下调 90s 看门狗，也没有改 connect 超时——先让数据说话，看
15s 告警和 90s 收尾在真实故障里各自表现如何。

---

## 迭代 29 · 握手卡死根因：TLS 抖动 × 20s 超时

**日期**：2026-12-06  
**方法**：不猜，分层量。

### 证据

1. **裸 TLS**：对 `llmworld.net:443` 连 20 次，**1 次握手超时**（卡到 8s 上限），
   成功的 19 次耗时 **0.14–0.26s**。
2. **WS 握手环**：用真实凭据连续 `open_stream` 10 次，**第 1、第 10 次失败**，
   报错固定为 `timed out during opening handshake`，耗时**正好 20s**
   （= 适配器的 `open_timeout`）。
3. 失败时任务栈停在 `ws_connect`，不是 `session.created` / `session.ready`。

### 根因

不是我们的状态机，也不是服务端协议：**到 llmworld.net 的 TLS/WSS 握手偶发挂住
（约 5–20%/次）**，属于网络边缘的瞬时故障。真正的问题是**每次抖动要付 20 秒**：

- `XknotRTC.open()` 用 `timeout=20s` 做握手超时；
- supervisor 失败后 0.6s 重连；若再撞一次，就是 **~40s 死声**；
- E2E 只等 45s，所以表现为「偶发失败、重跑即过」。

### 修复

- 握手超时从 20s 拆出来：**`open_timeout=6s`**（`RTC_OPEN_TIMEOUT` 可覆盖），
  `recv` 超时仍是 20s —— 正常握手 0.15–1s，6s 有 20 倍余量；
- 失败后 supervisor 仍按 0.6s 快重连：最坏恢复从 ~40s 降到 **~6.6s**；
- 新增契约断言：`open_timeout ≤ 6s`（`test_engine` 静态部分）。

### 验证

- 本地「只接受连接、不回 101」的对端：**6.0s** 准时失败（不再是 20s）；
- 修复后连跑 10 次真实握手：**10/10，每次 1.0s**；
- 部署 v0.34.25 冒烟：常开流 **0.6s**、ASR 正确、回答正确、下行 231KB；
- fast 13/13、full 22/22、audit 16/16。

### 为什么不是「服务端挂了」

同一时间 `rtc_probe` 能正常完成握手与一轮问答；失败只在**首次**握手偶发，
重连即恢复——典型的链路/边缘抖动，而不是服务端状态问题。

---

## 迭代 30 · 复核结论 + 超时优化到 3s

**日期**：2026-12-06  
**复核**（上次说「5–20%」太宽，重新量）：

| 测量 | 结果 |
| --- | --- |
| llmworld TLS 160 次（80@6s + 80@3s） | **6 次挂住（3.8%）**，全部在 TLS 阶段；TCP 0 失败 |
| TLS 成功耗时 | p50 **100ms** / max **285ms** |
| 对照 github.com 40 次 | 1 次挂住（2.5%） |

**修正后的结论**：不是 llmworld 特有——**本机到外网的 TLS 握手偶发挂住
（约 1%–6%/次，随时段波动）**，github 同样中招；TCP 正常，挂住时不会自愈，
只能靠超时重连。之前「5–20%」的说法偏宽，按 160 次样本收回。

**优化**：握手超时 6s → **3s**（正常握手的 10 倍余量）。失败仍按 0.6s 快重连：

- 单次抖动恢复：**~3.6s**（原 ~6.6s）；
- 连续两次抖动：~7s，概率约 0.1%–0.4%。

**验证**：静默对端准时 **3.0s** 失败；真实握手 10/10（各 1.0s）；
部署 v0.34.26 冒烟常开流 **0.5s** 就绪、ASR/回答/下行正常。

**未采用的方案**：

- 并行开两条握手：websockets 15 不支持传入已建好的 socket，得自写 WS 客户端，
  风险大于收益；
- 准备阶段预热会话：与「准备不开流、不占 token」的现有约束冲突；
- 页面「接通中」提示：需要前端构建，先记为候选。

---

## 迭代 31 · 开播预连：把手握藏进过渡页

**日期**：2026-12-06  
**发现**：从准备到直播本来就有一张过渡页（`POST /__phase live`）：三步
「确认身份 → 生成简报 → 连接引擎」，其中第 2 步要跑简报（通常 8s+），
但「连接引擎」原来只是 `set_phase` 之后的一个 2.4s 睡眠——真正的手握
发生在切 live 之后，抖动 3s 就直接变成「开播没声」。

**改动**：

- `app/turn/engine.py` 新增 `prewarm_show_stream()`：复用场次会话，拿
  `build_prompt`（此时简报已写好）握手；失败只告警、不抛；
- 过渡页第 3 步改到 `set_phase` **之前**：先预连，再切 live；只有页面上有
  leader 时才预连（纯 CLI 切阶段不占 token）；
- 预连成功 → 遮罩再留 0.25s；失败 → 沿用旧的 2.4s 兜底，rtc_loop 自己重试。

**验证**：

| 场景 | 结果 |
| --- | --- |
| 沙盒（mock，leader 先在） | POST 1.53s；`开播前预连` + `复用现有流` 都出现 |
| 部署实例（真实引擎） | 预连 **0.6s** 完成；POST 共 2.13s；返回后 **0.21s** stream=true；日志确认「复用现有流，不重发配置」 |
| 回退路径 | 预连失败仍按 2.4s + rtc_loop 重试，行为不变 |

**效果**：正常 0.5s、抖动 3s 的握手都发生在过渡页里，切 live 时流已经在；
「开播第一句要等 3 秒」的窗口消失。门的语义没变——准备阶段依然不开流，
只有点了开播、走了过渡页、且页面在场时才预连。

**代价**：过渡页期间会话提前存在约 0.6–3s（仍在当前 token 的单会话约束内）。

**门禁**：fast 13/13、full 22/22、audit 16/16；v0.34.27 已部署，测试场次已清。

---

## 迭代 32 · 去「华而不实」：过渡页等待、孤儿工具、观测台入口

**日期**：2026-12-06  
**判断**：真正华而不实的是「没有接线 / 没有入口 / 纯等动画」，不是功能本身。

### 改了什么

1. **过渡页纯等待**：`0.55s` 身份校验动画 → `0.15s`；两处 `0.7s`
   「没内容/提炼失败」的停顿删掉，提示文案并入第 3 步一起显示。
   开播 POST 从 **1.53s → 0.43s**（沙盒实测），页面照样看得见每一步。
2. **删 `monitor.py`**：130 行、每 5 秒写 monitor.md 的后台脚本；全仓零调用，
   功能被 `/observe` + `/__health` + `bench_turns` 覆盖。目录树同步删掉。
3. **`show/transcript.py` 从孤儿变成入口**：保留（下播切片原料有实际价值），
   新增 `live.py transcript [--id N]`，原来只有 `python3 -m show.transcript`，
   没人知道。
4. **`/observe` 加入口**：控制台标题旁「观测台 ↗」，不再只能靠记 URL。

### 查过但决定保留的

- `/__mic`：产品开麦走 WS，但它是给舞台页的远程控制 API（broadcast `mic`），
  测试在用，删了要改测试且失去外部控制能力；
- `/__health` 的 `prompt_head`：控制台的 RTC 配置面板正在用它做 prompt 预览，
  不是死字段；
- `live.py prune/retitle/category`：维护命令，不是装饰。

### 验证

- 开播流：沙盒预连 + 复用正常，POST 0.43s；真实部署冒烟此前 0.5s 就绪；
- 控制台截图确认「观测台 ↗」入口渲染正常；
- fast 13/13、full 22/22、audit 16/16、手动门禁 18/18 + 73/73 + 6/6；
- 部署 **v0.34.28**，phase=prep。

---

## 迭代 33 · 感知延迟优化：转写定稿就进入「在想」

**日期**：2026-12-06  
**先量后改**（真实引擎、单轮、非委托）：

| 节点 | 相对「说完」 |
| --- | --- |
| ASR 定稿 | **+0ms** |
| 服务端开轮（turn） | **+2100ms** |
| 首字 | +2140ms |
| 首段音频 | +3200ms |

结论：本地链路已经没什么可省的（定稿几乎即时），2.1s 是云端决策；但这段
时间里页面一直显示「聆听」，用户说完话后**两秒没有任何反馈**。

**改动**（纯感知层，不动协议）：

- `useVoice.onAsr`：转写一被定稿（非语气词、未静音）就把头像切到 `think`；
- 服务端判 none 时由既有的 `onDecide` / `onPhase(listening)` 收回聆听态；
- 静音/语气词不触发，避免误报。

**验证**（部署实例 + 真引擎 + CDP 观测页面）：

- 页面 `data-state`：语音结束 **+45ms** 变 `think`（改造前要等开轮 +2100ms）；
- turn 仍在 +2100ms，`speak` 随后出现；字幕正确；
- fast 13/13、full 22/22、手动门禁 18/18 + 73/73 + 6/6。

**边界**：真实 TTFB 不变（云端决策 + TTS 主导）；这次优化的是「说完到看见
她在想」的时间，从 ~2.1s 降到 ~0.05s。真正压 TTFB 需要流式引擎或改协议。

**回滚**：`git revert` 本次提交（前端一处 + 版本号）。

---

## 迭代 34 · 「Hold 住」根因：麦克风几乎无声 + 日志标签误导

**日期**：2026-12-06  
**现场**：16:39 那一轮本身是正常的（ASR「你好」→ TTS「你好，王哥」→ 49s
时 ai_done），之后 3 分钟没有新语音段。检查运行中的进程：

- `/__mic.wav` 最近 10 秒：**峰值 351（约 -39 dBFS），RMS -56 dBFS**；
- 5 秒窗口里 96% 的帧被静音门填零；
- 页面仍在发帧（`mic_frames` 每秒 +50），但本地 VAD 收不到语音段 → 不触发。

**结论**：不是状态机卡死，是**输入太轻**——低于 `-42 dBFS` 的帧被门控填零，
所以「说话没反应」。用合成语音连跑 3 轮真实引擎：3/3 都有 ASR、ai_done、
上行推送，后端多轮正常。

**修复**：

1. **台上可见**：`low_level` / `low_level_ok` 时广播 `directive{name:mic}`，
   页面顶部出现「麦克风声音很低」/「麦克风已恢复」。沙盒验证两条都到达页面。
2. **日志标签纠错**：`play start` / `play end` 原来写反了（start 打印
   「她正在说话」、end 打印「她没说话」），改成「开始出声 / 结束出声」，
   避免再把「正常收尾」误读成「她没说话」。

**关于版本**：launcher 不编译任何东西——它只是起 `server.py` + 打开 Chrome。
页面在 WS 重连时**不会重新加载 JS**，所以如果窗口是构建前打开的，会一直跑旧
前端；前端改过之后需要 ⌘R。核对版本看控制台页脚或 `/__health.version`。

**门禁**：fast 13/13、full 22/22；部署 v0.34.30，测试场次已清。

---

## 迭代 35 · 场次历史：后端缓存 + 前端重排

**日期**：2026-12-06  
**问题清单**（看代码后确认的）：

1. 模板里 5 个元素塞进 3 列 grid，信息挤在一起；
2. 对当前场始终写「进行中」，但阶段可能是准备/结束，语义错；
3. 标题栏的「N 场」只是**已加载条数**（最多 30），不是总场次；
4. `/__sessions` 每 10 秒轮询一次，每次都把每场 `audio.jsonl` 整文件解析一遍
   来数 `ai.said`——长场次越跑越贵；
5. 请求失败被 `catch {}` 静默吞掉，列表会停留在旧数据。

**改动**：

- 后端 `recorder.list_sessions`：轮次统计改为按 `(mtime, size)` 缓存，只在整个
  文件变化时重读一次；`/__sessions` 增加 `total`（真实场次数）。
- 前端重排为卡片：标题行（第 N 场 · 标题 · 当前场 · 重开）+ 元信息行
  （开始时间 · 轮次 · 缺 N 项）+ 点击展开总结；
- 状态文案改「当前场」；缺项用「缺 N 项」+ hover 看明细；
- 空状态与读取失败分开显示；失败时保留旧列表，不再清空；
- 重开按钮防误触态显示「再按确认」；
- 总数显示「最近 30 / 共 N 场」。

**验证**：

- 用 3 个种子场次截图：1440 宽 3 列、700 宽单列，卡片无溢出；
- `test_console` 73/73；fast 13/13、full 22/22、audit 16/16；
- 部署 v0.34.31，phase=prep。

**回滚**：`git revert` 本次提交（前端一处 + 两个后端函数）。

---

## 迭代 36 · 场次历史：删掉一场（要点两次）

**日期**：2026-12-07  
**需求**：导演台「场次历史」里能删旧场次。删目录不可恢复，所以入口要防误触。

**改动**：

- `show.recorder.delete_session(sid)`：只认编号目录（挡住 `../` 与 `.current.json`）；
  当前场抛 `ValueError`（指针还指着它）；删完顺手清 `_TURNS_CACHE`，避免轮询
  继续拿已删场次的旧轮次；删除和记录写入共用 `_lock`，不会删到写了一半的文件。
- 新端点 `POST /__sessions/delete {sid}`：409 = 当前场不许删，404 = 没有这一场，
  500 = 删不动（权限/占用），页面直接显示原因；`server.py` 自检清单同步。
- 导演台卡片：「重开」旁加「删除」；第一下变「再按确认」（5 秒不用就复位，
  和重开同一套防误触），第二下才发请求；当前场按钮置灰并写明原因。
- 删成功即重拉历史列表，并清掉这张卡片已展开的总结。
- 测试：`test_recorder` 覆盖当前场 / 路径穿越 / 不存在 / 正常删除；
  `test_console` 加按钮存在与接口联调（当前场 409、替身目录能删干净、404）。

**验证**：

- 沙盒（8841）：当前场 409；删 0001 后 `/__sessions` 的 total 与磁盘目录同步；
  `../x` 404；重连后当前场 0002 仍在。
- `test_recorder` 13/13；`test_console` 76/76（沙盒 8843）；
- 前端 `npm run build` + `test:client` 13/13；lint 基线随功能更新
  （stage.py 1257→1277、server.py 211→214、recorder.py 457→479）。
- fast 13/13；full 的 22 条门禁逐条跑过（audio_l1 / cassette / multi_client /
  clock_protocol / audio_clock / assist_pull / reconnect / identity / reuse_e2e
  全过）。整包 `gates --tier full` 当次卡住未出结果，改成逐条核验。

**限制**：改完时 8765 正在直播（phase=live），**没有重启**。新端点要等收播后
重启 `server.py` 才生效；前端 dist 已重建，旧进程下点「删除」会提示「没删掉」。


---

## 迭代 37 · 全链路切 Opus：上行 256→14 kbps、下行 384→50 kbps

**日期**：2026-12-07
**需求**：Live 平台切换到 Opus 上行 + 下行。服务端 0.7.0（当天 17:48 发布）已就绪：
上行 `?codec=opus`、下行 `?output_codec=opus`，两个方向独立协商、默认都是 pcm。

**假设**：上行 16 kHz、下行 48 kHz、20 ms 一包，libopus 默认参数（VOIP）就够用；
带宽各降一个量级，ASR 转写和播放不退化，编解码 CPU 可忽略。

**改动**：

- 新增 `agentic_rtc/opus.py`（ctypes 调系统 libopus）、`agentic_rtc/uplink.py`
  （上行协商/编码）、`agentic_rtc/downlink.py`（下行协商/解码）。适配器
  `push_audio` 走 uplink；收到的每个二进制帧走 downlink 解包，
  `AudioChunk.sr` = 48000（opus）或 24000（pcm）。
- 协商全部以 `session.created` 回显为准：老网关（0.6.0 及以前没有 `codec` /
  `output_codec` 字段）对应方向整条会话退回 PCM，不会半路换编码。三种降级：
  本机没 libopus（连接前就退）、网关不回显、服务端 `finish(service_error)` 说
  装不上 libopus（两个方向共用同一个库，一次报错两边一起退，用 PCM 重连一次，
  不空转）。下行单包解不开只丢那一包并计数，不终止本轮。
- `VOICE_CODEC` / `VOICE_OUTPUT_CODEC`（都默认 `opus`，设 `pcm` 可单独回滚）；
  URL 里显式写的 `codec=` / `output_codec=` 优先于环境变量。
- 替身网关支持 Opus 上下行与回显；`/__uplink` 账本；`tests/test_opus_rtc.py`
  71 项（上下行单元 + 5 条端到端路径），进 CI 与 full 门禁。
- `/__health.engine_protocol` 增加 `codec / output_codec` 及 `*_want /
  *_server / *_reason`、`output_decode_errors`。
- `tools/lint-baseline.json` 有意更新：新增三个模块，`xknot_rtc.py` / `mock_server.py`
  因 codec 胶水变长（`_drain` +1 行）；其余条目是上一轮未提交改动带来的既有行数。
- 顺手修了 `test_clock_live_real` 的过期静态断言：音频泵 Phase 1 已搬到
  `app/turn/pump.py`，断言还在 grep `rtc.py`，一直误报。

**指标**（真网关 0.7.0，同一段文本/录音）：

| 方向 | PCM | Opus | 降幅 |
| --- | --- | --- | --- |
| 上行（16k，真机 10 s 录音） | 256 kbps | 13.9 kbps（34.8 B/包） | −94.6% |
| 下行（同一段文本，实测） | 384 kbps（344548 B / 7178 ms） | 49.9 kbps（45262 B / 7254 ms） | −87.0% |
| 合计 | 640 kbps | 63.8 kbps | −90.0% |

- 编码 CPU：100 s 音频 0.506 s，rtf 0.0051（≈0.5% 单核）。
- 延迟：只吃已经攒好的 20 ms 帧，不额外缓冲；Opus 算法延迟 6.5 ms。
- 下行包数 122（PCM 60 ms 切片）→ 363（Opus 20 ms 包），`audio_end_ms` 口径不变。

**对照**（真网关）：

- 同一段 10 s 真机录音，PCM / Opus 上行转写都是 `呃，来听完了没有？`；
  另一段 TTS 语音都是 `你好，今天天气怎么样？`。
- 下行同一段文本，`session.created` 回显 `codec=opus / rate=48000 /
  output_codec=opus`，解出来的时长 7254 ms 与 `audio_end_ms` 一致。

**验证**：

- `test_opus_rtc` 71/71；`test_voice` 25/25；`audio_l1` 10/10、`audio_cassette` 3/3；
  `clock_protocol` 24/24、`audio_clock` 13/13、`assist_pull` 13/13、
  `multi_client` 17/17、`reconnect` 6/6、`identity` 18/18、`reuse_e2e` 4/4；
  其余轮次/lane 套件（`test_voice_e2e` 11/11、`test_none_silent` 7/7、
  `test_lanes` 13/13、`test_conversation` 11/11、`test_speech_text` 7/7、
  `test_text_barge` 13/13、`test_idle_turn` 6/6）全过。
- 真网关 `test_clock_live_real` 14/14（默认全 Opus 链路，真 ASR 定稿 + 回答正文 +
  speech.jsonl），`tools/rtc_clock_probe.py` 19/19。
- `gates --tier full` 22/23（唯一失败见下）；干净树 `audit.py` 16/16。
- **audit 唯一失败与本轮无关**：本机工作区有一个未跟踪的 `tools/slides.py`
  （HEAD 里没有），`import shutil/sys` 未使用。把 HEAD + 本轮改动导出到干净目录后
  跑 `audit.py` 是 16/16 通过，CI（只取跟踪文件）也是干净的。

**部署**：8765 上还是 v0.34.33 旧进程。新代码要等收播后重启 `server.py` 才生效；
重启后 `/__health.engine_protocol` 的 `codec / output_codec` 应都是 `opus`，
这是最快的核对点。浏览器侧没有改动（仍是 48k 播放），不需要重新构建前端。

**回滚**：`VOICE_CODEC=pcm` / `VOICE_OUTPUT_CODEC=pcm` 分别回滚上行/下行（不改代码，
下一次建流生效），或 revert 本提交。

**遗留**：无。服务端若回退到 0.6.0（只有上行 Opus），端侧会自动退回 PCM，不需要动代码。

---

## 迭代 38 · 委托子系统抽成 AssistManager + 删除 director-plan

**日期**：2026-12-07
**需求**：迭代 25 曾判断「委托子系统不硬拆」（耦合 5 个回合变量、需要 5 个回调，
搬出去不减复杂度）；迭代 26 把回合状态收成 `TurnState` 后已「技术上解除阻塞」。
现在兑现：把 `rtc_loop` 里的委托子系统独立成 `AssistManager`。

**改动**：

- 新增 `app/turn/assist.py`：`handle_delegate` + `AssistManager`。进程级状态
  （`_tasks`/`_active`/`_max`，即原 `_PULL_TASKS`/`_PULL_ACTIVE`/`_PULL_MAX`）挂
  **类属性**，跨连接存活——重连后旧 DSH 任务继续跑完、仍可被 `/rtc` 的
  `assist.fetch`/`assist.canceled` 取到；连接级状态（`_assist`/`_jobs`/`_lock`）挂
  **实例属性**，随 `rtc_loop` 重建。`eng`/`turn`/`sess` 传引用，`rtc_loop` 里对
  `turn.*` 的推进实时可见。
- `rtc_loop` 里的 12 个委托闭包（`_run_assist`/`_serve_fetch`/`_cancel_pull`/
  `_replay_done`/`_send_done`/`_send_done_rec`/`_store_result`/`_send_assist`/
  `_drop_assist`/`_assist_oldest`/`_conv_id`）迁成方法；`_refresh_prompt` 留在
  `rtc_loop` 作回调注入（依赖 `build_prompt`/`persona_prompt`）。
- `app/selfcheck.py`：`handle_delegate` 从 `rtc` 条目迁入新 `assist` 条目，
  并新增 `AssistManager`。

**结果**：

| 指标 | 之前 | 现在 |
| --- | --- | --- |
| `rtc.py` | 1830 行 | **1434 行** |
| `rtc_loop` | 1190 行 | **912 行** |
| 委托回归 | 4 套 | 全过（assist_pull 13 / delegation 34 / delegate_detach 18 / prep_delegate 14） |
| 门禁 | 26 告警 | 26 告警 0 失败（基线更新，`rtc_loop` 从冻结 1190 → 912） |

**验证**：`audit.py` 16/16；`lint_gate.py` 0 失败；引擎契约 / 重连 / 看门狗 /
文字抢占 / `test_flow` 102、lane 沙盒（conversation/lanes/none_silent/idle_turn/
replaced/audio_clock/reuse_e2e）全过；`test_loop_manifest` 49 覆盖 + 5 豁免对齐。

**同步的文档决策**：删除 `docs/director-plan.md`——已实现部分（cues/view/jobs/
委托改造）由 `architecture.md` §1.1–1.5 承载；未实现部分（统一队列 / 预取 /
悬空主动提示 / 复盘归档）评估后判定**不做**，决策依据沉淀进 `architecture.md`
§5.5：并发准入已被 8 槽 busy 拒绝处理（排队在直播里只会更晚）；prep 与
delegate 时间不重叠（各自有串行化，跨 kind 共享预算空转）；委托几乎全是实时、
不可预测问题，预取命中率趋近 0。

**回滚点**：`git revert` 本次提交。

---

## 迭代 39 · /rtc 0.9.0 编排模式：聆听/翻译不再借 bypass_llm

**日期**：2026-12-12
**假设**：服务端 0.9.0 把「ASR 之后走哪条腿」收成 `session.configure.mode`
（`conversation/transcribe/translate/repeat`），并在 `capabilities.modes` 里声明支持面。
端侧原来用「`bypass_llm=False` + 自拼翻译提示词」做同传，等于拿整个决策核心当翻译器：

- 每句多付一次 Call 1 决策；
- 每句原文+译文写进本 lane 的 history，下一句翻译被上一句带着走；
- 决策核心偶尔判 `reply_mode=none`，那一句直接不翻。

换成 `mode=translate`（+ `translate_style=sentence`）后，这三件事从机制上不存在。

**改动范围**：`agentic_rtc/{protocol,v6}.py`（模式常量 / capabilities 解析）、
`agentic_rtc/adapters/xknot_rtc.py`（`_plan_mode` / `open_stream` / `turn`）、
`app/turn/rtc.py`（`open_listen_engine` + `translate_loop`）、`app/turn/hub.py` +
`app/http/voice.py`（观测面）、替身网关、文档与测试。不碰音频链路、状态机、UI。

**结果**：

| 项 | 之前 | 现在 |
| --- | --- | --- |
| 翻译每句 LLM 调用 | 2（Call 1 + Call 2） | **1**（只有翻译生成） |
| 翻译 lane 写 history | 每句 user + assistant | **不写**（协议保证） |
| 首句译文时机 | 等 `finish_audio`（整段说完） | **每个 ASR 定稿句即翻**（`sentence`） |
| 翻译被判 none 而不翻 | 可能 | **不可能**（没有决策核心） |
| 老网关（无 `capabilities.modes`） | — | 自动退回 `bypass_llm` / conversation+prompt，日志告警 |
| `test_lanes` | 13 项 | **25 项**（断言聆听/翻译真按 mode 起流） |
| 协议回归 | — | 新增 `test_mode_rtc.py` **43 项** |

**顺手修的两个真问题**（都是这次逐条对照协议核出来的）：

- `_note_turn` 把聆听事件的 `request_id` 当轮身份：逐句翻译时第二句一定稿，
  后面同轮的 `llm.delta` 全被判旧轮丢掉（页面只剩第一句译文）。改为只认
  `turn_id`，替身网关同步不再给聆听帧伪造 `turn_id`。
- 对话 lane 少发了 `bypass_llm:false`：服务端 `_effective_mode` 对
  `mode=conversation` 仍会看 `bypass_llm`，网关级默认一旦为 true，对话会被静默
  降成 `repeat`（照读、不思考）。新老两条路径都显式关掉，并加回归。

**验证**：`audit.py` 16/0；跨仓契约 60/0（新增 MODES / TRANSLATE_STYLES /
capabilities.modes / 配置字段三方对齐）；`test_loop_manifest` 59 覆盖 + 6 豁免；
`mode_rtc 43`、`lanes 25`、`flow 102`、`clock_protocol 24`、`opus_rtc 60`、
`assist_pull 13`、`console 92`、`voice 25`（CI 形态）、`voice_e2e 11` 全过。
`lint_gate` 仍是那 6 项既有红（`stage.py` + rocketbox 5 个文件，本迭代未碰），
本次改动的文件按基线定向更新；`test_busy` 的失败在 HEAD 上复现，属既有。

**回滚点**：`git revert` 本次提交。
