# /rtc 智能协议与话轮生命周期（protocol v6 · LLM 决策核心）

> 权威规范：`xknot_tools_api/doc/rtc.md`（v6）。本文件是 **Live 端侧的对接说明**。
> wire 常量在 `agentic_rtc/protocol.py`，v6 纯解析/命令关联在 `agentic_rtc/v6.py`；
> 权威 JSON Schema 与黄金序列在 `xknot_tools_api/schema/rtc/v6/`。

---

## 0. 本质：/rtc 是「听—想—说」的组合虚拟模型

`/v1/tools/rtc` 把 **ASR → LLM → TTS** 编排成一个组合虚拟模型，一条 WebSocket 承载整场对话，
**全双工**：上行语音/文本、下行转写/正文/语音、反向求助帧共用一条长链。

关键设计：**LLM 是「对话决策核心」**。每一句完整输入（`finish_text` / `finish_audio` 定稿）
都进入一个**决策点**，LLM 计算一次状态转移；端侧状态机退化为
「执行器 + 校验器 + 兜底」。

| 归属 | 谁权威 |
| --- | --- |
| 意图、任务、能力、长期记忆、业务 persona | 调用方（Live 侧 / 主 Agent） |
| 实时音频、轮次身份、取消边界、事件顺序、`seq`、会话内 history | `/rtc` |
| 「这一句该不该答、怎么答」的话轮决策 | **LLM 决策核心** |
| 「欠用户一句话」的承诺账本 | `/rtc`（LLM 无状态，记不住自己许过什么） |

一句话：**语义归 Live，时序归 /rtc，话轮决策归 LLM（由 /rtc 执行并校验）。**

---

## 1. 三态回复（`reply_mode`）

每次决策 LLM 输出一个 `reply_mode`，决定这一句「发不发声、怎么发声」：

| reply_mode | 语义 | 例子 | 写 history | 端侧表现 |
| --- | --- | --- | --- | --- |
| `none` | 不发声 | 空转 / backchannel / 噪音 / 不打断 | 否 | **一个事件都不发**，保持聆听 |
| `inline` · 垫话 | 状态外壳（求助垫话） | 「好的，我查一下」 | 否 | 直接 TTS，无正文 |
| `inline` · 快问快答 | 反射性轻量回应 | 「你好」→「你好呀」 | 是 | 直接 TTS |
| `stream` | 实质生成（触发调用 2） | 复杂问题正文 | 是 | `response.created` → `llm.delta` → 音频 |

> **`none` 是静默的**：服务端不发 `session.state`、不发 `response.created`、不发 `done`。
> Live 侧绝不能在 `finish_text` 就 `begin_turn`，否则 20 秒后就会伪造出一条「没有出声」的假回合。

> **长内容一律走 `stream`**：`inline_text` 只放一句（服务端 prompt 要求 ≤40 字，
> 执行器超过 100 字会把 `inline` 降级为 `stream`）。数数（如 1→100）、列举清单、背诗、
> 复述长名单、逐步解释都属于正文，交给 Call 2。上游 0.3.0 起另有两道兜底：决策 JSON
> 在 `max_tokens` 处被截断时改走 `stream`，不再静默成 `none`（此前「数数」类请求
> 会因此静默超时）。

---

## 2. 决策 JSON（调用 1 输出契约）

```json
{
  "next_state": "listening" | "responding" | "awaiting",
  "reply_mode": "none" | "inline" | "stream",
  "inline_text": "...",
  "enable_thinking": false,
  "delegate": { "task": "...", "reason": "..." }
}
```

- 两次 LLM 调用（决策 + 生成）共享**字节级一致前缀**，复用后端 prefix KV-cache。
- 无任何 OpenAI tool_call：`think.deep` → `enable_thinking`；`agent.delegate` → `delegate` 字段。
- `delegate` 非空时，网关发 `assist.request` 给主 Agent（`?features=assist` 已协商）。

---

## 3. 状态机

**1 会话轴 + 1 对话状态轴（LLM 决策空间）+ 轮次执行记录。**

### 3.1 会话轴（5，不变）

`INIT → CONFIGURING → ACTIVE → DRAINING → CLOSED`

握手后**不立即聆听**，进入 `CONFIGURING`：等 `session.configure`（含必填 `prompt`），
回 `session.ready` 后才 `ACTIVE`。缺 `prompt` / 超时（默认 30s）都拒绝启动
（`finish {code:"config_required"}`）——云端不预设提示词，「无脑状态」不被允许。

