# DSH 驱动数字人：自主心跳（设计草案）

> 状态：**讨论稿，未落代码** · 2026-12-11
> 目标：让半拍在没有人说话时也能自己起念——但不是「每隔 N 秒做一段动作」。
> 边界：**不碰 `/rtc`**。驱动是平台的一个外部客户端，靠 SSE 看、靠两个现有 HTTP 端点动。

---

## 0. 结论先行

1. **自主 = 每秒判断一次「现在值不值得做点什么」，默认答案是不值得。**
   心跳是**评估时钟**，不是动作时钟。真人也大部分时间不动。
2. **规则管「要不要」，LLM 管「做什么、为什么」。**
   每一拍都过 LLM 既贵又会变成抽卡；规则先把 95% 的拍子关掉，只把开闸的那几拍交给 DSH。
3. **动作执行面只有两个端点**：`POST /__motion`（身体）和 `POST /__nudge`（开口）。
   开口的内容仍由 `/rtc` 决定——驱动只决定「该不该把话头递给她」。
   （另有场景/演播室接口：`/__holo/*` 世界库、`/__studio/*` 预设，不属于动作执行面。）
4. **驱动是独立进程**，不 import 任何运行时模块（`app.turn` / `app.http` / `app.state`）。
   唯一可借的是 `app/brain/dsh.py` 那个约 40 行的 subprocess 壳——它本身就没有
   运行时耦合；真要抽走时把那 40 行复制走即可。
   它挂了、被 kill、不启动，台上一切照旧。
5. **先做影子模式**：只连 SSE、只打印「它此刻想做什么」，一个动作都不发。
   跑两场，把「它想做的」和「你希望它做的」对齐，再打开执行。
6. 代码量预估：**7 个文件、约 600 行**，其中一半是纯函数（可单测、可回放）。
   一天能到可见效果，三天能到「有活人感」，之后都是调参。

---

## 1. 现在谁在驱动她，缺的是什么

| 驱动者 | 入口 | 触发 | 特点 |
| --- | --- | --- | --- |
| `/rtc` 对话 | `app/turn/rtc.py` | 王哥说话 / 服务端开轮 | 反应式；它决定说、说什么、何时打断 |
| 动作导演 | `app/turn/motion.py::spawn` | 回合收尾 | 绑在对话上，一次 DSH 一行 JSON，fire-and-forget |
| 操作员点击 | `frontend/src/lib/studio-focus.ts` | 点物件 | 只看/只走，人工 |
| 外部 agent | `mcp/motion_server.py` → `/__motion`（`holo_world` 走 `/__holo`） | 外部调用 | 边界，不是自治 |
| 阶段 | `prep/live/pause/end` | 切阶段 | 归位/停住 |

**缺的是第一行之外的那一层**：没有任何外部事件时，她自己为什么动。
现在的 `motion.py` 不是这一层——它必须等一个回合结束才醒；王哥安静五分钟，她就静静地站五分钟。

所以不要把新东西做成「第四种动作生产者」，要做成**唯一的「起念者」**：
其他生产者仍可以打断她，她只负责在没人管的时候不僵住。

---

## 2. 复杂度到底从哪来

真正需要定死的只有三件事：

1. **谁有权动她**（仲裁顺序）；
2. **什么算「该动了」**（感知 → 规则）；
3. **一次能动多少**（契约 + 预算）。

剩下的「复杂」基本都是自己吓自己。五个看起来必要、其实现在都不该做的东西：

| 想做的 | 为什么现在不做 |
| --- | --- |
| 通用行为树 / GOAP / 任务规划器 | 她只有 4 种 cue、一个房间、一个观众。规则表就是行为树，还更好读 |
| 每一拍都调 LLM | 10 秒一拍、一场 4 小时 = 1440 次；DSH 一次输入 ~4.4k token（实测），语义还会漂 |
| 新的消息总线 / 数据库 / 向量记忆 | 感知是投影不是存储；记忆只有「上次做了什么」，三行就够 |
| 让 LLM 自由写动作文本 | 只允许从白名单 cue 里选；写错一次就出画 |
| 在 `/rtc` 里加自主分支 | 那会把「说话」和「起念」焊死，以后两边都动不了。驱动在外面编排 |

