# co-cast · 系统架构

> 一个直播中台：三个人同框，一个磁盘真源，一条对话协议。
> **王哥（主播）· 半拍（/rtc 智能对话引擎）· 导演（DSH 主 agent）**

---

## 0. 一句话

`co-cast` 是**单进程 asyncio** 的直播对话中台：舞台页采集麦克风 → 本地做音频前处理 →
喂给云端 `/rtc`（ASR→LLM→TTS 的**组合虚拟模型**，LLM 是决策核心）→ 下行语音播给观众；
同时一个后台「导演」（DSH 主 agent）在准备阶段展开素材、在直播中承接委托。
**场次状态以磁盘为唯一真源**，页面只持有连接级/视觉级的临时候选状态。

---

## 1. 三个人

| 角色 | 实现 | 职责 | 权威边界 |
| --- | --- | --- | --- |
| **王哥**（主播） | 演播室页 `frontend/src/views/studio` + 麦克风/摄像头 | 说、听、被直播工具捕获 | 语义、意图、业务 persona |
| **半拍**（对话引擎） | 云端 `/v1/tools/rtc`，经 `agentic_rtc/` 适配 | 「听—想—说」，话轮决策 | 音频时序、轮次身份、取消边界、会话内 history |
| **导演**（主 agent） | `app/brain/`（DSH headless，三级兜底） | 准备阶段展开、暗线问答、承接委托 | 能力目录、任务执行、跨会话上下文 |

关键认知：**`/rtc` 不是一个纯 voice 引擎**。LLM 是「对话决策核心」，每句输入都过一个
决策点，回复分 `none` / `inline` / `stream` 三态（详见 [`rtc-protocol.md`](rtc-protocol.md)）。
`agentic_rtc/` 承载的是「有自主决策能力的 RTC」，不是「RTC 外面套个 agent」。

### 1.1 两种委托，一套底座

王哥在准备阶段发的每段材料，和半拍在直播中的 `assist.request`，本质是同一件事：
**把一件自己干不了的事交给导演**。两者共用 `app/brain/ask()`（DSH 主、RTC PLAN 兜底）、
同一份调用账本、同一路 SSE `director` 事件。

差别只在产物和收口方式，不在调用形态：

| | 王哥的委托（准备） | 半拍的委托（直播） |
| --- | --- | --- |
| 产物 | 四节展开建议，写回 `prep.jsonl` 给人看 | 一段客观事实。旧契约回传 `assist.result`；pull 契约（`features=assist.pull`）正文存 `delegations/`、只回 `assist.done` 摘要，按 `assist.fetch` 取正文。两种都落 `research.jsonl`（本轮知识库） |
| 收口 | 不杀在跑的；连发的多条并成一次，跑完再带最新快照补一次 | 不杀进程，转后台查完为止（显式 `assist.canceled` 才会取消；§4 硬约束 3） |
| 入口 | 打字 / 上传 / 链接 → `app/director/orchestrate.dispatch()` | `assist.request` → `app/turn/assist.py::AssistManager.run` |

共同约定：**一次委托 = 一次 DSH**。别再为某一边拆成多次调用——分节调用是
PLAN 时代（单次 ~300 字上限）的遗留，DSH 主路径没有这个限制。

### 1.2 本轮知识库：先查库，再联网

半拍的委托常是同类问题的重复（指数、天气、比分）。每次从零联网：慢、贵，而且
同一个事实两次查出两个数，台上就打架。所以每场现场攒一份知识库：

| 层 | 位置 | 作用 |
| --- | --- | --- |
| 收料 | `sessions/<id>/` 的 `research.jsonl` / `brief.md` / `prep.jsonl` / `notes.jsonl` | 磁盘真源，不另建缓存 |
| 查 | `show/knowledge.py::block(task)` | 按这一问的词把相关材料排前，拼进导演 prompt 最前面 |
| 存 | `show/knowledge.py::remember()` | 导演查回的结论写回 `research.jsonl`；同样的答案不再写第二遍 |

块里的标签就是可信度：`查` / `简报` 可直接引用，`准备` 是王哥给的材料，
`笔记·来源存疑` 只作线索（本地兜底也不会拿它当答案）。

