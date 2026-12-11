// 骨骼遮罩：决定一层动画"管哪些骨、管多少"。
//
// three.js 的 AnimationMixer 没有骨骼遮罩（官方明确回复不支持），所以这一层必须自己做。
// 约定：遮罩里没出现的骨 = 0（完全不管），避免"默认全 1"导致上层悄悄接管全身。

export type BoneMask = ReadonlyMap<string, number>

/** 用骨架里的骨骼名建一张遮罩；权重会被夹到 0..1。 */
export function createMask(entries: Record<string, number> = {}): BoneMask {
  const out = new Map<string, number>()
  for (const [bone, value] of Object.entries(entries)) {
    out.set(bone, clamp01(value))
  }
  return out
}

export function maskWeight(mask: BoneMask | undefined, bone: string): number {
  if (!mask) return 0
  return mask.get(bone) ?? 0
}

/** 全身遮罩：所有骨骼权重 1。只给 base 层或明确的"整身接管"用。 */
export function fullBodyMask(bones: readonly string[]): BoneMask {
  const out = new Map<string, number>()
  for (const bone of bones) out.set(bone, 1)
  return out
}

/**
 * 上身遮罩：从某根骨为根、向下按 Blender/UE 的"分支过滤"语义衰减。
 * depth 越大，越深的子骨权重越低；depth = Infinity 表示整支都是 1。
 */
export function branchMask(
  hierarchy: ReadonlyMap<string, readonly string[]>,
  root: string,
  depth = Infinity,
  falloff = 0.5,
): BoneMask {
  const out = new Map<string, number>()
  const walk = (bone: string, level: number): void => {
    const weight = level === 0 ? 1 : Math.max(0, Math.pow(falloff, level))
    out.set(bone, weight)
    if (level >= depth) return
    for (const child of hierarchy.get(bone) ?? []) walk(child, level + 1)
  }
  if (hierarchy.has(root)) walk(root, 0)
  return out
}

/** 两张遮罩取较大值（合并"上半身 + 右手"这类区域）。 */
export function mergeMasks(a: BoneMask, b: BoneMask): BoneMask {
  const out = new Map<string, number>(a)
  for (const [bone, weight] of b) {
    out.set(bone, Math.max(out.get(bone) ?? 0, clamp01(weight)))
  }
  return out
}

/** 遮罩的骨骼清单（调试 / 断言用）。 */
export function maskBones(mask: BoneMask): string[] {
  return [...mask.keys()].filter((bone) => (mask.get(bone) ?? 0) > 0).sort()
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0
  return Math.max(0, Math.min(1, value))
}
