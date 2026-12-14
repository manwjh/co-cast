# 数字人轨迹与舞台驱动（简化设计与落地）

> 3D 系统的分层与所有权见 [studio-3d-architecture.md](studio-3d-architecture.md)。

> 状态：S0–S7 已落地并做过无头验证 · 2026-12-11
> 前端已构建到 `frontend/dist`；后端 `server.py` 需重启一次才能加载新解析器、
> `/__motion/status` 与新 prompt 已随重启生效（2026-12-11 18:34 重启）。
> 目标：把现在分散在「语义动作 / 走位序列 / 点击焦点 / 机位导播 / MCP」里的运动能力，
> 收成 **一条轨迹、一套指令、一个时钟**。

![舞台平面：中心 + 弧形走道](stage-motion-plan.png)

---

## 0. 结论先行

1. **轨迹只有两种基本形**：中心锚点 `center`，和沿墙弧线 `arc(s)`（半径 10 m，`s` 是沿墙米数）。
   物件不单独建路径，点物件 = 走到它正面的弧线点，**转身面向观众站住**。
2. **三个阶段三种默认**：准备 = 中心站立；直播 = 按 cue 走弧线、环视自动跟；结束 = 停住。
3. **DSH 只出意图，不出帧**。走多久、什么时候停、相机怎么跟，全部由舞台端算；
   DSH 在一次 cue 里把「走 → 看 → 等 → 说」写清楚，下一轮拿回执。
4. **MCP 是外部边界，不是 DSH 的必经之路**。外部调用走 `avatar_cue` 下发、`avatar_status` 读状态
   （`pending.settled` 判断做完没有）；`avatar_cue` 可带 `wait` 等到终态再返回（默认 20 s、上限 30 s）。

一句话：**把「动作导演」降级成「写 cue 的人」，把时间和身体还给舞台。**

**收掉的东西一张表：**

| 维度 | 改造前 | 简化后 |
| --- | --- | --- |
| 动作词表 | 10 种 action + 5 种 semantic | 4 种：`go / act / wait / stop` |
| 位置 | `host / human` 两个离散站位 | `center` + `arc(s)` + `focus(id)` |
| 行走 | `walk_to` 直线，`semantic walk` 原地 | `go`：直线 + 弧线 + 站位点 |
| 点击 | 只转头，3.5 s 回正 | 走过去 → 转身面向观众 → 站住 |
| 机位 | `orbit` 手动看台 | `orbit` 在走位时自动跟 |
| 驱动 | DSH / 点击 / MCP 各自一套 | 一个队列，四个生产者 |

---

## 1. 现在为什么碎

| 能力 | 现在的实现 | 问题 |
| --- | --- | --- |
| 走位 | `studio-performance.ts` 的 `walk_to / return_home`，只认 `host / human` 两个站位 | 没有弧线；站位是离散的，加一个物件就要加一个站位 |
| 行走语义 | `studio-semantics.ts` 的 `walk` 是原地迈步，不会位移 | 「walk 语义」和「walk_to 动作」是两套东西，容易打架 |
| 点击 | `studio-focus.ts` 只转头/转身，3.5 s 后回正 | 人不会走到物件旁边；「看」和「去」是割裂的 |
| 机位 | `wide / ai / orbit` 三档；`orbit` 固定在看台点、只能手拖 | 人一走动就出画；`ai` 会跟但只是特写 |
| 阶段 | `prep` 只切机位和悬浮屏，不重置人的位置 | 上一场停在墙边，下一场准备阶段还站在墙边 |
| DSH | 每回合一次 JSON，`motion.py` 解析后 fire-and-forget | 走多久、到没到，DSH 当回合都不知道；只能靠下一次 `feedback` |
| MCP | `mcp/motion_server.py` 透传 10 种 action 到 `/__motion` | 调完就返回，没有「到了没」；外部指令没有 ack；只在 `live` 阶段生效 |

碎片化的根源不是文件多，而是**没有统一的「位置」和「指令」抽象**：
每个功能各自定义一套动作名、站位名和机位名。下面把它们收掉。

---

## 2. 三个概念

### 2.1 Place：位置

只有三种位置，全部是数据，不需要导航网格：

| 位置 | 定义 | 用途 |
| --- | --- | --- |
| `center` | 现有主持位 `(0.03, -0.23, -3.33)`，朝观众 | 准备阶段、开场、收场 |
| `arc(s)` | 半径 `R = 10.0 m` 的同心圆，`s` = 沿墙弧长（米） | 直播走位、环视跟拍 |
| `focus(id)` | 原点件的锚点；站位点 = 同一方位角上的走道点（非墙面物件兜底：沿半径向内退 `1.9 m`） | 点击物件、走到画/屏前 |

**弧线参数**（`s = 0` 在正后方大屏中心，`+s` = 画面右侧/东侧）：