`handle_delegate` 固定三步：

1. **先取库**：`knowledge.block(task)` 拼进 `director_answer` 的第一段；
2. **再委托**：导演有库直接用；库里没有、或实时数据已过时（块里带「几分钟前」），才联网搜；
3. **存回去**：结论按**发起委托那一刻**的场次落盘（跨场次返回也不串场），并补进下一轮提示。

降级边界：库读失败/写失败都不阻断委托与直播——这一次只是没有库可用。
库里已有的结论在本地兜底（`app/brain/local.py`）也优先于「查不了」。

### 1.4 委托 pull：正文留端侧，按需取

`/rtc` 的委托有两种收口方式，端侧按协商结果二选一（旧路径永不删）：

- **inline（旧）**：`assist.result {id, content}` —— 正文直接回给 /rtc；
- **pull（新）**：`assist.done {id, status, summary, size_bytes, expires_at}` 只回
  有界摘要；正文写 `sessions/<id>/delegations/<id>.txt`，索引写 `delegations.jsonl`，
  /rtc 要细节时发 `assist.fetch`，端侧按 `offset/max_bytes` 切一段
  `assist.content`（3 秒内必回，快路径不排长任务后面）。

几条硬规则：

- **先落库再 done**：索引写成功才算「可取」；
- **显式 canceled 才是终态**：停任务 + 删正文 + 回 `done(canceled, revision+1)`；
  turn 结束/打断/超时照旧不杀任务；
- **重连补报**：最近 10 分钟未过期、且尚未被 fetch 取回的 ok done 重发（同一 conversation_id），/rtc 按 id+revision 去重；
- **正文不进日志**：只打 id/status/字数/字节数。

详见 [`rtc-protocol.md` §5.1](rtc-protocol.md)。

### 1.5 端侧感知：SessionView 与自动翻图

导演的每次委托都是**一次新的 DSH 会话**（`dsh --json` 一次性调用），不记得上一单。
所以「现在讲到哪、刚才说了什么、有什么还没答」由端侧维护，按任务切一小段随
prompt 带过去（`view.slice_for()`，≤600 字，追加在准备记录之后）。

| 模块 | 作用 | 延迟 |
| --- | --- | --- |
| `show/view.py` | 最近 8 句、当前图/段、悬空问题；节流落 `sessions/<id>/view.json` | 微秒 |
| `show/slides.py` | 开播时把 outline/cards 编成带 cue 的 `slides.json` 与 PNG，注册素材带但不抢画面 | 秒级 |
| `show/cues.py` | 按 `slides.json` 的 cues 自动翻图；只认王哥定稿、只看下一张、只前进 | 毫秒 |
| `app/state.show_media()` | 自动翻图与控制台共用的上屏入口（校验 + scene + rundown 对齐） | — |
| `show/jobs.py` | DSH 调用账本：每次一单一行，按 kind 算 p50/p95（`GET /__jobs`） | — |

自动翻图的三条保命规则：**宁可停不可乱跳**（强 cue 一个就翻、弱 cue 要两个）、
**人接管优先**（手动切图/切版面 hold 30 秒）、**只前进不回退**。开关与参数
见 `.env.example` 的 `LIVE_AUTOCUE*`；离线调 cue 用 `tools/cue_replay.py`；
现场手动翻图用 `python3 live.py slide <n|next|prev|off>`。

### 1.6 点击焦点：鼠标下的物件 → 走过去站住

点一下演播室里的物件，数字人走到它附近并转身**面向观众**站住（不背对镜头）。
**只认点击**，不做悬停/轨迹追踪；动作不受直播阶段限制。

- **任何阶段**（`StudioApp.vue::startFocusWalk`）：走到物件附近 → 转身面向观众站住，
  红点只作标记；
- **直播阶段额外切到环视跟拍**：让人始终在画面里有位置；其他阶段保持当前机位。

分四层，相邻层之间只传数据：

