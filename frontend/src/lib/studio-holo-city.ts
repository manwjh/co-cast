// 内层全息世界的城市布局：纯计算，不碰 three（单测编译后直接跑）。
//
// 坐标约定（与 studio-scene 一致）：-z = 大屏后方，+z = 开口/观众侧，+x = 东。
// 城市是叠在圆圈内部的一层全息影像：只在给定半径内铺楼；数字人站位周围和
// 镜头走廊留空（影像不参与碰撞，但也不该盖住人）；大屏正前方限高，避免遮住主画面。

import { clamp01, mulberry32, segmentDistance, type HoloCapsule } from './studio-holo-layout'

export interface CityLot {
  /** 楼体中心（世界 x / z）。 */
  x: number
  z: number
  /** 占地：x 向宽、z 向深（米）。 */
  w: number
  d: number
  /** 楼高（米）。 */
  h: number
  /** 0..1 的随机数：窗格点亮与闪烁用。 */
  seed: number
}

export interface CityParams {
  /** 城市外半径（米）：整块街区必须落在圆内。 */
  radius: number
  /** 街区间距（米）：一个街区 + 一条街道。 */
  pitch: number
  /** 街道宽（米）。 */
  street: number
  minHeight: number
  maxHeight: number
  /** 限高区：以正后方（-z）为轴、半角 halfAngle 的扇形，楼高不超过 maxHeight。 */
  lowRise: { halfAngle: number; maxHeight: number }
  /** 楼高偏置的「市中心」：离得越近越高，reach 之外没有加成。 */
  downtown: Array<{ x: number; z: number; reach: number }>
  /** 禁建区。 */
  clear: HoloCapsule[]
  seed: number
}

export const DEFAULT_CITY_PARAMS: CityParams = {
  radius: 11.4,
  pitch: 1.5,
  street: 0.34,
  minHeight: 0.4,
  maxHeight: 3.4,
  // 主大屏沿墙弧长约 ±8.7 m（墙半径 11.65）→ 半角约 0.75 rad，再留一点余量。
  lowRise: { halfAngle: 0.8, maxHeight: 0.9 },
  // 两处高楼群放在大屏两侧的斜后方：大屏正前方限高，侧后方才有天际线。
  downtown: [
    { x: -7.2, z: -4.6, reach: 6.5 },
    { x: 7.6, z: -3.2, reach: 6.5 },
  ],
  clear: [],
  seed: 20261214,
}

/**
 * 生成楼体清单：街区网格 → 每块街区随机切成 1 / 2 / 4 栋 → 逐栋定高。
 * 同一个 seed 永远得到同一座城市。
 */
export function cityLayout(params: CityParams): CityLot[] {
  const { radius, pitch, street, minHeight, maxHeight, lowRise, downtown, clear } = params
  const block = pitch - street
  if (!(block > 0.2) || !(radius > 0)) return []
  const rng = mulberry32(params.seed)
  const lots: CityLot[] = []
  const reach = Math.ceil(radius / pitch)
  // 同一街区里相邻楼体之间的缝。
  const gap = 0.05
  for (let i = -reach; i <= reach; i += 1) {
    for (let j = -reach; j <= reach; j += 1) {
      const cx = i * pitch
      const cz = j * pitch
      // 整块街区（含对角）落在圆内才建，否则楼会戳出圆圈。
      if (Math.hypot(cx, cz) + block * Math.SQRT1_2 > radius) continue
      const pick = rng()
      const nx = pick < 0.28 ? 1 : pick < 0.62 ? 2 : pick < 0.86 ? 1 : 2
      const nz = pick < 0.28 ? 1 : pick < 0.62 ? 1 : pick < 0.86 ? 2 : 2
      for (let a = 0; a < nx; a += 1) {
        for (let b = 0; b < nz; b += 1) {
          const w = block / nx - gap
          const d = block / nz - gap
          const x = cx - block / 2 + (a + 0.5) * (block / nx)
          const z = cz - block / 2 + (b + 0.5) * (block / nz)
          // 禁建区：按「楼体中心到胶囊轴线的距离 < 半径 + 半对角」判断，略保守，
          // 保证整栋楼都在禁建区外。
          const half = Math.hypot(w, d) / 2
          if (clear.some((zone) => segmentDistance(x, z, zone.ax, zone.az, zone.bx, zone.bz) < zone.radius + half)) continue
          // 楼高：随机 × 市中心偏置（离市中心越近越高）。
          let bias = 0
          for (const center of downtown) {
            bias = Math.max(bias, 1 - clamp01(Math.hypot(x - center.x, z - center.z) / center.reach))
          }
          let h = minHeight + (maxHeight - minHeight) * Math.pow(rng(), 1.7) * (0.3 + 0.7 * bias)
          if (z < 0 && Math.abs(Math.atan2(x, -z)) < lowRise.halfAngle) h = Math.min(h, lowRise.maxHeight)
          lots.push({ x, z, w, d, h: Math.max(minHeight, Math.round(h * 20) / 20), seed: rng() })
        }
      }
    }
  }
  return lots
}