```
P(s) = ( R·sin(s/R),  -0.23,  -R·cos(s/R) )        R = 10.0
s(P) = R · atan2(P.x, -P.z)
```

- `s = 0` → `(0, -10)`，正对大屏中心；
- `s = ±7.5` → 大屏右沿 / 左沿（墙面弧长 ±8.7 m，投影到走道是 ±7.5 m）；
- `s = ±26.2` → 60° 开口的两侧边缘；走道可用范围取 `[-26, +26]`；
- 走道距大屏 1.65 m、距挂画 1.9 m，正好是「站得住、又不太远」的距离。

现有物件的弧线坐标（由几何推出，不另写一份）：

| 物件 | 锚点弧长（墙半径） | 走道 `s`（半径 10） |
| --- | --- | --- |
| 大屏·左区 / 中区 / 右区 | -6.13 / 0 / +6.13 | **-5.26 / 0 / +5.26** |
| 右屏·左区 / 中区 / 右区 | +14.4 / +20.5 / +26.6 | **+12.3 / +17.6 / +22.9** |
| 左侧挂画（6 幅） | -12.5 … -30.5，步进 -3.6 | **-10.5 / -13.5 / -16.6 / -19.6 / -22.6 / -25.6** |
| 左 / 右灯带 | ±10.6（墙面） | **±8.99** |

**为什么不建 2D 路径/导航网格**：房间里没有障碍物；除了墙，所有运动都可以用
「直线 + 一段圆弧」表达。直线段负责「中心 ↔ 走道」「走道 ↔ 站位」，
圆弧段负责「沿墙走 n 米」。这覆盖了演播室 95% 的走位，代码量和调试成本都最低。

### 2.2 Cue：指令

一套指令只有 **4 种**：

```jsonc
{
  "emotion": { "mood": "warm", "head": "nod", "arms": 0.4, "smile": 0.5, "brows": 0.1 },
  "cue": [
    { "go":   { "to": { "along": 5 }, "camera": "orbit" } },  // 未写 face → 默认 face audience
    { "wait": { "seconds": 1.2 } },
    { "act":  { "posture": "bow" } },
    { "go":   { "to": { "focus": "art.slow" }, "face": "audience" } }
  ],
  "reason": "讲完这一段，走到慢半拍那幅画前收个尾"
}
```

| 指令 | 字段 | 语义 |
| --- | --- | --- |
| `go` | `to`：`"center"` / `{arc}` / `{along}` / `{focus}`；`face`：`audience / camera / {object}`；`camera`：`wide / ai / orbit / keep`；`speed?` | 一次位移 + 到位后的朝向/机位。时长由舞台算，指令里**不写 duration** |
| `act` | `posture`：`bow / salute`；`gesture`：`point / wave / open`；`emotion`：表情；`duration?` | 原地动作，不位移 |
| `wait` | `seconds`：0.2–10 | 舞台端等待，不调 DSH |
| `stop` | — | 清空队列，站住；出现在 cue 里时执行到这一步就停住并丢弃后面的步骤 |

规则：

- 一个 cue 最多 8 步；单步位移最多 10 m；`wait` 单步最多 10 s。
- `go` 的目标只有上面四种；**站位表 `host / human` 删除**，`human` 用
  `focus:"screen.left"` 或 `arc: -5.26` 替代。
- **不再有 `semantic: walk/stand/turn`**：走路由 `go` 自动驱动走路动画，
  转身由 `face` 驱动；`act` 只保留一次性姿态（鞠躬、行礼）和手势。
- `emotion` 是顶层即时表情，不占 cue 步数；`act.emotion` 用于中途变脸。
- `go` 不写 `camera` 时保持当前机位；不写 `face` 时到位后默认朝观众。
- 旧的 `sequence`（10 种 action）与 `avatar_semantic / avatar_perform` 已删除；
  现在只有 `go / act / wait / stop` 这一种作者语言。

### 2.3 Clock：时钟

**舞台端是唯一的时间权威**：

```
DSH / 点击 / 阶段 / MCP
        │  产出 StageCue
        ▼
   一个队列（按优先级替换）
        ▼
  前端 rAF：算路径 → 算时长 → 逐帧推进 → 相机跟随
        ▼
  事件：started → step → done / failed
        ▼
  回执：POST /__performance/ack（现有通道）
```

- `started/step/done/failed` 现在已经在 `onPerformanceEvent` 里产生；补一个
  `step` 的进度上报（每个步骤一次，不是每帧），服务端就能回答「现在走到哪」。
- 回执沿用现有 `/__performance/ack` → `app/turn/motion.py::record_feedback`；
  DSH 下一轮 prompt 的 `{feedback}` 会带上最终 `position`、`status`、`index`。