| 层 | 位置 | 职责 |
| --- | --- | --- |
| 物件表 | `studio-scene.ts` 搭场景时 `registerFocus()` | 登记 id / 名字 / 类型 / 锚点；锚点取 `SCREEN_ZONE_CENTER`、`wallPlacement` 等几何，不另写坐标 |
| 焦点策略 | `studio-focus.ts`（纯逻辑，单测在 `tests/test_studio_focus.cjs`） | 方位角 → 身体/颈眼分摊、点击保持/淡出；无 three、无物件名 |
| 转身曲线 | `studio-turn.ts`（纯逻辑，单测在 `tests/test_studio_turn.cjs`） | 预备 → 最小 jerk 五次曲线正转 → 收势；具体参数以 `DEFAULT_TURN_SETTINGS` 为准，不在此写死 |
| 接线与仲裁 | `StudioApp.vue::updateFocus()` | 射线拾取 → 驱动 `setAvatarTransform / setAvatarLookAt / showFocusRing`；表演、排练、舞蹈期间让位 |

四条规则：

- **身体只转头眼补不到的那段**：`reachRad = 头 yaw + 眼 yaw`（由 `AVATAR_GAZE_LIMITS` 推出），
  剩下的交给身体，再按 `bodyCapRad`（默认 100°）夹取；单物件可用 `FocusTarget.bodyCapRad` 覆盖。
- **中区单独放宽到 130°**：中区在主播正后方，128° 身体 + 52° 颈眼才够 180°；代价是看中区时背对观众。
- **红点贴物件、不贴鼠标**：WebGL Sprite 画在物件锚点上，按距离缩放、朝相机偏移避免 z-fighting；
  3.5s 后 220ms 淡出。系统光标不进画面，直播工具采得到的是这层 WebGL。
- **不是转盘**：根节点转速带动脊柱滞后/侧倾、外侧脚垫步（`studio-avatar.ts`）；真正的「整段转身动画」
  仍没有素材，这一层是程序化过渡，不是关键帧。

### 1.7 全场时钟与语音段落

音频、转写、日志、记录要能对轴，靠两条：

- **原点固定**：场次开播时刻（`meta.started`）。`show/clock.py` 用 monotonic 推进，
  不受校时跳变影响；对外给 `t_ms()`（相对开播毫秒）、`now()`、`rel()`，`/__state`
  的 `clock` 是同一把尺子（`live_ms` 标出第一次进 live 的位置）。
- **帧带时刻**：客户端帧头 v2 = `magic|seq|flags|cap_ms`（页面 monotonic 毫秒），
  服务端首帧对齐到全场时钟，之后按帧长换算。VAD 收口时 `show/speech.py` 把这段
  写进 `sessions/<id>/speech.jsonl`，`user.said` 行带同一区间——「这句话对应哪段
  音频」可以直接反查。
- **随包给 /rtc**：`features=clock` 协商成功后（`hold` 可选；Live 默认用 `VOICE_FEATURES_REMOVE=hold` 移除），端侧把同一把尺子交给网关
  ——`clock.hello`（`origin_epoch_ms` + `client_mono_ms`）、15s `clock.ping`、
  每段 VAD 的 `audio.meta start/end`。服务端据此做打断切点（`played_ms`）和
  开口即停声（`hold`）。`capabilities.clock.enabled=false` 时一个时间帧都不发。

上行到 `/rtc` 与下行都默认 **Opus**（`?codec=opus&output_codec=opus`，一个二进制
帧一个包：上行 16 kHz / 20 ms，下行 48 kHz / 20 ms）；v6 实际编码看
`capabilities.audio.uplink/downlink`，请求与结果不一致会明确报错。PCM 路径为上行 16k、
下行 24k。帧内都没有元数据位，时间轴走同一条 WS 的控制帧，细节见
[`rtc-protocol.md`](rtc-protocol.md) §4.1 / §4.2 / §10。

### 1.8 演播室预设与内层世界

**演播室预设**是全局一份的 L1 真源（`.private/studio-presets.json`）：灯光 / 墙面 / 内层世界 /
机位表 / 画框；场次状态只记 `studioPreset`（选了哪套）。两个页面读同一份快照（`GET /__studio`
与 state 事件里的 `studioPresets`，rev 由预设库与内层世界库合成）。直播中（`live`/`pause`）
不换预设、不删在用的那套；正在用的那套只放行 `holo`，服务端强制；没在用的预设照常编辑。

