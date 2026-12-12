import type { AvatarHead, AvatarMood, AvatarGesture } from '@/lib/studio-types'

export type GestureName = AvatarGesture
export type PerformanceActionName = 'walk_center' | 'arc_walk' | 'walk_focus' | 'face' | 'gesture' | 'emotion' | 'semantic' | 'wait' | 'camera'

export interface PerformanceAction {
  action: PerformanceActionName
  target?: string
  name?: GestureName
  /** 语义动作名（action === 'semantic' 时必填）：stand / walk / turn / bow / salute。 */
  semantic?: string
  /** arc_walk：绝对弧长（米）或相对当前点的增量。 */
  mode?: 'absolute' | 'along'
  s?: number
  delta?: number
  /** walk_focus：物件 id；到点后自动面向锚点。 */
  focus?: string
  /** 走路速度（m/s），不填用 PERFORMANCE_LIMITS.walkSpeed。 */
  speed?: number
  duration?: number
  mood?: AvatarMood
  head?: AvatarHead
  arms?: number
  smile?: number
  brows?: number
  reason?: string
}

export interface BodyPosition { x: number; y: number; z: number }

// 房间几何：与 studio-scene.ts 的 wallPlacement / 后端 app/turn/capabilities.py 保持一致。
// 水平坐标与水平尺寸共用这一口径，垂直（y）独立。
export const ROOM_RADIUS = 12

// ===== 一体化大屏：正面一整块弧面，固定三个独立显示分区。
// 左 4:3（人物视频）· 中 16:9（主画面）· 右 4:3（应用窗口）。
// 分区尺寸与位置固定；每个分区有内容就显示内容，否则显示 PerfXLab Logo。
// 分区按「沿墙弧长」定位（相对大屏中心，米），弯曲后三个分区落在同一块圆柱面上。
export type ScreenZoneId = 'left' | 'center' | 'right'

// 屏中心高度：由「大屏底边离地 0.8m」推导 —— 地面(-0.28) + 0.8 + 屏高 3.88/2 ≈ 2.46。
// 若改 SCREEN_SCALE（屏高），这个值必须重新推导，不能沿用。
// 后端与 DSH 读的是 shared/capabilities.json 的 screenCenterY；两处由
// tests/test_geometry_contract.py 强制对齐，改一边忘了另一边会直接测试失败。
export const SCREEN_CENTER_Y = 2.46
// 大屏整体缩放系数：改这一处即可等比例放大整块一体屏。
// 各区宽度、跨度、弧角、分区中心、真人交流位全部由 SCREEN_ZONE_HEIGHT 推导，机位见 studio-scene.ts。
// 注意：shared/capabilities.json 的 screenScale 是后端读的那一份，需同步（test_geometry_contract 会拦）。
export const SCREEN_SCALE = 1.38
// 分区基准高度（SCREEN_SCALE=1.0 时的设计值，米）。
const SCREEN_ZONE_BASE_HEIGHT = 2.81
export const SCREEN_ZONE_HEIGHT = SCREEN_ZONE_BASE_HEIGHT * SCREEN_SCALE
// 分区之间的深色拼接缝宽（沿墙弧长，米）。
export const SCREEN_ZONE_GAP = 0.1
// 大屏圆柱面相对房间内壁的内缩量（米）。
const SCREEN_WALL_INSET = 0.35
export const SCREEN_WALL_RADIUS = ROOM_RADIUS - SCREEN_WALL_INSET
export const SCREEN_ZONE_ASPECT: Record<ScreenZoneId, number> = { left: 4 / 3, center: 16 / 9, right: 4 / 3 }
export const SCREEN_ZONE_WIDTH: Record<ScreenZoneId, number> = {
  left: SCREEN_ZONE_HEIGHT * SCREEN_ZONE_ASPECT.left,
  center: SCREEN_ZONE_HEIGHT * SCREEN_ZONE_ASPECT.center,
  right: SCREEN_ZONE_HEIGHT * SCREEN_ZONE_ASPECT.right,
}
export const SCREEN_WALL_SPAN =
  SCREEN_ZONE_WIDTH.left + SCREEN_ZONE_WIDTH.center + SCREEN_ZONE_WIDTH.right + SCREEN_ZONE_GAP * 2

export interface ScreenZoneArc { start: number; end: number; center: number }

