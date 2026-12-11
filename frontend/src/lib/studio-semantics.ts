// 统一运动系统的语义层：把「站 / 走 / 转身 / 弯腰 / 行礼」映射成
// 「基础层片段 + 程序化叠加层」。纯逻辑、零运行时依赖（单测编译后直接跑）。
//
// 设计取舍：
//   1. 语义表是数据：每个语义写清基础层、走路量、是否一次性、叠加姿态。
//      以后要把默认站立 / 行走换成 UAL 片段，只改这张表，不用动执行器。
//   2. 叠加姿态的偏移一律相对「bind × 站姿」（studio-rig 的契约），方向按站姿下的实测；
//      数字人用 overrideToward 往这份姿态收敛，所以结果与基础片段写了什么无关。
//   3. 一次性动作（弯腰 / 行礼）播完自动回到上一个语义；中途被打断时先走完退出段再切，
//      叠加层不做两套姿态混合，避免中途跳变。
//   4. 接管期间语义层是基础层与走路量的唯一所有者：studio-avatar 每帧按语义表写 setBase /
//      走路量，外部的 setWalk 会被盖掉；setSemantic(null) 交还后两者重新归外部。

export type MotionSemantic = 'stand' | 'walk' | 'turn' | 'bow' | 'salute'

export const SEMANTIC_NAMES: MotionSemantic[] = ['stand', 'walk', 'turn', 'bow', 'salute']

export function isMotionSemantic(value: unknown): value is MotionSemantic {
  return typeof value === 'string' && (SEMANTIC_NAMES as string[]).includes(value)
}

/** 叠加姿态：骨骼偏移（相对「bind × 站姿」的欧拉 XYZ，弧度）+ 髋骨配重位移。 */
export interface SemanticPose {
  bones: Record<string, [number, number, number]>
  /** 髋骨沿模型前后方向的位移（米，正 = 往后），用来在上身前屈时把重心留在脚上。 */
  hipsBack: number
}

export interface SemanticSpec {
  name: MotionSemantic
  label: string
  /** 基础层：'auto' = idle ↔ walk 按走路量自动混合；也可以写具体片段名（如 'ual:Idle_Loop'）。 */
  base: 'auto' | string
  /** 走路量 0..1。 */
  walk: number
  /** 一次性动作：播完回到上一个语义。 */
  oneShot: boolean
  /** 一次性动作的进入 / 保持 / 退出时长（秒）。 */
  enter: number
  hold: number
  exit: number
  /** 只能站着做：走路时请求它，会先回到站立。 */
  standOnly: boolean
  /** 朝向由外部驱动（转身的曲线在 studio-turn / 表演层），数字人只负责身体表现。 */
  heading: boolean
  /** 叠加姿态；null = 只驱动基础层。 */
  pose: SemanticPose | null
}

// 弯腰：脊柱三节前屈 0.94 rad + 颈 0.10 + 头 0.06（约 63°），髋骨后移 13 cm 配重；
// 腿由数字人按腿长自动补偿，脚留在原地（真机实测：水平漂移 0.010 m、高度差 0.006 m）。
// 手臂补偿的符号与量级来自实测：躯干前屈会把下垂的手臂甩向身后，左臂要 +Z、右臂要 −Z 往回抬，
// 0.85 rad 时整臂方向离垂直 6.2°（补偿 0.5 时还有 9.7°，再大就抬过头）。
const BOW_POSE: SemanticPose = {
  bones: {
    Spine: [0.32, 0, 0],
    Spine1: [0.32, 0, 0],
    Spine2: [0.3, 0, 0],
    Neck: [0.1, 0, 0],
    Head: [0.06, 0, 0],
    LeftArm: [0, 0, 0.85],
    RightArm: [0, 0, -0.85],
  },
  hipsBack: 0.13,
}

// 行礼：右手抚胸 + 微鞠躬 + 颔首。左臂随躯干前屈小幅补偿，自然下垂。
// 右手角度是坐标下降解出来的（目标：手腕在胸骨中线偏右 3 cm、胸口外侧 13 cm、颈下 20 cm），
// 落点误差 3 mm。上臂的 Y 分量是旋内 —— 没有它前臂只会往前折，手到不了胸口中线。
const SALUTE_POSE: SemanticPose = {
  bones: {
    Spine: [0.07, 0, 0],
    Spine1: [0.07, 0, 0],
    Spine2: [0.06, 0, 0],
    Neck: [0.05, 0, 0],
    Head: [0.07, 0, 0],
    LeftArm: [0, 0, 0.16],
    RightArm: [-0.243, -0.918, -0.3],
    RightForeArm: [0, 0, -2.262],
  },
  hipsBack: 0.02,
}

