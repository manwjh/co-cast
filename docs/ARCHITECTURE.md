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
serve 里的 watcher（唯一轮询者，0.05s）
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
麦克风 ──20ms 帧──► WS ──► MicIngest（拆帧头 / 体检 / 留证）──► sess.rtc_q ──► engine.push_audio
      ▲ 4 字节帧头：magic + seq + flags          │
      └ 客户端握手 config{mic:1} 后才生效          ├ 零帧率 / 丢帧 / 电平 → audio-quality.jsonl
                                                  │   连续异常自动存 .private/last-mic.wav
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

**帧头是观测，不是协议**：老客户端不发 `config{mic:1}`，服务端就按裸 PCM 透传；
拆不开的帧记账后**原样送下去**。宁可少一次观测，不能少一帧声音（`voice/mic.py`）。

**麦克风设备要钉住，不能用"系统默认"**：macOS 上录屏/翻译工具会装虚拟声卡
（`TFFAudio`、`tranScreen` 等），并可能被设为默认输入。虚拟设备没被喂数据时输出
纯静音，被喂时输出 20ms 脉冲 —— 两者都会毁掉 ASR。客户端按标签排掉这些设备、
优先内置麦克风（`voice-client.js` 的 `VIRTUAL_RE`），服务端再兜一道告警。

**闭麦是这套设计里唯一的 AEC**：她出声 → 麦克风帧直接丢 → 引擎听不见自己。

**上行增益在客户端补，因为浏览器 AGC 靠不住**：本机实测请求
`autoGainControl:true`、送进 ASR 的电平仍只有 -47 dBFS（正常说话应在 -20 上下），
差 25 dB 时云端判不出人声 —— 现象和"音频坏了、降噪过度"完全一样。
`voice-client.js` 在降采样之后、组帧之前做增益（`makeAgc`）：

| 项 | 值 | 为什么 |
|---|---|---|
| 目标 | -20 dBFS | 正常说话区间 |
| 噪声门限 | -55 dBFS | 低于此不放大，否则把嘶声顶给 ASR |
| 包络 | 起音快、释放约 4s | 跟句子走，不跟单帧走 |
| 限速 | 约 3.5 dB/s | 突变会有抽动感，ASR 也会断断续续 |
| 上限 | 30 dB | 宁可不够，不能把噪声拉满 |

增益**只解决"绝对电平太低导致判不出人声"，不改善信噪比** —— 底噪跟着一起抬。

**波形条和环境声读数读的是 `ambientLevels`，不是 `upLevels`**。这两条必须分开：

| 信号 | 口径 | 用途 |
|---|---|---|
| `ambientLevels` | 16k 语音带、**增益前**、不看连接状态 | 波形条 / 光晕 / 「房间有多吵」 |
| `upLevels` | 16k、**增益后**、断线清零 | 「传出去没有」 |
| `vc.uplink` / `vc.ambient` | 即时值 | 状态判断 |

混用会出两个可见的错：AGC 能把 -70 dBFS 拉到 -44，安静房间没人说话波形照样在动；
WS 重连那 0.6 秒里你在说话，波形反而全平 —— 看着像麦克风坏了。

**拿到了数组也别取 max。** `renderFrom` 以前是 `levelOf(arr)`（64 格取最大值），
而 64 × 20ms = 1.28 秒 —— 那是峰值保持表，不是电平表：

| | 说完落到 10% | 说话时的起伏 σ |
|---|---|---|
| 64 格取 max + 30fps | 1305 ms | **0.000（完全冻住）** |
| 80ms 窗 RMS + 20/180ms 包络 + rAF | 650 ms | 0.013 |

现在只取尾部 4 格（80ms）算 RMS，再过 `step()` 包络（τa=20ms、τr=180ms）。
刷新用 `requestAnimationFrame` + 真实 `dt`：33ms 采样 20ms 数据源，33/20 不是整数比，
每帧拿到的新信息量在 1 块和 2 块之间交替（实测 21 : 39），条会一顿一顿。

**时间常数必须按 dt 算，不能按帧数。** 光晕原来是每调用一次乘 0.93；
换 rAF 后 120Hz 屏每帧两次，按帧算会比 60Hz 屏暗快一倍。
`updateHalo` 现在是 `pow(0.93, dt/0.033)`。
实测两者能差 5.8 倍（安静房间 0.033 vs 上行 0.190），所以这不是口径洁癖，是数值真的不同。

**降噪（前处理）默认开**（`AUDIO_ENHANCE=spectral`；`off` 纯透传）。实测边界很清楚：

| 噪声 | SNR 增益 | 人声保真 |
|---|---|---|
| 50Hz 工频 @10dB | **+12.3 dB** | 0.997 |
| 粉红噪声（风扇）@10dB | +0.3 dB | 0.956 |
| 白噪声 @10dB | +0.4 dB | **0.883** |

