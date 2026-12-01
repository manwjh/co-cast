# 架构与数据流

![architecture](architecture.png)

> 图是形状，这份文档是**接口和时序**。

---

## 一、三层

| 层 | 在哪 | 干什么 | 不干什么 |
|---|---|---|---|
| **页面** | 浏览器 | 采集、播放、渲染、把按钮变成 POST | 不做判断，不做状态 |
| **本机服务** | `serve.py` / `audio_server.py` | 状态、语音、记录 | 不做界面 |
| **云端引擎** | RTC | ASR → LLM → TTS | 不知道有"场次"这回事 |

**一条铁律贯穿全部**：`同一 token 只允许一条引擎会话。`
任何第二处 `registry.build()` 都会把正在跑的语音踢断——历史上五次"语音莫名断掉"全是这个。

---

## 二、一个页面，四个阶段

```
        live.py start "标题" "副标题"
                 │
                 ▼
   ┌──────────► prep ──────► live ◄────► pause
   │                        │
   │                        ▼
   └── 只能新建场次 ─────── end
```

| 阶段 | 麦克风 | 引擎会话 | 谁在说话 | 页面 |
|---|---|---|---|---|
| `prep` | **关** | **不建** | 导演（打字） | 标题 / 主播 / 话题 / 交办记录 |
| `live` | 开 | 一条常开流 | 半拍（语音） | 同台两框；或观看版面（主画面 + 两临场窗）+ 波形 |
| `pause` | 关 | 保留 | 谁都别说 | 遮罩 |
| `end` | 关 | 关 | — | 本场总结 |

**回不到 prep**：`POST /__phase {"phase":"prep"}` → 409。

---

## 三、数据流

### 3.0 状态怎么到页面：推送，不是轮询

```
serve 里的 watcher（唯一轮询者，0.25s）
   ├ 读 state.json 的 rev
   └ 数 prep.jsonl 的条数
        │ 变了
        ▼
   SSE /__events  ──event: state──► 舞台页 applyState()
                   ──event: prep───► 舞台页 prepPoll()（只拉增量）

连不上（老浏览器 / 代理挡了）→ readyState=CLOSED → 自动退回轮询
```

**为什么推送**：轮询意味着页面手里有一份状态副本，要和服端对账。
副本一旦不同步，表现就是切阶段不动、场景被旧值覆盖、工作条读旧数据。
**推送之后页面没有副本要维护。**

### 3.1 准备：打字只给导演

```
舞台页 ──WS user_text──► audio_server
                          │  阶段=prep → 直接 return，**不进引擎**
                          ├─► sessions/<id>/prep.jsonl   (who=王哥)
                          └─► {"type":"asr"} 回显

舞台页 ──GET /__prep?since=T──► serve ──► 新增行（SSE 通知后拉一次增量）
导演   ──live.py reply "…"──► POST /__prep (who=导演)
```

### 3.2 开播

```
控制台 ──POST /__phase live──► serve 代理 ──► audio_server
                                               │ 1 校验身份（show/schema.py）
                                               │   缺标题/副标题 → 409，不开播
                                               │ 2 提炼：prep.jsonl → LLM → 简报+卡片
                                               │   写 sessions/<id>/brief.md、cards.json
                                               │ 3 state.phase = live
                                               ▼
舞台页 ◄─ 400ms 轮询见到 phase=live ─► 开麦克风，建常开流
```

### 3.3 一轮对话

```
麦克风 ──20ms 帧──► WS ──► sess.rtc_q ──► engine.push_audio
                                            │
                          端点（谁先判到算谁的）
                           ├ 本地 VAD：speech_stopped
                           └ 云端：finish_text
                                   ▼
                          扣扳机 engine.trigger()  (finish_audio)
                                   ▼
        engine 事件 ─┬─ llm.delta  → {"ai_text"} → 页面逐字
                     ├─ AudioChunk → 页面播放（同时 sess.speaking=True 闭麦）
                     └─ response.done → ai_done，记 ai.said
```

**闭麦是这套设计里唯一的 AEC**：她出声 → 麦克风帧直接丢 → 引擎听不见自己。

### 3.4 打断

