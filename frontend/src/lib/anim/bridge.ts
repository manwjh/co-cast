// 骨骼适配器：three.js 的 Object3D ↔ 纯逻辑 PoseBuffer。
//
// 这是"层栈"与"渲染骨架"之间唯一的桥。刻意只用**结构类型**（一个带
// quaternion.set 的对象），不 import three —— 这样单测用假骨骼就能跑，
// 也能证明层栈本身不依赖任何渲染细节。
//
// 约定：PoseBuffer 的骨骼顺序由 rig.names 决定；缺骨时对应位置保持单位旋转，
// 并且可以在启动时报出缺了哪些（缺骨必须报警，不能静默）。

import type { PoseBuffer } from './pose'
import { createPose, readQuat, writeQuat } from './pose'

/** three.Quaternion 的最小结构。 */
export interface QuatLike {
  x: number
  y: number
  z: number
  w: number
  set(x: number, y: number, z: number, w: number): unknown
}

/** three.Object3D 的最小结构（只用到四元数）。 */
export interface BoneLike {
  quaternion: QuatLike
}

/** 能按名字找物体的容器（three.Object3D 满足）。 */
export interface BoneLookup {
  getObjectByName(name: string): unknown
}

export interface PoseRig {
  readonly names: readonly string[]
  /** 与 names 同序；缺失的骨骼为 null。 */
  readonly nodes: readonly (BoneLike | null)[]
}

export function createPoseRig(root: BoneLookup | null, names: readonly string[]): PoseRig {
  const nodes = names.map((name) => {
    const found = root ? root.getObjectByName(name) : null
    return isBoneLike(found) ? found : null
  })
  return { names: [...names], nodes }
}

export function isBoneLike(value: unknown): value is BoneLike {
  if (!value || typeof value !== 'object') return false
  const candidate = (value as { quaternion?: unknown }).quaternion
  if (!candidate || typeof candidate !== 'object') return false
  const q = candidate as { set?: unknown; x?: unknown; w?: unknown }
  return typeof q.set === 'function' && typeof q.x === 'number' && typeof q.w === 'number'
}

/** 缺了哪些骨（按 names 顺序）。启动时应该把它报出来。 */
export function missingBones(rig: PoseRig): string[] {
  const out: string[] = []
  rig.nodes.forEach((node, i) => {
    if (!node) out.push(rig.names[i])
  })
  return out
}

/** 按 rig 的骨骼顺序建一个空姿态。 */
export function createRigPose(rig: PoseRig): PoseBuffer {
  return createPose(rig.names)
}

/** 骨骼 → 姿态：把当前渲染骨架的状态读进 PoseBuffer。 */
export function readPose(rig: PoseRig, pose: PoseBuffer): void {
  if (pose.bones.length !== rig.names.length) throw new Error('姿态与骨架骨骼数不一致')
  const scratch = { x: 0, y: 0, z: 0, w: 1 }
  for (let i = 0; i < rig.nodes.length; i += 1) {
    const node = rig.nodes[i]
    if (!node) continue
    const q = node.quaternion
    scratch.x = q.x
    scratch.y = q.y
    scratch.z = q.z
    scratch.w = q.w
    writeQuat(pose, i, scratch)
  }
}

/** 姿态 → 骨骼：层栈算完之后写回骨架。 */
export function writePose(rig: PoseRig, pose: PoseBuffer): void {
  if (pose.bones.length !== rig.names.length) throw new Error('姿态与骨架骨骼数不一致')
  const scratch = { x: 0, y: 0, z: 0, w: 1 }
  for (let i = 0; i < rig.nodes.length; i += 1) {
    const node = rig.nodes[i]
    if (!node) continue
    readQuat(pose, i, scratch)
    node.quaternion.set(scratch.x, scratch.y, scratch.z, scratch.w)
  }
}

/** 某根骨在 rig 里的下标（没有返回 -1）。 */
export function rigBoneIndex(rig: PoseRig, bone: string): number {
  return rig.names.indexOf(bone)
}