export const SCREEN_ZONE_ARC: Record<ScreenZoneId, ScreenZoneArc> = (() => {
  const leftStart = -SCREEN_WALL_SPAN / 2
  const centerStart = leftStart + SCREEN_ZONE_WIDTH.left + SCREEN_ZONE_GAP
  const rightStart = centerStart + SCREEN_ZONE_WIDTH.center + SCREEN_ZONE_GAP
  const span = (start: number, width: number): ScreenZoneArc => ({ start, end: start + width, center: start + width / 2 })
  return {
    left: span(leftStart, SCREEN_ZONE_WIDTH.left),
    center: span(centerStart, SCREEN_ZONE_WIDTH.center),
    right: span(rightStart, SCREEN_ZONE_WIDTH.right),
  }
})()

/** 沿墙弧长（相对大屏中心）→ 大屏圆柱面上的世界坐标。 */
export function screenPoint(arc: number, y = SCREEN_CENTER_Y): BodyPosition {
  const angle = arc / SCREEN_WALL_RADIUS
  return { x: Math.sin(angle) * SCREEN_WALL_RADIUS, y, z: -Math.cos(angle) * SCREEN_WALL_RADIUS }
}

/** 三个分区中心的世界坐标（机位与视线目标都取这里）。 */
export const SCREEN_ZONE_CENTER: Record<ScreenZoneId, BodyPosition> = {
  left: screenPoint(SCREEN_ZONE_ARC.left.center),
  center: screenPoint(SCREEN_ZONE_ARC.center.center),
  right: screenPoint(SCREEN_ZONE_ARC.right.center),
}

// 中心/主持位：准备阶段站立、开场收场，也是走位的默认回位点。
export const CENTER: BodyPosition = { x: 0.03, y: -0.23, z: -3.33 }

export const PERFORMANCE_LIMITS = {
  walkSpeed: 1.25,
  maxActions: 32,
  maxWait: 10,
}

// ===== 沿墙走道 =====
// 半径 10 m：离大屏墙面 1.65 m、离挂画 1.9 m。s = 0 在正后方大屏中心，
// +s = 画面右侧/东侧，单位米；开口（+z 前方）两侧各留 0.2 m 余量。
export const ARC_LANE_RADIUS = 10.0
const WALL_OPENING_ARC = (60 * Math.PI) / 180
export const ARC_S_LIMIT = ARC_LANE_RADIUS * (Math.PI - WALL_OPENING_ARC / 2) - 0.2
// 非墙面物件兜底的内缩量；墙面物件直接取同方位角的走道点。
export const FOCUS_STANDOFF = 1.9
export const CUE_LIMITS = { maxSteps: 8, maxMove: 10, maxWait: 10 }

/** 沿墙弧长（米）→ 走道世界坐标。 */
export function arcPoint(s: number, y = CENTER.y): BodyPosition {
  const angle = s / ARC_LANE_RADIUS
  return { x: Math.sin(angle) * ARC_LANE_RADIUS, y, z: -Math.cos(angle) * ARC_LANE_RADIUS }
}

/** 世界坐标 → 走道弧长（米）；只取方位角，半径归一化到走道。 */
export function arcS(point: { x: number; z: number }): number {
  return ARC_LANE_RADIUS * Math.atan2(point.x, -point.z)
}

export function clampArcS(s: number): number {
  return Math.max(-ARC_S_LIMIT, Math.min(ARC_S_LIMIT, s))
}

/** 点物件时站到哪：墙面物件 = 同方位角的走道点；其他物件沿半径向内退 1.9 m。 */
export function focusApproach(anchor: BodyPosition): BodyPosition {
  const radius = Math.hypot(anchor.x, anchor.z)
  if (radius >= ARC_LANE_RADIUS) return arcPoint(arcS(anchor), CENTER.y)
  const inward = radius < 1e-6 ? { x: 0, z: 1 } : { x: -anchor.x / radius, z: -anchor.z / radius }
  return {
    x: anchor.x + inward.x * FOCUS_STANDOFF,
    y: CENTER.y,
    z: anchor.z + inward.z * FOCUS_STANDOFF,
  }
}

// 走位只有直线段和走道圆弧，不建导航网格。

export const TARGETS: Record<string, BodyPosition> = {
  audience: { x: 0, y: 1.65, z: 5.33 },
  camera: { x: 0, y: 1.65, z: 5.33 },
  human: SCREEN_ZONE_CENTER.left,
  content: SCREEN_ZONE_CENTER.center,
}

