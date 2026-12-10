// 转身：把「从当前朝向到目标朝向」变成一次有蓄力、有主转、有收势的动作。
// 纯逻辑、零运行时依赖（单测编译后直接跑）。
//
// 设计取舍：
//   1. 主转用最小 jerk 五次曲线（起步/收尾速度、加速度都为 0），不再用 easeOutBack。
//      easeOutBack 在 t=0 就是最大角速度，90° 起步约 575°/s，看起来像被扳了一下。
//   2. 预备是反向蓄力（先往反方向压 1–3°），不是原地干等；按角度决定长短。
//   3. root 的过冲只留 0.7° 左右，真正的 follow-through 交给胸/头（见 studio-avatar）。
//   4. 中途改目标用三次 Hermite 接住当前角速度，不再从 0 重新甩。
//   5. 回正也按角度算时长，不再固定 520ms（大角度回正会更快、更假）。
//
// 这个模块只负责根节点 yaw；骨骼细节（头领先、胸滞后、支撑脚/摆动脚）后续由
// studio-avatar 按 phase / kind 叠加；现在先用 rate 驱动上身滞后和垫步。

import { angleDelta, clamp } from './studio-math'

export type TurnKind = 'glance' | 'pivot' | 'step'
export type TurnPhase = 'idle' | 'anticipate' | 'turn' | 'settle'

export interface TurnSettings {
  /** 预备的最短时间；真的蓄力时才用。 */
  anticipationMs: number
  /** 预备的最长时间；按转角在两者之间插值。 */
  maxAnticipationMs: number
  /** 主转时长 = base + perDegree × |Δ°|，再受 peakRate 约束。 */
  baseDurationMs: number
  perDegreeMs: number
  maxDurationMs: number
  /** 峰值角速度上限（rad/s），防止大角度被压得太快。 */
  peakRate: number
  /** 反向蓄力的最大角度（rad），按 Δ 比例取。 */
  counterYaw: number
  /** root 收势过冲（rad）；大过冲请交给胸/头。 */
  overshoot: number
  /** 收势时长（ms）；0 表示不过冲。 */
  settleMs: number
  /** 重定向时，新旧目标差小于这个角度就忽略，避免 focus 微调抖动。 */
  retargetEpsilon: number
  /** 回正时长折扣：回正比转过去稍快一点。 */
  returnScale: number
}

export const DEFAULT_TURN_SETTINGS: TurnSettings = {
  anticipationMs: 60,
  maxAnticipationMs: 160,
  baseDurationMs: 180,
  perDegreeMs: 4.7,
  maxDurationMs: 1100,
  peakRate: 6,
  counterYaw: 0.05,
  overshoot: 0.012,
  settleMs: 120,
  retargetEpsilon: 0.05,
  returnScale: 0.9,
}

export interface TurnAimOptions {
  /** false = 不留预备（中途改目标/回正时用）。 */
  anticipate?: boolean
  /** 覆盖时长（一般不用；回正由 returning 控制）。 */
  durationMs?: number
  /** 回正：不留蓄力、不过冲、稍快。 */
  returning?: boolean
}

export interface TurnFrame {
  yaw: number
  /** 当前角速度（rad/s），上层做倾斜/步态用。 */
  rate: number
  active: boolean
  /** 当前处在哪一段。 */
  phase: TurnPhase
  /** 这次转身按角度分的档。 */
  kind: TurnKind
  /** 整次转身的进度 0..1（含预备/收势）。 */
  progress: number
}

export interface StudioTurnController {
  /** 从 fromYaw 转向 toYaw；下一次 update 开始累计时间。 */
  aim: (fromYaw: number, toYaw: number, options?: TurnAimOptions) => void
  /** 推进 delta 秒。用累计时间而不是墙钟，卡帧后不会「瞬移」到目标。 */
  update: (delta: number) => TurnFrame
  /** 直接停在某个 yaw（切表演/强制归位时用）。 */
  cancel: (yaw: number) => void
  isActive: () => boolean
}

/** 最小 jerk 五次曲线：s(0)=0, s(1)=1, 两端速度/加速度为 0。 */
function quintic(u: number): number {
  return u * u * u * (10 + u * (-15 + 6 * u))
}

function smoothstep(u: number): number {
  return u * u * (3 - 2 * u)
}

/** 三次 Hermite：s(0)=0, s(1)=1, s'(0)=m0, s'(1)=0（重定向接速度用）。 */
function cubic(u: number, m0: number): number {
  const u2 = u * u
  const u3 = u2 * u
  return 3 * u2 - 2 * u3 + m0 * (u3 - 2 * u2 + u)
}

function kindFor(delta: number): TurnKind {
  const angle = Math.abs(delta)
  if (angle < 0.25) return 'glance'
  if (angle < 1.2) return 'pivot'
  return 'step'
}

function durationFor(settings: TurnSettings, angle: number, returning: boolean): number {
  const deg = (Math.abs(angle) * 180) / Math.PI
  const byAngle = settings.baseDurationMs + settings.perDegreeMs * deg
  // 五次曲线的峰值速度是平均速度的 1.875 倍；用 peakRate 反推最短时长。
  const bySpeed = (1.875 * Math.abs(angle)) / Math.max(0.1, settings.peakRate) * 1000
  const raw = Math.max(byAngle, bySpeed)
  return clamp(raw * (returning ? settings.returnScale : 1), 120, settings.maxDurationMs)
}