谱减擅长抠掉**稳态窄带**（工频、啸叫），对**宽带噪声几乎无效，还会啃人声** ——
如果你所在环境是空调/风扇那种宽带噪声为主，用 `AUDIO_ENHANCE=off` 更好。

开关都满足同样的接线约束（`test_enhance.py`）：逐帧 1:1 不漂移、关掉逐样本透传、
人声保真 > 0.99、满幅不越界。代价是**固定 +20ms 延迟**（一帧 OLA）。
CPU 实测 0.04ms/帧（约 400× 实时），可以忽略。当前命中情况看 `/__health` 的 `enhance`。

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

**不是静音，是"她在记"。** 转录归她，字出现在她那儿 —— 但**归属不是她的**。

这一条以前写反了：字落在她的框里，不等于话是她说的。聆听的音频来自同一支麦克风，
帧头只有 magic/seq/flags，没有声源位，也没有声纹或分路。同一个房间的外放、客人、
隔壁，都会被收进来 —— 系统**分辨不出来**。

所以判定只在一处做（`show/attribution.py`）：

| phase | studio | 有声源 | who | known |
|---|---|---|---|---|
| prep / pause / end | — | 否 | — | — |
| live | talk | 是（1 个） | 王哥 | true |
| live | listen | 是（1..N） | **None** | **false** |

`who=None` 是**明确的"不知道"**，不是没填。它随 `asr` 事件一路下到页面和 `notes.jsonl`：

- 页面：行首标「王哥」或「现场」，铭牌在聆听时写「半拍 · 聆听」；
- 笔记：`{"who": null, "known": false, "basis": "聆听：声源不设限"}`；
- 喂模型：`_notes_block` 写成「〔现场·来源未知〕」，让她拿到笔记时也知道来源不确定。

`live + talk` 的 `who=王哥` 是**单声源假设**，不是识别结果。这个假设在有人外放音频或
房间里有第三个人时会失效 —— 那时帧照样进 `rtc_q`，被当成一轮发言，她会去回答那个人。
日志里 `basis` 会写明这是假设，方便排查。

想真正分辨，只能物理分路（耳机监听 / 主画面独立声道 / 同屋第二支麦单独成流）。
在那之前，这套设计的价值不是"分辨得准"，而是**不假称分辨得准**。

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

**说了话但没转写**，看 `uplink`（这组数就是为了把"没送出去"和"引擎没回话"分开）：

| 字段 | 含义 | 正常 |
|---|---|---|
| `pushed` | 真正 push 给引擎的帧数 | 一直涨 |
| `drops` | 队列满被静默丢掉的帧 | **0**，涨了就是跟不上 |
| `gated` | 她说话时按设计丢掉的帧 | 可以涨，**不是故障** |

**`conns` 按连接列出**（`cid` / `leader` / `device` / `frames` / `zero_ratio` / `dbfs` / `pushed`）。
两个标签页同时开着时，只有 leader 的上行有意义；非 leader 的帧服务端直接丢，
并下发 `role:{leader:false}` 让那一页**自己关麦**。不这么做的话，macOS 上后拿到
输入的那一路常常只收到静音 —— `/__health` 显示 0 帧、quality 日志却在报 50% 零帧，
两边对不上，排查只能靠猜。

顺序是命门：`become_leader()` 是惰性触发的（等下一帧才接班），
所以**必须先判断接管、再丢弃**。反过来写，新页面永远等不到那一帧。
| `last_push_age` | 距最后一次 push 的秒数 | < 0.1 |
| `engine_events` | 引擎回的事件数 | 一直涨 |
| `last_event` / `last_event_age` | 最近事件名与年纪 | `text`、< 1s |

`pushed` 涨而 `engine_events` 不动 → 音频送到了但 ASR 不认（看电平）；
两个都不动 → 上行没进引擎（看 `mic` 和队列）。

**"她到底听成了什么"**：`GET /__mic.wav` 取这条连接最近 10 秒上行音频，
连同 `audio.log` 里的 `听到（en→zh）：'…'` 一起看 —— 一个听、一个读，对得上才叫正常。

### 4.4 页面 ↔ 语音的 WS 事件

