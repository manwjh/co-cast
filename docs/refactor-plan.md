# 后端重构方案（方案稿，未动代码）

> 状态：仅设计。所有代码、目录、prompt 保持原样，待王哥确认后再按阶段落地。
> 目标：**纯 Python、模块化**，把「对话类交互软件」的后端边界坐实，前端保持薄壳。

---

## 1. 结论先行

这个仓库已经在事实上长成了目标架构，缺的是**边界坐实**，不是推倒重写：

| 目标组件 | 现状 | 结论 |
|---|---|---|
| 现场 mic / speak / 音频前处理 | `audio_server.py`（DSP + 门控）+ `voice/enhance.py` + `voice/mic.py` | 已有，但和会话编排混在同一个上帝模块里 |
| `/tools/rtc`（快问快答 / 深度思考 / 工具求助） | `voice/adapters/xknot_rtc.py` 已封装进 `Mode` + `Capabilities` + `agent`/`auto_deep` | 已干净，**不需要再抽象一层「模式」** |
| DSH 做主 agent | `show/dsh_director.py` + `show/director.py` | 已落地，但**没走 port**，散在 4 处 |
| 控制页 / 直播页是前端 | `index.html` / `console.html` / `observe.html` + `app.js` 等 | 已分离，保持不动 |

重构的实质动作只有两类：**拆上帝模块** + **给主 agent 补 port**。

---

## 2. 现状盘点（准确边界）

### 2.1 已经做对、保持不动的部分

- `voice/ports.py` —— `VoiceEngine` Protocol + `Capabilities` + 事件流。应用层不 import 厂商 SDK。
- `voice/registry.py` —— 工厂表决定「用哪个引擎」，换引擎只加一行。
- `voice/adapters/xknot_rtc.py` —— 把 `/v1/tools/rtc` 的三种能力收在一个 WS 适配器里：
  - 快问快答 vs 深度思考 = `session.config` 的 `auto_deep` + `fast_max_tokens` / `deep_max_tokens`
  - 工具求助 = `agent.delegate` 事件 → `tool_result(call_id, content)`
  - 带外纠偏 = `inject` / `interrupt_http`
- `show/state.py` —— 场次状态唯一真源（文件 + `fcntl` 锁 + `rev` 单调）。**设计保持，位置迁到 `app/state.py`**。
- `show/runtime.py` —— 进程内活状态 `CTX`（有 `reset`、有「单 token 单会话」不变量）。**设计保持，位置迁到 `app/runtime.py`**。
- `show/config.py` —— 配置单点。**随 state/runtime 一并迁到 `app/config.py`**（横切基础设施，非数据）。
- `show/compose.py` + `prompts/` —— 人设 / 任务 / skill 外置为 Markdown，措辞改文件不碰代码。
- `show/` 数据侧（`recorder` / `brief` / `distill` / `memory` / `notes` / `hotwords` / `topics` / `schema` / `attribution`）整体职责清晰。

### 2.2 渗漏点（本次要治的）

1. **`audio_server.py` 是上帝模块（约 2730 行）**，混了五类职责：
   - 上行音频 DSP：`rms` / `resample` / 噪声门 / 前处理挂接
   - 半双工门控状态机：`Session`
   - 轮次编排：`rtc_loop` / `_pump` / `translate_loop` / `nudge` / `_schedule_handoff` / `idle_watch`
   - 导演编排：`director_watch` / `_director_evaluate` / `_director_kick` / `_director_inject` / `_director_hush`
   - WS / HTTP 路由：`ws_handler` + 一堆 endpoint

2. **「主 agent」没走 port**。大脑（DSH）散在四处，调用方式不统一：
   - `show/director.py`（门面：`reply` / `describe_image` / `answer` / `decide`）
   - `show/dsh_director.py`（DSH headless CLI 包装）
   - `show/distill.py` 的 `_brain`（DSH → RTC PLAN 兜底）
   - `show/delegate.py`（本地兜底，无 LLM）
   
   对比 `voice/`：语音引擎有 Protocol，大脑没有——这是不对称的，也是本次重构最核心的一处。

3. **反向依赖 / 硬编码**：
   - `audio_server._broadcast` 里有 `from server import _publish`（延迟 import 规避循环）。
   - `show/distill._run_plan` 硬编码 `uri = "wss://llmworld.net/v1/tools/rtc"`，绕过了 `voice/registry.py`。
   - `show/distill._run_plan` 从 `live import _creds`（域代码反着 import CLI 模块）。

4. **两个状态真源**：`server.STATE`（版面渲染态：scene/card/ai/camVisible）与 `show.state`（场次态：phase/muted/work）靠 `_snapshot()` 手工合并。分工写在注释里，但脆。

---

## 3. 目标结构