### 3.2 对话状态轴（4 语义状态）

```
LISTENING → DECIDING → LISTENING   （none / inline：空转或轻量回应后回到聆听）
                     → RESPONDING  （stream：意图闭合，实质生成）
                     → AWAITING    （delegate 委托主 Agent，附 inline 垫话）
RESPONDING → DECIDING              （回答期间有候选输入 → 打断判定）
RESPONDING → LISTENING             （回答完成）
AWAITING   → RESPONDING            （求助返回）
```

`DECIDING` 是枢纽瞬态（调用 1 在途），由执行器进入，LLM 不得将其命名为 `next_state`。

### 3.3 语义 barge-in（D1 治本）

回答期间上行音频**不再第一帧 PCM 直接掐断**，而是后台转写为候选转写（`candidate`），
定稿后 LLM 对比「当前正文」与「候选」：

- backchannel / noise（「嗯嗯是的」）→ `none`，当前回答继续播完，不打断。
- 实质新意图 / 明显插话 → 打断，候选作为新轮输入。

代价是真打断约有 **~1s 判定延迟**（判定期间继续播）。**Live 侧因此删除本地 VAD 抢切流**：
只在用户按「打断」或收到服务端 `response.canceled` 时才切流。

`features=hold` 时，判定期间不再继续播：用户开口（`audio.meta phase=start` 且
`played_ms ≥ 150`）先暂停下行音频；判 backchannel/noise 则恢复，判实质打断则用
端侧 `played_ms` 截断。

### 3.4 空转累积（`turn_buffer`）

用户分段说完一个意图（「嗯…那个…」→「就是我想问…」→「今天天气怎么样」），前面几段
语义未闭合时 `reply_mode=none` 累积进 `turn_buffer`（不进 history），直到闭合才合并成
「本句 input」。语义层清空/追问全交 LLM，状态机不设硬上限。

### 3.5 编排模式（`mode`）——聆听/翻译走哪条腿

`session.configure.mode` 决定「ASR 之后走哪条腿」，与 ASR 语种/热词、`input`/`output`
正交。服务端从 0.9.0 起支持，并在 `session.created.capabilities.modes` 里声明支持面
（缺这个字段 = 0.8 的老 v6 网关）：

| mode | 语义 | LLM | TTS | history | 需要 prompt |
| --- | --- | --- | --- | --- | --- |
| `conversation`（默认） | 现状对话 | 决策核心（Call1+Call2） | 按 `output` | 写 | 必填 |
| `transcribe` | 聆听记录：逐段转写 | 不调用 | 不调用 | 不写 | 不需要 |
| `translate` | 每段翻成 `target_language` | 仅翻译模板，无 Call 1 | 按 `output` | 不写 | 不需要 |
| `repeat` | 转写原样交 TTS | 不调用 | 需 `output` 含 audio | 不写 | 不需要 |

- `transcribe` 的记录就是 `finish_text` 流；`response.done` 只标段边界。`output` 会被
  服务端强制成 `text`，不会有音频。
- `repeat` 在 `output` 不含 audio 时退化为 `transcribe`（端侧 `_plan_mode` 提前做同一
  降级，别让日志写着 repeat、实际在转写）。
- `translate` 的 system 只有翻译器模板（目标语种、直译、不解释），不拼人设、不注入
  history；`target_language` 必填（缺了端侧在发 configure 前就报错，服务端也会回
  `session.ready{ready:false, reason:"target_language_required"}`）。`translate_style`
  取 `sentence` 时逐句翻（每个 ASR 定稿句即翻，首句译文远早于 `finish_audio`）；
  `bidirectional=true` 时按 ASR 逐句报告的语种自动选方向（此时 `source_language` 也必填）。
- **兼容**：`bypass_llm=true` 等价于 `output` 含 audio → `repeat`，否则 → `transcribe`；
  显式 `mode` 优先。老网关（没有 `capabilities.modes`）端侧只发 `bypass_llm`；
  `translate` 在老网关没有等价字段，退回「`conversation` + 翻译提示词」。
- **对话 lane 永远显式发 `bypass_llm:false`**（不管有没有 `mode`）：服务端级
  `XKNOT_TOOLS_RTC_BYPASS_LLM` 是全局默认值，`_effective_mode` 对
  `mode=conversation` 仍会去看 `bypass_llm` —— 不显式关掉，一条对话流可能被
  服务端默认值静默降成 `repeat`（照读、不思考）。

