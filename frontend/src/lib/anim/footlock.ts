// 足部锁定：让支撑脚在地面上"钉住"，修掉脚滑。
//
// 四条来自 2026 年最佳实践的核心约定（见 docs/animation-architecture.md §2.5）：
//   1. 锁的是**趾**，脚跟留自由度——90% 的接触发生在趾区，锁死脚跟会让 pivot 变假。
//   2. 接触按**速度**判，高度只作 sanity check——只看高度会把"静止在空中"当接触。
//   3. 锚点存**世界（或支撑面）坐标**，绝不存 root 局部——否则转身/走路会拖着脚走。
//   4. 锁定/解锁用**惯性化**过渡 + 逐脚权重，不用布尔硬切——硬切会"啪"一下。

import type { Vec3 } from '../studio-rig'
import { copyVec, vec } from './vec'
import {
  createInertialState, damp, inertialTransition, inertialUpdate,
  type InertialState,
} from './inertialize'
import { FOOT_LOCK } from './tuning'

export type FootSide = 'left' | 'right'
export type ContactState = 'planted' | 'lifted'

export interface FootLockConfig {
  /** 锁定/解锁的过渡时长（秒）。0.12~0.2 是常见区间。 */
  blendTime: number
  /** 进入锁定要求"当前输出与输入足够近"，防止从远处吸到地上。 */
  lockDistance: number
  /** 强制解锁：输入跑得太远，脚不能还钉在原地。必须 > lockDistance（迟滞）。 */
  unlockDistance: number
  /** 释放速度上限（米/秒）：释放时长按偏移自适应，防甩腿。 */
  maxReleaseSpeed: number
  /** 地面高度（世界 y）。 */
  groundY: number
  /** 接触速度阈值（米/秒，水平）。 */
  contactSpeed: number
  /** 接触高度阈值（米）。 */
  contactHeight: number
  /** 支撑权重的阻尼率（越大跟得越快）。 */
  weightRate: number
  /** 接触信号的阻尼率，抑制逐帧抖动。 */
  contactRate: number
  /**
   * 输入速度的低通率。有限差分对逐帧噪声极其敏感（±1cm 抖动在 60Hz 下
   * 折合 1.2 m/s），不滤波会把静止的脚判成"在跑"，于是永远锁不上。
   */
  velocityRate: number
}

export const DEFAULT_FOOT_LOCK: FootLockConfig = {
  blendTime: FOOT_LOCK.blendTime.value,
  lockDistance: FOOT_LOCK.lockDistance.value,
  unlockDistance: FOOT_LOCK.unlockDistance.value,
  maxReleaseSpeed: FOOT_LOCK.maxReleaseSpeed.value,
  groundY: 0,
  contactSpeed: FOOT_LOCK.contactSpeed.value,
  contactHeight: FOOT_LOCK.contactHeight.value,
  weightRate: FOOT_LOCK.weightRate.value,
  contactRate: FOOT_LOCK.contactRate.value,
  velocityRate: FOOT_LOCK.velocityRate.value,
}

export interface FootState {
  side: FootSide
  state: ContactState
  /** 支撑锚点，世界坐标；只在落地那一刻写入。 */
  anchor: Vec3
  inertial: InertialState
  /** 0..1：这一帧这只脚"该被当成支撑脚"的强度。 */
  weight: number
  /** 0..1：平滑后的接触信号（调试 / 外部仲裁用）。 */
  contact: number
  inputVelocity: Vec3
  lastInput: Vec3
  hasInput: boolean
}

export interface FootTarget {
  /** 趾的目标世界坐标（交给两骨 IK）。 */
  toe: Vec3
  /** 该用多大力气把脚拉过去（0 = 完全不管它）。 */
  weight: number
  planted: boolean
}

export function createFoot(
  side: FootSide,
  config: FootLockConfig = DEFAULT_FOOT_LOCK,
  initialToe: Vec3 = vec(0, config.groundY, 0),
): FootState {
  return {
    side,
    state: 'lifted',
    anchor: copyVec(vec(), initialToe),
    inertial: createInertialState(initialToe, config.blendTime),
    weight: 0,
    contact: 0,
    inputVelocity: vec(),
    lastInput: copyVec(vec(), initialToe),
    hasInput: false,
  }
}

