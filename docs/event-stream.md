# 事件流设计（一版到位）

> 状态：设计稿，未动代码。
> 目标：一次把「事件」这件事定死。之后加摄像头、加导演、加工具，
> 只往目录里加一行，不改传输、不改前端分发、不改落盘格式。

---

## 0. 一句话

现在的「事件流」是**页面从几条不同来源里拼出来的日志**。
要改成**后端唯一的一份事实叙述**：生产者只说一次，页面、落盘、复盘读同一份。

---

## 1. 现状：三套「事件流」，一条总线

| 层 | 位置 | 形态 | 谁消费 |
|---|---|---|---|
| 引擎协议 | `voice/ports.py` | `AsrFinal` / `TextDelta` / `AudioChunk` / `ResponseDone` 等 dataclass | Python 内部 |
| 实时推送 | `app/bus.py` + `/__events` | `{type: "asr", ...}` 的裸 payload，WS 与 SSE 同源 | 舞台页 / 控制台 / 观测台 |
| 落盘记录 | `show/recorder.py` | `audio.jsonl` / `stage.jsonl`，`ai.said` / `user.said` 等点号类型 | transcript / memory / monitor |

观测台这张卡只是第二层的一个视图（`ObserveApp.vue` 的 `appendSignal`），
它把 `asr` / `ai_done` / `vision` / `state` 各自翻译成一行 —— 语义是前端补出来的。

### 1.1 具体裂缝

1. **没有信封。** SSE 的 payload 就是业务字段本身，没有 `seq` / `ts` / `src` / `id`。
   时间由浏览器 `new Date()` 打点（`ObserveApp.vue:452`），跨源排序、延迟测量都不可信。
2. **没有回放。** 重连没有 `Last-Event-ID`，队列满（32）丢最旧，断了就是断了。
   页面刷新后，打开观测台只能看见「从现在开始」。
3. **快照和事件混在一条流里。** `state` 是全量快照，`asr` / `vision` 是增量事实。
4. **粒度不统一。** 语音是整句/整段的 final，视觉是 2.5 秒一帧的原始快照，
   却混在同一列：视觉 24 行/分钟，200 行缓冲约 8 分钟就把语音记录挤出去。
5. **同一事实发两次，名字还不一样。** ASR final 既发 `asr`（SSE）又写 `user.said`（jsonl）；
   回答既发 `ai_done`（SSE）又写 `ai.said`（jsonl）。
6. **消费契约不统一。** `ai_cut`、`config_ack` 会进 SSE，但观测台没有 handler，静默丢弃。
   告警也有两条路：SSE 的 `log`（只有 TTS 失败）和 `/__tail` 轮询日志文件。
7. **视觉显示的是原始帧，不是去抖后的事件。** 后端已经算了 `change`（`ws.py:586-590`），
   前端只取 `desc`（`ObserveApp.vue:702-707`）——所以卡片在 10:37:01 说「没人」、
   10:37:04 说「有一个人」，而同一秒的 `audio.log` 只记了「有人回到画面里了」。
   两个面板当场打架。

---

## 2. 目标模型

### 2.1 三种东西，不要混

| 层 | 定义 | 例子 | 落盘 | 回放 | 进历史 |
|---|---|---|---|---|---|
| **fact** | 已经发生、不可变的事实 | 听到一句、答完一段、人进入画面、切场景 | 是 | 是 | 是 |
| **signal** | 正在发生、下一秒就被覆盖的过程量 | 转写中间态、回答增量、电平、当前画面 | 否 | 否 | 否（只进实时行/图表） |
| **snapshot** | 某一刻的完整状态 | phase/scene/muted/rundown | 否 | 否 | 否（页面直接覆盖） |

这条分层是「一次性到位」的关键：
- **流式增量不是事件**，它只驱动「此刻」那一行；
- **历史只放 fact**，视觉抖动自然消失；
- 状态同步继续走 snapshot，不进历史。

### 2.2 信封（所有事件同一个）

```json
{
  "v": 1,
  "boot": "b-1764815700",
  "seq": 10241,
  "ts": 1764815824120,
  "src": "voice",
  "type": "voice.heard",
  "tier": "fact",
  "level": "info",
  "session": "0008",
  "turn": 7,
  "data": { "text": "今天聊点轻松的", "filler": false, "who": "王哥" }
}
```