还有一个必须承认的**历史结论**：`stage-motion-redesign.md` §4 明确写过
「不做每 N 秒自动走一段的定时器（那会又变成自动导播）」。
本设计不推翻它——**心跳只负责评估，默认产出为空；走位必须有内容理由或操作员触发。**
区别就在这一句：定时器是「到点就动」，心跳是「到点就看一眼，绝大多数时候什么都不做」。

---

## 3. 四个抽象

```
        ┌────────────────────── 每秒一拍 ──────────────────────┐
        │                                                      │
  SSE/HTTP ──▶ Perception ──▶ rules（纯函数）──▶ Beat ──▶ brain(DSH) ──▶ Directive ──▶ act
   感知源        快照投影         门控/冷却         要不要     少数时刻才走        一行 JSON      两个端点
        ▲                                                      │
        └────────────── 上一拍的结果也是感知（本体感觉）──────────┘
```

| 抽象 | 是什么 | 不是什么 |
| --- | --- | --- |
| **Perception** | 每一拍从「最后已知」重建的一份只读快照，所有字段带时刻 | 不是事件日志，不保存历史 |
| **Beat** | 一拍结论：`idle` / `reflex`（直接做安全小动作）/ `think`（叫 DSH） | 不是动作 |
| **Directive** | DSH 回来的一行 JSON：`emotion + cue + nudge + reason` | 不是自然语言台词 |
| **act** | 把 Directive 翻译成 `/__motion` / `/__nudge`，并负责仲裁与去重 | 不判断内容对不对 |

**关键**：`brain` 是可替换的。v0 的 brain 可以是「恒定返回空」，v1 是纯规则，
v2 才是 DSH。循环、感知、规则、执行一行不用改——这就是「不敢下手」的解药：
**先把不依赖 LLM 的部分做完、跑起来、看见它，再接大脑。**

---

## 4. 感知：一个投影，不是一条管道

### 4.1 现有信号（今天就能拿到）

| 源 | 获取方式 | 字段 | 用途 |
| --- | --- | --- | --- |
| 场次态 | `GET /__state` + SSE `state` | `phase/scene/muted/studio/floor/media/rundownIndex/avatar` | 感知与自主策略；动作本身不按 phase 门控 |
| 王哥说话 | SSE `asr`（有 `final=false` 的中间结果） | `text/final/filler/who` | 是否在说、说了多久、最后一句 |
| 回合 | SSE `turn` / `phase` / `ai_done` | `turn_id/state/phase` | 自己是否在说、上一轮何时结束 |
| 半拍说话 | SSE `ai_text` / `ai_done` / `ai_cut` | 文本 | 别在她说话时抢动作 |
| 动作回执 | `GET /__motion/status` | `running/feedback{status,turn_id,position,...}/pending{turn_id,steps,age_s,settled}/avatar` | 本体感觉：上一段走到哪、完成没 |
| 电平 | SSE `levels`（10 Hz） | `spk/up/gate…` | 可选；只用来判「真的有人声」 |
| 全场时钟 | `GET /__state.clock` | `t0/live_ms` | 「安静 23 秒」「开播 14 分钟」 |
| 天空/环境 | `GET /__sky` | 天气/日出日落 | 可选，开场寒暄用 |

**缺的、以后再加的**：弹幕/点赞/在线人数（平台没接）、点击焦点（现在只在前端，没有事件）。
它们不需要改结构——加一个源、加一个字段，规则表加一行。

### 4.2 把「她自己」也算感知

这是让复杂度掉一半的一步：**上一拍发了什么、做完没有、冷却到没有**，全部进 Perception 的
`self` 段，规则只读快照，不维护状态机。

```jsonc
{
  "t": 12345.6,
  "phase": "live", "scene": "dual", "muted": false, "studio": "talk", "watching": false,
  "host": {"speaking": false, "silent_s": 23.4, "last": {"text": "…", "at": 12322.1, "final": true}},
  "self": {"speaking": false, "busy": false,
           "motion": {"running": false, "status": "done", "index": 3, "at": 12300.0},
           "last": {"kind": "cue", "at": 12300.0, "ok": true}},
  "stage": {"media": {"kind": "image"}, "rundown_index": 2, "camera": "orbit"},
  "env": {"wall_s": 2.1, "show_min": 14.5},
  "signals": {"comments": []}
}
```

