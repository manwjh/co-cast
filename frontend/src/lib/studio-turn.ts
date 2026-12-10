// 转身过渡：把「从当前朝向到目标朝向」变成一次有预备、有收势的动作。
// 纯逻辑、零运行时依赖（单测编译后直接跑）。
//
// 一次转身分两段：
//   预备  anticipationMs —— 身体不动，先让视线/头转过去（数字人的 look-at 已经生效）；
//   正转  minDurationMs..maxDurationMs —— 按转角大小定时长，easeOutBack 末端轻微过冲再回正。
// 真正的骨骼细节（上身滞后、侧倾、脚步）在 studio-avatar 里根据根节点转速叠加；
// 这里只负责根节点的 yaw 曲线，所以换任何驱动（点击焦点 / 表演 face / 手动）都能用。

import { angleDelta, clamp, easeOutBack } from './studio-math'

export interface TurnSettings {
  /** 预备时间：视线先走、身体后动。 */
  anticipationMs: number
  /** 最小/最大正转时长；按转角在两者之间插值。 */
  minDurationMs: number
  maxDurationMs: number
  /** 回正用的固定时长（短一点，不拖）。 */
  returnDurationMs: number
  /** easeOutBack 的过冲系数：1.15 约 3% 过冲。 */
  overshoot: number
}

export const DEFAULT_TURN_SETTINGS: TurnSettings = {
  anticipationMs: 120,
  minDurationMs: 420,
  maxDurationMs: 880,
  returnDurationMs: 520,
  overshoot: 1.15,
}

export interface TurnAimOptions {
  /** false = 不留预备（中途改目标/回正时用）。 */
  anticipate?: boolean
  /** 覆盖时长（回正用 returnDurationMs）。 */
  durationMs?: number
}

export interface TurnFrame {
  yaw: number
  /** 当前角速度（rad/s），调试/上层做倾斜用。 */
  rate: number
  active: boolean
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

export function createStudioTurn(settings: TurnSettings = DEFAULT_TURN_SETTINGS): StudioTurnController {
  let fromYaw = 0
  let toYaw = 0
  let deltaYaw = 0
  let elapsedMs = 0
  let duration = settings.minDurationMs
  let anticipation = settings.anticipationMs
  let currentYaw = 0
  let lastYaw = 0
  let active = false

  function aim(from: number, to: number, options?: TurnAimOptions) {
    fromYaw = from
    toYaw = to
    deltaYaw = angleDelta(to, from)
    if (Math.abs(deltaYaw) < 1e-6) {
      // 已经朝向目标：不进入预备，也不留一个空转。
      active = false
      currentYaw = to
      lastYaw = to
      return
    }
    elapsedMs = 0
    currentYaw = from
    lastYaw = from
    active = true
    anticipation = options?.anticipate === false ? 0 : settings.anticipationMs
    duration = options?.durationMs
      ?? settings.minDurationMs + (settings.maxDurationMs - settings.minDurationMs) * Math.min(1, Math.abs(deltaYaw) / Math.PI)
  }

  function update(delta: number): TurnFrame {
    if (!active) return { yaw: currentYaw, rate: 0, active: false }
    const step = Math.max(0, delta) * 1000
    elapsedMs += step
    if (elapsedMs >= anticipation) {
      const t = clamp((elapsedMs - anticipation) / Math.max(1, duration), 0, 1)
      currentYaw = fromYaw + deltaYaw * easeOutBack(t, settings.overshoot)
      if (t >= 1) {
        // 过冲是曲线的事，终点必须精确落在目标上。
        currentYaw = toYaw
        active = false
      }
    }
    const rate = delta > 1e-4 ? angleDelta(currentYaw, lastYaw) / delta : 0
    lastYaw = currentYaw
    return { yaw: currentYaw, rate, active }
  }

  function cancel(yaw: number) {
    active = false
    currentYaw = yaw
    lastYaw = yaw
    fromYaw = yaw
    toYaw = yaw
    deltaYaw = 0
  }

  return { aim, update, cancel, isActive: () => active }
}
