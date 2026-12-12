# 3D 直播间的架构

> 状态：**架构基线（2026-12）**。这里的划分是决定，不是建议；后续改动按它落地。
> 面向的问题：为什么"修一个打滑"要动三个文件——因为没有为每个行为指定唯一主人。

---

## 1. 三条判据

一个 3D 直播间的架构好不好，只看三件事：

1. **一个行为只有一个主人**。走路归走路模块，表情归表情层，谁写 `root.position`、
   谁写骨骼，写死。跨模块改同一个状态，就是没有主人。
2. **可测量**。每个行为都有数字验收（走路支撑脚趾滑移：目标 0.02 m/s、当前守住 0.15（实测 0.086）；咳嗽时躯干 ≤ 3°），
   不接受"看起来好多了"。
3. **改动由缺陷驱动**。没有缺陷的地方不为了整齐去动它；反之，一个缺陷反复出现，
   说明缺的是接缝，不是补丁。

---

## 2. 分层

```
L4 接口层   studio-avatar/handle · state/events · studio-command
L3 表演层   studio-performance（cue → 目标）· studio-turn（朝向）· studio-focus（焦点）
L2 演员层   studio-avatar/*（外观 · 动画层栈 · IK · 表情）
L1 舞台层   studio-scene（场景组装）· environment/*（地面 · 屏 · 天空 · holo）
L0 平台     渲染器 · 相机 · 指针 · 时钟
```

规则：

- **只能向下调用**，同一层可以横向调用但不得写对方的状态；
- **L2 不知道 L3 的存在**（演员不知道有"表演"这回事）；
- **L1 不知道 L4**（舞台不解释命令）；
- 事件反向上传：L2 → L3 → L4，只走 `on()` 订阅。

---

## 3. 模块与职责（目标）

| 层 | 模块 | 职责 | 不做什么 |
|---|---|---|---|
| L0 | `scene/renderer` | 渲染器、时钟、尺寸、dispose | 不懂角色 |
| L0 | `scene/camera` | 机位（wide/ai/orbit）、跟随、拖拽 | 不懂动作 |
| L1 | `environment/floor`·`screens`·`sky`·`holo` | 各自的几何与材质 | 不碰 avatar |
| L1 | `studio-scene` | 组装 L0+L1+L2，对外只暴露门面 | 不写 avatar 内部状态 |
| L2 | `avatar/mount` | 加载 GLB、契约校验、bind、装配 | 不含行为 |
| L2 | `avatar/appearance` | 服装、肤色、体型 | 不碰动画 |
| L2 | `avatar/animation` | 层栈求值、状态机、`composeFrame` | 不碰位移 |
| L2 | **`avatar/locomotion`** | **位移 + 步态相位 + 踏步 + 足锁** | 不碰上半身 |
| L2 | `avatar/action` | 语义动作（鞠躬/行礼）、完成事件 | 不走位 |
| L2 | `avatar/face` | 表情指令、口型、自主情绪 | 不碰身体 |
| L3 | `studio-performance` | cue → `locomotion.moveTo()` / `action.play()`（`moveTo` 属 **P1 目标**，当前仍直调 `setAvatarTransform`） | **不直接改 root.position** |
| L3 | `studio-turn` | 转身速率 → 朝向 | 不碰步态 |
| L4 | `avatar/handle` | `set*` / `state()` / `on()` / `dispose()` | 不做策略 |
| L4 | `studio-command` | 谁能下发的唯一策略 | 不执行动作 |

---

## 4. 唯一所有权（硬规则）

| 状态 | 唯一写者 | 其他人 |
|---|---|---|
| `root.position` / `root.rotation.y` | **locomotion**（走路）与 turn（转身） | 只读；场景不得直接赋值 |
| 骨骼 `quaternion` | **animation.composeFrame**（唯一 `writePose` 调用点） | 只读；两个 sanctioned 合成后写入者：手指经 `applyHandPose`、腿 IK 经 `applyFootLock`，二者都不走 `writePose` |
| morph 权重 | **face** | 只读 |
| 材质与贴图 | **appearance** | 只读 |
| 动画权重（层栈） | **animation** | 只读 |
| 相机 | **camera** | 只读 |