### 4.3 用 SSE 当感知源的四个坑

1. **队列会丢帧**：`app/bus.py` 在订阅者队列满（32）时丢最旧的一帧；
   `levels` 是 10 Hz，消费端一阻塞就会把 `asr` 挤掉。
   对策：消费循环只做「赋值」，绝不做 IO/LLM；`levels` 只留最后一个值。
2. **`/__events` 不过滤**：要省带宽可以加 `?only=state,asr,turn,ai_done,ai_text,motion`
   （`app/http/stage.py` 一个查询参数，不碰 `/rtc`）。v0 先不加。
3. **状态有两条路**：`state` 事件和 `/__state` 会同时到，以 `rev` 大的为准；断线重连先拉一次 `/__state`。
4. **订阅本身有副作用**：`app/http/voice.py` 的电平推送是「有订阅者才算」的
   （`if not SUBSCRIBERS: continue`）。驱动常驻订阅会让 10 Hz 的电平计算在
   舞台页没开时也跑；人手在直播时无所谓，纯音频场景要记得这一点。

---

## 5. 心跳：两级时钟

### 5.1 数字

| 参数 | 默认 | 含义 |
| --- | --- | --- |
| `tick` | 1.0 s | 规则评估周期（纯内存，微秒级） |
| `think_gap` | 15 s | 两次 DSH 之间的最小间隔 |
| `think_budget` | 40 次/场 | 超过就只剩纯规则 |
| `think_deadline` | 8 s | DSH 超时；超时这一拍当 `idle`，不重试 |
| `act_gap` | 6 s | 两次对外动作之间的最小间隔 |
| `nudge_gap` | 180 s | 两次自主开口之间的最小间隔 |

一场 4 小时的最坏情况：`think` 40 次、`act` 数千次（但都被 `act_gap` 与规则压住）、
`nudge` 最多 80 次（实际远小于，还要过 `/rtc` 自己的空闲门）。

### 5.2 规则：只看快照的纯函数

规则的形状就三种：

```python
Rule(id="silence-mid", when=lambda p: 20 <= p["host"]["silent_s"] < 45, wake=False,
     act={"emotion": {"head": "tilt", "smile": 0.25}}, cooldown=45, prio=20)
Rule(id="silence-long", when=lambda p: p["host"]["silent_s"] >= 45 and p["stage"]["media"]["kind"] != "none",
     wake=True, ask="安静很久了，屏幕上有东西，要不要做点什么？", cooldown=90, prio=30)
```

一张起步规则表（8 条就够跑一场）：

| id | 何时 | 产出 | 冷却 | 过 LLM |
| --- | --- | --- | --- | --- |
| `phase` | `phase != live`、`rehearsal`、`muted`、`watching` | 全停 | — | 否 |
| `self-busy` | 半拍在说 / `busy` / 动作在跑 | 全停 | — | 否 |
| `long-talk` | 王哥连续说 > 12 s | 点头/微笑（`emotion`） | 30 s | 否 |
| `silence-early` | 安静 12–20 s，且没有动作在跑 | 换重心 / 微表情 | 30 s | 否 |
| `silence-mid` | 安静 20–45 s | 看观众方向的头部朝向 + 表情 | 45 s | 否 |
| `silence-long` | 安静 ≥ 45 s，舞台上有内容 | `nudge` 或「走到屏前」 | 90 s | **是** |
| `material-change` | `media/rundownIndex` 变化后 3 s | 看向/走向新内容 | 20 s | **是** |
| `clock` | 每 10 分钟 | 一次小动作/换情绪 | 600 s | 否 |

规则按 `prio` 排序，**取第一条命中的**，不合并、不排队——一次只起一个念。
命中后写回 `memory`（冷却 + 上次动作），下一次评估自然被压住。

### 5.3 循环本体（20 行）

