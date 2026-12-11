// 姿态缓冲与旋转代数：动画层栈的最底层。
//
// 为什么不用 Map<string, Quat>：每帧 22 根骨 × 60 帧/秒会产生大量临时对象，
// 而且层栈要做"整段骨骼按权重混合"，用索引 + 连续 Float32Array 更快也更不容易写错。
//
// 这个文件不引 three、不引任何运行时依赖：所有数学都能在 node 里直接单测。
// 旋转一律用四元数，禁止在中途转欧拉（欧拉有万向锁，且分解方式不唯一）。

import type { Quat, Vec3 } from '../studio-rig'

/** 一个骨架姿态：骨骼表 + 每骨四元数（连续存储）+ 根位移。 */
export interface PoseBuffer {
  /** 骨骼名，索引与 quats 的 4 字节块对应。 */
  readonly bones: readonly string[]
  readonly index: ReadonlyMap<string, number>
  /** 长度 = bones.length * 4，顺序 x,y,z,w。 */
  readonly quats: Float32Array
  /** 根（髋）位移 3 个分量；不关心位移的层可以忽略。 */
  readonly root: Float32Array
}

const EPS = 1e-8

export function createPose(bones: readonly string[], root?: Vec3): PoseBuffer {
  const index = new Map<string, number>()
  bones.forEach((bone, i) => {
    if (index.has(bone)) throw new Error('骨骼重名：' + bone)
    index.set(bone, i)
  })
  const quats = new Float32Array(bones.length * 4)
  for (let i = 0; i < bones.length; i += 1) quats[i * 4 + 3] = 1
  return {
    bones: [...bones],
    index,
    quats,
    root: new Float32Array([root?.x ?? 0, root?.y ?? 0, root?.z ?? 0]),
  }
}

export function boneIndex(pose: PoseBuffer, bone: string): number {
  const i = pose.index.get(bone)
  return i === undefined ? -1 : i
}

export function readQuat(pose: PoseBuffer, i: number, out: Quat): Quat {
  const o = i * 4
  out.x = pose.quats[o]
  out.y = pose.quats[o + 1]
  out.z = pose.quats[o + 2]
  out.w = pose.quats[o + 3]
  return out
}

export function writeQuat(pose: PoseBuffer, i: number, q: Quat): void {
  const o = i * 4
  pose.quats[o] = q.x
  pose.quats[o + 1] = q.y
  pose.quats[o + 2] = q.z
  pose.quats[o + 3] = q.w
}

export function copyPose(dst: PoseBuffer, src: PoseBuffer): void {
  if (dst.bones.length !== src.bones.length) throw new Error('姿态骨骼数不一致')
  dst.quats.set(src.quats)
  dst.root.set(src.root)
}

/** 把整个姿态重置成单位旋转（= 骨骼回到 bind 朝向）。 */
export function resetPose(pose: PoseBuffer): void {
  for (let i = 0; i < pose.bones.length; i += 1) {
    const o = i * 4
    pose.quats[o] = 0
    pose.quats[o + 1] = 0
    pose.quats[o + 2] = 0
    pose.quats[o + 3] = 1
  }
  pose.root.fill(0)
}

// ---------------------------------------------------------------------------
// 四元数代数（索引版本：直接读写 Float32Array，避免每帧产生临时对象）
// ---------------------------------------------------------------------------

export function normalizeAt(a: Float32Array, o: number): void {
  const x = a[o]
  const y = a[o + 1]
  const z = a[o + 2]
  const w = a[o + 3]
  const len = Math.hypot(x, y, z, w)
  if (len < EPS) {
    a[o] = 0
    a[o + 1] = 0
    a[o + 2] = 0
    a[o + 3] = 1
    return
  }
  a[o] = x / len
  a[o + 1] = y / len
  a[o + 2] = z / len
  a[o + 3] = w / len
}

/**
 * 最短弧球面插值，结果写进 out。
 *
 * 四元数是 SO(3) 的双覆盖（q 与 −q 表示同一旋转），不先取同号会插出走远路的
 * "转一大圈"，视觉上是角色突然反向扭半圈。
 */
export function slerpAt(
  out: Float32Array, outOffset: number,
  a: Float32Array, aOffset: number,
  b: Float32Array, bOffset: number,
  t: number,
): void {
  if (t <= 0) {
    copy4(out, outOffset, a, aOffset)
    return
  }
  if (t >= 1) {
    copy4(out, outOffset, b, bOffset)
    return
  }
  let bx = b[bOffset]
  let by = b[bOffset + 1]
  let bz = b[bOffset + 2]
  let bw = b[bOffset + 3]
  const ax = a[aOffset]
  const ay = a[aOffset + 1]
  const az = a[aOffset + 2]
  const aw = a[aOffset + 3]
  let cos = ax * bx + ay * by + az * bz + aw * bw
  if (cos < 0) {
    cos = -cos
    bx = -bx
    by = -by
    bz = -bz
    bw = -bw
  }
  if (cos > 1 - 1e-6) {
    out[outOffset] = ax + (bx - ax) * t
    out[outOffset + 1] = ay + (by - ay) * t
    out[outOffset + 2] = az + (bz - az) * t
    out[outOffset + 3] = aw + (bw - aw) * t
    normalizeAt(out, outOffset)
    return
  }
  const theta = Math.acos(cos)
  const sin = Math.sin(theta)
  const wa = Math.sin((1 - t) * theta) / sin
  const wb = Math.sin(t * theta) / sin
  out[outOffset] = ax * wa + bx * wb
  out[outOffset + 1] = ay * wa + by * wb
  out[outOffset + 2] = az * wa + bz * wb
  out[outOffset + 3] = aw * wa + bw * wb
  normalizeAt(out, outOffset)
}