| 字段 | 谁填 | 用途 |
|---|---|---|
| `v` | 总线 | 协议版本，坏了能降级 |
| `boot` | 总线 | 进程启动标识；重启后 `seq` 归零，靠它识别「这不是同一条流」 |
| `seq` | 总线 | 进程内单调；SSE 的 `id`；排序/补发/去重的唯一依据 |
| `ts` | 总线 | 服务端毫秒时间；显示、延迟、跨源对齐都用它，不用浏览器时间 |
| `src` | 生产者 | `voice` / `vision` / `stage` / `director` / `session` |
| `type` | 生产者 | 目录里的规范名，见 §3 |
| `tier` | 目录 | `fact` / `signal` / `snapshot`，生产者不手写 |
| `level` | 生产者 | `info` / `warn` / `error`，告警筛选靠它 |
| `session` | 总线 | 当前场次 id，落盘分目录用 |
| `turn` | 生产者（可省） | 一轮的编号，用于把「听到 → 回答」串起来 |
| `data` | 生产者 | 只放业务字段，不再混 `type`/`ts` |

**规则：`data` 里不许再出现 `type` / `t` / `wall` / `src`。** 这些归信封。

### 2.3 目录（唯一的一份命名表）

`app/events/catalog.json`，Python 和前端都读它（前端通过 `/__events/catalog` 拿，不复制）。

```json
{
  "version": 1,
  "groups": {
    "voice":    { "label": "语音", "color": "accent", "on": true },
    "vision":   { "label": "视觉", "color": "cool",   "on": true },
    "director": { "label": "导演", "color": "warm",   "on": true },
    "stage":    { "label": "舞台", "color": "dim",    "on": false },
    "session":  { "label": "系统", "color": "dim",    "on": false },
    "alert":    { "label": "告警", "color": "live",   "on": true }
  },
  "types": {
    "voice.heard": { "group": "voice", "tier": "fact", "label": "听到" },
    "vision.change": { "group": "vision", "tier": "fact", "label": "画面变化" }
  }
}
```

- 规范名统一为 `<src>.<动词>`，小写点号，**不再用 `asr` / `ai_done` 这类缩写**。
- `tier` 由类型决定，不从字段猜。
- 目录里没有的类型：开发期断言报错；生产期照常发，前端用 `type` 原文兜底显示，不静默丢。
- 新增一个源 = 加几条目录 + 发事件，前端不用改。

### 2.4 总线（`app/events/bus.py`）

```python
publish(type: str, data: dict, *, src=None, level="info", turn=None)
subscribe() -> Sub          # Sub: queue(512), dropped 计数
replay(since_seq) -> list   # 从环形缓冲补发
```

- `seq` 用 `itertools.count`，进程内单调；总线是唯一发号的地方。
- **环形缓冲只存 fact**（默认 5000 条），signal/snapshot 不占空间、不回放。
- 每个订阅者一个 `asyncio.Queue(512)`；满了丢最旧并累加 `dropped`，
  SSE 循环在下一次写之前先补一条 `system.gap`，把「丢了几条」告诉页面 —— **不静默**。
- 落盘 sink 也是订阅者，但在 `publish` 内同步写（见 §2.6），保证 `_recent_block` 这类
  「刚写完就要读」的调用点不会读到半拍之前的状态。
- 仍然是进程内单总线。这个项目是单进程（`server.py` 同时跑舞台/耳朵/嘴），
  不引入 Redis/MQ。

### 2.5 传输

**SSE `/__events`**

```
retry: 3000

id: 10241
event: voice.heard
data: {"v":1,"seq":10241,...}

: ping
```

- `id` = `<boot>-<seq>`（例如 `b-1764815700-10241`）。`EventSource` 重连会自动带
  `Last-Event-ID`，服务端解析后从环形缓冲补发，**断线不丢事件**。
  重启后 `boot` 变了：旧游标作废，直接回填最近 100 条，不会卡在「永远补不上」。
- 连接建立时依次发：
  1. `system.hello`：catalog + 服务端版本 + 当前 `cursor`
  2. `system.snapshot`：完整状态（替代现在的 `state`）
  3. 回填：`Last-Event-ID` 之后，或最近 100 条 fact（带 `?since=`）
- 15 秒心跳注释，防中间层掐连接。
- 不做服务端筛选：事实流量是几 Hz，客户端筛足够；切筛选不该重连。

**WS `/ws`（舞台页）**

- 服务端 → 客户端的事件也换同一个信封；客户端解码处统一摊平成
  `{...data, type}`，舞台页原有 handler 只改类型名，不改业务逻辑。
- 客户端 → 服务端的命令（`frame` / `text` / `interrupt` / `play`）保持原样，不进事件流。
- 音频二进制不动。

### 2.6 落盘（`app/events/sink.py`）