依赖方向固定为**单向**：`http → turn → (audio, director) → (voice, brain) → show/compose`。
`show` 只做**数据与 prompt**，**永远不 import `turn` / `http` / `server` / `live`，也不 import `app` 的编排层**。
状态与配置是横切基础设施，收在 `app/` 顶层（`state.py` / `runtime.py` / `config.py`）。

```text
Live/
├── server.py            # 入口 + aiohttp app 组装（薄壳：只绑路由、起生命周期）
├── live.py              # CLI（薄客户端，保持）
│
├── app/
│   ├── config.py        # 配置单点（迁移自 show/config.py）
│   ├── state.py         # 场次状态唯一真源（迁移自 show/state.py，接口不变）
│   ├── runtime.py       # 进程内活状态 CTX（迁移自 show/runtime.py，接口不变）
│   ├── bus.py           # pub/sub：SSE + WS 广播（消灭 server↔audio_server 反向 import）
│   ├── http/
│   │   ├── stage.py     # 舞台状态 / 素材 / 场次 / 上传 / 链接
│   │   └── voice.py     # 语音控制端点（health/interrupt/phase/mute/hold/subtitle/busy/nudge/mic.wav/session）
│   │
│   ├── audio/           # 上行前处理（纯函数，无 IO，最易测）
│   │   ├── dsp.py       # rms / resample / 噪声门
│   │   └── ingest.py    # MicIngest（帧头拆解 / 体检 / 留证）
│   │
│   ├── turn/            # 轮次编排（对话引擎核心）
│   │   ├── session.py   # 半双工门控 Session + gated()
│   │   ├── rtc.py       # 常开流 rtc_loop / 端点判定
│   │   ├── pump.py      # 临时会话 _pump（递话 / 自述 / 回执）
│   │   ├── translate.py # 聆听专职会话 translate_loop
│   │   ├── handoff.py   # _schedule_handoff / nudge / idle_watch
│   │   └── ws.py        # ws_handler（帧 / 文本 / 视觉 / 打断 / speak）
│   │
│   ├── director/        # 导演编排（建立在 brain 之上）
│   │   ├── orchestrate.py  # director_watch / _director_evaluate / _director_kick
│   │   ├── channel.py      # inject / interrupt / hush 带外通道
│   │   └── context.py      # _director_context / _brief_mainline
│   │
│   └── brain/           # 主 agent 抽象（本次新增，对齐 voice/ports.py）
│       ├── ports.py     # Brain Protocol
│       ├── dsh.py       # DSH headless adapter（迁移自 show/dsh_director.py）
│       ├── rtc_plan.py  # RTC PLAN 兜底（迁移自 distill._run_plan，走 registry 拿地址）
│       └── local.py     # 本地兜底（迁移自 show/delegate.handle）
│
├── voice/               # 引擎 port + registry + adapters（不动）
├── show/                # 数据与 prompt 侧：recorder / brief / distill / memory / notes / hotwords / topics / schema / attribution / prep / compose
└── prompts/             # 人设 / 任务 / skill（不动）
```

### 3.1 迁移连带项（state/runtime 搬走时必须一并处理）

1. **`config.py` 一起搬到 `app/config.py`**：`state.py` 现在 `from .config import cfg`，`config.py` 又被 `server` / `live` / `audio_server` / `voice` / `show` 全量引用——它和 `state` 同属横切基础设施，不属于数据。搬走后 `show/*` 改 `from app.config import cfg`，import 改动是机械的。
2. **`state ↔ attribution` 的延迟 import 关系**：`state.update()` 末尾会 `from . import attribution → _at.invalidate()`（归属缓存随状态失效），`attribution` 又读 `state`。搬走后 `app/state.py` 延迟 `from show import attribution`、`show/attribution.py` 延迟 `from app.state import read`，都是函数内延迟 import，无模块级环，但**必须保持延迟**，不能顺手改成顶层 import。
3. **`show/` 内的相对 import 要全部显式化**：从 `from .state import ...` 改成 `from app.state import ...`，避免「数据侧反向依赖编排层」的假象。

### 3.1 `brain/` 的 port 示意（对齐 `voice/ports.py`，非最终代码）

```python
# app/brain/ports.py —— 示意
class Brain(Protocol):
    name: str
    caps: Capabilities          # owns_search / vision / plan ...
    async def plan(self, prompt: str) -> str: ...          # 提炼简报/总结（慢活）
    async def answer(self, task: str, ctx: str) -> str: ...# 暗线问答
    async def decide(self, context: str) -> str: ...       # 导演判断（介入 or 无）
    async def describe_image(self, path: str, ctx: str) -> str: ...
```

实现链（保持现有三层优先级不变）：

```text
dsh.py（主，DSH headless，自带搜索/抓取）
  └─ 失败 → rtc_plan.py（RTC PLAN 模式，从 registry 拿 uri/token）
       └─ 失败 → local.py（纯本地：材料/笔记/记忆/时间/画面）
```

