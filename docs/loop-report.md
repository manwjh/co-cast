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
