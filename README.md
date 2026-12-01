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
python3 server.py            # 一个进程：舞台 + 耳朵 + 嘴（默认 :8765）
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
| **直播** | 开 | 开 | 正常 | 同台（两个等大 4:3 框）/ 看人 / 看她 / 观看 |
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
| **这一轮别接** | 下一次停顿不接话；按一次只挡一轮，之后自动恢复 |
| **开始直播 / 结束** | 切阶段（开播前自动提炼，下播前自动总结） |
| **新的一场** | 填标题 + 副标题 → 建新场，进入准备页；填好简报再开始直播；直播 / 暂停中禁用 |
| **工作** | 聆听 / 对话 / 暂停；聆听她只记，对话她参与，暂停都离开（麦克风自动关） |
| **聆听 · 翻译** | 聆听时翻不翻；方向 英→中 / 中→英 |
| **对话 · 话语权** | 自动 / 人；「人」时 AI 不自动接，按「说完了」才接 |
| **说完了** | 人拿话权时让 AI 接（只在「人」时可用） |
| **声音** | 音色 ID（下一场生效）、语速（本地播放 0.75–1.4，音高会略变）、试听 |
| **字幕** | 含外部音源 / 仅对话 |
| **版面** | 同台 / 看人 / 看她 / 观看 / 黑场（画面归谁） |
| **AI 只看不说** | 观看版面里她默认不接话，这里可关 |

**聆听窗**：每行带**来源**——能确知是他说的写「王哥」，不能确知就写「现场」并压暗（同一支麦克风里，外放、客人、隔壁都会被收进来，系统分辨不出来，所以不假称知道）。铭牌在聆听时写「半拍 · 聆听」，底部一行「只记不说 · 来源未知」。「翻译」开时在每行下面多一行译文（RTC 的专职会话：一条会话同时出原文和译文）。只要不是「聆听」，主播窗口就不留字——记是她的活儿。

**翻译方向**：默认**英→中**，控制台可切**中→英**（或 `live.py direction en2zh|zh2en`）；译文行用单字前缀 `中` / `英`（目标语言）。ASR 语言默认 `auto`（`VOICE_LANGUAGE`），先听对再翻译。

**方向配置和实际说话不符时要能看见**：配 en→zh 却一直说中文时，提示词会把中文"翻"成中文 —— 不报错、不出声、字幕照旧，最像"翻译坏了"。所以：提示词明确要求「本来就是目标语言就原样输出」，同时 `_warn_dir_mismatch` 在日志里报一次并给出该切的方向（`python3 live.py direction zh2en`）。

**端点**：默认 `VAD_BACKEND=off`——端点只认云端 `finish_text`，本地 VAD **不再决定**这一轮该不该答（打开也只提前 flush，不做主判）。云端收尾 `response.done` 和 `done` 都算一轮结束；20s 没出声 / 出声后音频停 12s 会触发回答看门狗，强制 `cancel` + 复位 + `ai_done(timeout)`，不让 `answering` 吞掉后续轮次。实测：云端点约 2.1–3.0s，但 0.7s 停顿不会切句，两句话完整进 ASR；本地 VAD 会在停顿处抢先答并吞掉后半句。

**声音**：RTC 的 `session.config` 实测支持 `voice_id`（音色），**不支持 `speed`**——发 `speed` 会让服务端直接关会话。所以「语速」做成本地播放速度（舞台和试听同一条路径，0.75–1.4），不改 TTS 合成，音高会跟着略变。音色在下一场开播时生效（本场换声会清上下文）；试听立即。

**记录归记录**：聆听时，麦克风**只进专职聆听会话**（`input=audio, output=text`），主搭档会话不听。原文进 `notes.jsonl`（本场素材），**不进** `audio.jsonl`（对话）；译文由同一条会话的 `llm.delta` 直接推给页面。暂停时两条会话都不进。她之后可以用 `delegate` 或重连时的 prompt 把笔记当素材取用。
| 场次历史 | 最近在前，点开看那场的总结 |

主播那一格右上角会显示「**麦已关**」——不用靠波形猜。

页面顶部有一行「**现场**」：`已播 00:12 · 观看 · 素材 2/5 · 她：“……”`——
一眼知道现在在哪，不用低头找。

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

## 二·七、版面：画面归谁

一条轴，五个版面。**版面只回答一个问题：这块画面归谁。**

| 版面 | scene | 画面 |
|---|---|---|
| 同台 | `dual` | 两块等大 4:3：上面王哥，下面半拍 |
| 看人 | `solo` | 他满屏竖构图；她收成底部一条字幕 |
| 看她 | `ai` | 她是一个圆（圆上一圈声纹）；他退到右上角小窗 |
| 观看 | `media` | 素材为主；两人两个等大的临场窗 |
| 黑场 | `blank` | 只剩标题 |