- 时长算法：起步 0.6 s 加速、巡航、到点 0.6 s 减速；
  总时长 `T ≈ d / v + 0.6`（`v = 1.25 m/s`，与现有 `PERFORMANCE_LIMITS.walkSpeed` 一致）。
  弧线段用恒定角速度，`ω = v / R`。

**为什么不让 DSH 逐帧驱动**：LLM 一次调用是秒级到几十秒，网络还会抖；
让它决定「这一帧迈哪只脚」既慢又不稳。DSH 只做「去哪、为什么去、到了说什么」，
舞台做「怎么去、多久到」。

---

## 3. 轨迹：中心 → 弧线 → n 米

三种 `go` 的路径规则：

| 指令 | 路径 |
| --- | --- |
| `{ "to": "center" }` | 从当前位置直线回中心（弧线外的点直接连线；在走道上则先沿弧走到 `s≈0` 再直线） |
| `{ "to": { "arc": 6 } }` | 从当前位置**直线**到走道上的 `s=6`；不绕弧，适合「走到某段墙前」 |
| `{ "to": { "along": 5 } }` | 先到走道入口（中心 → `s≈0`），再沿弧前进 5 m；`along` 带符号，负 = 往左/西 |
| `{ "to": { "focus": "art.slow" } }` | 从当前位置**直线**走到物件站位点；未写 `face` 时到位后转身面向观众 |

`along` 是相对量：从当前 `s` 加 `meters`；如果当前不在走道上，先按「最近入口」上道。
「中心 → 弧线 → 沿墙 5 米」就是：

```json
[{ "go": { "to": { "along": 5 }, "camera": "orbit" } }]
```

总路程 = 中心到入口 6.7 m + 5 m = 11.7 m，约 **10 s**；这是这套房间尺度下的真实时间，
不是 bug。**如果希望点一下 2–3 秒就到，只能缩小房间或降低站位距离**——
这个取舍需要先确认（见 §10）。

从中心上道默认走最近点（正后方 `s≈0`），观众看到的是背影；不想这样就走
`{ "arc": 5 }` 先斜着到侧面，再 `{ "along": n }`。这是走位编排的选择，不是两套机制。

**朝向**：走路时身体朝切线；到位后按 `face` 转向（默认观众）。
转向沿用 `studio-turn.ts` 的阻尼曲线，不新增一套。

**步态**：`studio-avatar.ts` 已经按实际地面速度调走路片段的时间缩放
（`walkGroundSpeed / walkCycleSpeed`），所以 1.25 m/s 不会滑步；`speed` 可选 1.0–1.5。

---

## 4. 三个阶段

| 阶段 | 数字人 | 机位 | 交互 |
| --- | --- | --- | --- |
| `prep` | **重置到 `center`**，站立，朝观众 | `wide`（准备屏按 wide 构图，保持 wide） | 点击物件也走过去，但不自动切机位 |
| `live` | 默认 `center` 站立；按 cue 走弧线 | 由 cue 指定；走弧线时 `orbit` 自动跟 | 点击物件 = 走过去站住；DSH 每回合可发 cue |
| `pause` | 进入时停住当前 cue | 保持 | 新动作照常放行 |
| `end` | 进入时停住当前 cue；下一场 `prep` 重置 | `wide` | 新动作照常放行 |

**动作与阶段无关**：`prep / live / pause / end` 都可以走位、表演；阶段只决定音频与画面。
命令门禁只剩两个拒因：数字人未就绪、排练正在占用。

`pause` 进入时显式 `stop()` 当前 cue；之后仍可下新动作（阶段不再做动作门禁）。

关键变化：**`prep` 进入时显式 `reset`**。现在 `watch(phase)` 只切机位，不碰位置；
上一场停在左墙，下一场准备阶段会一直站在左墙。`reset` 是瞬时归位，不是走回去——
准备阶段不走台步。

直播阶段**不会自己乱走**：走位必须来自操作员点击、控制台按钮或 DSH 回合收尾；
不做「每 N 秒自动走一段」的定时器（那会又变成自动导播）。

`demo / dance` 保持现有逻辑，不受这套 cue 影响。

---

## 5. 环视镜头自动跟踪

不新增机位，直接给现有 `orbit` 加「跟人」策略：

- 机位点不动：`(0, 3.35, 5.33)`（现有 `ORBIT_POSITION`）。
- 目标点 = 数字人当前位置 + 前向 `0.35 m` 预判 + 高度 `1.25 m`（构图留头）。
- 用阻尼追 yaw / pitch：`lambda ≈ 2.5 /s`；pitch 夹在 ±0.55 rad（现有 `ORBIT_PITCH_LIMIT`）。
- 切到 `orbit` 时，初值取数字人当前方位，不要先归零再甩过去。
- **只在 cue 正在走、且当前机位是 `orbit` 时自动跟**；操作员一拖，镜头就归他
  （不再自动跟，也不回弹），重新点「环视」才恢复跟拍并回正。站着不动时保持当前朝向，不自己乱扫。