```
控制台 ──POST /__interrupt──► audio_server
   1 页面停止播放        {"type":"stop_play"} → 清空音频缓冲
   2 sess.speaking=false 麦克风立刻能进
   3 sess.cut=true       还在路上的 AudioChunk 全丢（否则"按了还在响"）
   4 engine.cancel()     让她别算了
   5 记一条 interrupt    上下文里留痕：这句是被抢的
```

### 3.5 只听不说

```
控制台 ──POST /__mute {"on":true}──► state.muted = true
                                      │
   她的音频 / 文字 → 全部丢弃          │
   ASR 结果照发 ────────────────────► 页面：她的窗口变成**转录窗**
```

**不是静音，是"她在记"。** 转录归她，字就该出现在她那儿。

### 3.6 下播

```
控制台 ──POST /__phase end──► 总结（LLM）→ sessions/<id>/summary.md
                              → state.phase = end → 结束页滚动
```

### 3.7 委托（她要查东西时）

```
engine ──response.tool_call──► audio_server.handle_delegate
                                  │ show/delegate.py：本场材料 → 外网 → 上一场 → …
                                  ▼
engine ◄──POST tool_result (call_id)── audio_server
```

**必须在 60 秒内回**，否则服务端直接关会话（实测，不是文档说的 20 秒）。

---

## 四、接口

### 4.1 `server.py :8765`（舞台 + 语音）

| 方法 | 路径 | 入参 | 返回 | 谁调 |
|---|---|---|---|---|
| GET | `/` | — | 舞台 HTML | 浏览器 |
| GET | `/console` | — | 控制台 HTML | 手机 |
| GET | `/__state` | `?since=rev` | `{rev,state,ts}` | 兼容/兜底（SSE 连不上时） |
| GET | `/__events` | — | **SSE**：`state` / `prep` 两个事件 | 舞台（主通道） |
| POST | `/__state` | `{cid,state}` | `{rev}` | 页面（cam/ai 开关）/ CLI |
| POST | `/__stage` | `{scene?,focus?,media?}` | `{ok,state,rev}` | 导演台（版面/侧重/主画面） |
| POST | `/__rundown` | `{action,media?,show?}` | `{ok,rundown,index,media,scene}` | 舞台（素材带 add/next/prev/close/clear） |
| GET | `/__prep` | `?since=ts` | `{sid,title,subtitle,topics,category,rows,last}` | SSE 通知后拉增量 |
| GET | `/__work` | — | `{label,started,steps}` | 舞台（启动时一次） |
| GET | `/__cards` | — | `{cards}` | 舞台 |
| GET | `/__summary` | `?sid=` | `{sid,meta,summary}` | 结束页 / 历史 |
| GET | `/__sessions` | — | `{current,sessions[]}`（含 `problems`） | 控制台（10s） |
| POST | `/__prep` | `{who,text,kind}` | `{ok,count}` | 舞台 / 导演 |
| POST | `/__upload` | 文件 | `{text}` | 舞台（准备素材） |
| POST | `/__media` | `{name,type,data}` | `{ok,url,kind}` | 舞台（拖进来的图片/视频） |
| GET | `/media/<hash>` | — | 文件本身 | 舞台（主画面播放） |
| POST | `/__link` | `{url}` | `{title,text}` | 舞台 |
| POST | `/__phase` `/__interrupt` `/__mute` `/__mic` `/__subtitle` | 同下 | 原样转发 | 控制台（**同源代理**） |

### 4.2 `audio_server.py`（语音库，被 server.py 复用）

| 方法 | 路径 | 入参 | 返回 | 说明 |
|---|---|---|---|---|
| WS | `/ws` | 二进制=音频；JSON=事件 | JSON 事件流 | 只有**一个页面**能驱动引擎（leader） |
| POST | `/__phase` | `{phase}` | `{ok,phase}` | 开播校验身份；下播前自动总结 |
| POST | `/__interrupt` | — | `{ok,page}` | 打断 |
| POST | `/__mute` | `{on}` | `{ok,muted}` | 只听不说 |
| POST | `/__mic` | `{on}` | `{ok,mic}` | 关/开主播麦克风 |
| POST | `/__subtitle` | `{on}` | `{ok,subtitle}` | 字幕口径 |
| GET | `/__health` | — | 见下 | **排查第一站** |
| POST | `/__busy` | `{on,text}` | `{ok}` | 遮罩（CLI 触发提炼时） |
| POST | `/__nudge` | — | `{ok}` | 让她自己接一句（直播中拒绝） |
| GET | `/__session` | — | 引擎/授权状态 | 调试 |