**内层世界**只有一个库（`.private/holo-worlds.json`）：每条记录的 `kind` 是 `city`（程序化
天际线）/ `desert`（程序化沙丘）/ `glb`（模型，`/models/**.glb`），参数与配色都在记录上；
没有内置世界、没有隐藏表——删了就是没有，引用它的预设自动回落成关闭。三个入口：

- 设置面板「内层世界」下拉：选项来自世界快照（`studioPresets.holoWorlds`）；预设字段 `holo` 只认 `world:*`；
- HTTP：`GET /__holo/worlds`（含 `suppressed`）、`POST /__holo/world`（list/create/update/delete/apply）；
- MCP：`holo_world`（`app/turn/holo_tools.py` → `/__holo/world`，不在动作链路里）。

`holo-src/*.blend`（gitignore）+ 同名 `.json` 由 `app/holo_export.py` 用 Blender 无头导出到
`frontend/public/models/holo/auto/`，成功后自动登记/更新世界库里同 url 那条；GLB 世界删掉会记
`suppressed` 墓碑，重导不再自动复活；直播中不跑导出（`/__holo/glb` 的 `paused`）。
前端渲染在 `frontend/src/lib/studio-holo-world.ts`：GLB 用统一的全息着色器；摆放/缩放参数
`place`、`x/z`、`lift`、`yaw`、`scale`、`maxHeight`、`clips`；清空区只裁主持人前方的镜头走廊。

### 1.9 动作与 MCP（当前契约）

**作者语言（cue）**：`go` 走位（`center` / `arc(s 米)` / `along(米)` / `focus(id)`，可选
`camera`、`speed`、`face`）、`act`（`posture`: bow/salute、`gesture`: point/wave/open、`emotion`、
`duration`）、`wait {seconds}`、`stop`（前面的步骤照跑，之后的丢弃）。上限：8 步 / 单步位移 10 m /
单步等待 10 s。走位沿墙走道（半径 10 m，`s=0` 在正后方大屏中心，`|s| ≤ 25.98`），`speed` 0.6–2.0 m/s。
`camera`：`wide / ai / orbit / keep`；`face`：`audience / camera / {object:id} / keep`（缺省到位转向观众）。
`posture` 是固定节奏，`duration` 只对 `gesture / emotion` 生效。权威定义在
`app/turn/capabilities.py`、`app/turn/motion.py::normalize_cue`，DSH 的 cue 提示词在
`prompts/tasks/director_motion.md`。

**入口**：动作导演（回合尾一行 cue JSON，fire-and-forget）、HTTP `POST /__motion`（`normalize_cue` →
SSE `motion`）、MCP `mcp/motion_server.py` 的四个工具：`avatar_cue`（受理即返回；可选 `wait` 等到
终态，默认 20 s、上限 30 s）、`avatar_status`、`avatar_stop`、`holo_world`（走 `/__holo`，见 §1.8）。
`GET /__motion/status` → `{running, feedback(最近终态), pending(turn_id/steps/source/age_s/settled), avatar}`；
执行进度看 `pending.settled`。动作不按阶段门控；排练中 / 数字人未就绪（`not-ready`），或没有舞台/控制台接收方（`no-client`）时会拒绝，`POST /__motion` 返回 503。

---

## 2. 目录结构