| 方向 | type | 含义 |
|---|---|---|
| 上行 | 二进制 | 16k int16 麦克风帧（20ms，4 字节帧头：magic+seq+flags） |
| 上行 | `config` | `{mic:1,device}` 握手：声明会用帧头 |
| 下行 | `role` | `{leader:true/false}` 这一页是不是 leader；**false 时页面立即关麦** |
| 上行 | `mic_gain` | `{db}` 客户端上行增益当前倍率（变了才发，2s 节流） |
| 上行 | `mic_stat` | 探针统计（`AUDIO_DEBUG=1` 才有） |
| 上行 | `user_text` | 打字（只给导演，**不进引擎**） |
| 上行 | `play` | `{state:"start"/"end"}` 播放状态 |
| 上行 | `interrupt` | 页面侧打断 |
| 上行 | `player` | `{ctx,bytes,played,playing}` 每 3s |
| 上行 | `frame` | 摄像头 JPEG（本地视觉） |
| 下行 | `asr` | `{text,final,filler,who,label,known,basis}` —— `who=null` 表示来源未知 |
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
| `sessions/<id>/audio.jsonl` | audio | 总结、重连补上下文 | `user.said` `ai.said` `ai.interrupted` `user.filler` `interrupt`；`user.said` 带 `who/known/basis` |
| `sessions/<id>/notes.jsonl` | audio | `_notes_block` | 聆听素材（不是对话）；`who=null` 表示来源未知 |
| `sessions/<id>/summary.md` | `distill` | 结束页、控制台历史 | 四段式总结 |
| `sessions/<id>/brief.md` | `distill` | `build_prompt` | 开播时压出来的简报 |
| `.private/memory.md` | `memory` | 新场次的开场 | 上一场摘要 |
| `.private/rtc.json` | 启动 | 适配器 | 引擎凭据（0600，**不进 git**） |
| `.private/audio-quality.jsonl` | `MicIngest` | 排查 / 复盘 | 上行体检告警：零帧率、丢帧、电平过低、客户端自报统计 |
| `.private/last-mic.wav` | `MicIngest` | 人工听 | 最近 10 秒上行音频（按连接隔离），出怪话或告警时落盘 |

**随时取的实时证据**：`GET /__mic.wav` 直接返回当前连接最近 10 秒的上行音频。
不用等它出怪话落盘，也不用翻过期录音。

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
tests/             全部测试脚本（test_*.py / test_*.js）
  test_flow.py     逻辑（38）
  test_ui.py       真浏览器渲染（16）：页面结构 + 波形数据源 + 包络时间常数
  test_console.py  每个按钮端到端（22）
  test_mic.py      上行入口：帧头/丢帧/零帧体检/连接隔离/告警去重与回滞
  test_agc.js      上行增益：轻语音抬起来、安静不抬噪声、限速、不削顶
  test_ambient.js  环境声口径：不受 AGC 影响、断线不归零、关麦清零
  test_enhance.py  上行前处理接线：1:1 不漂移/透传/人声保真/不越界
tools/             诊断探针与压测（probe_* / measure_latency / soak）
  probe_enhance.py 前处理评测：CPU、延迟、真实录音叠加噪声的 A/B
  probe_mic.py     上行探针：抓客户端真正发出的字节（虚拟/真实麦克风）
  probe_asr_lang.py ASR 对照：同一段真实录音换语言设置跑，验证 auto 行为
  probe_wave_timing.js 波形时间常数：现状 vs 建议的回落速度、起伏、拍频
  probe_wave_dom.py    波形 DOM 成本：几根条、每帧写多少次、真渲染耗时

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
  mic.py           上行唯一入口：拆帧头 / 体检 / 按连接留证
  vad.py           端点检测（silero 主，energy 兜底）
  enhance.py       上行前处理（谱减 + 门控）；`AUDIO_ENHANCE=spectral` 才接主链路
  adapters/        xknot_rtc（云端）、local_say（本地兜底）
  mock_server.py   模拟引擎，测协议用
```

---

## 七、可测性

测试分四层，**每层验的东西不一样**：

```bash
python3 tests/test_engine.py    # 契约：对着真云端引擎验协议（RUN_ENGINE=1）
python3 tests/test_prompts.py   # 提示词回归：纯逻辑 + 模型行为探针（RUN_DSH=1）
python3 tests/test_voice_e2e.py # 链路：模拟引擎 + 独立语音服务，跑完整回合
python3 tests/test_console.py   # 控制：每个按钮 → 端点 → 状态真的变了
python3 tests/test_ui.py        # 渲染：真开浏览器，看页面画出来没有

# push 时自动跑（.github/workflows/ci.yml）
python3 audit.py          # 17 项：语法 / 未定义名字 / 死代码 / 关键入口 / 端点 / 日志
python3 tests/test_flow.py      # 38 项：语气词、门控、委托、场次结构
python3 tests/test_ui.py        # 8 项：真开浏览器，标题副标题话题有没有渲染出来
python3 tests/test_console.py   # 22 项：每个按钮 → 端点 → 状态真的变了
```

**测试跑在沙盒里**：`LIVE_STATE_FILE` / `LIVE_SESSIONS_DIR` 可以把状态和场次指到临时目录，
所以 `tests/test_voice_e2e.py` 不会碰到正在直播的那一场。

`audit.py` 的第 4 项「关键入口」专门堵"重构时误删函数"——
这类错误的表现是**页面能开、接口 200、就是不理人**，最难查。


---

## 八、实测延迟

**量法**：`tools/measure_latency.py` —— 真实云端引擎，6 轮，每轮先用 `say` 合成一句问话，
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

**量法**：`tools/soak.py 200` —— 模拟引擎 + 独立沙盒（不碰正在直播的那场），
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
