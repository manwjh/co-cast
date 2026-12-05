# 音频时间戳 · `/rtc` 全局时间（`features=clock,hold`）

> 状态：**端侧已实现**。协议语义以网关的
> [`rtc-time-model.md`](../../xknot_tools_api/doc/rtc-time-model.md) 为准，
> 本文只讲 Live 端怎么接、接在哪。
>
> 原提案（`features=audio_ts` + 段尾单帧 `audio.meta`）已被网关采用后的
> `clock`/`hold` 方案取代：段起止拆成两帧，另加时钟域握手与周期同步。

---

## 1. 为什么需要

`/rtc` 上行是裸 PCM（16k 单声道、20ms 一帧），帧里没有时间。服务端的 ASR、
VAD、回答音频和端侧的录音、日志、画面、`speech.jsonl` 只能靠各自收到的顺序
推时间，误差是整段排队 + 网络延迟。重连/补发时更无法判断中间空了多久。

Live 本地已经有一把**全场时钟**（[`show/clock.py`](../show/clock.py)）：

- 原点 = 场次开播（`sessions/<id>/meta.json` 的 `started`）；
- 进程内用 monotonic 推进，不受 NTP 校时跳变；
- 每帧音频带采集时刻（帧头 v2），VAD 段落写 `t0_ms/t1_ms`。

`features=clock` 就是把这条时间轴**随包**告诉 `/rtc`。

## 2. 协商

```text
wss://…/v1/tools/rtc?features=assist,assist.pull,clock,hold
```

- `clock`：`clock.hello` / `clock.ping` / `audio.meta`；
- `hold`：用户开口时服务端先暂停下行音频（依赖 `clock`）；
- Live 默认值见 `app/config.py::features`，可用 `VOICE_FEATURES` 覆盖；
- 服务端在 `session.created.features` 回显；**没回显就一个时间帧都不发**，
  老网关/老端侧行为完全不变。

## 3. 端侧发出的帧

### 3.1 时钟域（每连接一次 + 每 15s）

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

### 3.2 每个本地 VAD 段两帧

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

### 3.3 键盘打断

回答期间的键盘 `finish_text` 可带：

```json
{"event":"finish_text","client_time_ms":<开播后毫秒>,"played_ms":<播放位置>}
```

`played_ms` 由 `Session.played_or_last()` 给：播放时钟已被 `play_end` 清零时，
退回最后一个算得出来的位置，所以 `cancel` **一律带数**，服务端不需要按
`server_sent` 猜。没有播放过才是 0。

### 3.4 收尾保证（end + finish_audio 成对）

正常结束、被打断、断线、换场、泵异常退出——音频泵的 `finally` 都会补发
`audio.meta end` + `finish_audio`（用 `last_t + 20` 和已推帧数）。只有 start
没有 end 的段不会再出现，服务端不会因为缺收尾把 hold 挂住。

### 3.5 重连

- WS 重连（不是页面刷新）会重新发 `clock.hello`；同一进程内 `seg` 继续单调递增，
  服务端按新会话接收，不会回退。
- 页面换 leader 但引擎 WS 还活着时**不重发** hello——那是同一条连接、同一个
  时钟域，重发只会多一次 rebind。

## 4. 落点

- 协议常量：`agentic_rtc/protocol.py`（`EV_CLOCK_*` / `EV_AUDIO_META` / `FEATURE_CLOCK` / `FEATURE_HOLD`）；
- 发送：`agentic_rtc/adapters/xknot_rtc.py`（`clock_hello` / `clock_ping` /
  `audio_meta_start` / `audio_meta_end` / `finish_text`）；
- 接线：`app/turn/rtc.py`（绑定时钟域、15s ping、音频泵的段边界、文字提交）；
- 时钟源：`show/clock.py`（`t0()` / `t_ms()` / `audio_ms()`）。
- 回归：`tests/test_clock_protocol.py`（mock 网关，22 项）。

## 5. 与本地记录的关系

`speech.jsonl` 的 `t0_ms/t1_ms` 和 `audio.meta` 用同一组值，所以事后可以
「服务端日志第 12 段」↔「本地 speech.jsonl 第 12 段」↔「录音第 41.2 秒」
一一对上；这段区间不参与 LLM 上下文，只是元数据。
