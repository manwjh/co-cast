# co-cast · 系统架构

> 一个直播中台：三个人同框，一个磁盘真源，一条对话协议。
> **王哥（主播）· 半拍（/rtc 智能对话引擎）· 导演（DSH 主 agent）**

---

## 0. 一句话

`co-cast` 是**单进程 asyncio** 的直播对话中台：舞台页采集麦克风 → 本地做音频前处理 →
喂给云端 `/rtc`（一个 ASR→LLM→TTS 的**组合虚拟模型**，LLM 是决策核心）→ 下行语音播给观众；
同时一个后台「导演」（DSH 主 agent）在准备阶段展开素材、在直播中承接委托。
**磁盘是唯一真源**，页面永远没有自己的状态副本。

---

## 1. 三个人

| 角色 | 实现 | 职责 | 权威边界 |
| --- | --- | --- | --- |
| **王哥**（主播） | 舞台页 `frontend/src/views/stage` + 麦克风/摄像头 | 说、听、被直播工具捕获 | 语义、意图、业务 persona |
| **半拍**（对话引擎） | 云端 `/v1/tools/rtc`，经 `agentic_rtc/` 适配 | 「听—想—说」，话轮决策 | 音频时序、轮次身份、取消边界、会话内 history |
| **导演**（主 agent） | `app/brain/`（DSH headless，三级兜底） | 准备阶段展开、暗线问答、承接委托 | 能力目录、任务执行、跨会话上下文 |

关键认知：**`/rtc` 不是一个纯 voice 引擎**。v5 起 LLM 是「对话决策核心」，每句输入都过一个
决策点，回复分 `none` / `inline` / `stream` 三态（详见 [`rtc-protocol.md`](rtc-protocol.md)）。
这就是 `agentic_rtc/` 这个包名的由来：它承载的是「有自主决策能力的 RTC」，不是「RTC 外面
套个 agent」。

---

## 2. 目录结构

```text
Live/
├── server.py              # 入口：aiohttp app 组装（薄壳，只绑路由、起生命周期）
├── live.py                # CLI（导演/运维命令行，全走 HTTP，不直连引擎）
├── monitor.py             # 监控脚本
├── vision.py              # 视觉（已停用：摄像头 → 画面描述链路拆除，模块保留）
├── audit.py               # 全量自检脚本
│
├── agentic_rtc/           # ★ /rtc 智能对话引擎适配层（原 voice/，2026-12 更名+拆包）
│   ├── ports.py           #   VoiceEngine 端口协议 + 事件流 dataclass
│   ├── protocol.py        #   /rtc wire 协议唯一真源（事件名/finish code/features/相位）
│   ├── registry.py        #   工厂表：换引擎只改一行配置
│   ├── adapters/          #   xknot_rtc（云端）· local_say（兜底）
│   └── mock_server.py     #   协议替身服务（无云端时回归/联调用）
│
├── app/
│   ├── config.py          # 配置单点（惰性读 env）
│   ├── state.py           # 场次状态唯一真源（磁盘 + fcntl 锁 + rev 单调）
│   ├── runtime.py         # 进程内活状态 CTX
│   ├── bus.py             # pub/sub：SSE + WS 广播
│   ├── audio/             # ★ 本地音频 DSP（原 voice/ 拆入）
│   │   ├── mic.py         #   麦克风帧协议 + MicIngest（拆帧/体检）
│   │   ├── enhance.py     #   AGC + 谱减 + 静音门（上行前处理）
│   │   ├── vad.py         #   本地端点判定（silero/energy/off）
│   │   ├── peaks.py       #   波形环（电平观测）
│   │   ├── pushtap.py     #   逐帧留证（观测台对拍）
│   │   └── dsp.py         #   rms/resample/frame_dbfs/NoiseGate
│   ├── turn/              # 轮次编排（对话引擎核心）
│   │   ├── rtc.py         #   rtc_loop：一条常开流 + 回合/委托
│   │   ├── ws.py          #   ws_handler：接入与上下行
│   │   ├── session.py     #   半双工门控 Session + gated()
│   │   ├── engine.py      #   引擎实例按场次常驻
│   │   ├── core.py        #   emit/广播/字幕等共用
│   │   └── hub.py         #   ★ 会话 lane 路由：进程内所有引擎连接唯一出口
│   ├── brain/             # 主 agent 抽象（导演）
│   │   ├── dsh.py         #   DSH headless（主，自带搜索/抓取）
│   │   ├── rtc_plan.py    #   RTC PLAN 模式兜底（从 registry 拿地址）
│   │   └── local.py       #   纯本地兜底（材料/笔记/记忆/时间/画面）
│   ├── director/          # 导演编排（准备阶段展开）
│   └── http/              # 路由：stage.py（状态/素材/场次）· voice.py（语音控制端点）
│
├── show/                  # 数据与 prompt 侧：recorder/brief/distill/memory/notes/…
├── prompts/               # 人设/任务/skill（措辞改文件，不碰代码）
├── frontend/              # Vue 3 前端：stage（舞台）/console（控制台）/observe（观测台）
└── docs/                  # 本文档
```

**依赖方向单向**：`http → turn → (audio, director) → (agentic_rtc, brain) → show/prompts`。
`show/` 只做数据与 prompt，**永不** import `app` 编排层、`agentic_rtc`、`server`、`live`。