- fact → `sessions/<id>/events.jsonl`，一行一个信封，追加写。
- **分流**：`voice.heard` 的 `data.mode=="listen"`（聆听阶段）仍进 `notes.jsonl`，
  不进 events —— 那是素材，不是对白，和现在 `_record_said` 的行为一致。
- 额外两列：`t`（相对场次开播的秒，跨进程对齐）和 `wall`（本地 ISO 时间）。
  这两个只在落盘层加，不进总线。
- 换场次沿用现在的「每 2 秒确认一次」逻辑；写失败自动闭嘴，不抛异常。
- **一个文件替代 `audio.jsonl` + `stage.jsonl`。** 顺序天然按 `seq`，不用再按 `t` 排序合并。
- 旧场次没有 `events.jsonl`：所有读者**先读新文件，读不到回退旧文件**。
  旧场次永远能打开，新场次只写一份。

### 2.7 前端（观测台）

**不做并排多栏。** 事件流的价值是因果同轴（听到 → 回答 → 镜头变化在同一秒），
并排两列会把这个价值切掉；而且这张卡只占 1/4 屏，切两栏中文每行十几个字，读不了。

**做「单时间轴 + 顶部多选筛选」**，本质就是「选类别还是 all」，但用 chip：

```
┌ 现场事件流 ───────────────────────────────────────────────────────────────┐
│ [全部] [语音 42] [视觉 7] [导演 3] [舞台 2] [系统 5] [告警 1]   ☑ 自动滚动 │
│ ▸ 听到  今天聊点轻松的…                                                    │
│ ◂ 回答  是，确实复杂。我刚才可能讲得太散了…                                │
│ ⇄ 翻译  There is a…                                                       │
│ ◉ 画面  画面里有一个人，在画面中间，离镜头中（2.5s 前）                     │
├───────────────────────────────────────────────────────────────────────────┤
│ 10:37:06.480  语音·回答   是，确实复杂。我刚才可能讲得太散了…      1.8s    │
│ 10:37:09.902  视觉·变化   有人回到画面里了                                 │
└───────────────────────────────────────────────────────────────────────────┘
```

- **实时行只吃 signal**：`voice.heard.partial` / `voice.answer.delta` /
  `voice.translate.partial` / `vision.snapshot`。四段常驻，不再由前端累积回答。
- **历史只吃 fact**：服务端一次给全（`voice.answer` 自带完整文本和 `ttfb_ms`），
  前端不再维护 `answerBuf`、不再猜「什么时候算答完」。
- **视觉**：`vision.snapshot` 只进实时行；`vision.change` 才进历史。
  截图里「没脸 / 有人」来回跳的噪声从历史里彻底消失。
- chips 多选 + `全部`；默认 语音/视觉/导演/告警 开，舞台/系统 关；
  选择存 `localStorage`，刷新不丢。
- 行内点开：完整文本 + 信封（`seq`/`ts`/`turn`/`data` 原始 JSON）。
- 缺口：`system.gap` 渲染成一条红色分隔，写清丢了几条。
- 回填：连接时最近 100 条，顶部一条「已回填」分隔线。
- 抬头从「语音链路 · 事件流」改成「现场事件流」；顶部那条才是语音链路。

### 2.8 视觉的粒度（单独一条，别混进这次）

筛选只能遮住噪声，治不了延迟：2.5 秒/帧 + 3/5 帧确认 = **7.5–12.5 秒**才确认
「人回来了」。对导演来说，这个反应速度基本没用。

建议单开一轮：摄像头降到 1 秒/帧，`VisionState(n=2, n_leave=3)` ≈ 2–3 秒确认；
检测器从 Haar 换 YuNet/MediaPipe（同样本地、更稳）。这次先不动，但要在目录里
把 `vision.snapshot` 和 `vision.change` 分开，换检测器时前端不用改。

---

## 3. 事件目录 v1