- `ai` 特写 = 绕人的一条虚拟导轨：相对正前方的偏角 / 俯仰 / 推拉距离由操作员调，
  跟着人走位、转身，但不回弹；重新点「AI 主播特写」才回正。`wide` 固定。
- 输入统一成「选了机位就能转、能放大缩小」：左键拖 = 转视角；滚轮 / 触控板捏合 /
  触屏两指捏合 = 放大缩小（`wide` 推拉机位，`orbit` 收放视场角 12°–75°，`ai` 推拉 1.2–9.5 m）。
  这三个机位的 wheel 由场景自己消费，不能落到浏览器整页缩放：
  `CameraControls` 的 `mouseButtons.wheel` 设成 `ACTION.NONE` 时它连 `preventDefault`
  都不做，浏览器会把 macOS 的捏合（ctrl + wheel）当整页缩放，整页糊成位图。
- 特写的机位必须用 `setLookAt` 同步回 `CameraControls`：直接改 `camera.position` 会让
  `getView()`（保存机位 / 更新视角）读到旧的球形状态，画面动了但存下来的还是旧视角。

**不做轨道车/摇臂**：那需要新的机位实体、碰撞和导播规则，成本远高于「固定点转头」。
现在这套在 300° 的房间里足够用。

**不做自动导播**：相机只「跟」，不自己切 wide/ai；切机位仍由 cue 或操作员决定。
这是之前「停用自动导播，只保留手动机位」的延续。

---

## 6. 点击物件 → 走过去 → 站住

现有链路已经有点击拾取（`pickFocus` → `FocusTarget`），只差「走」：

```
pointerup（位移 < 5px、< 300ms）
  → raycast 命中 focusId
  → 查物件表：anchor
  → 算站位点：P = 同一方位角的走道点（墙面物件）；非墙面兜底 anchor - inward * 1.9
  → 算朝向：yaw = atan2(anchor.x - P.x, anchor.z - P.z)
  → 入队：[ { go: { to: {focus:id}, face:'audience' } } ]
  → 人走到 P，转身面向观众，停住（idle）
```

规则：

- **点同一个物件**：如果已经在站位 0.4 m 内，只转身，不走。
- **任何阶段点击**：都走过去站住；机位切换仍只在直播阶段自动发生。
- **点另一个物件**：从当前位置重新规划（替换当前 cue，见 §7.4）。
- **点空白 / Esc**：停住当前走位，原地站。
- **正在 DSH 走位**：点击直接打断并重新规划（操作员优先）。
- **正在鞠躬 / 行礼**：等它把 0.25 s 的退出段走完再起步（现有语义层的打断出口），不硬切。
- **排练 / 舞蹈 / demo**：点击让位（保持现有 `focusBlocked()` 的规则）。
- **机位**：直播中点击走位切 `orbit`（能跟、能看到人走）；准备阶段保持 `wide`
  （悬浮对词屏是按 wide 构图摆的）。不做「走完自动切回特写」——
  操作员自己按机位键；自动切回会和手动导播打架。
- **红点**：走的过程中红点留在物件上；到位后按现有 3.5 s 淡出。
  人转身面向观众站住，不再回到出发前的站姿，也不继续面向物件。
- **远物件**：从中心到最左挂画约 12.9 m，约 11 s。点一下等 11 s 是否可接受，
  是产品取舍（见 §10）；可选「超过 8 m 只转头不走」或「点两次才走」。
- **状态提示**：可选在控制台显示「走去 慢半拍 · 约 8 s」；不挡画面。

**站住之后**：语义层回到 `stand`，呼吸/idle 动画继续；`face` 保持面向观众；
下一次 `go` / 点击 / 阶段切换才会离开。

---

## 7. DSH 怎么驱动（核心问题）

### 7.1 分工：DSH 是导演，不是动画师

| 层 | 谁 | 负责 | 不负责 |
| --- | --- | --- | --- |
| 决策 | DSH（`show/director.motion`） | 去哪、为什么去、什么情绪、要不要停一拍 | 每帧位置、路径、时长、相机角度 |
| 执行 | 舞台前端（rAF） | 路径、速度曲线、步态、转身、相机跟随 | 决定要不要走 |
| 仲裁 | `StudioApp` + 服务端 | 谁可以打断谁、阶段切换、回执 | 生成内容 |

### 7.2 一轮的闭环

```
回合收尾
  → motion.spawn(said, ai)                 （现有，fire-and-forget）
  → DSH 返回 StageCommand（emotion + cue）
  → motion._parse 校验/裁剪
  → SSE motion（带 session_id / turn_id）
  → 前端 motionGate 接受
  → performance.execute(cue)
  → started / step / done
  → POST /__performance/ack
  → _LAST_FEEDBACK（下一次 prompt 的 {feedback}）
```