「侧重」（看人 / 看 AI / 平）那一行已经删了：它不是第三个按钮，它就是版面。
修一个修饰符改不出新构图，想要新构图就给它一个版面——这是这一节唯一要守的规矩。

**看人**：摄像头铺满，`object-fit:cover` 从 16:9 裁成 9:16，所以相机要竖着构图，
或者人坐近一点；他的字幕走顶部，她的字走底部渐变带，一上一下不打架。

**看她**：她没有摄像头，圆就是她的形状，名字刻在圆里。这张脸是一个独立组件
（`face.js`）：`Face.mount(el, {name})` 挂上去，之后只喂两句话——
`setState('listen'|'think'|'speak'|'idle')` 和 `setLevel(0..1)`；尺寸走 `setScale(k)`，
也可以直接改 CSS 变量 `--face-scale`（舞台按 `-` / `=`，或开页面时 `?face=1.2`）。
放大是往上长，不会压到下面的字。圆上一圈细条是她的声纹，
长度来自真实下行电平；她说话时环亮、余波扩散；她听的时候整圈往里收，那时亮的是他那个小窗。
字放在圆下面——一句话三四十个字，圆里装不下。

右上角他的小窗平时是正常亮度，**她开口的时候他才退暗**（.72 → .42）。别按帧开关：
人的电平一走一停，那样小窗会一闪一闪。「他刚说过」留 0.7 秒再落回去。

**光圈**：三个版面共用一个规则——**一次只亮一个**。谁在说，谁亮，另一个压到 70%。
电平只有一个来源（`updateHalo`），由 `--lvl` / `--who` 两个 CSS 变量喂给画框和圆。

圆自己还有三种样子（`body[data-ai]`，由 `app.js` 每帧写）。
环和刻度**一直亮着**（绿，2px / 2.4px），状态只改幅度和亮度：

| 状态 | 环 | 刻度 |
|---|---|---|
| 听 | 2px，52% | 整圈一起慢慢呼吸（3.4 秒一次），幅度小 |
| 想 | 2.5px，62%，一段亮弧绕圈走 | 一波亮的地方绕着流（2.2 秒一圈） |
| 说 | 2.5px，92%，起光晕 | 每根条就是她那一拍的音量，幅度最大 |
| 待命 | 2px，52% | 几乎不动，但没死 |

别加第二套动效，观众会读不出来。

- **切版面**：导演台「版面」→ 同台 / 看人 / 看她 / 观看 / 黑场；或 `live.py scene solo`；舞台上按 `2` / `3` / `4` / `7` / `6`。
- **素材带**：开播前把图片 / 视频 / 链接排成一条带（拖入、粘贴都会自动加进去；准备阶段只排队、不上屏）。直播中 `]` 下一个、`[` 上一个、`0` 收主画面。
- **快捷键**：`]` `[` 切素材，`0` 收主画面，空格 暂停/继续视频，`h` / `j` / `k` 切版面（看人 / 看她 / 同台）。
- **放素材（主路径）**：直播中直接把图片 / 视频**拖进舞台**，或按 ⌘V / Ctrl+V **粘贴**截图或链接——素材直接上主画面。上传的图片/视频存在 `.private/media/`，走 `/media/<hash>` 播放。
- **放素材（备选）**：`live.py media <url>`（脚本 / 远程用）。支持 mp4/webm、图片、YouTube / B 站嵌入；普通网页可能被对方的 X-Frame-Options 挡住。
- **只看不说**：主画面是主角，AI 默认只转写、不接话（`media.mute_ai`，默认开）。导演台「AI 只看不说」可关；或 `live.py media <url> --talk` 允许它讨论。
- **声音**：主画面默认静音，避免被麦克风收进去形成回声；要出声用 `live.py media <url> --sound`，带声音的自动播放需要点一下。
- **收掉**：`live.py media off`，或导演台「同台」回双框。

**字号**：台上说话的字只有一个旋钮 `--fs-live`（竖屏 `5vw`、横屏 `2.3vw`），主播字幕和 AI 文字共用；名字/状态走 `--fs-kicker`。改字号只动这两个变量，两边一起变。

**持久化**：`scene` / `media` 都落在 `show.state`（state.json），服务重启后版面不丢。合法值只有一个出处：`show/state.py` 的 `SCENES / MEDIA_KINDS`。老的 `focus` 字段读的时候会被丢掉。

**扩展方式**：版面就是 `scene` 的新值；`media` 是它的修饰符。再加版面 = 加一个 scene id + 一段 CSS + 一个渲染分支，状态模型不变。

## 三、命令

