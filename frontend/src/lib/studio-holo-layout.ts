// 内层全息世界的共用几何工具：纯计算，不碰 three（单测编译后直接跑）。
// 城市与沙漠都从这里取「禁建胶囊区」「点到线段距离」和噪声。

/** 禁建胶囊区：线段 a→b 外扩 radius；a === b 时就是圆。 */
export interface HoloCapsule {
  ax: number
  az: number
  bx: number
  bz: number
  radius: number
}

export function clamp01(value: number): number {
  return value < 0 ? 0 : value > 1 ? 1 : value
}

/** 平滑阶跃：x 从 edge0 到 edge1 时由 0 过渡到 1。 */
export function smoothstep(edge0: number, edge1: number, x: number): number {
  const t = clamp01((x - edge0) / (edge1 - edge0))
  return t * t * (3 - 2 * t)
}

/** 点 (px, pz) 到线段 a→b 的距离。 */
export function segmentDistance(
  px: number, pz: number,
  ax: number, az: number,
  bx: number, bz: number,
): number {
  const dx = bx - ax
  const dz = bz - az
  const lengthSq = dx * dx + dz * dz
  const t = lengthSq > 0 ? clamp01(((px - ax) * dx + (pz - az) * dz) / lengthSq) : 0
  return Math.hypot(px - (ax + dx * t), pz - (az + dz * t))
}

/** 可复现的伪随机数（mulberry32）：同一个种子永远是同一串数。 */
export function mulberry32(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

function hash2(ix: number, iz: number, seed: number): number {
  let h = Math.imul(ix | 0, 374761393) ^ Math.imul(iz | 0, 668265263) ^ Math.imul(seed | 0, 1442695041)
  h = Math.imul(h ^ (h >>> 13), 1274126177)
  h ^= h >>> 16
  return (h >>> 0) / 4294967296
}

/** 平滑值噪声：整数格点上取随机值，格内做平滑插值；返回 0..1。 */
export function noise2(x: number, z: number, seed: number): number {
  const ix = Math.floor(x)
  const iz = Math.floor(z)
  const fx = x - ix
  const fz = z - iz
  const sx = fx * fx * (3 - 2 * fx)
  const sz = fz * fz * (3 - 2 * fz)
  const a = hash2(ix, iz, seed)
  const b = hash2(ix + 1, iz, seed)
  const c = hash2(ix, iz + 1, seed)
  const d = hash2(ix + 1, iz + 1, seed)
  return a + (b - a) * sx + (c - a) * sz + (a - b - c + d) * sx * sz
}
