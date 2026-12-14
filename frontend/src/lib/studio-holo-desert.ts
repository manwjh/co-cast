import { noise2, segmentDistance, smoothstep, type HoloCapsule } from './studio-holo-layout'

// 内层全息世界的沙漠地形：纯计算，不碰 three（单测编译后直接跑）。
//
// 坐标约定（与 studio-scene 一致）：-z = 大屏后方，+z = 开口/观众侧，+x = 东。
// 地形是一张高度场：沙丘（非对称剖面：迎风面缓、背风面陡）+ 几座平顶山。
// 数字人站位周围与镜头走廊压平，大屏正前方限高，圆圈外为 0。

export interface DesertMesa {
  x: number
  z: number
  /** 山脚半径（米）；轮廓带噪声，不是一个正圆。 */
  radius: number
  /** 山顶高度（米）。 */
  height: number
}

export interface DesertParams {
  /** 地形外半径（米）：圆圈外为 0。 */
  radius: number
  /** 沙丘最高点（米）。 */
  maxHeight: number
  /** 风向（弧度）：沙脊垂直于风向。 */
  windAngle: number
  /** 沙丘间距（米）。 */
  wavelength: number
  mesas: DesertMesa[]
  /** 限高区：以正后方（-z）为轴、半角 halfAngle 的扇形，高度不超过 maxHeight。 */
  lowRise: { halfAngle: number; maxHeight: number }
  /** 压平区（站位、镜头走廊）。 */
  clear: HoloCapsule[]
  seed: number
}

export const DEFAULT_DESERT_PARAMS: DesertParams = {
  radius: 11.4,
  maxHeight: 1.9,
  windAngle: 0.35,
  wavelength: 3.2,
  // 平顶山放在大屏两侧（限高扇形之外）与左前方，给天际线一点硬朗的轮廓。
  mesas: [
    { x: -9.0, z: -3.6, radius: 1.5, height: 2.8 },
    { x: 8.6, z: -4.2, radius: 1.25, height: 2.3 },
    { x: -7.0, z: 5.5, radius: 1.0, height: 1.5 },
  ],
  // 主大屏沿墙弧长约 ±8.7 m（墙半径 11.65）→ 半角约 0.75 rad，再留一点余量。
  lowRise: { halfAngle: 0.8, maxHeight: 0.8 },
  clear: [],
  seed: 20261214,
}

export interface DuneSample {
  /** 地形高度（米）。 */
  h: number
  /** 离沙脊 / 山体边缘多近（0..1）：着色器用它提亮轮廓。 */
  crest: number
}

// 压平区边界到完全恢复高度之间的过渡宽度（米）。
const ZONE_FALLOFF = 2.2
// 沙脊落在一个周期里的位置：前面是缓升的迎风面，后面是陡降的背风面。
const WINDWARD = 0.68

/** (x, z) 处的地形高度与脊线接近度。 */
export function duneSample(x: number, z: number, params: DesertParams): DuneSample {
  const { radius, maxHeight, windAngle, wavelength, mesas, lowRise, clear, seed } = params
  const radial = Math.hypot(x, z)
  if (radial >= radius) return { h: 0, crest: 0 }

  const cos = Math.cos(windAngle)
  const sin = Math.sin(windAngle)
  const along = x * cos + z * sin
  const across = -x * sin + z * cos
  // 脊线弯曲：沿垂直风向的低频噪声扰动相位，沙脊就不会是一条直线。
  const offset = (seed % 997) * 1.37
  const warp = (noise2(across * 0.13 + offset, along * 0.08, seed) - 0.5) * 1.8 * wavelength
  const phase = (along + warp) / wavelength
  const f = phase - Math.floor(phase)
  // 非对称剖面：迎风面缓升到沙脊，背风面（滑落面）陡降；脊线和坡脚都是折线。
  const profile = f < WINDWARD
    ? Math.pow(f / WINDWARD, 1.3)
    : 1 - (f - WINDWARD) / (1 - WINDWARD)
  // 沙丘高矮不一。
  const amp = 0.4 + 0.6 * noise2(x * 0.11 + offset, z * 0.11, seed + 7)
  let h = maxHeight * amp * profile
  let crest = profile

  for (const mesa of mesas) {
    const d = Math.hypot(x - mesa.x, z - mesa.z)
    const edge = mesa.radius * (0.86 + 0.28 * noise2(x * 0.9, z * 0.9, seed + 31))
    const m = 1 - smoothstep(edge - 0.3, edge, d)
    if (m <= 0) continue
    h += (Math.max(h, mesa.height) - h) * m
    // 山体边缘（峭壁带）也算轮廓。
    crest = Math.max(crest * (1 - m), 1 - Math.abs(m * 2 - 1))
  }

  // 大屏正前方限高：从扇形半角起，0.2 rad 内过渡到全高。
  if (z < 0) {
    const top = Math.max(maxHeight, ...mesas.map((mesa) => mesa.height))
    const angle = Math.abs(Math.atan2(x, -z))
    const cap = lowRise.maxHeight + (top - lowRise.maxHeight) * smoothstep(lowRise.halfAngle, lowRise.halfAngle + 0.2, angle)
    if (h > cap) {
      crest *= cap / h
      h = cap
    }
  }

  // 压平区：站位与镜头走廊内为 0，向外 ZONE_FALLOFF 米内恢复。
  let mask = 1
  for (const zone of clear) {
    const d = segmentDistance(x, z, zone.ax, zone.az, zone.bx, zone.bz)
    mask = Math.min(mask, smoothstep(0, 1, (d - zone.radius) / ZONE_FALLOFF))
  }
  // 圆圈边缘压平（着色器还会再淡出一圈）。
  mask = Math.min(mask, 1 - smoothstep(radius * 0.9, radius, radial))
  return { h: h * mask, crest: crest * mask }
}