**Live 的聆听 lane 就走这条**（`app/turn/rtc.py::open_listen_engine`，由 `translate_loop` 驱动）：

| 页面状态 | 端侧发 | 产出 |
| --- | --- | --- |
| 聆听（不翻译） | `mode=transcribe, output=text` | `finish_text` → 笔记 + 页面 |
| 聆听 + 翻译 | `mode=translate, target_language=<方向>, source_language=<方向>, translate_style=sentence, output=text` | `finish_text` 原文 + `llm.delta` 译文 |

> 0.8 时代这条 lane 是「`bypass_llm=False` + 自拼翻译提示词」，看起来一样，实际多付了
> 一次 Call 1 决策，而且每句译文会进本 lane 的 history（上一句译文会带偏下一句），
> 偶尔还会被决策核心判成 `none`（该翻的那句没翻）。换成 `mode=translate` 后这三点都没了。

---

## 4. 事件清单

> 常量在 `agentic_rtc/protocol.py`（`EV_*` / `FINISH_*` / `FEATURE_*` / `PHASE_*`）。
> 任何拿事件名/状态名/features/code 做判断的代码，只允许从那里引用，不得硬编码字符串。

### 4.1 上行（Live → /rtc）

| 事件 | 说明 |
| --- | --- |
| 二进制音频 | 默认 **Opus（`?codec=opus`）**：一个二进制帧 = 一个 Opus 包，常用 20 ms，16 kHz 单声道编码；v6 以 `session.created.capabilities.audio.uplink.codec` 为准，必须与请求一致。持续发不补静音，说完发 `finish_audio`。**帧内没有时间字段**：端侧帧头 v2（`magic/seq/flags/cap_ms`）只到网关；`features=clock` 时用下面的 `clock.*` / `audio.meta` 把时间轴随包给 /rtc（见本文 §9） |
| `clock.hello` | `features=clock`：`{clock_id, origin_epoch_ms, origin_mono_ms:0, client_mono_ms}`，绑定端侧时钟域（场次开播 = 原点）；控制事件，configure 前后都受理，每连接一次 |
| `clock.ping` | `features=clock`：`{id, client_mono_ms}`，周期同步（15s，重连立即一次），服务端回 `clock.pong` |
| `audio.meta` | `features=clock`：VAD 段元数据。`phase:"start"` 在该段第一帧 PCM 之前带 `{seg,t0_ms,played_ms,src}`；`phase:"end"` 在 `finish_audio` 之前带 `{seg,t1_ms,frames}`。`features=hold` 时 start 会让服务端先暂停下行 |
| `session.configure` | 一次性必填，回 `session.ready`；`prompt` **仅 `conversation` 必填**；`speech_text:true` 开启下行逐段朗读文本回声（默认关，Live 侧对应 `VOICE_SPEECH_TEXT`）；`input` 见 §4.2、`mode`/`target_language`/`source_language`/`translate_style`/`bidirectional` 见 §3.5 |
| `session.config.patch` | 就绪后增量，`effective_at:"next_turn"`；回执另带 `invalid_fields` |
| `client_event_id` | configure / patch / cancel / inject / interrupt 均可携带；适配器自动生成，回执必须原样带回 |
| `text` + `finish_text` | 键盘文本输入（`input` 为 `text`/`both` 时）；一次提交 = 一或多个 `text` + 一个 `finish_text`，见 §4.2。回答期间的 `finish_text` 可带 `client_time_ms`/`played_ms` 作为打断切点（`features=clock`） |
| `finish_audio` | 结束聆听轮 |
| `cancel` | `{reason, played_ms}`；`played_ms` 强烈建议传（否则 best-effort 截断） |
| `assist.result` | 回传委托结果 `{id, content}` |
| `assist.progress` | 委托进行中的进度事实 `{id, detail}`（`features=assist`）；Live 暂未发送 |
| `session.inject` / `session.interrupt` | 主 Agent 注入用户轮 / 打断（`features=assist`）；Live 端的 `live.py tell/hush` 走平台 HTTP 的 `/sessions/{id}/inject|interrupt`，不占 WS |

### 4.2 输入模式与键盘文本（一次提交）

`session.configure.input` 三种取值：

| 值 | 含义 |
| --- | --- |
| `audio` | 默认，只听麦克风；此时 `text` 帧回 `input.rejected(code=text_input_disabled)` |
| `text` | 纯键盘（无麦克风输入） |
| `both` | 语音 + 键盘并行；Live 的直播常开流用这个 |

