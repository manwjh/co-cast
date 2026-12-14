// 内层全息世界的 GLB 清单与摆放计算：纯数据 + 纯计算，不碰 three（单测编译后直接跑）。
//
// 模型有两个来源：
//   1. 仓库固定目录：文件放进 public/models/holo/，在 HOLO_GLB_ENTRIES 里加一行；
//   2. 后端自动导出：.blend 放进仓库根的 holo-src/，后端导出成 GLB 并给出清单
//      （app/holo_export.py），页面拉回来用 setRemoteGlbEntries 登记。
// 两者都进设置面板的「内层世界」。加载与全息材质在 studio-holo-world 里。

import { segmentDistance, type HoloCapsule } from './studio-holo-layout'

/** 清单里的一项：一个放进圆圈的 GLB 模型。 */
export interface HoloGlbEntry {
  /** 世界 id：带 glb: 前缀，和程序化世界（city / desert）区分开。 */
  id: string
  name: string
  hint: string
  /** 模型地址（站点根相对，例如 /models/holo/xxx.glb）。 */
  url: string
  /** 适配后的最大高度（米）；不写用默认值。 */
  maxHeight?: number
  /** 轮廓色（十六进制）；不写用默认全息青。 */
  edge?: string
  /** 要播放的动画片段名；不写就播第一段。 */
  clips?: readonly string[]
  /** 摆在哪：居中填满圆圈（默认），或摆到镜头走廊左 / 右侧的空地上。 */
  place?: GlbPlace
  /** 贴合之后的整体倍率：0.3 缩到三分之一，2 放大一倍。 */
  scale?: number
  /** 显式摆放位置（世界坐标，米）；不写用 place 的默认落点。 */
  x?: number
  z?: number
  /** 离地高度（米）。 */
  lift?: number
  /** 绕竖轴旋转（度）。 */
  yaw?: number
}

/** 仓库里的 GLB 模型清单；清单为空时「内层世界」只有程序化世界。 */
export const HOLO_GLB_ENTRIES = [
  {
    id: 'glb:demo-right',
    name: '演示模型 · 右侧',
    hint: '自转的环与晶体，摆在走廊右侧空地',
    url: '/models/holo/demo.glb',
    place: 'right',
    edge: '#ffd9a0',
  },
  {
    id: 'glb:demo-left',
    name: '演示模型 · 左侧',
    hint: '同一个模型，摆在走廊左侧空地',
    url: '/models/holo/demo.glb',
    place: 'left',
    edge: '#ffd9a0',
  },
] as const satisfies readonly HoloGlbEntry[]

// 清单里出现过的世界 id。仓库清单为空时只剩后端自动导出的 glb: 前缀 id。
export type HoloGlbId = (typeof HOLO_GLB_ENTRIES)[number]['id'] | `glb:${string}`

// 后端自动导出的清单项（运行时登记）。
let remoteEntries: HoloGlbEntry[] = []

/**
 * 校验后端给的一条清单项；不合规返回 null。
 * 宁可少一个选项，也不去加载来路不明的地址：id 必须是 glb: 前缀、地址必须在 /models/ 下且是 .glb。
 */