```python
async def heartbeat(cfg, probe, rules, brain, act):
    while True:
        await asyncio.sleep(cfg.tick)
        p = probe.snapshot()                    # 纯内存，微秒级
        beat = rules.decide(p)                  # 纯函数，无 IO；默认 idle
        if beat.kind != "think":
            await act.apply(beat, p)            # 反射动作，act 内部仍会自查门控
            continue
        if not brain.available(p):              # 在飞 / 冷却 / 预算
            continue
        d = await brain.think(p, beat.ask)      # DSH，≤8s，可取消；失败返回 None
        if d:
            await act.apply(d, p)               # 服务端 normalize_cue 再校验一次
```

没有队列、没有事件循环嵌套、没有状态机。所有「聪明」都在
`rules.decide` 和 `brain.think` 两个函数里，而它们都可以离线跑。

### 5.4 为什么规则只负责「开闸」

- LLM 不该判断「现在该不该动」：它看不到时间流逝，也没有成本感；
- 但 LLM 擅长「为什么动」：屏幕上是什么、刚才聊到哪、该走还是该说；
- 所以 `reflex` 的产出直接可执行（安全词表），`think` 的产出才允许带内容和走位。

---

## 6. 大脑：DSH 一拍一问

### 6.1 实测（2026-12-11，本机 headless）

| 调用 | 耗时 | 输入 token |
| --- | --- | --- |
| 新会话，两个字回答 | 1.3 s | 4 367 |
| `--session-id` 续接同一会话 | 1.05 s | 159（其余走缓存）+ 9 728 缓存读 |

结论：**冷启动不到 2 秒，心跳里放 LLM 完全来得及**；但 token 基数（系统提示）不小，
所以「每拍都调」不是延迟问题，是成本和噪音问题。

### 6.2 有状态还是无状态

| 方案 | 优点 | 缺点 |
| --- | --- | --- |
| **无状态（推荐 v0）**：每次新会话，digest 里带「上次动作」三行 | 简单、可回放、可单测、不会越聊越飘 | 记不住「为什么」 |
| `--session-id` 复用一场一个会话 | 有连续意图，token 便宜 | 上下文会累积；同一 session 并发调用要自己串行 |

先无状态。她的「记忆」就是 `drive.json` 里的三行：上次做了什么、什么时候、成没成。
只有当发现她反复做同一件事、或者需要跨分钟的意图延续时，再切 session-id。

### 6.3 契约：一行 JSON，只从白名单里选

输入（≤600 字，纯文本 digest）：

```text
【此刻】直播第 14 分 30 秒 · 王哥已安静 23 秒 · 你站在 center · 大屏第 3/9 张 · 机位 orbit
【刚才】王哥："这一层其实讲的是…"（25 秒前）  你："对，这里有三件展品…"（21 秒前）
【你自己】上个动作：无；最近一次开口 3 分钟前
【能做的】emotion(head/mood/smile) · act(gesture/bow) · go(center/arc/along) · nudge · 什么都不做
```

输出（沿用动作导演的信封，加一个布尔 `nudge`）：

```jsonc
{"emotion": {"mood": "warm", "head": "tilt", "smile": 0.3},
 "cue": [],
 "nudge": false,
 "reason": "他停下来想事情，给个反应就够"}
```

三条硬约束：

- **`nudge` 不出台词**。它只是「把话头递给她」，词仍由 `/rtc` 说——人设、音色、
  打断边界都不分叉。这是「不碰 `/rtc`」的关键。
- **`cue` 只允许 `go/act/wait/stop`**。服务端 `normalize_cue()` 已经是唯一翻译点，
  驱动不做第二份校验；非法就 400，这一拍作废。
- **默认空**。prompt 里明确写：没有内容理由，`cue: []`、`nudge: false` 就是正确答案。

---

## 7. 手：两个端点，一条仲裁链

```
driver ──POST /__motion {"tool":"avatar_cue","arguments":{…}}──▶ normalize_cue ──▶ SSE motion ──▶ 前端执行
driver ──POST /__nudge──────────────────────────────────────────▶ session.inject ──▶ /rtc 说话
```

两个端点今天就有，**不需要改服务端**。注意三点：

