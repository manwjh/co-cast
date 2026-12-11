import type { AvatarHead, AvatarMood, AvatarGesture, StudioShot } from '@/lib/studio-types'

export type PositionId = 'host' | 'human'
export type GazeTarget = 'audience' | 'human' | 'content' | 'camera'
export type GestureName = AvatarGesture
export type PerformanceActionName = 'walk_to' | 'return_home' | 'arc_walk' | 'walk_focus' | 'face' | 'gaze' | 'gesture' | 'emotion' | 'semantic' | 'wait' | 'camera' | 'idle'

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
  duration?: number
  mood?: AvatarMood
  head?: AvatarHead
  arms?: number
  smile?: number
  brows?: number
  reason?: string
}

export interface BodyPosition { x: number; y: number; z: number }

export interface Obstacle { x: number; z: number; r: number }

// 房间几何：与 studio-scene.ts 的 wallPlacement / 后端 app/turn/capabilities.py 保持一致。
// 直径已缩小到原 2/3（ROOM_RADIUS 18 → 12）：水平坐标与水平尺寸均 ×2/3，垂直（y）保持不变。
export const ROOM_RADIUS = 12

// ===== 一体化大屏：正面一整块弧面，固定三个独立显示分区。
// 左 4:3（人物视频）· 中 16:9（主画面）· 右 4:3（应用窗口）。
// 分区尺寸与位置固定，不再有布局切换；每个分区有内容就显示内容，否则显示 PerfXLab Logo。
// 分区按「沿墙弧长」定位（相对大屏中心，米），弯曲后三个分区落在同一块圆柱面上。
export type ScreenZoneId = 'left' | 'center' | 'right'

// 屏中心高度：屏幕纵向居中的世界 Y 值。放大后保持中心不变（王哥确认），
// 底部 = SCREEN_CENTER_Y - SCREEN_ZONE_HEIGHT/2，顶部 = SCREEN_CENTER_Y + SCREEN_ZONE_HEIGHT/2。
export const SCREEN_CENTER_Y = 3.35
// 大屏整体缩放系数：改这一处即可等比例放大整块一体屏。
// 各区宽度、跨度、弧角、分区中心、真人交流位全部由 SCREEN_ZONE_HEIGHT 推导，机位见 studio-scene.ts。
// 注意：后端 app/turn/capabilities.py 的 SCREEN_SCALE 需同步修改。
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

// 站位：每个站位都落在「配对机位」的画内，并且不挡主体。
//   host    主持位，wide / ai 机位
//   human   真人交流位，站在左区（人物视频）左侧外沿，不遮挡分区画面
// 真人交流位随大屏一起走：左区左沿沿墙弧长再往左 0.9 m、离墙 1.3 m。
// 角度按墙半径归一化，站位落在「离墙 1.3 m」的同心圆上。
const HUMAN_STAND_GAP_ARC = 0.9
const HUMAN_STAND_WALL_INSET = 1.3
const humanStandArc = -SCREEN_WALL_SPAN / 2 - HUMAN_STAND_GAP_ARC
const humanStandAngle = humanStandArc / SCREEN_WALL_RADIUS
const humanStandRadius = SCREEN_WALL_RADIUS - HUMAN_STAND_WALL_INSET

export const POSITIONS: Record<PositionId, BodyPosition> = {
  host: { x: 0.03, y: -0.23, z: -3.33 },
  human: {
    x: Math.sin(humanStandAngle) * humanStandRadius,
    y: -0.23,
    z: -Math.cos(humanStandAngle) * humanStandRadius,
  },
}

// 站位 → 到位后该用的机位。动作导演按这张表配对，
// 避免「人已经走出画面，却还在对着画外的东西做指向手势」。
export const STATION_SHOTS: Record<PositionId, StudioShot[]> = {
  host: ['wide', 'ai'],
  human: ['wide'],
}

export const PERFORMANCE_LIMITS = {
  walkSpeed: 1.25,
  maxActions: 32,
  maxWait: 10,
}

// ===== 沿墙走道（新的位置模型）=====
// 半径 10 m：离大屏墙面 1.65 m、离挂画 1.9 m。s = 0 在正后方大屏中心，
// +s = 画面右侧/东侧，单位米；开口（+z 前方）两侧各留 0.2 m 余量。
export const ARC_LANE_RADIUS = 10.0
const WALL_OPENING_ARC = (60 * Math.PI) / 180
export const ARC_S_LIMIT = ARC_LANE_RADIUS * (Math.PI - WALL_OPENING_ARC / 2) - 0.2
// 非墙面物件兜底的内缩量；墙面物件直接取同方位角的走道点。
export const FOCUS_STANDOFF = 1.9
export const CUE_LIMITS = { maxSteps: 8, maxMove: 10, maxWait: 10 }

/** 中心/主持位：准备阶段站立、开场收场。 */
export const CENTER: BodyPosition = { ...POSITIONS.host }

/** 沿墙弧长（米）→ 走道世界坐标。 */
export function arcPoint(s: number, y = POSITIONS.host.y): BodyPosition {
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
  if (radius >= ARC_LANE_RADIUS) return arcPoint(arcS(anchor), POSITIONS.host.y)
  const inward = radius < 1e-6 ? { x: 0, z: 1 } : { x: -anchor.x / radius, z: -anchor.z / radius }
  return {
    x: anchor.x + inward.x * FOCUS_STANDOFF,
    y: POSITIONS.host.y,
    z: anchor.z + inward.z * FOCUS_STANDOFF,
  }
}

// 走位避障：桌子已移除，地面无障碍物。
export const OBSTACLES: Obstacle[] = []

export const TARGETS: Record<string, BodyPosition> = {
  audience: { x: 0, y: 1.65, z: 5.33 },
  camera: { x: 0, y: 1.65, z: 5.33 },
  human: SCREEN_ZONE_CENTER.left,
  content: SCREEN_ZONE_CENTER.center,
}

export const DEMO_SEQUENCE: PerformanceAction[] = [
  { action: 'walk_to', target: 'host' },
  { action: 'camera', target: 'wide' },
  { action: 'face', target: 'audience' },
  { action: 'gesture', name: 'wave', duration: 2.4 },
  { action: 'gaze', target: 'human', duration: 1.4 },
  { action: 'emotion', mood: 'warm', head: 'nod', arms: 0.35, smile: 0.45, brows: 0.1 },
  { action: 'wait', duration: 1.2 },
  { action: 'walk_to', target: 'human' },
  { action: 'camera', target: 'wide' },
  { action: 'face', target: 'human' },
  { action: 'gesture', name: 'open', duration: 2.2 },
  { action: 'walk_to', target: 'host' },
  { action: 'camera', target: 'wide' },
  { action: 'face', target: 'audience' },
  { action: 'gesture', name: 'wave', duration: 2.2 },
  { action: 'idle' },
]
