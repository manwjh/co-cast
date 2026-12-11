// 动画层栈：base → override → additive。
//
// 这是整个重构的地基。它只做一件事：给定一个基础姿态和一串带遮罩的层，
// 算出最终姿态，并且**保证每根骨在同一帧只有一个满权重的拥有者**。
//
// 为什么必须自己实现：three.js 的混合是"按权重归一化的加权平均"，
// 两个满权重 action 会得到 50/50，而不是"上层替换下层"。引擎不兜底，就得架构兜底。

import type { BoneMask } from './mask'
import { maskWeight } from './mask'
import {
  copyPose, multiplyAt, scaleAngleAt, slerpAt,
  type PoseBuffer,
} from './pose'

export type LayerKind = 'override' | 'additive'

export interface Layer {
  /** 出错时报这个名字，别用匿名层。 */
  name: string
  kind: LayerKind
  mask: BoneMask
  /** 0..1，会被遮罩再乘一次。 */
  weight: number
  /**
   * override 层：绝对姿态（这一层认为角色应该长这样）。
   * additive 层：相对参考姿势的增量（不是绝对姿态）。
   */
  pose: PoseBuffer
}

export interface WriterConflict {
  bone: string
  /** 同时满权重拥有这根骨的层（按权重降序）。 */
  owners: { name: string; weight: number }[]
}

export interface BudgetOverflow {
  bone: string
  /** 所有 override 层在这根骨上的有效权重之和。 */
  total: number
}

/** 一根骨的有效权重 = 层权重 × 遮罩权重。 */
export function effectiveWeight(layer: Layer, bone: string): number {
  return clamp01(layer.weight) * maskWeight(layer.mask, bone)
}

/**
 * 找出"一根骨被多个满权重 override 层同时拥有"的冲突。
 *
 * 这是硬约束：两个 owner 并存时，"谁替换谁"只由求值顺序决定，
 * 结果不再由设计决定——UE/Unity/three 三家在这种配置下的结果甚至各不相同。
 */
export function findWriterConflicts(layers: readonly Layer[], threshold = 0.5): WriterConflict[] {
  const byBone = new Map<string, { name: string; weight: number }[]>()
  for (const layer of layers) {
    if (layer.kind !== 'override') continue
    for (const bone of layer.pose.bones) {
      const weight = effectiveWeight(layer, bone)
      if (weight < threshold) continue
      const list = byBone.get(bone) ?? []
      list.push({ name: layer.name, weight })
      byBone.set(bone, list)
    }
  }
  const conflicts: WriterConflict[] = []
  for (const [bone, owners] of byBone) {
    if (owners.length > 1) {
      owners.sort((a, b) => b.weight - a.weight)
      conflicts.push({ bone, owners })
    }
  }
  return conflicts.sort((a, b) => a.bone.localeCompare(b.bone))
}

/** 每根骨上覆盖层权重和超过 1 的情况（权重没归一）。 */
export function findBudgetOverflow(layers: readonly Layer[], epsilon = 1e-3): BudgetOverflow[] {
  const totals = new Map<string, number>()
  for (const layer of layers) {
    if (layer.kind !== 'override') continue
    for (const bone of layer.pose.bones) {
      const weight = effectiveWeight(layer, bone)
      if (weight <= 0) continue
      totals.set(bone, (totals.get(bone) ?? 0) + weight)
    }
  }
  const out: BudgetOverflow[] = []
  for (const [bone, total] of totals) {
    if (total > 1 + epsilon) out.push({ bone, total })
  }
  return out.sort((a, b) => a.bone.localeCompare(b.bone))
}

export interface OwnerClaim {
  name: string
  /** 这一层在写哪些骨骼。 */
  bones: readonly string[]
  /** 这一层当前的整体权重（0..1）。 */
  weight: number
}