这已经是现有链路，**不需要为了「智能」再加一条**。要改的只有：

- `_parse` 认识 `go / act / wait / stop`，并校验弧线范围和物件 id；
- cue 里允许 `wait`，但只作为「表演节拍」，不是「等网络」；
- 下一次 prompt 的 `{feedback}` 带上 `position` 和 `arc_s`，DSH 就能知道
  「上一段走到哪了、有没有被打断」；
- prompt 规则（`prompts/tasks/director_motion.md`）：
  - 一次 cue 最多两个 `go`，单段 2–6 m；两段之间必须有 `face` / `wait` / `act`；
    单段超过 8 m 就拆到下一轮，中间给一个停拍；
  - 走弧线必须配 `camera: orbit`；
  - 到位后 `face` 观众或物件，再做手势；
  - `wait` 一般 0.5–3 s，超过 3 s 要有内容理由；
  - 没有内容理由不要走；大多数回合 `cue: []`。

### 7.3 「等待」到底怎么等

分三种，别混：

| 场景 | 做法 | 原因 |
| --- | --- | --- |
| cue 内部「走完再鞠躬」 | 队列天然串行，`go` 的下一步在到位后才开始 | 舞台知道到位时刻，不需要任何等待指令 |
| cue 内部「站住停一拍」 | `{ "wait": { "seconds": 1.5 } }`，舞台端计时 | 不占 DSH 调用，不受网络抖动影响 |
| 跨 cue「等它走完再决定下一句」 | **不在直播里做**。DSH 下一轮拿 `feedback` 再决定 | 直播等 LLM 秒级往返会冷场；动作是增强，不是对话的前置条件 |
| 排练 / 外部 agent「等它到」 | MCP 的 `avatar_status`（或 `avatar_cue` 的 `wait`：默认 20 s、上限 30 s） | 这里可以慢，需要确定性 |

**结论**：DSH 的「等待」= 写进 cue 的 `wait` + 下一轮读 `feedback`。
不要给 DSH 一个阻塞的 `sleep` 工具，也不要在直播热路径里 `await` 动作完成。

### 7.4 一个队列，四个生产者

| 生产者 | 优先级 | 例子 |
| --- | --- | --- |
| 阶段切换 | 100（清空队列） | `prep` 重置、`end` 停住 |
| 操作员点击 | 30（可打断 DSH/MCP） | 点挂画 → 走过去 |
| DSH 动作导演 | 20 | 回合收尾 → 走弧线 → 鞠躬 |
| MCP 外部调用 | 10（只在空闲时执行） | 外部 agent / 排练脚本 |

规则：同优先级「后到替换先到」；低优先级不打断高优先级；`stop` 清空一切。
这样「点击」永远压得住自动动作，操作员不会被人抢控制权。

### 7.5 MCP 放在哪

MCP **不是 DSH 内部驱动的必经之路**。现在 DSH 走的是
`show/director.motion` → JSON → SSE，这条链路更短、有 `session_id/turn_id` 网关、
有回执；MCP 是给**外部客户端**（Claude Desktop、别的 agent、排练脚本）用的边界。

如果确实要让 DSH 以原生工具调用 MCP，需要装一个 **config-only bundle**：

```yaml
- id: mcp-cocast-motion
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: cocast
    transport: stdio
    command: python3
    args: ['-m', 'mcp.motion_server']
    cwd: /Users/wangjunhui/Work-Sync/active/Live
    env:
      COCAST_URL: http://127.0.0.1:8765
    failOnStartupError: true
```

S6 之后装好，工具名是 `mcp__cocast__avatar_cue` 等。**但不要让 DSH 同时走两条路**：
要么继续用动作导演（推荐），要么让动作导演只输出 MCP 调用；不要两边都发，
否则一次回合会有两条 motion 事件。

---

## 8. 数字人 MCP 实测（2026-12-11，历史记录）

> 本节记录的是 2026-12-11 当时的工具面（`avatar_semantic` / `avatar_perform`）；这两个工具已删除，
> 当前工具面见 §8.5 / §8.6 与 `app/turn/motion_tools.py`、`app/turn/holo_tools.py`。
> 测试时舞台正处于 `live`（正在直播），所以**没有发任何会让人动起来的指令**。
> 真实舞台只做了非法调用校验（不产生 motion 事件，`rev` 不变）；完整调用链用 mock 舞台验证。

### 8.1 协议与工具发现

```text
initialize  → protocolVersion 2024-11-05, serverInfo co-cast-motion 1.0.0   ✓
tools/list  → avatar_semantic / avatar_perform / avatar_stop                ✓
ping        → {}                                                           ✓
```