### 4.3 `GET /__health`

```json
{
  "leader": true,              // 台上那页在不在
  "stream": true,              // 常开流建好没有
  "phase": "live",
  "reconnects": 0,             // 重连次数
  "last_asr_age": 1.8,         // 你多久前说过话
  "last_audio_sent_age": 0.4,  // 她多久前出过声这（服务端视角）
  "audio_bytes_sent": 184320,
  "player": {"ctx": "running", "playing": true, "got": 184320, "played": 184320}
}
```

**没声音时按顺序看**：`stream` → `last_audio_sent_age` → `player.ctx`。
哪一步是 `null` / `suspended`，问题就在哪。

### 4.4 页面 ↔ 语音的 WS 事件

| 方向 | type | 含义 |
|---|---|---|
| 上行 | 二进制 | 16k int16 麦克风帧（20ms） |
| 上行 | `user_text` | 打字（只给导演，**不进引擎**） |
| 上行 | `play` | `{state:"start"/"end"}` 播放状态 |
| 上行 | `interrupt` | 页面侧打断 |
| 上行 | `player` | `{ctx,bytes,played,playing}` 每 3s |
| 上行 | `frame` | 摄像头 JPEG（本地视觉） |
| 下行 | `asr` | `{text,final}` |
| 下行 | `ai_text` | 她的文字（流式） |
| 下行 | `ai_done` | `{canceled?,empty?}` |
| 下行 | `turn` | `{state:"start"}` |
| 下行 | `busy` | `{on,text}` 遮罩 |
| 下行 | `directive` | `{name,state,label}` 指令条 |
| 下行 | `muted` | `{on}` 切转录窗 |
| 下行 | `stop_play` | 立刻停止播放 |

---

## 五、磁盘

| 文件 | 谁写 | 谁读 | 内容 |
|---|---|---|---|
| `.private/state.json` | `show/state.py` | serve / audio / 页面 | **唯一状态真源**：阶段、场景、静音、工作条、标题；带 `rev` |
| `sessions/<id>/meta.json` | `recorder` | 全部 | 本场身份（标题、副标题、话题、分类、开始时间） |
| `sessions/<id>/prep.jsonl` | audio / serve | 导演、提炼 | 王哥 / 导演 / 后台 三类行 |
| `sessions/<id>/audio.jsonl` | audio | 总结、重连补上下文 | `user.said` `ai.said` `ai.interrupted` `user.filler` `interrupt` |
| `sessions/<id>/summary.md` | `distill` | 结束页、控制台历史 | 四段式总结 |
| `sessions/<id>/brief.md` | `distill` | `build_prompt` | 开播时压出来的简报 |
| `.private/memory.md` | `memory` | 新场次的开场 | 上一场摘要 |
| `.private/rtc.json` | 启动 | 适配器 | 引擎凭据（0600，**不进 git**） |

**进程内状态 vs 磁盘状态**：`show/runtime.py` 里的 `CTX` 只活着一次运行（谁在台上、哪条会话），
磁盘上的 `state.json` 才是跨重启的真源。测试用 `CTX.reset()` 清干净，不用重启进程。

**为什么 meta.json 归场次自己不归指针**：指针只有一份，开新场次就被覆盖——历史场次的标题就是这么丢的。

---

## 六、模块

```
server.py          舞台 HTTP + 语音 WS（单进程，页面/状态/上传/链接/引擎）
audio_server.py    语音 WS + 引擎编排
live.py            命令行（导演用）
monitor.py         只读监控，写 monitor.md
audit.py           静态 + 端点 + 日志自检
test_flow.py       逻辑（38）
test_ui.py         真浏览器渲染（8）
test_console.py    每个按钮端到端（22）

show/
  runtime.py       进程内的活状态（ACT / SHOW / 引擎），带重置和单会话守卫
  state.py         唯一状态（文件锁 + rev）
  recorder.py      场次、事件流、meta、prune
  prep.py          准备记录
  schema.py        场次必填约束
  compose.py       提示词拼装器（角色 × 状态 × 本场上下文，唯一入口）
  director.py      准备阶段的导演（分节问导演 + 直播带外递话）
  distill.py       准备→简报、直播→总结
  memory.py        跨场记忆
  hotwords.py      ASR 专名
  delegate.py      委托执行
  topics.py        话题与分类
  brief.py         开播前素材
  transcript.py    记录渲染

prompts/
  roles/           常驻身份（persona.md 半拍 / host.md 王哥 / director.md 导演）
  skills/          状态行为（listen / watching / translate / muted，按 state 挂载）
  tasks/           一次性任务模板（提炼 / 总结 / 导演指令 / 翻译，占位符 {content} 等）

voice/
  ports.py         VoiceEngine 协议、Mode、Capabilities
  registry.py      按 URI 选适配器
  adapters/        xknot_rtc（云端）、local_say（本地兜底）
  mock_server.py   模拟引擎，测协议用
```

