// 片段 → 站姿标定（UE 里叫 Retarget Pose）。
//
// 问题：动画片段是别人的骨架录的，它的"中性姿态"和我们 RIG_STAND_POSE 不是一回事。
// 实测（2026-12，无头 Chrome 量的）：
//   Mixamo walking.fbx   头抬高 23°、肘少弯 20°
//   ual:Walk_Loop        脊柱压前 15°、颈前倾 18°
//   ual:Walk_Formal_Loop 脊柱压前 14°
// 换片段只是换一种错法。正确做法是把片段的参考姿态对齐到我们的站姿。
//
// 做法：取每根骨在整段上的**平均姿态**，把它对齐到「bind × 站姿偏移」；
// 修正量在骨骼局部空间右乘到全部关键帧 —— 片段自身的动态（摆臂、迈步）原样保留。
//
// 纯数学，不引 three：单测直接用数组跑。

import type { Quat } from '../studio-rig'

export interface QuatTrack {
  name: string
  values: ArrayLike<number>
}

/** 平均四元数：先按首帧统符号（q 与 −q 是同一个旋转），再逐分量平均并归一化。 */
export function meanQuat(values: ArrayLike<number>): Quat {
  const count = Math.floor(values.length / 4)
  if (count < 1) return { x: 0, y: 0, z: 0, w: 1 }
  const rx = values[0]
  const ry = values[1]
  const rz = values[2]
  const rw = values[3]
  let mx = 0
  let my = 0
  let mz = 0
  let mw = 0
  for (let i = 0; i < count; i += 1) {
    const o = i * 4
    const dot = values[o] * rx + values[o + 1] * ry + values[o + 2] * rz + values[o + 3] * rw
    const sign = dot < 0 ? -1 : 1
    mx += values[o] * sign
    my += values[o + 1] * sign
    mz += values[o + 2] * sign
    mw += values[o + 3] * sign
  }
  return normalizeQuat({ x: mx / count, y: my / count, z: mz / count, w: mw / count })
}

/**
 * 修正量 = mean⁻¹ × (bind × stand)。
 *
 * 语义：把整段轨道右乘这个四元数之后，轨道的平均值会落在「bind × 站姿偏移」上，
 * 也就是和本站姿一致；而每个关键帧相对平均值的偏移不变，所以动作本身没被改。
 */
export function standCorrection(mean: Quat, bind: Quat, stand: Quat): Quat {
  const target = quatMultiply(bind, stand)
  return quatMultiply(quatConjugate(mean), target)
}

/** 把修正量右乘到整条轨道：q' = q ⊗ corr。 */
export function applyRightCorrection(values: ArrayLike<number>, corr: Quat): void {
  const writable = values as Float32Array
  const count = Math.floor(values.length / 4)
  for (let i = 0; i < count; i += 1) {
    const o = i * 4
    const q = { x: values[o], y: values[o + 1], z: values[o + 2], w: values[o + 3] }
    const out = quatMultiply(q, corr)
    writable[o] = out.x
    writable[o + 1] = out.y
    writable[o + 2] = out.z
    writable[o + 3] = out.w
  }
}

/**
 * 批量标定。`lookup` 按骨骼名给出 bind 与站姿偏移；返回实际处理了几条轨道。
 * 只处理 `.quaternion` 轨道；名字不在 lookup 里的骨骼跳过（腿/髋通常不标定）。
 */
export function calibrateTracks(
  tracks: readonly QuatTrack[],
  lookup: (bone: string) => { bind: Quat; stand: Quat } | null,
): number {
  let applied = 0
  for (const track of tracks) {
    const dot = track.name.lastIndexOf('.')
    if (dot < 0 || track.name.slice(dot + 1) !== 'quaternion') continue
    const bone = track.name.slice(0, dot)
    const entry = lookup(bone)
    if (!entry) continue
    const mean = meanQuat(track.values)
    const corr = standCorrection(mean, entry.bind, entry.stand)
    applyRightCorrection(track.values, corr)
    applied += 1
  }
  return applied
}

export function normalizeQuat(q: Quat): Quat {
  const len = Math.hypot(q.x, q.y, q.z, q.w)
  if (len < 1e-8) return { x: 0, y: 0, z: 0, w: 1 }
  return { x: q.x / len, y: q.y / len, z: q.z / len, w: q.w / len }
}

export function quatConjugate(q: Quat): Quat {
  return { x: -q.x, y: -q.y, z: -q.z, w: q.w }
}

export function quatMultiply(a: Quat, b: Quat): Quat {
  const out = {
    x: a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y,
    y: a.w * b.y - a.x * b.z + a.y * b.w + a.z * b.x,
    z: a.w * b.z + a.x * b.y - a.y * b.x + a.z * b.w,
    w: a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z,
  }
  return normalizeQuat(out)
}