### 8.2 完整调用链（MCP stdio → mock `/__motion`）

把 `COCAST_URL` 指向本地 mock，发 4 个 `tools/call`（3 个合法 + 1 个非法）：

| 调用 | 结果 |
| --- | --- |
| `avatar_semantic {"name":"bow"}` | `isError:false`，mock 收到 `{"tool":"avatar_semantic","arguments":{"name":"bow"}}` |
| `avatar_perform`（walk_to + camera + wait） | `isError:false`，mock 收到完整 sequence |
| `avatar_stop` | `isError:false` |
| `avatar_perform`（非法 action） | `isError:true`，mock 返回 `{"ok":false,"error":"bad action"}` |

结论：stdio 换行 JSON-RPC、参数透传、错误映射（HTTP 400 → `isError`）都正常。

### 8.3 真实舞台校验（只发非法调用）

| 调用 | 响应 |
| --- | --- |
| `{"tool":"nope"}` | `{"ok":false,"error":"未知工具：nope"}` |
| `{"tool":"avatar_semantic","arguments":{"name":"dance"}}` | `{"ok":false,"error":"未知语义：dance（可选：stand / walk / turn / bow / salute）"}` |
| `{"tool":"avatar_perform","arguments":{"sequence":[]}}` | `{"ok":false,"error":"序列里没有一个合法动作"}` |

`/__state` 的 `rev` 前后都是 `979278273`，确认没有产生 motion 事件。

### 8.4 发现的问题

1. **没有完成/状态语义**：`avatar_perform` 在 `publish("motion")` 后就返回，
   不等前端执行完；调用方拿不到「到了没、走到哪」。
2. **外部指令没有回执**：`StudioApp` 对 `source==='mcp'` 的 motion 把
   `performanceContext = null`，所以不会 POST `/__performance/ack`；
   DSH 的 `_LAST_FEEDBACK` 也拿不到。
3. **只在 `live` 阶段生效**（已修）：`motion` 处理器曾在 `phase !== 'live'` 时直接 return，
   在 `prep/end` 调 MCP 会「ok 但没反应」；现在动作门禁不再看阶段，只有排练/未就绪会挡。
4. **动作词表还是旧的 10 种**：没有弧线、`to`、`along`、`focus`，和本设计不兼容。
5. **DSH 当前没有装 MCP**：本会话工具表里没有 `mcp__*`；上面的 bundle 还没安装。
6. **没有鉴权**：`/__motion` 只靠绑 `127.0.0.1` 防护；本机其他进程可以调。可以接受，但要知道。

### 8.5 建议

- 对外主工具收敛成 3 个动作工具：`avatar_cue`、`avatar_status`、`avatar_stop`；
  `avatar_semantic` / `avatar_perform` 已删除。另有一个场景工具 `holo_world`
  （内层世界：list / create / update / delete / apply），不混进动作链路。
- 服务端提供 `GET /__motion/status`（`feedback` 终态 + `pending{settled,age_s}`）；MCP 的
  `avatar_cue` 已支持 `wait`（`true` = 20 s，数字 ≤ 30 s；stdio 端 `urlopen` 超时按 `5 + wait` 放宽）。
- 外部 cue 也要发 `performanceContext`，或者单独发 `source=mcp` 的 ack；
  至少让 MCP 能拿到终态。
- 动作不再按阶段门控（已落地）：非 `live` 阶段也照常执行；拒绝时统一回报 `reason`。

---

## 8.6 落地状态（同日）

| 切片 | 状态 | 证据 |
| --- | --- | --- |
| S0 走道几何 + 前后端契约 | ✅ | `test_studio_geometry_contract.cjs` 36/36（走道 17 项） |
| S1 `walk_center` / `arc_walk` / `walk_focus` 执行器（含 `go.speed` 0.6–2.0） | ✅ | `test_studio_performance.cjs` 20/20 |
| S2 弧线走位 + 环视跟拍 | ✅ | 无头 Chrome：沿墙 5 m 终点误差 < 1 cm；环视看向点移动 5.57 m、机位不位移 |
| S3 点击物件走过去 | ✅ | 无头 Chrome：走到 `art.slow` 站位误差 < 1 mm，面向观众误差 0.018 rad，红点可见 |
| S4 阶段：prep reset / pause stop | ✅ | 无头 Chrome：切 prep 后回中心 `(0.03, -3.33)` |
| S5 DSH cue 解析 + prompt | ✅ | `test_motion.py` 28/28；cue 归一化 / 解析 / 反馈有单测 |
| S8 内层世界库（AI 即兴写 → 落盘 → 摆到台上；只有一套：库） | ✅ | `test_holo_worlds.py` 59/59；真浏览器端到端 11/11（创建 → `__holoWorld()` 一致 → 编辑 → 删除回落） |
| S9 设置项：灯光 / 形象模型 / 内层世界统一为下拉 | ✅ | 无头 Chrome：灯光 7 项、形象 114 项、内层世界来自世界库 |
| S6 MCP v2 `avatar_cue` / `avatar_status` + ack | ✅（wait / notes / pending 已补） | `test_motion.py` 28/28；真实舞台验证：`wait:8` 1.5 s 带终态返回、`notes` 回报钳位、`pending.settled` 由 false 翻 true |
| S7 删除 host/human、旧 10 action、自动导播、旧 human/content 机位 | ✅ | 旧 MCP 工具、`walk_to/return_home/gaze/idle`、`avatar_semantic/avatar_perform` 全部删除；低层语义层保留（stand/bow/salute 仍在用） |