---

## 七、可测性

测试分四层，**每层验的东西不一样**：

```bash
python3 test_engine.py    # 契约：对着真云端引擎验协议（RUN_ENGINE=1）
python3 test_prompts.py   # 提示词回归：纯逻辑 + 模型行为探针（RUN_DSH=1）
python3 test_voice_e2e.py # 链路：模拟引擎 + 独立语音服务，跑完整回合
python3 test_console.py   # 控制：每个按钮 → 端点 → 状态真的变了
python3 test_ui.py        # 渲染：真开浏览器，看页面画出来没有

# push 时自动跑（.github/workflows/ci.yml）
python3 audit.py          # 17 项：语法 / 未定义名字 / 死代码 / 关键入口 / 端点 / 日志
python3 test_flow.py      # 38 项：语气词、门控、委托、场次结构
python3 test_ui.py        # 8 项：真开浏览器，标题副标题话题有没有渲染出来
python3 test_console.py   # 22 项：每个按钮 → 端点 → 状态真的变了
```

**测试跑在沙盒里**：`LIVE_STATE_FILE` / `LIVE_SESSIONS_DIR` 可以把状态和场次指到临时目录，
所以 `test_voice_e2e.py` 不会碰到正在直播的那一场。

`audit.py` 的第 4 项「关键入口」专门堵"重构时误删函数"——
这类错误的表现是**页面能开、接口 200、就是不理人**，最难查。


---

## 八、实测延迟

**量法**：`measure_latency.py` —— 真实云端引擎，6 轮，每轮先用 `say` 合成一句问话，
推流 → 等端点 → 扣扳机 → 记到第一个音频帧。**每轮前先排空管道**，否则会量到上一轮的尾巴
（第一版就是这么量出 1ms 的假数）。

| 段落 | 中位 | p90 | 最快 | 最慢 |
|---|---|---|---|---|
| **说完 → 第一声**（用户感知） | **2364 ms** | 2959 ms | 2204 | 2959 |
| 扣扳机 → 第一声（引擎生成） | 1835 ms | 2430 ms | 1675 | 2430 |

拆开看：

```
你说完 ──0.53s──► 服务端判端点 ──1.84s──► LLM+TTS 出第一声
                                 └── 这一段 78% 是云端，我们改不了
```

**结论：2.4 秒。** 对"直播闲聊"够用（观众听得出这是真在想，不是卡），
对"实时对话"偏慢（人和人之间约 200ms）。

**我们能动的只有两处**：
- 端点判定（0.53s）：本地 VAD 已经在判，还能压
- 首句长度：让模型先说短句，第一声更快


---

## 九、稳定性压测

**量法**：`soak.py 200` —— 模拟引擎 + 独立沙盒（不碰正在直播的那场），
200 轮完整回合：推音频 → 端点 → 扣扳机 → 收文字和音频。

```
回合    200 次，成功 200 次（100%）
延迟    中位 347 ms   p90 353 ms   最快 336   最慢 1117
错误    0 条
```

**这一轮顺带抓到一个真 bug**：模拟引擎把"回答"用 `finish_text` 发出来，
而 `finish_text` 在我们的编排层里是 **ASR 事件**（用户说完了）。
于是收到回答 → 当成用户又说话 → 再扣扳机 → 无限自问自答，压测跑到第 ~180 轮就炸。

真实引擎不会这样（`finish_text` 只在 ASR 侧出现），但**这暴露了编排层的一个假设**：
它信任每一个 `finish_text`。修 mock 之后 200 轮零错误。

**注意**：347ms 是**本机管线**（不含云端）。用户感知的 2.4 秒见第八节。