export const SEMANTICS: Record<MotionSemantic, SemanticSpec> = {
  stand: {
    name: 'stand',
    label: '站立',
    base: 'auto',
    walk: 0,
    oneShot: false,
    enter: 0,
    hold: 0,
    exit: 0,
    standOnly: false,
    heading: false,
    pose: null,
  },
  walk: {
    name: 'walk',
    label: '行走',
    base: 'auto',
    walk: 1,
    oneShot: false,
    enter: 0,
    hold: 0,
    exit: 0,
    standOnly: false,
    heading: false,
    pose: null,
  },
  turn: {
    name: 'turn',
    label: '转身',
    base: 'auto',
    walk: 0,
    oneShot: false,
    enter: 0,
    hold: 0,
    exit: 0,
    standOnly: false,
    heading: true,
    pose: null,
  },
  bow: {
    name: 'bow',
    label: '弯腰',
    base: 'auto',
    walk: 0,
    oneShot: true,
    enter: 0.55,
    hold: 0.5,
    exit: 0.7,
    standOnly: true,
    heading: false,
    pose: BOW_POSE,
  },
  salute: {
    name: 'salute',
    label: '行礼',
    base: 'auto',
    walk: 0,
    oneShot: true,
    enter: 0.5,
    hold: 0.9,
    exit: 0.6,
    standOnly: true,
    heading: false,
    pose: SALUTE_POSE,
  },
}

function smoothstep(u: number): number {
  const k = Math.max(0, Math.min(1, u))
  return k * k * (3 - 2 * k)
}

/** 被打断时退出段最长这么久（秒），免得让人干等。 */
export const INTERRUPT_EXIT = 0.25

export interface SemanticFrame {
  /** 当前生效的语义（一次性动作播完后回到上一个语义）。 */
  name: MotionSemantic
  /** 最近一次请求的语义。 */
  requested: MotionSemantic
  base: 'auto' | string
  walk: number
  /** 叠加层权重 0..1（进入 / 保持 / 退出的包络）。 */
  weight: number
  pose: SemanticPose | null
  heading: boolean
  /** 一次性动作进行中。 */
  active: boolean
  /** 这一帧一次性动作刚结束。 */
  done: boolean
}

export interface SemanticRunner {
  /** 请求一个语义；不认识的语义返回 false。 */
  set: (name: MotionSemantic) => boolean
  update: (delta: number) => SemanticFrame
  getState: () => SemanticFrame
}

export function createSemanticRunner(initial: MotionSemantic = 'stand'): SemanticRunner {
  let current: MotionSemantic = initial
  let requested: MotionSemantic = initial
  let active: { spec: SemanticSpec; t: number; returnTo: MotionSemantic; exit: number; from: number; interrupted: boolean } | null = null
  let pending: MotionSemantic | null = null
  let done = false

  /** 一次性动作的权重包络：进入 → 保持 → 退出；被打断时从打断那一刻的权重直接往下走。 */
  function envelope(): number {
    if (!active) return 0
    const { spec, t } = active
    if (t < spec.enter) return smoothstep(t / Math.max(0.01, spec.enter))
    if (t < spec.enter + spec.hold) return 1
    const start = active.interrupted ? active.from : 1
    return start * (1 - smoothstep((t - spec.enter - spec.hold) / Math.max(0.01, active.exit)))
  }

  function frame(): SemanticFrame {
    const spec = active ? active.spec : SEMANTICS[current]
    const weight = envelope()
    return {
      name: active ? active.spec.name : current,
      requested,
      base: spec.base,
      walk: active ? 0 : spec.walk,
      weight,
      pose: active ? active.spec.pose : null,
      heading: spec.heading,
      active: !!active,
      done,
    }
  }

  function start(name: MotionSemantic) {
    const spec = SEMANTICS[name]
    if (!spec.oneShot) {
      current = name
      return
    }
    // 只能站着做的动作：先把走路量收掉，再开始。
    const returnTo: MotionSemantic = current === 'walk' || spec.standOnly ? 'stand' : current
    current = returnTo
    active = { spec, t: 0, returnTo, exit: spec.exit, from: 1, interrupted: false }
  }

  function set(name: MotionSemantic): boolean {
    if (!isMotionSemantic(name)) return false
    requested = name
    if (active) {
      // 打断：从当前权重直接走一段缩短的退出（不再等进入 / 保持走完），再切到新语义。
      pending = name
      active.from = envelope()
      active.interrupted = true
      active.t = active.spec.enter + active.spec.hold
      active.exit = Math.min(active.exit, INTERRUPT_EXIT)
      return true
    }
    if (name === current) return true
    start(name)
    return true
  }

  function update(delta: number): SemanticFrame {
    done = false
    if (active) {
      active.t += Math.max(0, delta)
      const total = active.spec.enter + active.spec.hold + active.exit
      if (active.t >= total) {
        const next = pending ?? active.returnTo
        active = null
        pending = null
        done = true
        if (next !== current) start(next)
      }
    }
    return frame()
  }

  return { set, update, getState: frame }
}