```bash
python3 live.py status                  # 现在什么状态
python3 live.py start "标题" "副标题"    # 开新场次（两个都必填）
python3 live.py phase live|pause|end    # 切阶段（prep 只能靠 start）
python3 live.py studio talk|listen      # 工作：对话 / 聆听
python3 live.py translate on|off        # 聆听时翻不翻
python3 live.py direction en2zh|zh2en   # 翻译方向
python3 live.py floor auto|human        # 话语权：自动 / 人
python3 live.py yield                   # 人拿话权：说完了，让 AI 接
python3 live.py scene media             # 观看版面（也可 dual / blank ...）
python3 live.py media <url>             # 放主画面：视频 / 图片 / 嵌入（默认 AI 只看不说）
python3 live.py media <url> --talk      # 同上，但允许 AI 接话讨论
python3 live.py media off               # 收主画面，回同台
python3 live.py rundown add <url>       # 加入素材带（--no-show 只排队）
python3 live.py rundown next|prev|close|clear|list
python3 live.py focus host|ai|none      # 旧命令：= 看人 / 看她 / 观看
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
  memory.md                上一场的记忆（开新场时写入）
```

**跨阶段只共用两样东西**：场次记录（磁盘）和简报（`sessions/<id>/brief.md`）。
准备会话和直播会话的对话历史**互不可见**——台上不会冒出「你刚才让我找数据」。

---

## 五、模块

```
index.html  app.css  app.js  voice-client.js              前台（无构建，改完刷新即生效）

server.py          单进程（8765）：页面、状态、上传、链接 + 语音 WS、门控、回合、引擎编排
audio_server.py    语音逻辑库（被 server.py 复用；不再单独启动）
live.py            控制台客户端（所有命令）
monitor.py         本场监控（只读，写 monitor.md）
vision.py          本地视觉（OpenCV 人脸，不出机器）

show/
  state.py         唯一的直播状态（读写 .private/state.json，带文件锁）
  recorder.py      场次与事件流（append-only JSONL）
  compose.py       提示词拼装器（角色 × 状态 × 本场上下文，唯一入口）
  director.py      准备阶段的导演（分节问导演 + 直播带外递话）
  distill.py       准备→简报、直播→总结
  memory.py        跨场记忆
  hotwords.py      ASR 专名
  brief.py         开播前的素材暂存
  feed.py          外部音源解码
  delegate.py      委托执行（我们这边的手）
  topics.py        话题与分类
  transcript.py    记录渲染

prompts/
  roles/           常驻身份（persona.md 半拍 / host.md 王哥 / director.md 导演）
  skills/          状态行为（listen / watching / translate / muted，按 state 挂载）
  tasks/           一次性任务模板（提炼 / 总结 / 导演指令 / 翻译，占位符 {content} 等）

voice/
  ports.py         VoiceEngine 协议、Mode、Capabilities
  registry.py      按 URI 选适配器
  adapters/        xknot_rtc（云端）、local_say（本地兜底）
```

**解耦原则**：引擎只认 `VoiceEngine` 协议，换引擎不动上层。提示词同理——资产外置
在 `prompts/`，措辞改文件不碰代码；`show/compose.py` 是唯一的拼装入口。

---

## 六、测试

```bash
python3 tests/test_flow.py      # 分诊/指令/热词/卡片/关键入口/HTTP 端点
python3 tests/test_vad.py       # VAD 环境适应 + 起音不丢
python3 tests/test_mic.py       # 上行入口：帧头/丢帧/零帧体检/连接隔离
python3 tests/test_enhance.py   # 上行前处理：谱减+门控 1:1 不漂移/透传/人声保真
node tests/test_agc.js          # 上行增益：轻语音抬起来、安静不抬噪声、不削顶
node tests/test_ambient.js      # 环境声口径：不受 AGC 影响、断线不归零、关麦清零
python3 tests/test_engine.py    # 引擎契约（RUN_ENGINE=1 才真连云端）
python3 tests/test_prompts.py   # 提示词回归（纯逻辑；RUN_DSH=1 加跑模型行为探针）
python3 tests/test_voice_e2e.py # 端到端语音：自己起模拟引擎+语音服务，跑一遍完整回合
python3 tests/test_console.py   # 控制台每个按钮 → 端点 → 状态真的变了

python3 tools/measure_latency.py 6   # 真实引擎延迟（要停服务释放会话）
python3 tools/soak.py 200            # 200 轮稳定性压测（模拟引擎，独立沙盒）
python3 live.py doctor               # 体检：依赖/端口/凭据/状态/磁盘
```

### 麦克风上行到底发出了什么

ASR 听不清时，先分清是**发送侧**还是**服务端**的问题。`tools/probe_mic.py` 把客户端
实际发出的字节抓下来（含逐帧零散度和电平），别靠猜：

