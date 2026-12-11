// 惯性化（inertialization）：切换动画源时，把"位置和速度的跳变"转成一条衰减曲线。
//
// 为什么不用交叉淡入：cross-fade 要在过渡期同时求值两条动画，成本翻倍；
// 而且权重本身在变会额外产生速度（见 Holden《Propagating Velocities》）。
// 惯性化只求值一条，把差值存进 offset 按多项式衰减，位置与速度都连续。
//
// 这里实现的是三次（cubic）版本：四个约束（两端位置为 0、两端速度为 0）。
// 函数签名与 Orange Duck 2026 的配方对齐，便于对照阅读。

import type { Vec3 } from '../studio-rig'
import { copyVec, vec } from './vec'

export interface InertialState {
  /** 当前输出。 */
  position: Vec3
  /** 当前输出的速度。 */
  velocity: Vec3
  /** 衰减中的偏移：输出 − 输入源。 */
  offsetPosition: Vec3
  offsetVelocity: Vec3
  /** 距上一次 transition 的时间（秒）。 */
  time: number
  blendTime: number
}

export function createInertialState(position: Vec3, blendTime = 0.15): InertialState {
  return {
    position: copyVec(vec(), position),
    velocity: vec(),
    offsetPosition: vec(),
    offsetVelocity: vec(),
    time: blendTime,
    blendTime,
  }
}

interface CubicWeights {
  w0: number
  w1: number
  w2: number
  w3: number
}

/**
 * 三次惯性化权重。注意 w2/w3 带 1/blendTime：它们作用于"速度"，所以量纲不同。
 * blendTime 必须 > 0，否则会除零。
 */
export function cubicWeights(t: number, blendTime: number): CubicWeights {
  const blend = Math.max(blendTime, 1e-6)
  const clamped = Math.max(0, Math.min(1, t))
  const t2 = clamped * clamped
  const t3 = t2 * clamped
  return {
    w0: 2 * t3 - 3 * t2 + 1,
    w1: (t3 - 2 * t2 + clamped) * blend,
    w2: (6 * t2 - 6 * clamped) / blend,
    w3: 3 * t2 - 4 * clamped + 1,
  }
}

/**
 * 切换输入源：把"当前输出"与"新输入"的差记成新的 offset，时间清零。
 *
 * 注意：两个 offset 必须都用**切换前**的旧值计算。有些参考实现先更新
 * offsetPosition 再拿它算 offsetVelocity，会引入一个随 blendTime 放大的偏差。
 */
export function inertialTransition(
  state: InertialState,
  sourcePosition: Vec3,
  sourceVelocity: Vec3,
  destinationPosition: Vec3,
  destinationVelocity: Vec3,
): void {
  const w = cubicWeights(state.time / Math.max(state.blendTime, 1e-6), state.blendTime)
  const oldOffset = state.offsetPosition
  const oldOffsetVel = state.offsetVelocity
  const nextOffset = vec(
    sourcePosition.x + oldOffset.x * w.w0 + oldOffsetVel.x * w.w1 - destinationPosition.x,
    sourcePosition.y + oldOffset.y * w.w0 + oldOffsetVel.y * w.w1 - destinationPosition.y,
    sourcePosition.z + oldOffset.z * w.w0 + oldOffsetVel.z * w.w1 - destinationPosition.z,
  )
  const nextOffsetVel = vec(
    sourceVelocity.x + oldOffset.x * w.w2 + oldOffsetVel.x * w.w3 - destinationVelocity.x,
    sourceVelocity.y + oldOffset.y * w.w2 + oldOffsetVel.y * w.w3 - destinationVelocity.y,
    sourceVelocity.z + oldOffset.z * w.w2 + oldOffsetVel.z * w.w3 - destinationVelocity.z,
  )
  copyVec(state.offsetPosition, nextOffset)
  copyVec(state.offsetVelocity, nextOffsetVel)
  state.time = 0
}

/** 每帧推进：输出 = 输入 + 衰减中的 offset。 */
export function inertialUpdate(
  state: InertialState,
  inputPosition: Vec3,
  inputVelocity: Vec3,
  delta: number,
  out: Vec3,
): void {
  const dt = Math.max(0, delta)
  const blend = Math.max(state.blendTime, 1e-6)
  const w = cubicWeights((state.time + dt) / blend, blend)
  const offset = state.offsetPosition
  const offsetVel = state.offsetVelocity

  out.x = inputPosition.x + offset.x * w.w0 + offsetVel.x * w.w1
  out.y = inputPosition.y + offset.y * w.w0 + offsetVel.y * w.w1
  out.z = inputPosition.z + offset.z * w.w0 + offsetVel.z * w.w1

  state.velocity.x = inputVelocity.x + offset.x * w.w2 + offsetVel.x * w.w3
  state.velocity.y = inputVelocity.y + offset.y * w.w2 + offsetVel.y * w.w3
  state.velocity.z = inputVelocity.z + offset.z * w.w2 + offsetVel.z * w.w3

  copyVec(state.position, out)
  state.time += dt
}

/** 一阶平滑（阻尼）：支撑权重这类 0..1 的量用它，避免锁定/解锁硬切。 */
export function damp(current: number, target: number, rate: number, delta: number): number {
  if (!Number.isFinite(rate) || rate <= 0) return target
  const k = 1 - Math.exp(-rate * Math.max(0, delta))
  return current + (target - current) * k
}
