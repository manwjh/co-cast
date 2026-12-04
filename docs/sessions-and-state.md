# 状态机与会话 lane

> 两条状态真源、一套半双工门控、按用途分 lane 的会话路由。
> 起因（2026-12-04）：刷新一次直播前台，云端看板就多一张「可续 59.9m」的会话卡片。

---

## 0. 两条状态真源

| 真源 | 位置 | 形态 | 用途 |
| --- | --- | --- | --- |
| **磁盘态** | `app/state.py` → `.private/state.json` | `rev` 单调 + `fcntl` 锁 + `_touch` 敲门 | 场次状态（phase/scene/muted/work/…），刷新/重启不丢 |
| **活状态** | `app/runtime.py` → 进程内 `CTX` | 内存 dict，有 `reset` | 连接级瞬时态（leader、当前 lane、引擎实例） |

规则：**磁盘是唯一真源**；活状态只是它的进程内缓存。多标签页只同步画面（磁盘态），
不各自持有副本。

---

## 1. 半双工门控（`app/turn/session.py`）

对话是半双工：她说话时麦克风不听（所以**不需要 AEC 消回声**）。核心不变量：

1. 她说时闭麦；关门后留 **350ms 扬声器混响尾巴**再开输入门。
2. **打断 = `play_end(force)` + `cut` + `engine.cancel`** —— 只这三件事，不抢先、不截流。
3. 上行前处理**按连接隔离**（`Session` 级实例，不跨页共享）。

---

## 2. 回合状态机

> v5 后：**轮次由服务端开启**，本地只做「已确认在回答」的执行记录。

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

关键点：

- **`finish_text` ≠ 开一轮**。它只记转写、发字幕、进 `_pending_decision`
  （`LIVE_DECISION_GRACE` 默认 2.5s）。过了宽限还没有 `session.state responding` /
  `response.created`，就认为这句是 `none`（空转/垫话），静默回到聆听。
- **`session.state phase`**：`responding` → 开轮；`awaiting` → `turn_state=awaiting`
  （保持 busy，等 `assist.result`）；`listening` → 收轮。这是服务端的权威相位信号。
- **本地 VAD 不抢切流**：`speech_started` 不再置 `cut` / `stop_play`，只由用户按「打断」
  或服务端 `response.canceled` 切流（语义 barge-in，见 [`rtc-protocol.md`](rtc-protocol.md) §3.3）。

---

## 3. 会话 lane（`app/turn/hub.py`）

`EngineHub` 是进程内**所有**引擎连接的唯一出口。v5 之前一把 key 只允许一条会话，裸连会被踢；
v5 改成「同一把 key 可同时跑多场（不同 conversation_id）」，裸连就静默地活下来——
**每连一次，云端看板多一张卡片**。

所以规则是：**一用途一条 lane，一条 lane 一个稳定 id**。

| lane | conversation_id | 谁在用 | 生命周期 |
| --- | --- | --- | --- |
| `talk` | `<场次 id>` | `rtc_loop`（主对话） | 按场次常驻，换场才关 |
| `listen` | `<场次 id>-listen` | `translate_loop`（聆听/翻译） | 跟随连接，刷新即续接 |
| `plan` | `<场次 id>-plan` | `brain/rtc_plan.plan`（文本提炼） | 一次调用 |
| `say` | `<场次 id>-say` | 临时 TTS/递话（非直播期） | 复用模块引擎 |
| `preview` | `<场次 id>-preview` | 音色试听 | 一次调用 |

- 派生规则在 `show/recorder.py:lane_conversation_id()`：主对话用场次 id 本身，其它 lane
  加固定后缀。
- **不带 `conversation_id` 的 `/rtc` 连接 = 云端新建一个会话**。新增任何旁路会话，
  必须先在 `hub.LANES` 登记、并走 `HUB.spawn()`；直接 `XknotRTC(...)` 就是给看板加卡片。
- 不共用同一个 id：`/rtc` §9.7 规定同一 `conversation_id` 只允许一条活连接，
  共用会互相 `replaced`（4001）。

---

## 4. 刷新 = 续接，不是新建

```
页面刷新 → WS 重连 → 新 leader
        → talk   : 复用 SHOW["eng"]（stream_ready 就不重发配置）
        → listen : 关闭旧连接 → 用同一个 <场次>-listen 重新握手
                   → 服务端回 session.created{resumed:true}
```

`/__health.lanes` 直接给出当前进程开着的每条 lane：

```json
"lanes": {
  "talk":   {"conversation_id": "bfcb77a8…", "ready": true, "resumed": true},
  "listen": {"conversation_id": "bfcb77a8…-listen", "ready": true, "resumed": true}
}
```

查「看板上又多了一张卡片」时先看这里：如果 `listen` 的 id 不是 `<场次>-listen`，
就是又有人绕过中台裸连了。

---

## 5. 已知约束与未决项

- **平台侧** `rtc_conversation_ttl_s` 默认 3600s：客户端断开后会话还在内存里留一小时。
  这是设计（NAT 断线要能续），不是泄漏；只要 id 稳定，看板上就只会有一场直播的固定几条 lane。
- **聆听模式下 talk 会话仍在线**：它不听不说但连接占着。彻底统一有两条路——
  (1) 中台只保留「当前 active lane」，切 studio 关一条开一条（简单，但切一次握手）；
  (2) 用 `session.config.patch` 把同一连接切成 `bypass_llm + output:text`（真单管道，但要
  重构 `rtc_loop`/`translate_loop` 收帧归属）。当前未决。

---

## 6. 回归

`tests/test_lanes.py`（lane 身份与续接）、`tests/test_replaced.py`（replaced 不自动重连）、
`tests/test_none_silent.py`（none 不开假回合）、`tests/test_conversation.py`（conversation 恢复）。