```text
Live/
├── server.py              # 入口：aiohttp app 组装（只绑路由、起生命周期）
├── live.py                # CLI（导演/运维命令行，全走 HTTP）
├── audit.py               # 静态自检（语法/未定义/死代码/关键入口/端点/日志）
│
├── mcp/motion_server.py   # MCP stdio 服务（avatar_cue/status/stop + holo_world）
├── tools/blender/         # .blend 生成/导出脚本（export_holo / make_chip / make_pyramid）
├── agentic_rtc/           # ★ /rtc 智能对话引擎适配层
│   ├── ports.py           #   VoiceEngine 端口协议 + 事件流 dataclass
│   ├── protocol.py        #   /rtc wire 常量（事件名/finish code/features/相位）
│   ├── v6.py              #   v6 握手解析、能力构造、命令关联与卡带重绑
│   ├── registry.py        #   装配点：按配置造引擎（允许读 app.config）
│   ├── adapters/          #   xknot_rtc（云端）· local_say（本地 TTS 兜底）
│   └── mock_server.py     #   协议替身服务（无云端时回归/联调）
│
├── app/
│   ├── config.py          # 应用配置单点（惰性读 env）
│   ├── state.py           # 场次状态真源（磁盘 + fcntl 锁 + rev 单调）
│   ├── runtime.py         # 进程内活状态 CTX
│   ├── bus.py             # pub/sub：SSE + WS 广播
│   ├── audio/             # 本地音频 DSP
│   │   ├── mic.py         #   麦克风帧协议 + MicIngest（拆帧/体检）
│   │   ├── enhance.py     #   VAD + AGC + 谱减 + 门控（上行前处理）
│   │   ├── vad.py         #   端点判定（silero/energy/off）
│   │   ├── peaks.py       #   波形环（电平观测）
│   │   ├── pushtap.py     #   逐帧留证（观测台对拍）
│   │   └── dsp.py         #   rms/resample/frame_dbfs/NoiseGate
│   ├── turn/              # 轮次编排（对话引擎核心）
│   │   ├── rtc.py         #   rtc_loop：一条常开流 + 回合/委托
│   │   ├── pump.py        #   音频泵：VAD 段 / audio.meta / finish_audio
│   │   ├── watchdog.py    #   回合看门狗：只判「何时收尾」
│   │   ├── turnstate.py   #   当前回合状态（answering/id/时钟/awaiting）
│   │   ├── ws.py          #   ws_handler：接入与上下行
│   │   ├── session.py     #   回合状态 Session + gated()
│   │   ├── engine.py      #   引擎实例按场次常驻
│   │   ├── core.py        #   emit/广播/字幕等共用
│   │   ├── holo_tools.py  #   MCP 的 holo_world 工具（世界库 CRUD/apply）
│   │   └── hub.py         #   会话 lane 路由：进程内所有引擎连接唯一出口
│   ├── brain/             # 主 agent 抽象（导演）
│   │   ├── dsh.py         #   DSH headless（主，自带搜索/抓取）
│   │   ├── rtc_plan.py    #   RTC PLAN 模式兜底
│   │   └── local.py       #   纯本地兜底（材料/笔记/记忆/时间）
│   ├── director/          # 导演编排（准备阶段展开）
│   ├── studio_presets.py  # 演播室预设库（灯光/墙面/内层世界/机位表/画框，全局一份）
│   ├── holo_worlds.py     # 内层世界库（单库：city/desert/glb；校验/CRUD/墓碑）
│   ├── holo_export.py     # holo-src/*.blend → GLB 自动导出（Blender 无头）并登记世界库
│   ├── http/              # 路由：stage.py（状态/素材/场次）· voice.py（语音）· holo.py/studio.py（世界库/预设）
│
├── show/                  # 数据与 prompt 侧：recorder/clock/speech/brief/knowledge/memory/…
├── prompts/               # 人设/任务/skill（措辞改文件，不碰代码）
├── frontend/              # Vue 3 前端：studio（演播室）/console（控制台）/observe（观测台）
└── docs/                  # 本文档
```

### 依赖方向

主线：`http → turn → (audio, agentic_rtc, brain) → show/prompts`，不允许反向。

已知例外与冻结项（改动时要一并想清楚）：

- `agentic_rtc/` 的 `registry.py`、`adapters/xknot_rtc.py`、`adapters/local_say.py`、
  `mock_server.py` 读 `app.config`，`adapters/xknot_rtc.py` 另用 `show.logging_setup`；
  这些跨层引用已在 `lint_gate` 基线冻结，纯接口仍只放在 `ports.py` / `protocol.py`。
- `app/brain/rtc_plan.py` 引用 `app.turn.hub`：PLAN 也需要 lane 身份，并要检查
  「直播常开流在跑」。
- `show/director.py` 调用 `app.brain.ask`、`app.turn.capabilities`，`show/distill.py`
  调用 `app.brain.ask`：它们是「导演 prompt / 慢活 + 上层调用」的适配层，不是纯数据模块。