违反这条的典型症状：两个模块都写 `root.position` → 走位与转身互相抢 → 脚滑。

---

## 5. 关键接口

```ts
// L2 locomotion：走路唯一的入口
interface Locomotion {
  /** 目标点（世界坐标）。到达后回调一次。 */
  moveTo(target: Vec3, opts?: { speed?: number; onArrive?: () => void }): void
  /** 立即停在原地（不插值）。 */
  stop(): void
  /** 每帧：推进位移、步态相位、踏步、足锁。唯一改 root 的地方。 */
  update(delta: number): void
  /** 当前是否在走、走了多少、支撑脚滑移（验收读它）。 */
  state(): { walking: number; speed: number; phase: number; slideRate: number }
}

// L3 performance：cue 只表达意图
interface Performance {
  execute(steps: CueStep[]): void
  stop(): void
}

// L4 handle：宿主的全部视野
interface AvatarHandle {
  state(): AvatarStateSnapshot
  on(name: 'modeChange' | 'actionEnd', cb: (p: unknown) => void): () => void
  dispose(): void
  // … 信号 setter（电平/阶段/视线/手势/语义/表情/舞蹈）
}
```

**locomotion 的步态是里程驱动**：`phase += 前进米数 / 每周期步幅`，不按时间推进。
走完一个步幅步态正好走完一圈，脚必然落在该落的位置。

---

## 6. 数据流

```
SSE / MCP / 排练 / CLI
        │  命令（带来源）
        ▼
   studio-command（唯一策略：谁能下发）
        │
        ▼
   studio-performance（cue → 意图）
        ├── locomotion.moveTo(x,z)   ──► 位移 + 步态 + 足锁
        └── action.play('bow')       ──► 层栈覆盖层
        │
        ▼
   avatar.update(delta)
        ├─ animation：片段 → 层栈求值 → 唯一写骨骼点
        ├─ face：morph
        └─ 事件上抛：modeChange / actionEnd
        │
        ▼
   handle.state() / on()  ──►  宿主 / MCP / 观测台
```

---

## 7. 不变量（每条对应一处检查）

| 不变量 | 检查方式 |
|---|---|
| 每根骨一帧只有一个满权重 owner | `findOwnerOverflow` + 验收断言 |
| 只有 `composeFrame` 调 `writePose` | `grep -c writePose` = 1（手指/足锁是合成后写者，走 `applyHandPose`/`applyFootLock`，不算违规） |
| 只有 locomotion 写 `root.position` | `grep -n "root.position"` 只出现在 `avatar.setTransform`（写）与场景读取处；无直接 `root.position =` 赋值 |
| 步态与地面同速 | 支撑脚**趾**滑移 ≤ 0.15 m/s（验收，实测 0.086）；量脚趾不量脚踝——脚踝绕趾转动（脚跟离地）不是滑移 |
| 命令策略只有一处 | `decide()` 单测 24 条 |
| 能力表后端单一来源 | 后端读 `shared/capabilities.json`；前端暂手抄（node 测试相对路径深度差，见 P2 未完成） |

---

## 7.5 足锁调度（走路 / 语义 / 舞蹈 三者共存）

足锁是"让支撑脚钉在地面"的唯一机制，但**一帧只能由一个主人驱动它**。
历史教训（见 git 58c2749 / 4356d13 及其 revert）：在 update 尾部挂了
`if 舞蹈 ... else if 走路 ...` 三个分支，结果语义动作期间走路分支也触发，
一脚被两个锚点拉，鞠躬脚滑从 2cm 恶化到 11cm。

### 7.5.1 规则（实现前先按这个写）

1. **单调用点**：每帧合成（composeFrame）之后，只调用一次 `applyFootLock`。
   调用参数由"当前模式"算出来，而不是由多个 `else if` 各自调。