1. `/__motion` 落的 `source` 是 `"mcp"`；如果希望日志/观测台区分「自主」和「外部」，
   给 `post_motion` 加一个 `source` 白名单字段（`mcp|drive`），前端 `acceptExternal`
   同步认 `drive`。**这是全套里唯一可选的、非 `/rtc` 的改动**（约 6 行）。
2. `/__motion` 不再按 `phase` 门控；`prep/pause/end` 下调用也会执行。
   自主驱动若希望只在直播阶段动作，由它自己的规则决定。
3. `/__nudge` 自己已经做了门控：没常开流、`busy`、`gated`、`muted`、`watching`、
   `hold` 都会返回 `ok:false`。**驱动重用它，不要在外面再写一遍判断**——两套判断
   迟早会打架。

仲裁顺序（从高到低），实现方式是「驱动先自查，服务端仍可拒」：

| 优先级 | 谁 | 驱动怎么做 |
| --- | --- | --- |
| 100 | 阶段切换 / 停止 | 一拍内发现 `phase` 变了，立刻停 |
| 30 | 操作员（点击、控制台） | 不抢；检测到 5 秒内有外部 motion 就本拍跳过 |
| 20 | 回合动作导演（`motion.py`） | `/__motion/status.running` 为真或 6 秒内刚有动作 → 跳过 |
| 10 | 自主驱动 | 只有前三条都空才发 |

再加一条去重：**同一 `(cue 指纹 + 位置)` 在 90 秒内不重复发**。

---

## 8. 为什么这套真的不碰 `/rtc`

```
┌─────────── server.py ───────────┐
│  /rtc 轮次 ◀── 音频 ── 舞台页    │        （一行不改）
│  SSE /__events  ────────────────┼──▶ driver（独立进程）
│  /__motion /__nudge ◀───────────┼──── driver 只这两个出口
└─────────────────────────────────┘
```

- 驱动不 import 运行时模块（`app.turn` / `app.http` / `app.state`），只依赖几条 HTTP/SSE 契约；
  唯一例外是 `app.brain.dsh`（subprocess 壳），抽走时复制那 40 行即可；
- 驱动进程不在 = 功能完全不存在，不需要 feature flag 也不会污染直播；
- 驱动发出去的每个动作都要过服务端现有校验，非法就丢——它没有「绕过系统」的能力；
- 未来想把它拆成独立仓库/独立机器，只需要改 `--url`。

唯一的耦合是 `/__nudge`：它确实会让 `/rtc` 说一句。但那是既有能力（导演台已经在用），
不是协议改动；而且开口是最后一片，前面所有阶段都不需要它。

---

## 9. 落地：四个切片，每片都能停

模块就这些（顶层 `driver/`，和 `mcp/` 一样是独立进程，可以整个搬走）：

```text
driver/
├── __main__.py   # 入口：--shadow / --live / --replay / --record
├── probe.py      # 唯一的读：SSE + /__state + /__motion/status → Perception
├── rules.py      # 纯函数：Perception → Beat（门控 / 冷却 / 排序）
├── digest.py     # 纯函数：Perception → ≤600 字 prompt
├── brain.py      # 唯一的 subprocess：DSH 一拍一问 + 结果解析
├── act.py        # 唯一的写：/__motion、/__nudge、仲裁、去重
├── memory.py     # drive.jsonl / 冷却 / 预算 / 上次动作
└── prompt.md     # 舞台行为 prompt（自带，不依赖 prompts/）
```

| 切片 | 做什么 | 不做什么 | 验收 | 估时 |
| --- | --- | --- | --- | --- |
| **P0 影子** | SSE 接入 → Perception → 规则 → 把「此刻会做什么」打印/落 `drive.jsonl` | 不发任何动作 | 记录一场真实直播，回放能看到每拍判断；纯规则单测全绿 | 半天 |
| **P1 反射** | 打开 `act`，只放 `emotion`（点头/微笑/歪头/换重心） | 不走位、不开口 | 直播里她不再僵住；操作员一动她就让位 | 半天 |
| **P2 思考** | 接 DSH；先 `--dry-run` 只记录 20 次决定，再打开 `cue` | 不开口 | 走位/手势有内容理由；非法 cue 为 0 | 1 天 |
| **P3 开口** | `nudge` 打开，`nudge_gap` 180 s | 不自造台词 | 冷场时她自己接一句；王哥一说话就停 | 半天 |
| P4 感知扩展 | 弹幕/点赞、点击焦点、`look` 语法 | — | 按需 | — |