- `show/attribution.py`、`show/clock.py`、`show/slides.py` 在函数内惰性读 `app.state`；
  `show/cues.py` 直接读写 `app.state`（自动翻图与上屏入口共用它），并读 `app.config`。
  `app.state.update()` 反向调 `attribution.invalidate()`，没有导入期循环。
- `show/recorder.py`、`logging_setup.py`、`brief.py`、`memory.py`、`doctor.py`、
  `cues.py` 读 `app.config`：config 是共享叶子，不参与编排。

除以上例外，`show/` 不 import `app` 编排层 / `agentic_rtc` / `server` / `live`。

---

## 3. 分层与数据流

```
[浏览器·薄]  stage / console / observe  ──HTTP/WS/SSE──▶  server.py（路由组装）
                                                              │
          ┌───────────────────────────────────────────────────┼────────────────────┐
          ▼                                                   ▼                    ▼
    app/turn/ 轮次编排                                   app/director/         app/http/
    （半拍该说啥、何时打断/自述）                        （准备阶段展开）      （状态/素材/场次）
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
麦克风 48k → AEC/NS → 降采样 16k → WS 帧(648B，含 8B v2 帧头) → 拆帧/体检
  → VAD + AGC + 谱减 + 静音门(-42dBFS) → 端点 VAD 判「说完」→ rtc_q
  → /rtc：ASR 转写 → finish_text → LLM 决策(none/inline/stream)
  → llm.delta/音频(48k，默认 Opus；PCM 回滚 24k) → 舞台页播放队列(48k) → 扬声器
```

---

## 4. 五条硬约束

1. **同一个 `conversation_id` 只允许一条活连接**；一场直播按用途跑多条 lane
   （不同 `conversation_id`），但都由 `app/turn/hub.py` 统一出口管理，旁路不裸连。
2. **本地 VAD 判「说完」，云端 LLM 判「答不答」**：`finish_text` 只交转写，轮次由服务端
   `session.state responding` / `response.created` 开启（`none` 决策静默，不造假回合）。
3. **assist 委托不堵主链**：`assist.request` 交后台任务，等待期由 `deadline_ms`/`LIVE_KEEPALIVE`
   顶住，超时/打断不杀进程（显式取消除外；结果写 `research.jsonl` 下轮回注）。
4. **录音 / 状态写盘失败不影响直播**：写失败降级不抛。
5. **多标签只允许一个 leader 跑引擎/开麦/出声**；所有舞台页都通过同一份广播
   接收文本、阶段与回合状态，但音频二进制只发给 leader（否则两个窗口会双声）。

---

## 5. 会话 lane 与状态机

`app/turn/hub.py` 是进程内所有引擎连接的**唯一出口**。一场直播不是一条会话，而是按用途分的
多条 lane，每条带稳定派生的 `conversation_id`。

| lane | conversation_id | 用途 | 生命周期 |
| --- | --- | --- | --- |
| `talk` | 本场 `meta.conversation_id`（UUID） | 主对话（`rtc_loop`） | 按场次常驻，换场才关 |
| `listen` | `<conversation_id>-listen` | 聆听/翻译（`translate_loop`） | 跟随连接，刷新即续接 |
| `plan` | `<conversation_id>-plan` | 文本提炼（`brain/rtc_plan`） | 一次调用 |
| `say` | `<conversation_id>-say` | 临时 TTS / 手动自述 | 复用模块引擎 |
| `preview` | `<conversation_id>-preview` | 音色试听 | 一次调用 |

### 5.1 状态的三个层次

| 层 | 位置 | 形态 | 用途 |
| --- | --- | --- | --- |
| **场次态（真源）** | `app/state.py` → `.private/state.json` | `rev` 单调 + `fcntl` 锁 | phase/scene/muted/work/音色/翻译/话语权…，刷新/重启不丢 |
| **连接态（进程内）** | `app/runtime.py` → `CTX` | 内存 dict，有 `reset` | leader、当前会话、引擎实例、lane 句柄 |
| **页面视觉态（进程内）** | `app/http/stage.py` → `STATE` | 内存 dict，随进程消失 | camVisible / aiVisible / mirror / guides / cardIndex / ai 面板；刷新回默认 |

