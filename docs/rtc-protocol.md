# /rtc 智能协议与话轮生命周期（protocol v5 · LLM 决策核心）

> 权威规范：`xknot_tools_api/doc/rtc.md`（v5）。本文件是 **Live 端侧的对接说明**，
> 讲清楚「我们是怎么理解并接住这个协议的」。wire 常量唯一真源在 `agentic_rtc/protocol.py`。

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
回 `session.ready` 后才 `ACTIVE`。缺 `prompt` / 超时（默认 10s）都拒绝启动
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

### 3.4 空转累积（`turn_buffer`）

用户分段说完一个意图（「嗯…那个…」→「就是我想问…」→「今天天气怎么样」），前面几段
语义未闭合时 `reply_mode=none` 累积进 `turn_buffer`（不进 history），直到闭合才合并成
「本句 input」。语义层清空/追问全交 LLM，状态机不设硬上限。

---

## 4. 事件清单

> 常量在 `agentic_rtc/protocol.py`（`EV_*` / `FINISH_*` / `FEATURE_*` / `PHASE_*`）。
> 任何拿事件名/状态名/features/code 做判断的代码，只允许从那里引用，不得硬编码字符串。

### 4.1 上行（Live → /rtc）

| 事件 | 说明 |
| --- | --- |
| 二进制音频 | PCM s16le 16k 单声道，持续发不补静音，说完发 `finish_audio` |
| `session.configure` | 一次性必填（`prompt` 必填），回 `session.ready`；`speech_text:true` 开启下行逐段朗读文本回声（默认关，Live 侧对应 `VOICE_SPEECH_TEXT`）；`input` 见 §4.3 |
| `session.config.patch` | 就绪后增量，`effective_at:"next_turn"` |
| `text` + `finish_text` | 键盘文本输入（`input` 为 `text`/`both` 时）；一次提交 = 一或多个 `text` + 一个 `finish_text`，见 §4.3 |
| `finish_audio` | 结束聆听轮 |
| `cancel` | `{reason, played_ms}`；`played_ms` 强烈建议传（否则 best-effort 截断） |
| `assist.result` | 回传委托结果 `{id, content}` |
| `assist.progress` | 委托进行中的进度事实 `{id, detail}`（`features=assist`）；Live 暂未发送 |
| `session.inject` / `session.interrupt` | 主 Agent 注入用户轮 / 打断（`features=assist`）；Live 端的 `live.py tell/hush` 走平台 HTTP 的 `/sessions/{id}/inject|interrupt`，不占 WS |

### 4.3 输入模式与键盘文本（一次提交）

`session.configure.input` 三种取值：

| 值 | 含义 |
| --- | --- |
| `audio` | 默认，只听麦克风；此时 `text` 帧会被忽略 |
| `text` | 纯键盘（无麦克风输入） |
| `both` | 语音 + 键盘并行；Live 的直播常开流用这个 |

键盘是**一次提交**语义：

- 可以发一个或多个 `{"event":"text","text":"…"}` 拼装，最后 `{"event":"finish_text"}` 定稿；
- 一次 `finish_text` 只触发一次决策；键盘文本不累积、不判断「未闭合」、没有逐字增量决策；
- 回答期间发 `finish_text` 会进语义打断门（LLM 可能判 backchannel 而不打断）；**要硬停用 `cancel`**；
- `output` 独立选 `text` / `audio` / `audio+text`（与 `input` 无关）。

键盘提交里的英文 / 字母数字 / 引号内术语会记入本会话的 ASR 词表，下一轮语音识别
自动带「术语表」纠正专名；词表按 `conversation_id` 隔离、断线可恢复，服务端可用
`XKNOT_TOOLS_ASR_GLOSSARY_ENABLED=false` 关闭。

文本长度受 `max_text_chars` 限制，超限收到 `finish(code=invalid_input)`（会话结束）。

### 4.2 下行（/rtc → Live）