/**
 * 推进一只脚。`inputToe` 是动画（或程序化层）给出的趾世界坐标。
 *
 * 返回值里的 `toe` 已经过锁定修正，`weight` 告诉 IK 该用几分力。
 * 调用方负责把 `toe` 喂给两骨 IK，并对 `weight` 做双脚归一（两脚都 1 时各半）。
 */
export function updateFootLock(
  foot: FootState,
  inputToe: Vec3,
  delta: number,
  config: FootLockConfig = DEFAULT_FOOT_LOCK,
  out: FootTarget = { toe: vec(), weight: 0, planted: false },
  /**
   * 作者声明的接触度（0..1）。给了就以它为准，不再用速度启发式：
   * 手写/程序化动画里脚本来就在滑动，按速度判会永远判不出接触。
   * 高度仍然要过——作者说"踩地"但脚抬在半空时不能锁。
   */
  contactHint?: number,
): FootTarget {
  const dt = Math.max(0, delta)

  // 1) 输入速度：有限差分 + 低通。第一帧没有历史，按 0 处理（不要炸出一个假速度）。
  const hadInput = foot.hasInput
  if (hadInput && dt > 1e-6) {
    const rawX = (inputToe.x - foot.lastInput.x) / dt
    const rawY = (inputToe.y - foot.lastInput.y) / dt
    const rawZ = (inputToe.z - foot.lastInput.z) / dt
    foot.inputVelocity.x = damp(foot.inputVelocity.x, rawX, config.velocityRate, dt)
    foot.inputVelocity.y = damp(foot.inputVelocity.y, rawY, config.velocityRate, dt)
    foot.inputVelocity.z = damp(foot.inputVelocity.z, rawZ, config.velocityRate, dt)
  } else {
    foot.inputVelocity.x = 0
    foot.inputVelocity.y = 0
    foot.inputVelocity.z = 0
  }
  copyVec(foot.lastInput, inputToe)
  foot.hasInput = true

  // 2) 接触判定：水平速度 + 高度。速度是主判据（脚滑本质是速度问题）。
  const horizontalSpeed = Math.hypot(foot.inputVelocity.x, foot.inputVelocity.z)
  const height = inputToe.y - config.groundY
  const contactNow = contactHint === undefined
    ? horizontalSpeed < config.contactSpeed && height < config.contactHeight
    : contactHint > 0.5 && height < config.contactHeight
  foot.contact = damp(foot.contact, contactNow ? 1 : 0, config.contactRate, dt)

  // 3) 双阈值迟滞：进锁要近，解锁要远（或输入不再接触）。
  const distance = Math.hypot(
    foot.inertial.position.x - inputToe.x,
    foot.inertial.position.y - inputToe.y,
    foot.inertial.position.z - inputToe.z,
  )
  // 首帧没有速度历史，判不出"在不在动"：这一帧不锁，等下一帧再说。
  if (foot.state === 'lifted' && hadInput && contactNow && distance < config.lockDistance) {
    foot.state = 'planted'
    foot.anchor.x = inputToe.x
    foot.anchor.y = config.groundY
    foot.anchor.z = inputToe.z
    // 以锚点为源、目标也是锚点 → offset 吸收"当前输出与锚点的差"。
    inertialTransition(foot.inertial, foot.anchor, vec(), foot.anchor, vec())
  } else if (foot.state === 'planted' && (!contactNow || distance > config.unlockDistance)) {
    foot.state = 'lifted'
    // 释放时长自适应：偏移越大、释放越久。固定 blendTime 时，走路站相结束的
    // 大偏移会在 0.14s 内甩完，出现几十 m/s 的甩腿。用 maxReleaseSpeed 把
    // 释放速度封顶，偏移 0.7m → blendTime ≥ 0.28s。
    foot.inertial.blendTime = Math.max(config.blendTime, distance / config.maxReleaseSpeed)
    inertialTransition(foot.inertial, foot.anchor, vec(), inputToe, foot.inputVelocity)
  }

  // 4) 源选择 + 推进。
  const source = foot.state === 'planted' ? foot.anchor : inputToe
  const sourceVelocity = foot.state === 'planted' ? vec() : foot.inputVelocity
  inertialUpdate(foot.inertial, source, sourceVelocity, dt, out.toe)

  // 5) 权重渐变：解锁不是瞬间放手，是 80ms 内放开。
  foot.weight = damp(foot.weight, foot.state === 'planted' ? 1 : 0, config.weightRate, dt)
  out.weight = foot.weight
  out.planted = foot.state === 'planted'
  return out
}
