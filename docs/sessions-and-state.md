# 状态机与会话 lane

> 场次状态在磁盘、连接状态在内存、页面只持有视觉瞬态；
> 一套半双工门控，按用途分 lane 的会话路由。

---

## 0. 状态的三个层次

| 层 | 位置 | 形态 | 用途 |
| --- | --- | --- | --- |
| **场次态（真源）** | `app/state.py` → `.private/state.json` | `rev` 单调 + `fcntl` 锁 + `_touch` 敲门 | phase/scene/muted/work/音色/翻译/话语权…，刷新/重启不丢 |
| **连接态（进程内）** | `app/runtime.py` → `CTX` | 内存 dict，有 `reset` | leader、当前会话、引擎实例、lane 句柄 |
| **页面视觉态（进程内）** | `app/http/stage.py` → `STATE` | 内存 dict，随进程消失 | camVisible / aiVisible / mirror / guides / cardIndex / ai 面板；刷新后回默认 |

规则：**场次态以磁盘为准**；页面视觉态不是真源，`get_state()` 每次都会用磁盘态覆盖
同名业务字段（phase/scene/media/…），避免两份真源打架。

热路径只读缓存：`app/state.py:cached()` 提供 100ms 的读透缓存，供
`is_muted()` / `is_watching()` 这类每块音频都会问的数据面使用；`update()` 写完
立即 `invalidate()`，本进程写立即可见，外部 CLI 写最多晚 100ms。`phase` 属于
控制面，不走这个缓存。

---

## 1. 半双工门控（`app/turn/session.py`）

对话是半双工：她说话时麦克风不听（所以**不需要 AEC 消回声**）。核心不变量：

1. 她说时闭麦；客户端回报 `play end`（或服务端终止事件）才开输入门。
2. **打断 = `play_end(force)` + `cut` + `engine.cancel`** —— 只这三件事，不抢先、不截流。
3. 上行前处理**按连接隔离**（`Session` 级实例，不跨页共享）。

---

## 2. 回合状态机

> **轮次由服务端开启**，本地只做「已确认在回答」的执行记录。

本地回合生命周期（`app/turn/rtc.py` 的 `rtc_loop`）：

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
                              │                              │
                              ▼                              ▼
                         end_turn()                     emit(ai_cut) → end_turn()
                         ai_done                        （用户打断 → 已播前缀保留在页面）
```

`Session.turn_state` 只有三个值：`listening` / `waiting` / `responding`。
`waiting` 表示「已发 finish_audio、等服务端开轮」，`sess.busy()` 在等待/回答期间为真，
麦克风据此闭住。

关键点：

- **`finish_text` ≠ 开一轮**。它只记转写、发字幕、进 `_pending_decision`
  （`LIVE_DECISION_GRACE` 默认 2.5s）。过了宽限还没有 `session.state responding` /
  `response.created`，就认为这句是 `none`（空转/垫话），静默回到聆听。
- **`session.state phase`**：`responding` → 开轮；`awaiting` → `turn_state=awaiting`
  （保持 busy，等 `assist.result`）；`listening` → 收轮。
- **本地 VAD 不抢切流**：`speech_started` 不置 `cut` / `stop_play`，只由用户按「打断」
  或服务端 `response.canceled` 切流（语义 barge-in，见 [`rtc-protocol.md`](rtc-protocol.md) §3.3）。

---

## 3. 会话 lane（`app/turn/hub.py`）

`EngineHub` 是进程内**所有**引擎连接的唯一出口。`/rtc` 允许同一把 key 同时跑多场
（不同 `conversation_id`），所以裸连不会失败，只会**每次刷新在云端多一张卡片**。

规则：**一用途一条 lane，一条 lane 一个稳定 id**。

| lane | conversation_id | 谁在用 | 生命周期 |
| --- | --- | --- | --- |
| `talk` | 本场 `meta.conversation_id`（UUID） | `rtc_loop`（主对话） | 按场次常驻，换场才关 |
| `listen` | `<conversation_id>-listen` | `translate_loop`（聆听/翻译） | 跟随连接，刷新即续接 |
| `plan` | `<conversation_id>-plan` | `brain/rtc_plan.plan`（文本提炼） | 一次调用 |
| `say` | `<conversation_id>-say` | 临时 TTS / 手动自述（非直播期） | 复用模块引擎 |
| `preview` | `<conversation_id>-preview` | 音色试听 | 一次调用 |

- 派生规则在 `show/recorder.py:lane_conversation_id()`：主对话用场次 meta 里的
  `conversation_id`，其它 lane 加固定后缀。
- **不带 `conversation_id` 的 `/rtc` 连接 = 云端新建一个会话**。新增任何旁路会话，
  必须先在 `hub.LANES` 登记、并走 `HUB.spawn()`。
- 不共用同一个 id：同一 `conversation_id` 只允许一条活连接，共用会互相 `replaced`（4001）。

---

## 4. 刷新 = 续接，不是新建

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
就是又有人绕过中台裸连了。

---

## 5. 已知约束与未决项

- **平台侧** `rtc_conversation_ttl_s` 默认 3600s：客户端断开后会话在内存里留一小时。
  这是设计（NAT 断线要能续），不是泄漏；只要 id 稳定，看板上就只会有一场直播的固定几条 lane。
- **聆听模式下 talk 会话仍在线**：它不听不说但连接占着。彻底统一有两条路——
  (1) 中台只保留「当前 active lane」，切 studio 关一条开一条（简单，但切一次握手）；
  (2) 用 `session.config.patch` 把同一连接切成 `bypass_llm + output:text`（真单管道，但要
  重构 `rtc_loop`/`translate_loop` 收帧归属）。当前未决。
- **页面视觉态不落盘**：刷新后摄像头/镜像/安全区/卡片序号回默认；这是有意的，
  避免把设备相关的显示偏好写进场次记录。
- **音频 JSONL 只尾部读**：补上下文、列笔记这类「最近 N 条」用
  `show.recorder.tail_jsonl()`，不回读整场；归纳/计数类仍全读。
- **多舞台页**：先连上的一页成为 leader，负责开麦、跑引擎、播音频；后连的页
  只是跟随页，但仍会收到 `asr` / `ai_text` / `ai_done` / `turn` / `directive`
  等广播，所以文本与阶段一致，只是没有声音。音频不广播，避免双声与回声。

---

## 6. 回归

`tests/test_lanes.py`（lane 身份与续接）、`tests/test_replaced.py`（replaced 不自动重连）、
`tests/test_none_silent.py`（none 不开假回合）、`tests/test_conversation.py`（conversation 恢复）。