**实现时的两个取舍**：

1. **cue 的翻译点放在后端**：`app/turn/motion.normalize_cue()` 把作者语言翻成
   `camera → walk → face` 的 action 列表，前端执行器只多认 `arc_walk / walk_focus`，
   不复制一套嵌套 cue 解析。DSH、MCP、`/__motion` 共用这一个翻译点。
2. **直播中点击物件一律切 `orbit`**（准备阶段保持 `wide`）。无头截图里 wide 会把
   走到墙边的人留在画面左缘，切环视后人始终在画面中心；准备阶段不能切，因为
   悬浮对词屏是按 wide 构图摆的。

**后续已完成**：MCP 的 `wait`（见 S6）；世界库、导出管线与设置的当前行为见 `docs/architecture.md` §1.8。
无头 Chrome 的端到端验证脚本当时在临时目录跑，未入库；回归以 `tests/test_motion.py`、
`node tests/test_studio_holo_glb.cjs` 等为准。

---

## 9. 实施切片

| 切片 | 内容 | 主要文件 | 验收 |
| --- | --- | --- | --- |
| S0 | 几何：走道、`arcPoint/arcS`、物件站位点；前后端同源 | `studio-capabilities.ts` / `app/turn/capabilities.py` | `tests/test_studio_geometry_contract.cjs` 逐字段相等 |
| S1 | 队列：`go/act/wait/stop` 执行器 | `studio-performance.ts`（或新 `studio-cue.ts`） | 新纯逻辑测试：路径、时长、串行、打断 |
| S2 | 弧线走位 + 步态 + `orbit` 自动跟 | `studio-performance.ts` / `studio-scene.ts` | 中心→走道→5 m；相机全程框住人 |
| S3 | 点击走位 | `studio-focus.ts` / `StudioApp.vue` | 点挂画→走到→面向观众站住；点空白停 |
| S4 | 阶段：`prep` 重置；`live` 默认 center | `StudioApp.vue` / `app/state.py`（若需事件） | 上一场停在墙边，下一场 prep 回中心 |
| S5 | DSH prompt + 解析 + 能力契约 | `prompts/tasks/director_motion.md` / `app/turn/motion.py` | `test_motion.py` 新 schema |
| S6 | MCP v2：`avatar_cue/status/stop` + ack（wait 未做） | `motion_tools.py` / `motion_server.py` / `stage.py` | 协议测试 + mock 全链路；真实舞台只测校验 |
| S7 | 清理：删 `host/human` 站位、旧 10 action、自动导播、旧 human/content 机位、旧 MCP 工具 | 多处 | 全量测试 + 无头走位验证 |

工作量粗估：S0–S2 是主体（2–3 天），S3–S4 1 天，S5–S6 1–2 天，S7 半天。
**先做 S0–S3 就能看到「中心 → 弧线 → 点物件走过去」的效果**，S5 以后才接 DSH/MCP。

---

## 10. 需要先确认的 5 件事

1. **`center` 是哪个点？** 现主持位 `(0.03, -3.33)`，还是房间几何中心 `(0, 0)`？
   本设计默认前者；改后者会让人离大屏更远、离观众更近，所有距离都要重算。
2. **走道半径 10 m / 离墙 1.65–1.9 m 是否合适？** 这是「站得住又不太远」的折中；
   想更贴近墙（更有压迫感）可以 10.4，想离墙远一点（不挡大屏）可以 9.6。
3. **点击远物件，接受 6–11 秒的走位吗？** 如果不接受，需要选：
   「超过 8 m 只转头不走」/「点两次才走」/「缩小房间」三选一。
4. **`prep` 阶段点击要不要允许走？** 本设计允许但不切机位；如果准备阶段要保持
   「人在中心对词」的固定构图，就禁用点击走位（只转头）。
5. **DSH 的等待只做到「cue 内 + 下一轮回执」够不够？** 如果要在排练里
   「走 3 米 → 停下等外部信号 → 再走」，才需要 MCP 的阻塞 `status/await`；
   直播不建议加。

---