| 事件 | 说明 |
| --- | --- |
| `session.created` | `session_id`/`conversation_id`/`resumed`/`history_turns`/`protocol_version:5`/`server_version`/`features` |
| `session.ready` | `{ready, applied, unsupported}` |
| `text` / `finish_text` | ASR 草稿 / 定稿（可多次） |
| `response.created` | 回答生命周期起点 |
| `agent.thinking` | 仅 `enable_thinking` 时，`phase:"deep"` |
| `llm.delta` | 正文增量 |
| `response.audio_started` | 第一片 PCM 前标记 |
| `speech.text` | `session.configure.speech_text:true` 时逐段回声该段**将要朗读的确切文本**（`segment_id` 会话内从 0 单调递增、`text` 已预处理）；仅用于观察音频输出，Live 侧只记日志、暂不参与业务 |
| `response.done` | 正常收尾（`status` / `audio_end_ms` / `canceled`） |
| `response.canceled` | 该轮最后事件（`truncated_text` = 已播前缀） |
| `cancel.ack` | 空闲/重复 cancel，`active:false` |
| `input.ignored` | `not_configured` / `already_configured` / `finish_in_progress` / … |
| `assist.request` / `assist.canceled` | 反向求助帧 |
| `session.state` | `{phase, turn_id, pending_tools}`，相位变化即广播 |
| `finish` | 会话终止，带 `code` |

> `server_version` 是服务端**产品版本**（如 `0.3.0`），只用于排查，不参与能力协商；
> wire 协议号仍是 **5**。产品版本与协议号分离，新增字段/事件走 `features`。

### 4.3 finish code

| code | 含义 | 端侧处理 |
| --- | --- | --- |
| `success` | 正常收尾 | 降级 INFO |
| `input_timeout` | 空闲 60s | 降级 INFO |
| `busy` | 同 token 已有别的会话 | 单独日志 + 退避，不自动重连 |
| `config_required` | 10s 内没 configure / 缺 prompt | 配置错误 |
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
- 求助被放弃（超时/打断/断线）→ 下发 `assist.canceled`，调用方停止该 `id` 后台任务。
- **Live 侧当前策略：委托不设 deadline**。`deadline_ms` 只作参考，DSH 查到为止；
  引擎等满 120s 会发 `assist.canceled`，之后 DSH 继续跑，结果写 `research.jsonl`
  并在下一轮 `session.config.patch` 回注。用户打断/引擎取消都**不杀进程**。
- **先查本轮知识库，再联网**：每次 `assist.request` 先由 `show/knowledge.py` 把本场
  已有材料按这一问排好，拼进导演 prompt（见 `docs/architecture.md` §1.2）；导演只在
  库里没有、或实时数据过时时才搜索，结论再落回 `research.jsonl`，下一问先命中。

---

## 6. 会话续接（`conversation_id`）

`session_id` 属于连接，`conversation_id` 属于对话。详见 [`sessions-and-state.md`](sessions-and-state.md)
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
- **`agentic_rtc/adapters/xknot_rtc.py`**：一个适配器两种用法——
  `turn()` 一次性回合（`Mode.CHAT/ASR/TTS/PLAN/FULL`）产出 typed event；
  `open_stream()` 常开流（`rtc_loop` 用）按 dict 事件名分发。
- **`app/turn/rtc.py`**：常开流 `rtc_loop` 的回合生命周期。关键点：
  `finish_text` 只记转写并进 `_pending_decision`（`LIVE_DECISION_GRACE` 默认 2.5s），
  **轮次由服务端开启**（`session.state responding` / `response.created` 才 `begin_turn`）；
  `session.state awaiting` → `turn_state=awaiting` 保持 busy，等 `assist.result`。

---

## 8. 验证方式

```sh
# 下播后（直播中会拒绝）
python3 tools/rtc_probe.py --out /tmp/rtc-golden.jsonl
python3 tools/rtc_probe.py --diff /tmp/rtc-golden.jsonl
```

重点看三件事：`none` 之后有没有 `session.state listening`；`response.created` 与
`session.state responding` 的先后；`assist.request` 与垫话音频的相对顺序。
协议回归：`tests/test_none_silent.py`、`tests/test_replaced.py`、`tests/test_lanes.py`。
