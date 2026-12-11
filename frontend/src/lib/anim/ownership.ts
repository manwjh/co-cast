// 骨骼所有权：同一根骨上的覆盖层权重之和不能超过 1。
//
// 这是"多写入者"的量化判据。两个半权重的层叠在一起是合法的
// （语义动作 0.5 + 舞蹈 0.5，和恰好为 1），但和超过 1 之后，
// 结果就由求值顺序决定，而不是由设计决定。
//
// 为什么要在运行期量：three.js 的混合是"按权重归一化的加权平均"，
// 同一配置在 UE / Unity / three 三家结果不同（后层覆盖 / replace / 加权平均），
// 引擎不兜底，只能由架构自己保证。
//
// 历史说明：这里曾经还有一套完整的层栈求值器（PoseBuffer + 遮罩 + override/additive
// 合成）。它在生产里没有调用点——身体层的合成是固定的五组权重，塞进通用求值器
// 只有分配与索引开销。按"不留死代码"的规矩删掉了，只保留真正被 `__avatar.layers()`
// 调用的这一半。要恢复的时机见 docs/animation-architecture.md §5.9。

export interface OwnerClaim {
  name: string
  /** 这一层在写哪些骨骼。 */
  bones: readonly string[]
  /** 这一层当前的整体权重（0..1）。 */
  weight: number
}

export interface OwnerOverflow {
  bone: string
  total: number
}

export function findOwnerOverflow(
  claims: readonly OwnerClaim[],
  epsilon = 1e-3,
): OwnerOverflow[] {
  const totals = new Map<string, number>()
  for (const claim of claims) {
    const weight = clamp01(claim.weight)
    if (weight <= 0) continue
    for (const bone of claim.bones) {
      totals.set(bone, (totals.get(bone) ?? 0) + weight)
    }
  }
  const out: OwnerOverflow[] = []
  for (const [bone, total] of totals) {
    if (total > 1 + epsilon) out.push({ bone, total })
  }
  return out.sort((a, b) => a.bone.localeCompare(b.bone))
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0
  return Math.max(0, Math.min(1, value))
}