键盘是**一次提交**语义：

- 可以发一个或多个 `{"event":"text","text":"…"}` 拼装，最后 `{"event":"finish_text"}` 定稿；
- 一次 `finish_text` 只触发一次决策；键盘文本不累积、不判断「未闭合」、没有逐字增量决策；
- 回答期间发 `finish_text` 会进语义打断门（LLM 可能判 backchannel 而不打断）；**要硬停用 `cancel`**；
- `output` 独立选 `text` / `audio` / `audio+text`（与 `input` 无关）；唯一的例外是
  `mode=transcribe`——服务端会把 `output` 强制成 `text`（纯文本记录，不发音频）。

键盘提交里的英文 / 字母数字 / 引号内术语会记入本会话的 ASR 词表，下一轮语音识别
自动带「术语表」纠正专名；词表按 `conversation_id` 隔离、断线可恢复，服务端可用
`XKNOT_TOOLS_ASR_GLOSSARY_ENABLED=false` 关闭。

文本长度受 `limits.max_text_chars` 限制，超限回 `input.rejected(code=text_too_long)`；
待提交缓冲清空，会话继续。

### 4.3 下行（/rtc → Live）

| 事件 | 说明 |
| --- | --- |
| `session.created` | `session_id`/`conversation_id`/`resumed`/`history_turns`/`protocol_version:6`/`server_version` + `capabilities`/`rejected_features`/`limits`；音频格式看 `capabilities.audio`，支持的编排模式看 `capabilities.modes`（§3.5） |
| `session.ready` | `{ready, applied, unsupported, invalid_fields, client_event_id}` |
| `clock.ack` | `features=clock`：确认时钟域绑定，带 `client_mono_ms/server_mono_ms/server_origin_epoch_ms/boot_id` |
| `clock.pong` | `features=clock`：回 `clock.ping` 的同一 `id` + 服务端时刻 |
| `t_server_ms` | `features=clock` 时所有下行事件都带（服务端会话单调毫秒）；排序仍只认 `seq` |
| `text` / `finish_text` | ASR 草稿 / 定稿（可多次） |
| `response.created` | 回答生命周期起点 |
| `agent.thinking` | 仅 `enable_thinking` 时，`phase:"deep"` |
| `llm.delta` | 正文增量 |
| `response.audio_started` | 第一片下行音频前标记。`output_codec=opus` 时之后的每个二进制帧是**一个完整 Opus 包**（48 kHz，20 ms/包），不再是 24k PCM 的 60 ms 切片 |
| `speech.text` | `session.configure.speech_text:true` 时逐段回声该段**将要朗读的确切文本**（`segment_id` 会话内从 0 单调递增、`text` 已预处理）；仅用于观察音频输出，Live 侧只记日志、暂不参与业务 |
| `response.done` | 正常收尾（`status` / `audio_end_ms` / `canceled`） |
| `response.canceled` | 该轮最后事件（`truncated_text` = 已播前缀） |
| `cancel.ack` | 空闲/重复 cancel，`active:false` |
| `input.rejected` | 非法 JSON、未知事件、未配置/模式冲突、字段/长度/帧大小错误；默认不断链 |
| `input.ignored` | 重复 configure、空闲/重复 cancel 等幂等空操作 |
| `session.injected` | 带命令 ID 的 inject 已受理，`accepted:true` |
| `assist.request` / `assist.canceled` | 反向求助帧 |
| `session.state` | `{phase, turn_id, pending_tools}`，相位变化即广播 |
| `finish` | 会话终止，带 `code` |

> **聆听事件没有 `turn_id`**（rtc.md §9.4）：`text` / `finish_text` 属于聆听轮，只带
> `request_id`。端侧不能拿它当「当前轮」——否则逐句翻译时第二句一定稿，后面还在
> 同一轮里的 `llm.delta` 会被判成旧轮丢掉（页面只剩第一句译文）。实现见
> `agentic_rtc/adapters/xknot_rtc.py::_note_turn`，回归见 `tests/test_mode_rtc.py`。

> `server_version` 只用于排查，不参与能力协商；wire 协议号是 **6**。
> Live 默认请求 `assist,assist.pull,clock`（`VOICE_FEATURES_REMOVE` 默认再移除
> `hold`），实际能力只认 `capabilities`；非法依赖或未知 feature 看
> `rejected_features`。`clock.enabled=false` 时一个时间帧都不发。
> v6 不提供旧握手字段和旧错误语义适配。