```bash
# 基准：虚拟麦克风喂已知音频，不碰真麦克风
python3 tools/probe_mic.py --wav /tmp/sine48k.wav --seconds 8

# 真实麦克风（会录到房间里的声音，产物只留在本机）
python3 tools/probe_mic.py --real --seconds 10

# A/B 浏览器音频处理：Apple 神经语音隔离 / 关降噪 / 关自动增益
python3 tools/probe_mic.py --real --voice-isolation
python3 tools/probe_mic.py --real --no-ns --no-agc
```

产物在 `<out>/sent.wav` 和 `report.json`。判定口径：

| 形态 | 含义 |
|---|---|
| 零帧**长段连续**（`longest_zero_run` 大） | 真的没说话 / 软件门控，正常 |
| 零帧**逐帧交替**（`longest_zero_run` ≈ 1–2） | 设备按 20ms 脉冲送音，或 APM 在插零 |
| `zero_ratio` ≈ 1.0 | 输入设备没在送音频 |
| 中位电平 < -45 dBFS | 增益不足，任何降噪都救不回来 |

**先查虚拟声卡。** macOS 上装录屏/翻译工具的会装虚拟驱动（本机就是
`TFFAudio`、`tranScreen`），并且可能被设成**系统默认输入**。虚拟设备没人喂数据时
是纯静音，被喂时是 20ms 一段的脉冲 —— 两种都会毁掉 ASR，现象却像"降噪过度"。
查一眼：`system_profiler SPAudioDataType | grep -A2 "Default Input"`。

`voice-client.js` 会自动避开这些设备（按标签匹配 `virtual/虚拟/TFFAudio/tranScreen/
BlackHole/...`），优先内置麦克风；换不到就日志告警。用 `--device` 可以手动指定。

`voice/mic.py` 也能直接体检一段录音：`python3 -m voice.mic --in x.wav`。

`tests/test_voice.py` 是换引擎时的回归基准。

---

## 七、设计约束

写代码时守这几条：

| 约束 | 为什么 |
|---|---|
| 状态只有一个真源（`.private/state.json`） | 多个副本必然对不上账 |
| 阶段只能单向推进 | 回退会让新场次一出生就在 `end` |
| 语气词过滤必须在所有路径上 | 漏一条，「嗯」就会被接话 |
| 打字回合不能占用消息循环 | 否则 `interrupt` 读不到 |
| 开新场次只走 `start_session()` | 只读路径建场次会凭空多出空场 |
| 关键函数有 `audit.py` 守着 | 误删时能立刻停下，而不是带病上线 |

**共同点：一个东西只能有一个主人。**

---

## 八、已知边界

- **半双工**：它说话时不听。想插话靠客户端 barge-in（你盖过它才打断）。
- **端点判定在云端**：默认 `VAD_BACKEND=off`，只认云端 `finish_text`（约 2–3 秒，但句子完整、停顿不切句）；本地 VAD 只作可选提前 flush（`VAD_BACKEND=silero`），不再决定是否回答。
- **委托窗口 60 秒**：它发起委托后 60 秒不回，整条会话断。
- **ASR 热词**走服务端 `.env`，不是每场动态。
- **多标签 / 刷新**：同一时间只让一个页面跑引擎会话（leader）。leader 断开后，剩下的页面在下一个麦克风帧自动接管，不用手动刷新。
- **主画面声音默认关**：避免被麦克风收进去形成回声；`--sound` 是显式选择。
- **观看模式 AI 默认只看不说**：`media.mute_ai` 默认开，避免它对视频内容乱接话；要讨论用 `--talk` 或导演台关掉。
- **嵌入页受 X-Frame-Options 限制**：YouTube / B 站有专用嵌入，普通网页可能放不出来。
- **舞台拖素材只收图片/视频**：单个上限 80MB，存在 `.private/media/`；链接直接当嵌入，不下载。
- **版面做了同台 / 看人 / 看她 / 观看 / 黑场**：嘉宾、画中画还没做。

---

## 九、一句话

**观众看到的是两个人；实际是三个人在配合。**
导演不该出现在画面里，但必须能看见、能控制。

## 场次数据：对话 / 素材 / 记忆 分开存

每一场在 `sessions/<id>/` 下独立归档：

- `audio.jsonl`：对白（user.said / ai.said）
- `notes.jsonl`：聆听素材（不是对话）。`who` 为 `null` 表示**来源未知**（聆听时常见），不是没填。
- `prep.jsonl`：准备记录
- `brief.md`：本场简报（live 阶段 prompt 只读这个）
- `summary.md`：下播总结
- `memory.md`：本场记忆（下播/开新场时归档）

`.private/` 只放指针和当前状态：

- `state.json`：当前阶段/工作条/标题
- `memory.md`：最后一场记忆（delegate 召回用）
- `rtc.json`：凭据

新场不会读上一场的 `brief.md`；上一场记忆只通过 `delegate` 显式召回。
