# co-cast

> 版本号只定义在一处：`show/version.py`。这里不写死，避免又漂移。

**Two people on screen. Three in the room.**

A livestream stage where a human host and an AI co-host share the frame —
and a director agent sits behind them: gathering material before the show,
cueing during it, and staying out of the shot.

<img src="docs/stage-portrait.png" width="320" alt="the stage">

**[架构与数据流 → docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** · [图](docs/architecture.svg)

CI 在 push 时跑全部测试（`.github/workflows/ci.yml`）。
实测延迟：**说完 → 第一声 2.4 秒**（中位，真实引擎，见架构文档第八节）。

---

## 一、开起来

### 前置

- **macOS**（本地兜底依赖 `say`）+ **ffmpeg**（音频格式转换）
- Python 3.9+，依赖见 [`requirements.txt`](requirements.txt)：

```bash
pip install -r requirements.txt
```

- 引擎凭据（不填会用本地 `say` 兜底，能出声、但不会"听"也不会"想"）。把
  [`.env.example`](.env.example) 复制成 `.env` 或直接 `export`：

```bash
export VOICE_ENGINE="xknot://wss://llmworld.net/v1/tools/rtc?token=你的token"
export VOICE_TOKEN="你的token"
```

### 起服务

```bash
python3 serve.py 8765        # 舞台（页面、状态）
python3 audio_server.py      # 耳朵和嘴（麦克风、播放、引擎）
```

### 开一场

```bash
python3 live.py start "碳基生命+硅基生命" "AI沉思录，现在与未来"
#                      └─ 标题（必填）        └─ 副标题（必填）
```

**标题和副标题都是必填**——没有它们，这场在历史里就只是一个编号（`live.py start` 会直接拒绝）。

浏览器打开 `http://localhost:8765/`。**必须 localhost**，否则拿不到麦克风权限。

---

## 二、四个阶段，单向

```
start ──▶ 准备(prep) ──▶ 直播(live) ⇄ 暂停(pause) ──▶ 结束(end)
                                    （回不去准备）
```

| 阶段 | 摄像头 | 耳朵 | 出声 | 页面 |
|---|---|---|---|---|
| **准备** | **关** | **关** | **半拍不出声** | 标题 / 副标题 / 主播 / 话题 + 交办记录 |
| **直播** | 开 | 开 | 正常 | 同台（两个等大 4:3 框） |
| **暂停** | 开 | 关 | 静音 | 遮罩 |
| **结束** | 关 | 关 | — | 本场总结（滚动）+ 素材卡 |

**直播阶段半拍只听麦克风。** 打字不走对话，只当导演指令——因为打字要另开一条引擎会话，
而同一个 token 只允许一条：新的一开，正在跑的语音就被服务端踢断（这是"语音莫名断掉"的根因）。

**准备阶段是两个人：你和我（导演）。**

- 半拍**不出场**——她是演员，备料是后台的事。不做提示词约束，是**压根不送引擎**。
- 你说的话只落记录，由我读、我办、我回（`live.py reply`）。
- 她是聋的：音频根本不收，不是"听见不说"。
- 代价：我回得比半拍慢。准备页会显示「⟳ 已交给导演，等他回」，不是石沉大海。

回不到准备——想重新准备，就 `live.py start` 新开一场。

---

## 二·五、控制台（主播用）

```bash
open http://localhost:8765/console
```

一个给主播本人的页面，**不要放进直播画面**（手机或第二个屏幕开着）：

| 按钮 | 干什么 |
|---|---|
| **打断** | 她那句立刻停，麦克风交给主播 |
| **开始直播 / 暂停 / 结束** | 切阶段（开播前自动提炼，下播前自动总结） |
| **只听不说** | 她转写你说话、不出声（她的窗口变成转录窗） |
| **关我的麦** | 浏览器停止上行，波形立刻压平 |
| **字幕** | 含外部音源 / 仅对话 |
| 场次历史 | 最近在前，点开看那场的总结 |

**为什么只需要一个「打断」**：这套设计里，**她说话时麦克风根本不听**，所以
不需要回声消除、不需要打断阈值、不需要估算她还要说多久。
想插话就按键——**人比算法可靠**。

## 二·六、一场直播必须有什么

**没有标题和副标题，不许开播。** 这不是形式——历史上三场直播全叫「未命名」，
回头翻记录时根本认不出哪一场是哪个。

| 字段 | 必填 | 说明 |
|---|---|---|
| `title` | ✅ | 这一场叫什么 |
| `subtitle` | ✅ | 一句话说明这期聊什么 |
| `topics` | | 平台话题，3-5 个 |
| `category` | | 平台分类 |
| `started_at` | ✅ | 自动填 |
| `host` / `partner` | | 谁和谁 |

存在 `sessions/<id>/meta.json`，**指针文件只负责指向哪一场**。

```bash
python3 live.py start "碳基生命+硅基生命" "AI沉思录，现在与未来"
# 缺副标题会被直接拒绝，并告诉你缺什么

python3 live.py retitle 0003 "标题" "副标题"   # 给历史场次补
```

## 三、命令

```bash
python3 live.py status                  # 现在什么状态
python3 live.py start "标题" "副标题"    # 开新场次（两个都必填）
python3 live.py phase live|pause|end    # 切阶段（prep 只能靠 start）
python3 live.py title "主标题" "副标题"   # 改本场身份
python3 live.py topics "A股,闲聊"        # 话题标签（平台靠它分发）
python3 live.py category "财经 · 闲聊"

python3 live.py work "正在查资料"        # 后台工作条（会走时间）
python3 live.py work --step "拿到数据"   # 追加一步
python3 live.py work --done             # 收工

python3 live.py mute / unmute           # 台上闭嘴 / 放开
python3 live.py distill                 # 把准备阶段压成简报

python3 live.py tail                    # 最近几轮对话
python3 live.py tell "……"               # 带外塞一句指令（不改场景）
python3 live.py hush                    # 打断它
python3 live.py nudge                   # 让它自己接一句

python3 live.py feed 音频路径            # 准备一段外部音源
python3 live.py hotwords                # 本场 ASR 热词表

python3 live.py reply "……"              # 导演回一句（准备页可见）
python3 live.py prune                   # 删掉空场次
python3 live.py open                    # 用应用模式开舞台窗口（无地址栏）
```

**这些命令我（后台）会用**，你也可以直接敲。

---

## 四、一张图看清数据在哪

```
sessions/
  0001/                    ← 第 1 场（编号递增，不看日期）
    prep.jsonl             准备阶段：你说的话 + 后台干的活
    audio.jsonl            直播对白
    stage.jsonl            画面变化
    brief.md               开播前提炼的简报
    summary.md             下播后的总结
    cards.json             卡片
    hotwords.json          本场专名（喂给 ASR/prompt）
    monitor.md             实时监控指标

  .counter                 下一个场次编号
  .current.json            当前场次指针

.private/
  state.json               **唯一的状态真源**（阶段/静音/工作条/标题）
  rtc.json                 引擎凭据（0600）
  feed.wav                 待播放的外部音源
  show.md                  本场简报（直播阶段读这个）
  memory.md                上一场的记忆（开新场时写入）
```

**跨阶段只共用两样东西**：场次记录（磁盘）和简报（`show.md`）。
准备会话和直播会话的对话历史**互不可见**——台上不会冒出「你刚才让我找数据」。

---

## 五、模块

```
index.html  app.css  app.js  voice-client.js  content.js   前台（无构建，改完刷新即生效）

serve.py           舞台服务（8765）：页面、/__state、/__prep、/__work、上传、链接解析
audio_server.py    语音服务（8766）：WebSocket、门控、回合、引擎编排、指令执行
live.py            控制台客户端（所有命令）
monitor.py         本场监控（只读，写 monitor.md）
vision.py          本地视觉（OpenCV 人脸，不出机器）

show/
  state.py         唯一的直播状态（读写 .private/state.json，带文件锁）
  recorder.py      场次与事件流（append-only JSONL）
  distill.py       准备→简报、直播→总结
  memory.py        跨场记忆
  hotwords.py      ASR 专名
  brief.py         开播前的素材暂存
  feed.py          外部音源解码
  delegate.py      委托执行（我们这边的手）
  topics.py        话题与分类
  transcript.py    记录渲染

voice/
  ports.py         VoiceEngine 协议、Mode、Capabilities
  registry.py      按 URI 选适配器
  adapters/        xknot_rtc（云端）、local_say（本地兜底）
```

**解耦原则**：引擎只认 `VoiceEngine` 协议，换引擎不动上层。

---

## 六、测试

```bash
python3 test_flow.py      # 分诊/指令/热词/卡片/关键入口/HTTP 端点
python3 test_gate.py      # 门控数学（回声）
python3 test_vad.py       # VAD 环境适应 + 起音不丢
python3 test_engine.py    # 引擎契约（RUN_ENGINE=1 才真连云端）
python3 test_voice_e2e.py # 端到端语音：自己起模拟引擎+语音服务，跑一遍完整回合
python3 test_console.py   # 控制台每个按钮 → 端点 → 状态真的变了

python3 measure_latency.py 6   # 真实引擎延迟（要停 8766 释放会话）
python3 soak.py 200            # 200 轮稳定性压测（模拟引擎，独立沙盒）
python3 test_reconnect.py      # 引擎断线恢复（模拟引擎挂掉→重连→下一轮）
python3 live.py doctor         # 体检：依赖/端口/凭据/状态/磁盘
```

`test_voice.py` 是换引擎时的回归基准。

---

## 七、几条硬经验（踩过的坑，别再踩）

| 现象 | 真因 |
|---|---|
| 切阶段页面不动 | 状态搬家了，`rev` 没跟着搬 |
| 准备页藏起来 | 状态空了被当成"直播中"，现在默认"准备" |
| 说话它乱搭话 | `start` 没重置阶段，新场次一出生就在 `end` |
| 「嗯」被接话 | 语气词过滤挂在语音路径，兜底路径没挂 |
| 输入没反应 | 打字回合占着消息循环，`interrupt` 读不到 |
| 工作条不亮 | 状态写进了新家，端点还在读旧家 |
| 指令全废 | 重构时切片算错，函数被删了还不知道 → 现在有 `test_flow` 守着 |

**共同点：一个东西有多个副本，改了一处，另一处还在原地。**

---

## 八、已知边界

- **半双工**：它说话时不听。想插话靠客户端 barge-in（你盖过它才打断）。
- **端点判定在服务端**：实测 2.68 秒，偏保守（不切半句，但慢）。
- **委托窗口 60 秒**：它发起委托后 60 秒不回，整条会话断。
- **ASR 热词**走服务端 `.env`，不是每场动态。
- **多标签**：只让第一个连接的页面跑引擎会话（leader）。

---

## 九、一句话

**观众看到的是两个人；实际是三个人在配合。**
导演不该出现在画面里，但必须能看见、能控制。