规则：**场次态以磁盘为准**；页面视觉态不是真源，`get_state()` 每次用磁盘态覆盖同名业务字段
（phase/scene/media/…），避免两份真源打架。

热路径只读缓存：`app/state.py:cached()` 提供 100ms 读透缓存，供 `is_muted()` /
`is_watching()` 这类每块音频都会问的数据面使用；`update()` 写完立即 `invalidate()`，
本进程写立即可见，外部 CLI 写最多晚 100ms。`phase` 属控制面，不走缓存。

### 5.2 回合状态机

> **轮次由服务端开启**，本地只做「已确认在回答」的执行记录。

```
聆听 listening ──finish_text──▶ 交转写 + 进 _pending_decision（宽限 2.5s）
                                    │
                    ┌───────────────┼────────────────┐
            none（静默）      session.state       response.created
            服务端不发事件      responding          （兜底路径）
                 │                │                  │
                 ▼                ▼                  ▼
            保持聆听，          begin_turn()      begin_turn()
            不开假回合          mark_responding   mark_responding
                                    │                  │
                                    └────────┬─────────┘
                                             ▼
                                     answering = True
                                     发文字(llm.delta) / 音频(AudioChunk)
                                             │
                              ┌──────────────┴──────────────┐
                         response.done                response.canceled
                         （正常收尾）                  （打断：truncated_text = 已播前缀）
                              │                              ▼
                              ▼                         emit(ai_cut) → end_turn()
                         end_turn() / ai_done          （已播前缀保留在页面）
```

`Session.turn_state` 有四个值：`listening` / `waiting` / `responding` / `awaiting`
（等待 `assist.result`）。`waiting` 表示「已发 finish_audio、等服务端开轮」。
`sess.busy()` 在等待/回答期间为真，
但它挡的是「再扣一次扳机」，**不是上行**——v6 是全双工，回答期间仍持续上行，由服务端
判定 barge-in（见 [`rtc-protocol.md`](rtc-protocol.md) §3.3）。

关键点：

- **`finish_text` ≠ 开一轮**：只记转写、发字幕、进 `_pending_decision`
  （`LIVE_DECISION_GRACE` 默认 2.5s）。过了宽限没有开轮信号，就当这句是
  `none`（空转/垫话），静默回到聆听。
- **`session.state phase`**：`responding` → 开轮；`awaiting` → `turn_state=awaiting`
  （保持 busy，等 `assist.result`）；`listening` → 收轮。
- **本地 VAD 不抢切流**：`speech_started` 不置 `cut` / `stop_play`，只有用户按「打断」
  或服务端 `response.canceled` 才切流（语义 barge-in）。

### 5.3 lane 规则

- 派生规则在 `show/recorder.py:lane_conversation_id()`：主对话用场次 meta 里的
  `conversation_id`，其它 lane 加固定后缀。
- **不带 `conversation_id` 的 `/rtc` 连接 = 云端新建一个会话**。新增旁路会话必须先
  在 `hub.LANES` 登记，并走 `HUB.spawn()`。
- 同一 `conversation_id` 只允许一条活连接，共用会互相 `replaced`（4001）。

### 5.4 刷新 = 续接，不是新建

```
页面刷新 → WS 重连 → 新 leader
        → talk   : 复用 SHOW["eng"]（stream_ready 就不重发配置）
        → listen : 关闭旧连接 → 用同一个 <conversation_id>-listen 重新握手
                   → 服务端回 session.created{resumed:true}
```

`/__health.lanes` 直接给出当前进程开着的每条 lane：

```json
"lanes": {
  "talk":   {"conversation_id": "bfcb77a8…", "ready": true, "resumed": true},
  "listen": {"conversation_id": "bfcb77a8…-listen", "ready": true, "resumed": true}
}
```

查「看板上又多了一张卡片」时先看这里：如果 `listen` 的 id 不是 `<conversation_id>-listen`，
就是有人绕过中台裸连了。

### 5.5 已知约束

- **平台侧** `rtc_conversation_ttl_s` 默认 3600s：客户端断开后会话在内存里留一小时。
  这是设计（NAT 断线要能续），不是泄漏；id 稳定时看板上只有这一场的固定几条 lane。