---

## 3. 分层与数据流

```
[浏览器·薄]  stage / console / observe  ──HTTP/WS/SSE──▶  server.py（路由组装）
                                                              │
          ┌───────────────────────────────────────────────────┼────────────────────┐
          ▼                                                   ▼                    ▼
    app/turn/ 轮次编排                                   app/director/         app/http/
    （半拍该说啥、何时打断/递话）                        （准备阶段展开）      （状态/素材/场次）
          │                                                   │
          ▼                                                   ▼
    agentic_rtc/ 引擎(RTC)                               app/brain/ 主agent(DSH)
    「半拍」台上说                                        「导演」后台判断
          │                                                   │
          └───────────────────┬───────────────────────────────┘
                              ▼
                    show/ + prompts/（场次/简报/记忆/人设）
```

一轮对话的端到端链路（详见 [`audio-pipeline.md`](audio-pipeline.md)）：

```
麦克风 48k → AEC/NS → 降采样 16k → WS 帧(640B) → 拆帧/体检
  → AGC + 谱减 + 静音门(-42dBFS) → 本地 VAD 判端点 → rtc_q
  → /rtc：ASR 转写 → finish_text → LLM 决策(none/inline/stream)
  → llm.delta/音频(24k) → 舞台页播放队列(48k) → 扬声器
```

---

## 4. 四条硬约束

1. **同一 token 只允许一条 RTC 会话**（v5 起按 `(api_key, conversation_id)` 可跑多场，
   但仍由 `app/turn/hub.py` 唯一出口管理，旁路不裸连）。
2. **本地 VAD 判「说完」，云端 LLM 判「答不答」**：`finish_text` 只交转写，轮次由服务端
   `session.state responding` / `response.created` 开启（`none` 决策静默，不造假回合）。
3. **assist 委托不堵主链**：`assist.request` 交后台任务，等待期由 `deadline_ms`/`LIVE_KEEPALIVE`
   顶住，超时/打断不杀进程（结果写 `research.jsonl` 下轮回注）。
4. **录音 / 状态写盘失败不影响直播**：磁盘是唯一真源，但写失败降级不抛。

---

## 5. 会话 lane

`app/turn/hub.py` 是进程内所有引擎连接的**唯一出口**。一场直播不是一条会话，而是按用途分的
多条 lane，每条带稳定派生的 `conversation_id`。详见 [`sessions-and-state.md`](sessions-and-state.md)。

| lane | conversation_id | 用途 |
| --- | --- | --- |
| `talk` | `<场次 id>` | 主对话（rtc_loop） |
| `listen` | `<场次 id>-listen` | 聆听/翻译（translate_loop） |
| `plan` | `<场次 id>-plan` | 文本提炼（brain/rtc_plan） |
| `say` | `<场次 id>-say` | 临时 TTS/递话 |
| `preview` | `<场次 id>-preview` | 音色试听 |

---

## 5.5 半拍头像状态机（face）

舞台页的半拍头像（`frontend/src/lib/face.ts`）讲的是**「半拍的心思」——RTC 话轮决策**，
不是音量；音量（电平）交给 `.wave` 波形条表达，两者分工。状态由 `app/turn/rtc.py` 的
引擎事件透传 → `useVoice.waveMode` → `wave.setMode` → `face.setState` 逐层驱动：

| 状态 | 含义 | 触发（服务端事件） | 持续 |
| --- | --- | --- | --- |
| `idle` | 待机 | 无活动 | 持续 |
| `listen` | 聆听王哥 | `ai_done` 后 / `session.state.phase=listening` | 持续 |
| `think` | 思考 | `turn.state=start`（应答王哥） | 持续 |
| `speak` | 说话 | `ai_text`（有下行音频） | 持续 |
| `delegate` | 求助导演查资料 | `session.state.phase=awaiting` | 持续 |
| `decide` | 听了、想了、决定不接话 | 判 none 超时（`decision_grace`） | ~1.4s 瞬态 |
| `interrupted` | 被打断 | `response.canceled` | ~0.8s 瞬态 |
| `proactive` | 主动递话/自述 | `turn.state=start, reason=proactive` | ~0.9s 瞬态 |

**关键取舍**：

- 头像与波形条**分职**：波形条管电平，头像管决策语义。`delegate`/`decide`/
  `interrupted`/`proactive` 是「音频波形表达不了、只有 RTC 决策层知道」的信息，
  这正是头像区别于音量计的立身之本。
- **瞬态 vs 持续态**：`delegate`/`think` 会停留几秒到几十秒，适合上头像主形态；
  `decide`/`interrupted`/`proactive` 是 <1s 的一瞬，由前端 `setTimeout` 兜底回退
  （`interrupted`→`listen`、`decide`→`listen`、`proactive`→`think`），避免卡死。
- 新帧透传在 `app/turn/rtc.py`：`phase`（`session.state.phase`）、`decide`
  （判 none 超时）、`interrupted`（`response.canceled`）、`turn.reason`（递话/自述）。

---

## 6. 文档索引

- [`rtc-protocol.md`](rtc-protocol.md) —— /rtc v5 智能协议与话轮生命周期
- [`sessions-and-state.md`](sessions-and-state.md) —— 状态机与会话 lane
- [`audio-pipeline.md`](audio-pipeline.md) —— 音频链路与上行前处理