这样「导演 = 主 agent」就从散在 4 处的调用，收敛成一个可替换的 `Brain` 实现，换主 agent（比如以后换模型 / 换平台）只改一行注册，和 `voice/registry.py` 同构。

---

## 4. 数据流（心智模型，两层智能）

```
[前端·薄]  index/console/observe  ──HTTP/WS──▶  server.py（路由组装）
                                                     │
                 ┌───────────────────────────────────┼───────────────────────┐
                 ▼                                   ▼                       ▼
           turn/ 轮次编排                      director/ 导演编排          app/http 路由
           （半拍该说啥、               （观察整场，决定要不要           （状态/素材/场次/上传）
            何时打断/递话）                带外递话给半拍）
                 │                                   │
                 ▼                                   ▼
            voice/ 引擎(RTC)                     brain/ 主agent(DSH)
           「半拍」台上说                      「导演」后台判断
                 │                                   │
                 └───────────────┬───────────────────┘
                                 ▼
                          show/ + prompts/
                        （场次/简报/记忆/人设）
```

- **半拍**（`voice`）：台上语音 agent，负责「听 → 说」，走 `/tools/rtc` 常开流。
- **导演**（`brain`）：后台主 agent，负责「判断 / 调度 / 带外纠偏」，走 DSH。
- **turn**：把前两者接起来的对话状态机（何时闭麦、何时扣扳机、何时递话）。
- **director**：建立在 `brain` 之上的编排逻辑（事件触发 + 心跳兜底）。

---

## 5. 红线（重构必须守住，任一破坏即回滚）

1. **保持单进程 asyncio，不上微服务**。「一个进程一个端口」是刻意正确的简化，模块化是**代码内分层**，不是进程间拆分。
2. **半双工门控不变量**：
   - 她说话时麦克风不听（所以不需要 AEC）
   - 关门后留 350ms 扬声器混响尾巴
   - 打断 = `play_end(force)` + `cut` + `engine.cancel`
3. **单 token 单会话**：任何地方不许绕过 `get_show_engine()` 另开引擎会话，否则会把正在跑的直播语音踢断。
4. **引擎会话按场次常驻**：刷新页面不丢上下文，换场次才关旧会话。
5. **leader 选举**：只有 `role=stage` 的页面接管引擎；多标签只同步画面。
6. **`show.state` 唯一真源**：`rev` 单调、`fcntl` 锁、`_touch` 敲门，写路径唯一。
7. **上行前处理默认开**：`AUDIO_ENHANCE` 默认 spectral；`off` 只关谱减/AGC/门控这一层，帧级静音门默认 -42 dBFS（带 3 dB 回滞 + 100ms 拖尾）仍生效。前处理/门控**按连接隔离**（`Session` 级实例，不跨页共享）。
8. **prompt 措辞只迁移不改语义**：`prompts/` 文本原样搬，不趁机改人设。

---

## 6. 非目标（明确不做）

- 不上微服务 / 多进程 / 消息队列。
- 不重写 `voice/` 引擎抽象（已经是对的）。
- 不为「快问快答 / 深度思考 / 工具求助」新建「模式」抽象（已被 `Mode` + `Capabilities` + `agent`/`auto_deep` 覆盖）。
- 后端不引入新依赖（保持 `aiohttp + numpy + websockets`）。

> 前端 Vue 化是另一条线，见 §9。后端「纯 Python」与前端「Node 工具链」互不影响：Vite 只产出纯静态文件，`server.py` 仍只做 Python 托管。

---

## 7. 落地顺序（每阶段独立可交付、可回滚）

| 阶段 | 动作 | 风险 | 守护 |
|---|---|---|---|
| P0 | 抽 `app/bus.py`，消灭 `from server import _publish` 反向 import | 低 | SSE 订阅者测试 |
| P0.5 | `state.py` / `runtime.py` / `config.py` 迁到 `app/`（机械 import 改动 + 保持 `state↔attribution` 延迟 import） | 低 | 全量 pytest |
| P1 | 抽 `app/audio/`（dsp + ingest 纯函数） | 低 | `test_enhance` / `test_vad` / `test_mic` |
| P2 | 抽 `app/turn/`（Session + rtc_loop + ws_handler） | 中 | `test_voice*` / `test_flow` / `test_engine` |
| P3 | 建 `app/brain/` port，迁移 director / distill / delegate，**拔掉 `wss://llmworld.net` 硬编码和 `from live import _creds`** | 中 | `test_prompts`（RUN_DSH）/ `test_console` |
| P4 | 抽 `app/director/` 编排 | 中 | 直播 smoke |
| P5 | 抽 `app/http/`，`server.py` 变成薄壳 | 低 | 路由自检 `_selfcheck` |

每阶段完成后的验收：