## 附：与现有文档/测试的关系

- 点击焦点的现有四层拆分（物件表 / 策略 / 转身曲线 / 接线）保留；
  本设计只在策略后面加一个「走到站位点」的 producer。
- `tests/test_studio_geometry_contract.cjs` 继续作为前后端几何的唯一报警器；
  S0 新增的 `arcPoint / arcS / 站位点` 必须进这份契约。
- `app/turn/capabilities.py` 是 DSH 的可执行契约；S5 先改它，再改 prompt，
  最后改解析器，顺序不能反。
- MCP 服务的 stdio 协议不依赖 DSH；即使不装 bundle，也可以用
  `python3 -m mcp.motion_server` 单独测。

---

## 11. 二轮清洗（2026-12-11 晚）

S7 之后仍留了几处「新老并存」。这一轮只做减法，不改可见行为：

| 清理 | 原来的做法 | 现在 |
| --- | --- | --- |
| 避障 | `OBSTACLES` 恒空，`detourPoint / planPath` 每次空转 | 删除。走位就是「直线段 + 走道圆弧」 |
| `act.posture` 后门 | schema 只允许 `bow/salute`，解析器却接受 `stand/walk/turn` 和旧字段名 `semantic` | 只认 `POSTURES`，旧字段名拒收 |
| `shotGaze()` | 恒返回 `'camera'` | 删除，6 处调用直接写 `'camera'` |
| 节目编排位置 | `DEMO_SEQUENCE` 住在几何契约 `studio-capabilities.ts` 里 | 搬到 `studio-rehearsal.ts`（`SHOW_REHEARSAL` / `GAIT_REHEARSAL`） |
| 排练入口 | `demoActive / performanceDemoActive / danceActive` 三个布尔，11 处门禁各写一遍 | 一个 `rehearsalKind`；互斥规则只在 `planRehearsalStart` 定义一次 |

行为变化只有一处：**舞蹈现在也参与互斥**——跳暖场舞期间不再接 DSH 的 `motion`
和语音回合（此前只有表情排练和节目排练会挡，舞蹈会和它们抢动作层）。

### 形象槽位（P1，已落地）

- **状态**：`avatar.model` 进 `AVATAR_KEYS`，跟 `body/skin/outfit` 一样属于人设卡；
  前后端对不认识的 id 都回落 `default`。
- **清单**：`avatar-presets.ts:AVATAR_MODELS`。加一个模型 = 加一项
  `{id, name, url, rig}`；`resolveAvatarModel()` 负责回落。
- **加载**：`mountStudioAvatar(pos, modelUrl)` / `mountStudioScene(el, {avatarModelUrl})`，
  模型地址不再写死在 loader 里。
- **门禁**：`avatar-contract.ts` —— 20 根骨骼 + 9 个表情通道，加载时逐名对照，
  缺什么打一行可读清单（`describeContractIssues`）。
- **界面**：演播室「设置 → 主播形象 → 形象模型」；导演台人设卡也有一个下拉。
- **限制**：换模型要重建骨架与动画，只在页面挂载时生效；切换后提示刷新。
  同骨架（ReadyPlayerMe 系）可直接复用 UAL / Mixamo 动画；异骨架要重跑
  `frontend/scripts/bake_ual_clips.py`。

### 全动作演练（P2，已落地）

设置菜单里原来的三个排练入口（表情与动作排练 / 完整节目排练 / 步态专项）收成一个
**全动作演练**：一个目录、一个播放器、一个浮层。

- **目录**：`studio-rehearsal.ts:DRILLS`，7 组 31 项——表情 6 / 头部 4 /
  姿态 3 / 手势 3 / 阶段体态 5 / 走位 7 / 机位 3。每项声明 `look`（直接写场景）
  或 `cue`（进动作队列），二选一；两段现成节目变成「走位」组里的两项。
  视线不单独演练：它由 `face` 朝向、点击焦点和阶段体态共同决定，单独摆一个
  「看哪里」的按钮反而看不出因果。
- **播放器**：项内按 `seconds` 自动翻下一项，可暂停/上下项/按组跳转。
- **浮层**：显示当前组、项、实际传给人物的参数（MOOD/HEAD/GAZE/PHASE/LEVEL 或
  动作队列的每一步）。
- **舞蹈不并进来**：它跟 BGM 时钟和音乐播放器绑在一起，仍在「暖场舞蹈」区单独跑。

`tests/test_studio_rehearsal.cjs` 守三件事：每一项都恰好一种驱动、每段 cue 都能
真的跑完、组表里没有空组。

下一步候选：模型热切换（现在是刷新生效）、排练录制回放。

> 注意：`app/turn/motion.py` 的改动要重启 `server.py` 才生效；前端改动已构建进
> `frontend/dist`，刷新页面即生效。直播中不重启。