### 4.4 finish code

| code | 含义 | 端侧处理 |
| --- | --- | --- |
| `success` | 正常收尾 | 降级 INFO |
| `input_timeout` | 空闲 60s | 降级 INFO |
| `busy` | 同 token 已有别的会话 | 单独日志 + 退避，不自动重连 |
| `config_required` | 30s 内没 configure / 缺 prompt | 配置错误 |
| `rate_limited` | 限流 | 退避 |
| `invalid_input` / `service_error` | 输入非法 / 引擎内部失败 | 告警 |
| `replaced` | 另一连接用同一 `conversation_id` 接管（close 4001） | **不自动重连**，否则两个实例互相抢 |

---

## 5. 委托（`assist.request` / `assist.result` / `assist.progress`）

`/rtc` 干不了的事，通过 `delegate` 字段触发 `assist.request` 反向求助主 Agent。
全程走同一条 WebSocket（`features=assist`），不存在 HTTP 回调。

- 等待期的进度由主 Agent 用 `assist.progress {id, detail}` 反映**事实**，网关 LLM
  再表达成口语；不再按固定 deadline ladder 播垫话。**Live 当前不发送 progress**，
  所以等待期只有决策时的 inline 垫话，垫话不写 history、不参与截断。
- 求助被放弃时谁发 `assist.canceled` 取决于协商：**legacy（未协商 `assist.pull`）**
  在超时/打断/断线时下发，调用方停止该 `id` 的后台任务；**pull 只停止等待**
  （任务继续、晚到的 `done` 仍进账本），只有用户明确取消才发 `canceled`——
  Live 协商了 pull，所以走后者（见 §5.1）。
- **Live 侧当前策略：委托不设 deadline**。`deadline_ms` 只作参考，DSH 查到为止。
  已协商 `assist.pull` 时，turn 结束/打断/超时都只停止等待，不杀任务，晚到的 `done`
  仍进账本；只有显式 `assist.canceled` 才是终态：`cancel_pull` 取消任务、删正文并回
  `done(canceled)`，结果不会再写入 `research.jsonl`。
- **先查本轮知识库，再联网**：每次 `assist.request` 先由 `show/knowledge.py` 把本场
  已有材料按这一问排好，拼进导演 prompt（见 `docs/architecture.md` §1.2）；导演只在
  库里没有、或实时数据过时时才搜索，结论再落回 `research.jsonl`，下一问先命中。

---

### 5.1 pull 契约（`features=assist.pull`）

协商成功（`session.created.capabilities.assist.pull=true`）后，委托走 pull：
**正文留端侧，/rtc 只收有界摘要，需要细节时再 fetch。**

| 方向 | 帧 | 说明 |
| --- | --- | --- |
| 下行 | `assist.request` `{id, task, result_mode:"pull", deadline_ms}` | 端侧执行 |
| 上行 | `assist.done` `{id, status, summary, has_content, content_type, size_bytes, expires_at, revision}` | `summary` ≤200 字，只写事实 |
| 下行 | `assist.fetch` `{id, fetch_id, offset, max_bytes}` | 3 秒内必须回 |
| 上行 | `assist.content` `{id, fetch_id, content, content_type, encoding, total_bytes, truncated, next_offset}` | 有界切片，`max_bytes` 是硬上限 |
| 上行 | `assist.fetch.failed` `{id, fetch_id, reason}` | `not_found / not_ready / expired / internal` |

端侧规则（`app/turn/assist.py::AssistManager.run`）：

1. `result_mode="pull"` **且** 协商到 `assist.pull` 才走 pull；否则保持旧 `assist.result`，
   旧路径一条不删（网关灰度期混跑必须两种都能答）。
2. **先落库再 done**：正文写 `sessions/<id>/delegations/<id>.txt`，索引写
   `delegations.jsonl`；写失败回 `done(status="error")`，不发可取。
3. `fetch` 是快路径：查索引 + 切片 + 回包，不排长任务后面；`done` 之前来的 fetch 回
   `not_ready`，过期回 `expired`，取消/不存在回 `not_found`。
4. 显式 `assist.canceled` 是终态：停任务（杀 DSH）、删正文、回
   `done(status="canceled", revision+1)`。turn 结束/打断/超时**不发** canceled，
   任务继续（和旧契约一致，见 §5）。