/**
 * 覆盖层预算溢出：同一根骨上所有 override 层权重之和 > 1。
 *
 * 这是"多写入者"的量化判据：两个半权重的层叠在一起是合法的（语义 0.5 + 舞蹈 0.5），
 * 但和不能超过 1——超过之后结果由求值顺序决定，而不是由设计决定。
 */
export function findOwnerOverflow(
  claims: readonly OwnerClaim[],
  epsilon = 1e-3,
): { bone: string; total: number }[] {
  const totals = new Map<string, number>()
  for (const claim of claims) {
    const weight = clamp01(claim.weight)
    if (weight <= 0) continue
    for (const bone of claim.bones) {
      totals.set(bone, (totals.get(bone) ?? 0) + weight)
    }
  }
  const out: { bone: string; total: number }[] = []
  for (const [bone, total] of totals) {
    if (total > 1 + epsilon) out.push({ bone, total })
  }
  return out.sort((a, b) => a.bone.localeCompare(b.bone))
}

// additive 层需要一块临时旋转，避免逐骨分配对象。
let scratch = new Float32Array(4)

/**
 * 求值：base 写进 out，然后按顺序叠加覆盖层与加法层。
 *
 * 顺序是语义的一部分：
 *   override 之间后者覆盖前者（但只在自己的遮罩范围内）；
 *   additive 永远叠在"当前结果"上，且右乘（骨骼局部空间）——
 *   呼吸、点头、微表情都属于"沿着骨自己的轴动"。
 */
export function evaluateLayers(base: PoseBuffer, layers: readonly Layer[], out: PoseBuffer): void {
  copyPose(out, base)
  out.root.set(base.root)
  if (scratch.length < out.quats.length) scratch = new Float32Array(out.quats.length)

  for (const layer of layers) {
    if (layer.kind !== 'override') continue
    applyOverride(layer, out)
  }
  for (const layer of layers) {
    if (layer.kind !== 'additive') continue
    applyAdditive(layer, out)
  }
}

function applyOverride(layer: Layer, out: PoseBuffer): void {
  // 跨骨架的层不允许混用：骨骼名对不上时宁可跳过，也不要写出半截姿态。
  if (layer.pose.bones.length !== out.bones.length) {
    throw new Error('覆盖层骨骼数与基础姿态不一致：' + layer.name)
  }
  for (let i = 0; i < out.bones.length; i += 1) {
    const weight = effectiveWeight(layer, out.bones[i])
    if (weight <= 0) continue
    const o = i * 4
    slerpAt(out.quats, o, out.quats, o, layer.pose.quats, o, weight)
  }
  lerpRoot(out, layer)
}

function applyAdditive(layer: Layer, out: PoseBuffer): void {
  if (layer.pose.bones.length !== out.bones.length) {
    throw new Error('加法层骨骼数与基础姿态不一致：' + layer.name)
  }
  for (let i = 0; i < out.bones.length; i += 1) {
    const weight = effectiveWeight(layer, out.bones[i])
    if (weight <= 0) continue
    const o = i * 4
    scaleAngleAt(scratch, 0, layer.pose.quats, o, weight)
    multiplyAt(out.quats, o, out.quats, o, scratch, 0)
  }
  addRoot(out, layer)
}

/** 覆盖层的根位移：按层权重线性插值（与旋转同权重，避免"人到了位移没到"）。 */
function lerpRoot(out: PoseBuffer, layer: Layer): void {
  const weight = clamp01(layer.weight)
  if (weight <= 0) return
  for (let i = 0; i < 3; i += 1) {
    out.root[i] = out.root[i] + (layer.pose.root[i] - out.root[i]) * weight
  }
}

/** 加法层的根位移是"加"：呼吸的上下浮动、踏步的重心偏移都属于增量。 */
function addRoot(out: PoseBuffer, layer: Layer): void {
  const weight = clamp01(layer.weight)
  if (weight <= 0) return
  for (let i = 0; i < 3; i += 1) out.root[i] += layer.pose.root[i] * weight
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0
  return Math.max(0, Math.min(1, value))
}