function copy4(out: Float32Array, oc: number, src: Float32Array, sc: number): void {
  out[oc] = src[sc]
  out[oc + 1] = src[sc + 1]
  out[oc + 2] = src[sc + 2]
  out[oc + 3] = src[sc + 3]
}

/** 旋转向量（轴 × 角，弧度）→ 四元数。 */
export function quatExpAt(out: Float32Array, o: number, vx: number, vy: number, vz: number): void {
  const angle = Math.hypot(vx, vy, vz)
  if (angle < 1e-6) {
    // 小角近似：避免 sin(θ)/θ 的 0/0
    out[o] = vx * 0.5
    out[o + 1] = vy * 0.5
    out[o + 2] = vz * 0.5
    out[o + 3] = 1
    normalizeAt(out, o)
    return
  }
  const half = angle * 0.5
  const s = Math.sin(half) / angle
  out[o] = vx * s
  out[o + 1] = vy * s
  out[o + 2] = vz * s
  out[o + 3] = Math.cos(half)
}

/**
 * 四元数 → 旋转向量（轴 × 角，弧度）。总是走最短弧（w ≥ 0）。
 * 这是 additive 动画的关键：只有在对数空间里，才能"按权重缩放一段旋转"。
 */
export function quatLogAt(
  out: { x: number; y: number; z: number },
  a: Float32Array, o: number,
): void {
  let x = a[o]
  let y = a[o + 1]
  let z = a[o + 2]
  let w = a[o + 3]
  if (w < 0) {
    x = -x
    y = -y
    z = -z
    w = -w
  }
  const len = Math.hypot(x, y, z)
  if (len < 1e-6) {
    out.x = x * 2
    out.y = y * 2
    out.z = z * 2
    return
  }
  const angle = 2 * Math.atan2(len, w)
  const s = angle / len
  out.x = x * s
  out.y = y * s
  out.z = z * s
}

/**
 * 对一段旋转按权重取幂：exp(w · log(q))。
 *
 * 这是"加法动画"唯一正确的缩放方式。直接 w·q 不是四元数、不对应任何旋转；
 * 直接 q1·q2 是旋转复合，不是叠加。
 */
export function scaleAngleAt(
  out: Float32Array, o: number,
  a: Float32Array, ao: number,
  weight: number,
): void {
  if (weight <= 0) {
    out[o] = 0
    out[o + 1] = 0
    out[o + 2] = 0
    out[o + 3] = 1
    return
  }
  if (weight === 1) {
    copy4(out, o, a, ao)
    return
  }
  const v = { x: 0, y: 0, z: 0 }
  quatLogAt(v, a, ao)
  quatExpAt(out, o, v.x * weight, v.y * weight, v.z * weight)
}

/** out = a · b（先 a 后 b；四元数乘法不可交换）。 */
export function multiplyAt(
  out: Float32Array, o: number,
  a: Float32Array, ao: number,
  b: Float32Array, bo: number,
): void {
  const ax = a[ao]
  const ay = a[ao + 1]
  const az = a[ao + 2]
  const aw = a[ao + 3]
  const bx = b[bo]
  const by = b[bo + 1]
  const bz = b[bo + 2]
  const bw = b[bo + 3]
  out[o] = aw * bx + ax * bw + ay * bz - az * by
  out[o + 1] = aw * by - ax * bz + ay * bw + az * bx
  out[o + 2] = aw * bz + ax * by - ay * bx + az * bw
  out[o + 3] = aw * bw - ax * bx - ay * by - az * bz
  normalizeAt(out, o)
}

/** out = conj(a)；用于从绝对姿态求"相对参考的增量"。 */
export function conjugateAt(out: Float32Array, o: number, a: Float32Array, ao: number): void {
  out[o] = -a[ao]
  out[o + 1] = -a[ao + 1]
  out[o + 2] = -a[ao + 2]
  out[o + 3] = a[ao + 3]
}

/** 两个姿态的旋转差（角度，弧度）：用来做 golden pose 断言与收敛判断。 */
export function poseAngleBetween(
  a: PoseBuffer, b: PoseBuffer, bone: string,
): number {
  const i = boneIndex(a, bone)
  const j = boneIndex(b, bone)
  if (i < 0 || j < 0) throw new Error('姿态里没有骨骼：' + bone)
  let dot = a.quats[i * 4] * b.quats[j * 4]
    + a.quats[i * 4 + 1] * b.quats[j * 4 + 1]
    + a.quats[i * 4 + 2] * b.quats[j * 4 + 2]
    + a.quats[i * 4 + 3] * b.quats[j * 4 + 3]
  dot = Math.min(1, Math.abs(dot))
  return 2 * Math.acos(dot)
}

/** 整段姿态的最大骨骼夹角（标定 / 调试用）。 */
export function poseMaxAngle(a: PoseBuffer, b: PoseBuffer): number {
  let max = 0
  for (const bone of a.bones) {
    max = Math.max(max, poseAngleBetween(a, b, bone))
  }
  return max
}