5. 重连：最近 10 分钟、未过期、**尚未被 fetch 取回**的 `done` 重发一遍
   （取回即标记，避免重复表达）；/rtc 按 `id+revision` 去重。
6. 并发上限 8（和 /rtc 单 conversation 上限对齐），超了立即回
   `done(status="error", summary="当前任务排队已满")`，不静默丢。
7. 日志只打 id/status/字数/字节数，不打正文（契约 §12）；正文文件权限 0600。

---

## 6. 会话续接（`conversation_id`）

`session_id` 属于连接，`conversation_id` 属于对话。详见 [`architecture.md`](architecture.md) §5
和 `app/turn/hub.py`。

- 绑定键 `(api_key, conversation_id)`；同一把 key 可同时跑多场（不同 id）。
- 重连带同一 `conversation_id` → `session.created {resumed:true, history_turns:N}`，
  恢复 `config` / `history` / `turn_buffer`；仍要重发 `session.configure`。
- 同一 `conversation_id` 只允许一条活连接，第二条顶掉第一条（旧连接收 `finish{code:"replaced"}` + 4001）。

---

## 7. Live 端如何映射

- **`agentic_rtc/ports.py`**：`VoiceEngine` Protocol + 事件 dataclass
  （`AsrPartial` / `AsrFinal` / `TextDelta` / `AudioChunk` / `ResponseDone` /
  `ResponseCanceled` / `AssistRequest` / `SessionState` / …）+ `Capabilities`
  （`owns_vad=False`、`owns_barge_in=True`、`owns_memory=True`）。
- **上下行编码**：`agentic_rtc/uplink.py`（上行）与 `agentic_rtc/downlink.py`
  （下行）读取 `capabilities.audio`；请求与服务端不一致会报错。本机缺 libopus 时先选 PCM；
  服务端明确拒绝 Opus 时只降级重连一次。
  `agentic_rtc/opus.py` 是 ctypes 版编码器/解码器；`/__health.engine_protocol`
  的 `codec / output_codec` 及其 `*_want / *_server / *_reason` 是现场判据。
  下行解不开只丢那一包（`output_decode_errors` 计数），不终止本轮。
- **`agentic_rtc/adapters/xknot_rtc.py`**：一个适配器两种用法——
  `turn()` 一次性回合（`Mode.CHAT/ASR/TTS/PLAN/FULL`，分别落成
  `conversation` / `transcribe` / `repeat`）产出 typed event；
  `open_stream()` 常开流（`rtc_loop` 用）按 dict 事件名分发，`mode` 走
  `_plan_mode`：服务端 `capabilities.modes` 里有就发 `mode`，没有就退回
  `bypass_llm`（translate 退 `conversation` + 翻译 prompt），并返回实际生效的模式。
- **`app/turn/rtc.py`**：常开流 `rtc_loop` 的回合生命周期。关键点：
  `finish_text` 只记转写并进 `_pending_decision`（`LIVE_DECISION_GRACE` 默认 2.5s），
  **轮次由服务端开启**（`session.state responding` / `response.created` 才 `begin_turn`）；
  `session.state awaiting` → `turn_state=awaiting` 保持 busy，等 `assist.result`。
  `features=clock` 的接线也在这里：`session.ready` 后 `clock.hello`，收到 ack 后立即
  ping 一次、之后每 15s；音频泵在 VAD 段第一帧前发 `audio.meta start`、在
  `finish_audio` 前发 `end`；键盘提交的 `finish_text` 带 `client_time_ms/played_ms`。
- **`app/turn/rtc.py::translate_loop`**：聆听 lane。不翻译走 `mode=transcribe`，
  翻译走 `mode=translate` + `target_language`/`source_language` +
  `translate_style=sentence`（逐句出译文）；`finish_text` 记原文，`llm.delta` 记译文。
  以前是「`bypass_llm` + 自拼提示词」，现在只在老网关上才回退到那条路。

---

## 8. 验证方式

```sh
# 下播后（直播中会拒绝）
python3 tools/rtc_probe.py --out /tmp/rtc-golden.jsonl
python3 tools/rtc_probe.py --diff /tmp/rtc-golden.jsonl

# 全局时间：clock.hello/ack + ping/pong + audio.meta + 打断切点
python3 tools/rtc_clock_probe.py --wav /tmp/clock-probe.wav
# 直播页在跑但网关允许并发会话时，用独立 conversation 探：
python3 tools/rtc_clock_probe.py --allow-live

# 在正在跑的舞台上验「开口 hold → 停声 → 打断/恢复」（需先显式启用 hold）
python3 tools/live_hold_check.py
```