2. **主人 = 模式**，优先级 dance > act > walk > stand：

   | 模式 | supportL/R 来源 | level | unlockDistance |
   |---|---|---|---|
   | dance | 舞蹈姿态的 support 字段（作者声明） | danceLevel | 默认 0.16 |
   | act | 恒 1（鞠躬/行礼是站着的） | 1 | 默认 0.16 |
   | walk | 相位→接触表（离线采样片段脚 Y，`sampleWalkContact`），`supportAt(phase)` 查表 | walkShown | ~半个步幅（0.7） |
   | stand | 不锁，仅 settleFeet 落平 | — | — |

3. **互斥**：act/dance 生效时，绝不查 walk 的接触表；walk 生效时不查 act/dance。

4. **走路接触表必须从骨骼采样，不能读四元数轨道**：走路片段没有脚的位置轨道，
   脚 Y 烘焙在旋转里，必须离线驱动 mixer 演一遍读趾世界 Y。

5. **释放时长按偏移自适应**（maxReleaseSpeed）：走路站相结束偏移大，
   固定 blendTime 会甩腿；偏移/上限决定释放时长。

6. **主人切换时复位脚锁状态**：`leftLock`/`rightLock` 的锚点/惯性是跨帧共享的，
   走↔鞠躬↔舞切换时必须置空，否则上一模式的陈旧锚点会污染新动作（鞠躬脚滑
   从 2cm 恶化到 11cm 的根因，见 178893f）。

### 7.5.2 单调用点的伪代码

```ts
function footLockOwner(): { sl: number; sr: number; level: number; unlock: number } | null {
  if (danceShown)  return { sl: danceNow.supportLeft,  sr: danceNow.supportRight,  level: danceLevel, unlock: 0.16 }
  if (semActive)   return { sl: 1, sr: 1, level: 1, unlock: 0.16 }
  if (walkShown > 0.02 && walkContactL && walkContactR)
                   return { sl: supportAt(walkContactL, walkPhase),
                            sr: supportAt(walkContactR, walkPhase),
                            level: walkShown, unlock: 0.7 }
  return null
}
// update()：合成之后
const owner = footLockOwner()
if (owner) applyFootLock(delta, owner.level, owner.sl, owner.sr, owner.unlock)
else settleFeet(/* 站姿落平 */)
```

`applySemanticHips` 里的髋后移**与足锁解耦**：髋后移负责位置，足锁由上面的
单调用点统一负责，不再在 applySemanticHips 里再调一次。

## 8. 迁移计划

每步独立可验收、可回滚；**缺陷驱动，不做无缺陷处的重排**。

| 阶段 | 内容 | 验收 |
|---|---|---|
| **P1（优先）** | 提取 `avatar/locomotion`：位移、相位、踏步、足锁归一处；`performance` 改调 `moveTo()` | 52 条姿态验收 + 新增「支撑脚滑移 ≤0.02 m/s」 |
| **P2** | 能力表单一来源：`capabilities.json` → 前端 TS + 后端 Python 各自生成 | 两侧数值一致的单测 |
| **P3** | 拆 `studio-scene` 的 environment（屏/天空/holo/地面） | 场景视觉无变化 + destroy 清单收敛 |
| **P4** | 拆 `avatar/mount` 与 `avatar/animation` | 行数下降，行为不变 |
| 不做 | 重写渲染层、引入 ECS、换动画引擎 | — |

**P1 之前必须确认**：工作区没有别人正在改 `studio-performance / studio-avatar / studio-scene`。
并发改动是这轮最大的实际风险（已经发生过把别人文件提交进自己 commit 的事）。

---

## 9. 明确不做

- **不引入 ECS**：单角色、动作词汇小，ECS 只会把"谁写骨骼"藏进调度器；
- **不做多后端抽象**（多骨架/多引擎）：没有第二个后端；
- **不重写相机与渲染**：它们没有缺陷；
- **不为了"整齐"拆文件**：行数不是缺陷。
