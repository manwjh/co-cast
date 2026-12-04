# 直播中台的会话路由（lane）

> 起因：2026-12-04 云端 `/internal/rtc` 看板上，刷新一次直播前台就多一张
> 「可续 59.9m」的会话卡片；同一时刻有两条 `在线`。查下来不是信号被推了
> 两遍，而是**会话被开了两条**。

## 1. 现场证据

云端看板上的 6 张卡片分成两类，id 形状不一样：

| 卡片 id | 谁 | 说明 |
|---|---|---|
| `bfcb77a8…871af`（无连字符） | 主对话 | 我们场次 meta 里的 `conversation_id`（`uuid4().hex`） |
| `90739a62-ca76-…`（标准 UUID） | 聆听/翻译 | 没带 id，服务端自动生成 —— 每连一次一个 |

`audio.log` 里能直接对上：

```
RTC 新会话：conversation=6b438df8-66a0-47cb-8b44-5381d12a653d   ← 12:33:11 刷新
RTC 新会话：conversation=8b889d10-8b6d-49d7-a6b2-eb32550c242b   ← 12:33:17 刷新
RTC 新会话：conversation=7489d391-86c8-4e5c-b1b8-6b1ac594643c   ← 12:33:29 刷新
RTC 会话续接：conversation=bfcb77a8… 恢复 0 轮历史                ← 主对话一直是同一个
```

结论：

- **信号没有双推**。上行麦克风在 `app/turn/ws.py` 里按 `studio` 只进一条
  队列（`listen → tr_q`，否则 `rtc_q`），同一条 PCM 不会同时喂两条会话。
- **会话开了多条**。主对话早就带 `conversation_id`，但聆听/翻译那条在
  `translate_loop` 里直接 `XknotRTC(uri, tok, language=…)` 裸连，没有 id。
- v5 之前一把 key 只允许一条会话，裸连会被服务端踢掉；v5 改成
  「同一把 key 可同时跑多场（不同 id）」之后，裸连全都活下来了 ——
  刷新一次就多一条，60 分钟后才回收。

## 2. 规则：一用途一条 lane，一条 lane 一个稳定 id

`app/turn/hub.py` 是进程内所有引擎连接的**唯一出口**：

| lane | conversation_id | 谁在用 | 生命周期 |
|---|---|---|---|
| `talk` | `<场次 id>` | `rtc_loop`（主对话） | 按场次常驻，换场才关 |
| `listen` | `<场次 id>-listen` | `translate_loop`（聆听/翻译） | 跟随连接，刷新即续接 |
| `plan` | `<场次 id>-plan` | `brain/rtc_plan.plan`（文本提炼） | 一次调用 |
| `say` | `<场次 id>-say` | 临时 TTS / 递话（非直播期） | 复用模块引擎 |
| `preview` | `<场次 id>-preview` | 音色试听 | 一次调用 |

不带 `conversation_id` 的 `/rtc` 连接 = 云端新建一个会话。所以
**新增任何旁路会话时，必须先在 `LANES` 登记、并走 `HUB.spawn()`**；
直接 `XknotRTC(...)` 就是给看板加一张新卡片。

派生规则在 `show/recorder.py:lane_conversation_id()`：主对话用场次 id
本身，其它 lane 加固定后缀。不共用同一个 id —— `/rtc` §9.7 规定同一个
`conversation_id` 只允许一条活连接，共用会互相 `replaced`（4001）。

## 3. 刷新 = 续接，不是新建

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

查「看板上又多了一张卡片」时，先看这里：如果 `listen` 的 id 不是
`<场次>-listen`，就是又有人绕过中台裸连了。

## 4. 还没做的（下一步）

- **聆听模式下 talk 会话仍在线**。它不听、不说，但连接占着，看板上会
  同时出现 `在线` 的两条（talk + listen）。彻底统一有两条路：
  1. 中台只保留"当前 active lane"，切 studio 时关一条、开另一条
     （简单，但切模式有一次握手）；
  2. 用 `session.config.patch` 把同一个连接切成 `bypass_llm + output:text`
     （真正一条管道，但要重构 `rtc_loop`/`translate_loop` 的收帧归属）。
- **平台侧**：`rtc_conversation_ttl_s` 默认 3600s，客户端断开后会话还会
  在内存里留一小时。这是设计（NAT 断线要能续），不是泄漏；但如果中台
  能保证 id 稳定，看板上就只会有一场直播的固定几条 lane。