**P0 是最重要的一片**，因为它把「自主」变成可观察、可回放、可评审的东西，
而不是一个只能在直播里碰运气调的玄学。建议 P0 先跑两场再动 P1。

回放工具（P0 自带）：`python3 -m driver --record` 把一场的 SSE 落成
`sessions/<id>/events.jsonl`，`--replay` 用它驱动规则并打印决策时间线。
和 `tools/cue_replay.py` 是同一个思路：先离线对拍，再上台。

---

## 10. 已知陷阱（都是这套设计里会真实咬人的）

1. **cue 语言里没有「只看一眼」**。`face` 只能挂在 `go` 上，`focus` 是点击的语义；
   想让她「转头看大屏」而不走，现在只能用 `emotion.head` 糊弄，或者加一种
   独立的 `look`（动 `normalize_cue` + 前端执行器）。**建议 P1 不做，P4 再评估。**
2. **和回合动作导演抢动作**。两套都发 `motion`，同一秒可能一前一后。仲裁只靠
   `/__motion/status` 会有 100–300 ms 窗口；更稳的做法是 P2 之后把
   `motion.py::spawn` 收进 driver（让 driver 成为唯一动作出口），但这会动
   `app/turn/motion.py`——**单独一片，别和自主一起做**。
3. **准备阶段也能动**。动作门禁已不再按 `phase` 拦截；只有排练占用或未就绪会挡。
4. **DSH 的工具/审批**。headless 会话是带工具的 agent；一旦它决定去读文件或联网，
   这一拍就从「判断」变成「干活」，还可能卡在审批上直到超时。
   驱动调用要显式限权（`--approval-policy never`）、prompt 里写死「不要调用工具」，
   并把超时当 `idle` 处理。（`app/brain/dsh.py::_cmd` 目前没有传这个参数，驱动侧要自己传。）
5. **直播中重启 server**。任何服务端改动（包括可选的 `source` 字段）都要挑非直播时间；
   驱动进程自己可以随时重启，这是它比改服务端安全的地方。
6. **「她动了但观众不知道为什么」**。每次动作的 `reason` 要落 `drive.jsonl`；
   观测台/控制台以后可以加一栏「她刚才为什么动」。没有理由的动作就是故障。
7. **DSH 版本/账号**。驱动和导演共用 `~/.dsh-cocast.env` 与 `DSH_HOME`；
   同账号并发多进程没有验证过限流，`think_gap` 也是保护这一层。

---

## 11. 需要先拍的三件事

1. **自主要不要开口？**
   - 只要身体（emotion/手势/走位）：P0–P2 全部不碰 `/rtc`，最安全；
   - 要开口：加 P3，走 `/__nudge`，词由 `/rtc` 说。
   建议：先只做身体，跑两场再决定。
2. **心跳的第一现场是「冷场」还是「有内容」？**
   - 冷场（安静 45 s+）→ 需要 `nudge`；
   - 有内容（屏幕换了、聊到某个展品）→ 只需要 `cue`，不用开口。
   两者决定 P1 规则表的排序。
3. **驱动是独立进程还是一段服务内任务？**
   建议独立进程（`python3 -m driver`）：隔离最彻底、可单独重启、可抽走；
   代价是观测台要另开一栏看它。服务内任务省一个进程，但和音频/回合共享事件循环。

---

## 附：和现有文档的关系

- `app/turn/motion.py`：回合动作导演保留，**P2 之前它是唯一动作出口**；driver 只在它空闲时补位。
- `mcp/motion_server.py`：外部 MCP 是另一个入口，和 driver 共用 `/__motion`；两者不要同时驱动。内层世界的 `holo_world` 走 `/__holo`，不在动作队列里。
- `docs/stage-motion-redesign.md` §4「不做定时器」：本设计的心跳是评估时钟，默认产出为空，不冲突。
- `docs/architecture.md` §5.5「DSH 每次调用是新会话」：driver 无状态方案正是顺着这条约束设计的。