重点看三件事：`none` 之后有没有 `session.state listening`；`response.created` 与
`session.state responding` 的先后；`assist.request` 与垫话音频的相对顺序。
协议回归：`tests/test_none_silent.py`、`tests/test_replaced.py`、
`tests/test_lanes.py`（聆听 lane 真的按 `mode` 起流：只记 = transcribe、翻译 = translate）、
`tests/test_mode_rtc.py`（编排模式字段面 + 老网关 bypass_llm 降级）、
`tests/test_cross_repo_contract.py`（模式/配置字段与云端、替身网关三方对齐）。

---

## 9. 全局时间（`features=clock`；`hold` 可选）

音频、转写、日志要对同一根时间轴；`clock` 是 v6 的协商结果，`hold` 是额外的可选能力（Live 默认通过 `VOICE_FEATURES_REMOVE=hold` 移除）。下面是从端侧视角的实现细节。协议语义以网关的 `rtc-time-model.md` 为准。

### 9.1. 为什么需要

`/rtc` 上行默认 **Opus**（16k 单声道、20ms 一帧；PCM 是回滚路径），帧里没有时间。服务端的 ASR、
VAD、回答音频和端侧的录音、日志、画面、`speech.jsonl` 只能靠各自收到的顺序
推时间，误差是整段排队 + 网络延迟。重连/补发时更无法判断中间空了多久。

Live 本地已经有一把**全场时钟**（[`show/clock.py`](../show/clock.py)）：

- 原点 = 场次开播（`sessions/<id>/meta.json` 的 `started`）；
- 进程内用 monotonic 推进，不受 NTP 校时跳变；
- 每帧音频带采集时刻（帧头 v2），VAD 段落写 `t0_ms/t1_ms`。

`features=clock` 就是把这条时间轴**随包**告诉 `/rtc`。

### 9.2. 协商

```text
wss://…/v1/tools/rtc?features=assist,assist.pull,clock
```

- `clock`：`clock.hello` / `clock.ping` / `audio.meta`；
- `hold`（可选）：用户开口时服务端先暂停下行音频（依赖 `clock`）；Live 默认不请求，
  需要显式放开 `VOICE_FEATURES_REMOVE` 并确认网关支持；
- Live 默认值见 `app/config.py::features`，可用 `VOICE_FEATURES` 覆盖；
- 服务端在 `session.created.capabilities.clock` 回显；`enabled=false` 时一个时间帧都不发。
  缺依赖的请求会出现在 `rejected_features`，不能当作已启用。

> 下文的 `hold` 相关行为仅在显式启用 `hold` 时生效；Live 默认配置不请求它。

### 9.3. 端侧发出的帧

### 9.3.1 时钟域（每连接一次 + 每 15s）

```json
{"event":"clock.hello","clock_id":"show-<场次 id>",
 "origin_epoch_ms":<开播 epoch 毫秒>,"origin_mono_ms":0,
 "client_mono_ms":<开播后毫秒>}

{"event":"clock.ping","id":"p1","client_mono_ms":<开播后毫秒>}
```

Live 的 `origin_mono_ms` 恒为 **0**：端侧 monotonic 直接以开播为原点，
`client_mono_ms` 就是 `show.clock.t_ms()`。服务端回 `clock.ack` / `clock.pong`，
用它估 `server_ms - client_ms` 的偏移。

- `clock.hello` 在 `session.ready` 之后立即发（configure 前后都受理）；
- `clock.ping` 收到 ack 后立即一次，之后每 15s；重连补发 hello。

### 9.3.2 每个本地 VAD 段两帧

```json
// 第一帧 PCM 之前
{"event":"audio.meta","phase":"start","seg":12,
 "t0_ms":41230,"played_ms":3180,"src":"vad"}

// 段尾、finish_audio 之前
{"event":"audio.meta","phase":"end","seg":12,"t1_ms":43110,"frames":94}
```