| 规范名 | tier | src | group | label | 现在叫什么 |
|---|---|---|---|---|---|
| `voice.heard.partial` | signal | voice | voice | 听到… | `asr(final=false)` |
| `voice.heard` | fact | voice | voice | 听到 | `asr(final=true)` + `user.said` |
| `voice.answer.delta` | signal | voice | voice | 回答… | `ai_text` |
| `voice.answer` | fact | voice | voice | 回答 | `ai_done` + `ai.said` |
| `voice.answer.canceled` | fact | voice | voice | 回答取消 | `ai_done(canceled)` |
| `voice.answer.interrupted` | fact | voice | voice | 被打断（说了一半） | `ai.interrupted` |
| `voice.answer.timeout` | alert | voice | alert | 回答超时 | `ai_done(timeout)` |
| `voice.proactive` | fact | voice | voice | 主动补一句 | `ai.proactive` |
| `voice.filler` | signal | voice | voice | 语气词 | `user.filler` |
| `voice.translate.partial` | signal | voice | voice | 翻译… | `translation(final=false)` |
| `voice.translate` | fact | voice | voice | 翻译 | `translation(final=true)` |
| `voice.turn` | fact | voice | voice | 轮次开始 | `turn(start)` |
| `voice.say` | fact | voice | voice | 系统说 | `say` + `ai.say` |
| `voice.cut` | fact | voice | voice | 截断 | `ai_cut` |
| `voice.barge` | fact | voice | voice | 被打断 | `barge` |
| `vision.snapshot` | signal | vision | vision | 画面 | `vision(desc)` |
| `vision.change` | fact | vision | vision | 画面变化 | `vision(change)` |
| `vision.unavailable` | alert | vision | alert | 视觉不可用 | `log(err)` |
| `stage.scene` | fact | stage | stage | 场景 | `scene` |
| `stage.card` | fact | stage | stage | 卡片 | `card` |
| `stage.media` | fact | stage | stage | 素材 | `media` |
| `stage.rundown` | fact | stage | stage | 流程 | `rundown` |
| `stage.show` | fact | stage | stage | 开播/重开 | `show.start` |
| `stage.ai.status` | fact | stage | stage | AI 状态 | `ai.status` |
| `stage.ai.text` | fact | stage | stage | 画面文字 | `ai.text` |
| `stage.think` | fact | stage | stage | 思考 | `ai.think` |
| `director.prep` | fact | director | director | 准备 | `prep` |
| `director.busy` | fact | director | director | 忙碌 | `busy` |
| `session.phase` | fact | session | session | 阶段 | `directive(name=phase)` |
| `session.mic` | fact | session | session | 麦克风 | `mic` |
| `session.role` | fact | session | session | 主从 | `role` |
| `session.interrupt` | fact | session | session | 打断 | `interrupt` |
| `session.alert` | alert | session | alert | 告警 | `log(warn/error)` |
| `system.snapshot` | snapshot | system | — | 状态快照 | `state` |
| `system.gap` | signal | system | alert | 事件缺口 | 新增（连接内合成，level=warn） |
| `audio.levels` | signal | audio | — | 电平 | `levels` |

**同一事实只发一次。** `voice.heard` 不再既发 SSE 又写 `user.said`；
`voice.answer` 不再既发 `ai_done` 又写 `ai.said`。落盘由 sink 从总线接，生产者只调一次。

> 判定规则：**今天写进 jsonl 的一律 fact**（保住 transcript / memory 的输入）；
> **增量、电平、每帧画面一律 signal**（只进实时行/图表）。
> 例外：语气词（`user.filler`）各读者本来就过滤，归 signal，不落盘。
> `notes.jsonl` 是素材不是事件流，保持独立，不并进来。
> `system.hello` / `system.gap` 是连接级控制帧：不进环形缓冲、不落盘，
> `gap` 用 `level=warn` 保证「告警」筛选下永远可见。
> 表里是主要类型；`REC.emit` 的 16 类在实现时全部要有映射，漏一个就断言失败。

---

## 4. 迁移

### 4.1 生产者

| 文件 | 改什么 |
|---|---|
| `app/turn/core.py` | `_emit_asr` 改发 `voice.heard.partial` / `voice.heard`；`_broadcast` 删除，统一走 `publish` |
| `app/turn/ws.py` | `emit()` 不再「WS + publish 两份」，改成 `publish` 后由 WS 适配器分发；视觉拆 snapshot/change |
| `app/turn/rtc.py` | `emit(ai_text/ai_done/translation/turn)` → `voice.*`；`R.emit(ai.said/...)` → `voice.*` |
| `app/http/stage.py` | `REC.emit(...)` → `stage.*`；`state` → `system.snapshot`；SSE 端点加回放/补发 |
| `app/http/voice.py` | `levels` → `audio.levels`；`busy/mic/directive` → `director.*` / `session.*` |
| `app/director/orchestrate.py` | `prep` → `director.prep` |
| `show/recorder.py` | 保留场次管理；`Recorder.emit` 退役，改由 `app/events/sink.py` 写 `events.jsonl` |

### 4.2 消费者