```bash
python3 server.py          # 起得来，_selfcheck 通过
pytest -q                  # 全绿
python3 live.py doctor     # 健康
# 一次真实对话 smoke：开播 → 说话 → 回复 → 打断 → 收播
rg 'from (server|live) import' app/ show/ voice/   # 空结果（反向依赖清零）
```

---

## 8. 已拍板

1. **顶层目录 = `app/`**（与 `voice/`、`show/` 并列），容纳 `bus` / `http` / `turn` / `audio` / `director` / `brain`。
2. **`state.py` / `runtime.py` 迁到 `app/`**（连带的 `config.py` 一并迁），`show/` 只留数据与 prompt 侧。

> 后续若发现还有未决项，回到本节补记。

---

## 9. 前端 Vue 化（王哥追加 · 2026-12-02）

### 9.1 决策

- **Vue 3 + Vite + TypeScript**。
- **三页一次性重写**：`stage`（舞台/直播前台）/ `console`（控制台）/ `observe`（观测台）。
- **前端目录 = `frontend/`**（与后端 `app/` 并列，避免撞名）。
- 状态管理用 **Pinia**，替代现有「`S` 对象 + 手动 DOM + BroadcastChannel」。
- 三页各自独立 entry，共用 `src/lib` / `src/api` / `src/stores` / `src/components`。

### 9.2 目录

```text
frontend/
├── index.html              # Vite 入口
├── vite.config.ts          # 三个页面 entry + 开发代理到 8765
├── package.json
├── tsconfig.json
└── src/
    ├── main.ts             # 按路由/入口挂载对应 view
    ├── lib/                # 浏览器原生能力，不进 Vue 组件
    │   ├── voice-client.ts # 采集/播放/AEC（AudioWorklet），照搬 voice-client.js 语义
    │   └── face.ts         # Canvas 人脸动画，照搬 face.js
    ├── api/                # 通信层 + 类型（对齐后端既有契约）
    │   ├── http.ts         # /__state /__stage /__prep /__upload ...（fetch 封装）
    │   ├── ws.ts           # /ws?role=stage 语音通道（onAsr/onTurn/onAiText/onTranslation...）
    │   ├── sse.ts          # /__events 状态流
    │   └── types.ts        # 状态/事件/素材/场次的 TS 类型
    ├── stores/             # Pinia：stageState / prepState / mediaState ...
    ├── views/
    │   ├── stage/          # 直播前台
    │   ├── console/        # 控制台
    │   └── observe/        # 观测台
    └── components/         # 跨页组件（AI 面板、素材、卡片、转录窗...）
```

### 9.3 硬约束（前端重构红线）

1. **`voice-client`（AEC 采集/播放）和 `face`（Canvas）是浏览器原生能力，不进 Vue 组件**——作为独立模块保留，用 composable 薄包一层。AEC 参考信号、AudioWorklet、播放必须在舞台页同一上下文，这些是物理约束，不是样式问题。
2. **后端对外接口不变**（HTTP 路由 / SSE `/__events` / WS `/ws` 事件名与字段一律照旧），前端 TS 类型以**现有 `server.py` + `audio_server.py` + `app.js`/`voice-client.js` 的契约**为准，不是新发明接口。
3. **帧头协议一致**：`MIC_MAGIC=0xA7`、`FLAG_CLIENT_ZERO=0x01`、`FRAME_BYTES=640` 与后端 `voice/mic.py` 严格一致，迁移不改位。
4. **`?role=stage` / `?control=1` / `?ratio=` / `?cam=` 等 URL 参数语义保持**——`live.py open` 和 bookmark 靠它们开窗口。

### 9.4 部署（渐进）

- 开发：`vite dev`（proxy `/`、`/ws`、`/__events` → `127.0.0.1:8765`）。
- 生产：`vite build` → `frontend/dist/`；`server.py` 优先托管 `dist/`，不存在则退回旧静态文件（渐进迁移，直到三页全部迁完再删旧文件）。
- `live.py open` 打开的是 `http://localhost:8765/`，指向 `dist/` 或旧文件，无需改 URL。

### 9.5 落地顺序

| 阶段 | 动作 | 守护 |
|---|---|---|
| F1 | 搭 Vue3+Vite+TS 脚手架（三 entry + proxy） | `npm run build` 通过 |
| F2 | 抽共享层 `api/`（http/ws/sse + types）+ 迁移 `voice-client`/`face` 到 `lib/` | TS 编译 + 类型对齐旧契约 |
| F3 | 舞台页 `stage` 重写（先跑通核心直播前台） | 一次真实对话 smoke |
| F4 | 控制台 `console` 重写 | 控制台功能逐项对拍 |
| F5 | 观测台 `observe` 重写 | 只读观测对拍 |
| F6 | `server.py` 托管 `dist/` + `live.py open` 适配 | 新旧静态文件共存验证 |