| 字段 | Live 端取值 |
| --- | --- |
| `seg` | 进程内单调递增（跨重连不重置），比服务端要求更严格 |
| `t0_ms/t1_ms` | 实际送出的音频区间（含 VAD 预卷，预卷按 400ms 时间窗裁剪），相对开播，半开 |
| `played_ms` | 用户开口时 `Session.played_or_last()`（浏览器 play 回执；清零后退回最后位置） |
| `frames` | 实际送出的 20ms 帧数；和 `t1-t0` 严格对应，可直接核对丢帧 |
| `src` | 本地 VAD 判的边界，固定 `vad` |

`start` 在 VAD 判开口的**这一帧立刻发**，先于任何 PCM；预卷按 400ms
时间窗裁剪、不跨段复用，当前音频不再排在几十帧旧音频后面。检测延迟
（VAD 开口 → 发出）超过 300ms 会留一条告警日志。

服务端把 `seg` 挂回同一段的 ASR `text` / `finish_text`；`hold` 生效时
`phase=start` 且 `played_ms ≥ 150` 会让它先停声，再等语义判定。

### 9.3.3 键盘打断

回答期间的键盘 `finish_text` 可带：

```json
{"event":"finish_text","client_time_ms":<开播后毫秒>,"played_ms":<播放位置>}
```

`played_ms` 由 `Session.played_or_last()` 给：播放时钟已被 `play_end` 清零时，
退回最后一个算得出来的位置，所以 `cancel` **一律带数**，服务端不需要按
`server_sent` 猜。没有播放过才是 0。

### 9.3.4 收尾保证（end + finish_audio 成对）

正常结束、被打断、断线、换场、泵异常退出——音频泵的 `finally` 都会补发
`audio.meta end` + `finish_audio`（用 `last_t + 20` 和已推帧数）。只有 start
没有 end 的段不会再出现，服务端不会因为缺收尾把 hold 挂住。

### 9.3.5 重连

- WS 重连（不是页面刷新）会重新发 `clock.hello`；同一进程内 `seg` 继续单调递增，
  服务端按新会话接收，不会回退。
- 页面换 leader 但引擎 WS 还活着时**不重发** hello——那是同一条连接、同一个
  时钟域，重发只会多一次 rebind。

### 9.4. 落点

- 协议常量：`agentic_rtc/protocol.py`（`EV_CLOCK_*` / `EV_AUDIO_META` / `FEATURE_CLOCK` / `FEATURE_HOLD`）；
- 发送：`agentic_rtc/adapters/xknot_rtc.py`（`clock_hello` / `clock_ping` /
  `audio_meta_start` / `audio_meta_end` / `finish_text`）；
- 接线：`app/turn/rtc.py`（绑定时钟域、15s ping、音频泵的段边界、文字提交）；
- 时钟源：`show/clock.py`（`t0()` / `t_ms()` / `audio_ms()`）。
- 回归：`tests/test_clock_protocol.py`（mock 网关，22 项）。

### 9.5. 与本地记录的关系

`speech.jsonl` 的 `t0_ms/t1_ms` 和 `audio.meta` 用同一组值，所以事后可以
「服务端日志第 12 段」↔「本地 speech.jsonl 第 12 段」↔「录音第 41.2 秒」
一一对上；这段区间不参与 LLM 上下文，只是元数据。

## 10. 编码协商（上行 `codec` / 下行 `output_codec`）

两个方向**独立**协商，一条 URL 可以全 Opus、也可以只切一边：

```text
wss://…/v1/tools/rtc?codec=opus&output_codec=opus&features=…
```

| 方向 | query | 线上格式 | 端侧 |
| --- | --- | --- | --- |
| 上行 | `codec` | `opus`：一个 WS 帧 = 一个包（16k 编码，20 ms）；`pcm`：16k s16le | `agentic_rtc/uplink.py` 编码，服务端解到 48k→16k 喂 ASR |
| 下行 | `output_codec` | `opus`：一个 WS 帧 = 一个包（48k，20 ms）；`pcm`：24k s16le 切片 | `agentic_rtc/downlink.py` 解成 48k PCM 直接给播放 |

- 默认都请求 `opus`，以 `capabilities.audio.uplink/downlink.codec` 为准；
  v6 请求与服务端结果不一致就报错，不会半路换编码。
- `response.done.audio_end_ms` / `response.canceled.audio_end_ms` 仍按**源 PCM
  时长**计，与编码无关；`cancel` 时服务端丢弃未发出的尾包。
- 配置：`VOICE_CODEC` / `VOICE_OUTPUT_CODEC`（都默认 `opus`，设 `pcm` 可单独回滚）；
  URL 里显式写的 `codec=` / `output_codec=` 优先于环境变量。