export function sanitizeGlbEntry(raw: unknown): HoloGlbEntry | null {
  if (!raw || typeof raw !== 'object') return null
  const item = raw as Record<string, unknown>
  const id = typeof item.id === 'string' ? item.id : ''
  const url = typeof item.url === 'string' ? item.url : ''
  const name = typeof item.name === 'string' ? item.name.trim() : ''
  const hint = typeof item.hint === 'string' ? item.hint.trim() : ''
  // glb:custom 是调试钩子占用的 id，不能被清单项顶掉。
  if (!id.startsWith('glb:') || id === 'glb:custom' || !name || !hint) return null
  if (!url.startsWith('/models/') || !url.endsWith('.glb') || url.includes('..')) return null
  const entry: HoloGlbEntry = { id, name, hint, url }
  if (item.place !== undefined) {
    if (item.place !== 'center' && item.place !== 'left' && item.place !== 'right') return null
    entry.place = item.place
  }
  if (item.edge !== undefined) {
    if (typeof item.edge !== 'string' || !/^#[0-9a-fA-F]{6}$/.test(item.edge)) return null
    entry.edge = item.edge
  }
  if (item.maxHeight !== undefined) {
    if (typeof item.maxHeight !== 'number' || !Number.isFinite(item.maxHeight) || item.maxHeight <= 0) return null
    entry.maxHeight = item.maxHeight
  }
  if (item.clips !== undefined) {
    if (!Array.isArray(item.clips) || !item.clips.every((clip) => typeof clip === 'string' && clip.length > 0)) return null
    entry.clips = item.clips as string[]
  }
  return entry
}

/** 登记后端自动导出的清单项：坏条目丢掉，重名（与仓库清单或彼此）丢掉。返回真正登记上的。 */
export function setRemoteGlbEntries(raw: unknown): HoloGlbEntry[] {
  const list = Array.isArray(raw) ? raw : []
  const seen = new Set<string>(HOLO_GLB_ENTRIES.map((entry) => entry.id))
  const next: HoloGlbEntry[] = []
  for (const item of list) {
    const entry = sanitizeGlbEntry(item)
    if (!entry || seen.has(entry.id)) continue
    seen.add(entry.id)
    next.push(entry)
  }
  remoteEntries = next
  return next
}

/** 后端自动导出的清单项（只读）。 */
export function remoteGlbEntries(): readonly HoloGlbEntry[] {
  return remoteEntries
}

/** 全部清单项：仓库清单在前，后端自动导出的接在后面。 */
export function holoGlbEntries(): readonly HoloGlbEntry[] {
  // 清单为空时元素类型是 never；这里按清单项的接口取，条目加进来也不用改。
  const entries: readonly HoloGlbEntry[] = HOLO_GLB_ENTRIES
  return [...entries, ...remoteEntries]
}

/** 按 id 取清单项；不是 GLB 世界就返回 null。 */
export function holoGlbEntry(id: string): HoloGlbEntry | null {
  const entries: readonly HoloGlbEntry[] = HOLO_GLB_ENTRIES
  return entries.find((entry) => entry.id === id)
    ?? remoteEntries.find((entry) => entry.id === id)
    ?? null
}

/** 适配后的最大高度（米）：影像别顶到天花板，也别把大屏挡得太满。 */
export const DEFAULT_GLB_MAX_HEIGHT = 4.2

/** 占地按圆圈半径的这个比例收：再往外就是边缘渐隐带。 */
export const GLB_FIT_RATIO = 0.8

/**
 * 侧边空地的占地半径上限（米）：模型收小一点、贴着走廊一侧站，全景机位里才整只入画。
 * 按全景机位（垂直视场 42°、16:9）核算：占地圆最外沿落在画面横向约 96% 处、脚下约 95% 处，
 * 再大就贴到画面边缘了。改这个值要重新对一遍取位与入画范围。
 */
export const GLB_SIDE_MAX_RADIUS = 1.4

export interface GlbBox {
  min: { x: number; y: number; z: number }
  max: { x: number; y: number; z: number }
}

export interface GlbFit {
  /** 等比缩放系数。 */
  scale: number
  /** 缩放之后再平移的量（世界坐标）：占地中心对到位置中心，底面贴演播室地面。 */
  offset: { x: number; y: number; z: number }
  /** 适配后的高度（米）：显形动画扫到这么高。 */
  height: number
}

/** 模型摆在哪：居中填满圆圈（默认），或摆到镜头走廊左 / 右侧的空地上。 */
export type GlbPlace = 'center' | 'left' | 'right'

export interface GlbSpot {
  /** 占地中心（世界 x / z）。 */
  x: number
  z: number
  /** 占地半对角线不能超过它（米）。 */
  radius: number
}

/**
 * 模型该摆在哪。居中就是圆心，占地收到圆圈半径的 GLB_FIT_RATIO（再往外是边缘渐隐带）；
 * 摆到一侧则是在「渐隐带之内、站位与走廊淡出带之外」的空地里取位：先看这一侧最多能放下多大的圆，
 * 再把占地收小到 GLB_SIDE_MAX_RADIUS，然后贴着淡出带取离圆心最近的位置——模型又小又靠画面中间，
 * 全景机位里才不会被画面边缘裁掉。
 * zones 是留空胶囊区，falloff 是它们的淡出过渡宽度；这一侧没有空地时 radius 不大于 0。
 */
export function glbSpot(
  spec: { center: { x: number; z: number }; radius: number },
  zones: readonly HoloCapsule[],
  falloff: number,
  place: GlbPlace,
): GlbSpot {
  const limit = spec.radius * GLB_FIT_RATIO
  if (place === 'center') return { x: spec.center.x, z: spec.center.z, radius: limit }
  const sign = place === 'left' ? -1 : 1
  const room = (x: number, z: number) => {
    // 只看这一侧：越过中线就是另一侧的空地了。
    if ((x - spec.center.x) * sign < 0) return 0
    let free = limit - Math.hypot(x - spec.center.x, z - spec.center.z)
    for (const zone of zones) {
      free = Math.min(free, segmentDistance(x, z, zone.ax, zone.az, zone.bx, zone.bz) - zone.radius - falloff)
    }
    return free
  }
  // 先粗扫一遍找大致位置，再在它附近细扫：两遍步数固定，结果确定。
  const scan = (
    cx: number, cz: number, spanX: number, spanZ: number, steps: number,
    visit: (x: number, z: number, free: number) => void,
  ) => {
    for (let i = 0; i <= steps; i += 1) {
      for (let j = 0; j <= steps; j += 1) {
        const x = cx + ((i / steps) * 2 - 1) * spanX
        const z = cz + ((j / steps) * 2 - 1) * spanZ
        visit(x, z, room(x, z))
      }
    }
  }
  const midX = spec.center.x + (sign * limit) / 2
  // 第一遍：这一侧最多能放下多大的圆（没有空地时 radius 保持 0）。
  let largest: GlbSpot = { x: spec.center.x + sign * limit, z: spec.center.z, radius: 0 }
  const grow = (x: number, z: number, free: number) => {
    if (free > largest.radius) largest = { x, z, radius: free }
  }
  scan(midX, spec.center.z, limit / 2, limit, 48, grow)
  scan(largest.x, largest.z, limit / 24, limit / 24, 48, grow)
  if (largest.radius <= 0) return { x: largest.x, z: largest.z, radius: 0 }
  // 空地本来就比上限小：有多大用多大。
  if (largest.radius <= GLB_SIDE_MAX_RADIUS) return largest
  // 第二遍：占地收小之后重新取位——放得下这个圆的点里，取离圆心最近的。
  const radius = GLB_SIDE_MAX_RADIUS
  let nearest: GlbSpot = { x: largest.x, z: largest.z, radius }
  let nearestDistance = Math.hypot(largest.x - spec.center.x, largest.z - spec.center.z)
  const near = (x: number, z: number, free: number) => {
    if (free < radius) return
    const distance = Math.hypot(x - spec.center.x, z - spec.center.z)
    if (distance < nearestDistance) {
      nearestDistance = distance
      nearest = { x, z, radius }
    }
  }
  scan(midX, spec.center.z, limit / 2, limit, 48, near)
  scan(nearest.x, nearest.z, limit / 24, limit / 24, 48, near)
  return nearest
}

/**
 * 把模型的包围盒摆进给定的位置：等比缩放到「占地不出这个位置、高度不超上限」，
 * 再平移成占地中心对位置中心、底面贴地。模型原来多大、偏在哪都不影响结果。
 */
export function fitGlb(
  box: GlbBox,
  target: GlbSpot & { floorY: number },
  maxHeight: number = DEFAULT_GLB_MAX_HEIGHT,
): GlbFit {
  const sizeX = box.max.x - box.min.x
  const sizeY = box.max.y - box.min.y
  const sizeZ = box.max.z - box.min.z
  // 包围盒四角都要落在圆里，所以按半对角线算，而不是按半宽。
  const halfDiagonal = Math.hypot(sizeX, sizeZ) / 2
  const radiusFit = halfDiagonal > 1e-6 ? target.radius / halfDiagonal : Number.POSITIVE_INFINITY
  const heightFit = sizeY > 1e-6 ? maxHeight / sizeY : Number.POSITIVE_INFINITY
  let scale = Math.min(radiusFit, heightFit)
  // 退化模型（没有尺寸）不缩放，至少别算出 NaN / 0。
  if (!Number.isFinite(scale) || scale <= 0) scale = 1
  const centerX = (box.min.x + box.max.x) / 2
  const centerZ = (box.min.z + box.max.z) / 2
  return {
    scale,
    offset: {
      x: target.x - centerX * scale,
      y: target.floorY - box.min.y * scale,
      z: target.z - centerZ * scale,
    },
    height: sizeY * scale,
  }
}

/** 色差小于这个值就当黑白灰：看不出材质，回落到全息底色。 */
export const GLB_TINT_MIN_SPREAD = 0.12
/** 底色里模型自带颜色占多少（其余是全息底色）。 */
export const GLB_TINT_MIX = 0.75

/** 线性空间 → 显示空间（sRGB）：全息着色器按显示空间直接写颜色。 */
function toDisplay(c: number): number {
  return c <= 0.0031308 ? c * 12.92 : 1.055 * Math.pow(c, 1 / 2.4) - 0.055
}

export interface GlbTint {
  x: number
  y: number
  z: number
}

/**
 * 模型自带颜色当底色：换算到显示空间后和全息底色混一下。
 * 黑白灰的材质看不出颜色，回落到全息底色；没有颜色信息（STL 转出来的模型）同样回落。
 */
export function glbTint(
  linear: { r: number; g: number; b: number } | null | undefined,
  fallback: GlbTint,
): GlbTint {
  if (!linear) return fallback
  const r = toDisplay(linear.r)
  const g = toDisplay(linear.g)
  const b = toDisplay(linear.b)
  const spread = Math.max(r, g, b) - Math.min(r, g, b)
  if (spread < GLB_TINT_MIN_SPREAD) return fallback
  return {
    x: fallback.x + (r - fallback.x) * GLB_TINT_MIX,
    y: fallback.y + (g - fallback.y) * GLB_TINT_MIX,
    z: fallback.z + (b - fallback.z) * GLB_TINT_MIX,
  }
}

/**
 * 选出要播放的动画片段：清单点名优先；没点名、或者点的名字模型里没有，就播第一段。
 * 一次播好几段动作（待机 + 走路叠在一起）姿态会花，所以默认只播一段。
 */
export function pickGlbClips(names: readonly string[], wanted?: readonly string[]): string[] {
  if (!names.length) return []
  if (!wanted || !wanted.length) return [names[0]]
  const picked = wanted.filter((name) => names.includes(name))
  return picked.length ? picked : [names[0]]
}