| 文件 | 改什么 |
|---|---|
| `frontend/src/api/sse.ts` | 换成 `api/events.ts`：信封解析、catalog、回放、gap |
| `frontend/src/views/observe/ObserveApp.vue` | 实时行吃 signal，历史吃 fact，chips，回填，改名 |
| `frontend/src/views/console/ConsoleApp.vue` | `state` → `system.snapshot` |
| `frontend/src/stores/stage.ts` | 同上 |
| `frontend/src/lib/voice-client.ts` | 信封摊平适配；类型名改规范名 |
| `show/transcript.py` | 读 `events.jsonl`；旧场次回退旧文件 |
| `show/memory.py` | 同上 |
| `app/turn/rtc.py::_recent_block` | 同上（读 fact 而不是 jsonl 里的旧类型） |
| `app/http/stage.py::_summary` | 同上 |
| `monitor.py` | 同上 |
| `show/recorder.py::list_sessions` | 统计 `voice.answer`；旧场次回退 `ai.said` |
| `show/recorder.py::prune_empty` | 「有没有内容」同时认 `events.jsonl`，别把新场次当空场删掉 |

### 4.3 旧场次

- 新场次只写 `events.jsonl`。
- 读者统一走一个小函数 `load_session_rows(sid)`：有 `events.jsonl` 读新，没有读
  `audio.jsonl` + `stage.jsonl` 并映射成规范名。
- 旧场次的 `transcript.md` 不重新生成也没关系；生成时自动走回退。

---

## 5. 落地顺序

三刀，同一分支，一起发；每刀可单独回滚。

**第 1 刀：模型（不改变行为）**
- `app/events/catalog.json` / `bus.py` / `emit.py` / `sink.py`（sink 先不接）
- 单测：seq 单调、ring 只存 fact、queue 溢出出 gap、目录完整性
- 验收：`pytest tests/test_events.py`，现有功能零变化

**第 2 刀：生产者 + 传输 + 落盘**
- 所有 `emit` / `_broadcast` / `REC.emit` 迁到 `publish`
- SSE 信封 + `id` + 回放 + `system.gap`；WS 信封
- sink 接总线，写 `events.jsonl`
- 验收：`tests/test_voice_e2e.py` 通过；一场 mock 直播后 `events.jsonl`
  的 fact 类型齐全、顺序单调；旧场次回退可读

**第 3 刀：前端**
- `api/events.ts` + 观测台新面板 + 控制台/舞台适配
- `npm run build`，`tests/test_ui.py`
- 验收见 §6

> 第 2 刀和第 3 刀必须同一次发布：中间态前端不认识新类型。
> 第 1 刀是纯增量，可以提前进。

---

## 6. 验收

- [ ] 开播中途打开 `/observe`：能看到最近 100 条 fact，实时行四段都在动。
- [ ] 视觉历史里**没有**「没脸 / 有人」来回跳；只有 `vision.change`。
- [ ] 切「语音 / 视觉 / 导演 / 系统」筛选，列表立刻变，不重连、不丢滚动位置。
- [ ] 拔网/杀 SSE 再恢复：断线期间的事件补回来，`seq` 连续。
- [ ] 强制让队列溢出：页面出现一条 `system.gap`，写清丢了几条。
- [ ] 回答行显示 `ttfb_ms`；时间戳来自服务端 `ts`，不是浏览器到达时间。
- [ ] 新场次 `transcript.md` 内容与旧版一致；旧场次仍能生成。
- [ ] `live.py` / 控制台 / 舞台页不受影响（e2e + 手点一遍）。
- [ ] `npm run build` + `pytest` + `test_ui.py` 全绿。

---

## 7. 明确不做

- **不做并排多栏。** 会切掉因果同轴；筛选已经覆盖「只看某一类」。
- **不把 `levels` / 音频写盘。** 10Hz 的波形没有复盘价值，只进实时图。
- **不做服务端筛选。** 事实几 Hz，客户端筛足够；切换不该重连。
- **不引入数据库/消息队列。** 单进程 + 环形缓冲 + JSONL 够用。
- **不在前端累积回答。** final 由服务端给全，前端不再维护 `answerBuf`。

---

## 8. 待定（需要拍板）

1. **WS 也换信封，还是先只换 SSE？**
   建议换。不换的话同一件事在舞台页叫 `asr`、在观测台叫 `voice.heard`，
   「统一」只统一了一半。换的成本是 `voice-client.ts` 一个适配层 + 类型名，业务逻辑不动。
2. **落盘是否同批迁？**
   建议同批。否则事实在总线里叫 `voice.answer`、在 jsonl 里叫 `ai.said`，
   复盘时还得再映射一次。迁移有旧场次回退，风险可控。
3. **视觉 Cadence 是否这轮一起改？**
   建议单独一轮。它改的是检测器和采样率，和事件模型解耦；但目录先按
   snapshot/change 分开，之后换检测器前端不用动。