export function createStudioTurn(overrides: Partial<TurnSettings> = {}): StudioTurnController {
  const settings: TurnSettings = { ...DEFAULT_TURN_SETTINGS, ...overrides }

  let phase: TurnPhase = 'idle'
  let kind: TurnKind = 'glance'
  let active = false
  let returning = false
  let retargeting = false

  let fromYaw = 0
  let targetYaw = 0
  let currentYaw = 0
  let lastYaw = 0
  let lastRate = 0
  let direction = 1

  let turnStartYaw = 0
  let turnDelta = 0
  let counter = 0
  let overshoot = 0
  let anticipation = 0
  let duration = 0
  let settle = 0
  let retargetM0 = 0

  let phaseElapsed = 0
  let totalElapsed = 0
  let totalDuration = 0

  function frame(rate: number): TurnFrame {
    return {
      yaw: currentYaw,
      rate,
      active,
      phase,
      kind,
      progress: active ? clamp(totalElapsed / Math.max(1, totalDuration), 0, 1) : 1,
    }
  }

  function idle(yaw: number) {
    active = false
    phase = 'idle'
    kind = 'glance'
    fromYaw = yaw
    targetYaw = yaw
    currentYaw = yaw
    lastYaw = yaw
    lastRate = 0
    turnDelta = 0
    totalElapsed = 0
    totalDuration = 0
  }

  function startRetarget(to: number, options: TurnAimOptions) {
    const delta = angleDelta(to, currentYaw)
    if (Math.abs(delta) < 1e-6) {
      idle(currentYaw)
      return
    }
    returning = Boolean(options.returning)
    retargeting = true
    fromYaw = currentYaw
    targetYaw = currentYaw + delta
    direction = Math.sign(delta) || 1
    kind = kindFor(delta)
    counter = 0
    overshoot = 0
    anticipation = 0
    settle = 0
    turnStartYaw = currentYaw
    turnDelta = delta
    duration = options.durationMs ?? durationFor(settings, delta, returning)
    // 把当前角速度接进新曲线；夹住归一化初速，避免新目标很近时甩过头。
    retargetM0 = clamp((lastRate * (duration / 1000)) / Math.max(0.05, Math.abs(turnDelta)) * direction, -0.75, 1.25)
    phase = 'turn'
    phaseElapsed = 0
    totalElapsed = 0
    totalDuration = duration
    active = true
  }

  function aim(from: number, to: number, options: TurnAimOptions = {}) {
    if (active) {
      // 目标没变多少就不重开，避免 focus 每帧的微小修正把曲线打断。
      if (Math.abs(angleDelta(to, targetYaw)) < settings.retargetEpsilon) return
      startRetarget(to, options)
      return
    }

    const delta = angleDelta(to, from)
    if (Math.abs(delta) < 1e-6) {
      idle(from)
      return
    }

    returning = Boolean(options.returning)
    retargeting = false
    fromYaw = from
    targetYaw = from + delta
    direction = Math.sign(delta) || 1
    kind = kindFor(delta)

    // 预备：反向蓄力。glance 不蓄力，回正也不蓄力。
    counter = returning || kind === 'glance'
      ? 0
      : clamp(0.03 * Math.abs(delta), 0.006, settings.counterYaw)
    anticipation = counter === 0 || options.anticipate === false
      ? 0
      : clamp(
          settings.anticipationMs + 0.8 * ((Math.abs(delta) * 180) / Math.PI),
          settings.anticipationMs,
          settings.maxAnticipationMs,
        )

    // root 只留很小的过冲；回正不过冲，避免「回位还甩一下」。
    overshoot = returning ? 0 : settings.overshoot * clamp(Math.abs(delta) / 1, 0, 1)
    settle = overshoot > 0.001 ? settings.settleMs : 0

    turnStartYaw = fromYaw - direction * counter
    turnDelta = delta + direction * (counter + overshoot)
    duration = options.durationMs ?? durationFor(settings, turnDelta, returning)

    currentYaw = fromYaw
    lastYaw = fromYaw
    lastRate = 0
    phaseElapsed = 0
    totalElapsed = 0
    totalDuration = anticipation + duration + settle
    phase = anticipation > 0 ? 'anticipate' : 'turn'
    active = true
  }

  function update(delta: number): TurnFrame {
    if (!active) return frame(0)
    const step = Math.max(0, delta) * 1000
    phaseElapsed += step
    totalElapsed += step

    if (phase === 'anticipate') {
      const u = clamp(phaseElapsed / Math.max(1, anticipation), 0, 1)
      currentYaw = fromYaw - direction * counter * smoothstep(u)
      if (u >= 1) {
        currentYaw = turnStartYaw
        phase = 'turn'
        phaseElapsed = 0
      }
    } else if (phase === 'turn') {
      const u = clamp(phaseElapsed / Math.max(1, duration), 0, 1)
      currentYaw = retargeting
        ? fromYaw + turnDelta * cubic(u, retargetM0)
        : turnStartYaw + turnDelta * quintic(u)
      if (u >= 1) {
        if (settle > 0) {
          currentYaw = turnStartYaw + turnDelta
          phase = 'settle'
          phaseElapsed = 0
        } else {
          currentYaw = targetYaw
          idle(targetYaw)
        }
      }
    } else if (phase === 'settle') {
      const u = clamp(phaseElapsed / Math.max(1, settle), 0, 1)
      const start = turnStartYaw + turnDelta
      currentYaw = start + (targetYaw - start) * smoothstep(u)
      if (u >= 1) {
        currentYaw = targetYaw
        idle(targetYaw)
      }
    }

    const rate = delta > 1e-4 ? angleDelta(currentYaw, lastYaw) / delta : 0
    lastYaw = currentYaw
    lastRate = rate
    return frame(rate)
  }

  function cancel(yaw: number) {
    idle(yaw)
  }

  return { aim, update, cancel, isActive: () => active }
}