- **聆听模式下 talk 会话仍在线**：它不听不说但连接占着。彻底统一有两条路：只保留
  active lane（切一次握手），或用 `session.config.patch` 把同一连接切成
  `mode=transcribe`（0.9.0 起有真正的聆听模式；`bypass_llm + output:text` 是它的
  老别名）。两条都要重构收帧归属，当前未决。
- **页面视觉态不落盘**：刷新后摄像头/镜像/安全区/卡片序号回默认；有意如此。
- **音频 JSONL 只尾部读**：补上下文、列笔记用 `show.recorder.tail_jsonl()`，不回读整场；
  归纳/计数类仍全读。
- **多舞台页**：先连上的一页是 leader（开麦、跑引擎、播音频）；后连的只是跟随页，
  仍收到 `asr` / `ai_text` / `ai_done` / `turn` / `directive` 广播，文本与阶段一致，
  但没有声音——音频不广播，避免双声与回声。
- **导演侧不建统一队列 / 预取 / 悬空主动提示**（原 `director-plan.md` 的 P1/P2，
  2026-12-07 评估后搁置）。注意：**并发委托是真实预期**，不是低频——等待期不
  `await`，用户继续追问会打断并开新 turn 再发 `assist.request`，多个 DSH 子进程
  同时跑，所以有并发上限 8（`AssistManager._max`）+ busy 拒绝 + 同 id 幂等（协议 §5.1 §6）。不做的
  理由是：① 并发准入已被 8 槽 busy 拒绝处理，而「排队」在直播里只会更晚（原
  plan §5.2 自己也写 delegate 回 busy 不排队）；② 统一队列要合并的 prefetch /
  review 根本不存在，compile（准备编译）发生在开播前、与直播 delegate 时间不
  重叠，跨 kind 共享预算是个空转；③ 委托几乎全是「查 XX 最新新闻」这类实时、
  不可预测问题，预取「段落资料」命中率趋近 0；晚到结果下一轮切片
  （`view.slice_for`）已能带出。另：DSH 每次调用是新会话（无跨单记忆）、写操作
  被沙箱审批挡，所以预研 / 视图 / 切图必须端侧做——这是现状，不是待办。

### 5.6 回归

`tests/test_lanes.py`（lane 身份与续接）、`tests/test_replaced.py`（replaced 不自动重连）、
`tests/test_none_silent.py`（none 不开假回合）、`tests/test_conversation.py`（conversation 恢复）。

---

## 5.7 决策状态与拾音可视化（历史）

> 2026-12-11 二轮审核（`ccf4b4f`）删除了头像状态机、声带、拾音点三个可视化实现
> （`face.ts` / `audio-display.ts` / `mic-dot.ts` 均已不存在）。现在只剩类型层：
> `frontend/src/lib/presence.ts` 定义 `PresenceMode` 八态，`useVoice.waveMode`
> 仍在写这个状态，但**没有任何消费者**——舞台页不渲染头像状态与拾音点。
>
> 若将来恢复可视化：从 `waveMode` 接一个渲染层即可，状态语义以 `presence.ts` 为准
> （`idle` / `listen` / `think` / `speak` / `delegate` / `decide` / `interrupted` /
> `proactive`）。拾音设备仍以 `/__mic_device` → `state.json.micDevice` 为单一真源，
> 开播前从 `/__state` 取回喂给 `voice-client`。

---

## 6. 文档索引

- [`rtc-protocol.md`](rtc-protocol.md) —— /rtc **v6** 智能协议与话轮生命周期
- [`audio-pipeline.md`](audio-pipeline.md) —— 音频链路与上行前处理
- [`audio-e2e.md`](audio-e2e.md) —— 音频端到端回归（mock/真实引擎、场景与取证）
- [`prep-pack.md`](prep-pack.md) —— 准备阶段的本场包：热词、开播校验、/rtc 提示词模块
- [`animation-architecture.md`](animation-architecture.md) —— 数字人动画层栈、标定与足锁
- [`avatar-onboarding.md`](avatar-onboarding.md) —— 数字人形象接入契约与验收
