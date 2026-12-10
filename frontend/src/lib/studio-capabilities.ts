import type { AvatarHead, AvatarMood, AvatarGesture, StudioShot } from '@/lib/studio-types'

export type PositionId = 'host' | 'human'
export type GazeTarget = 'audience' | 'human' | 'content' | 'camera'
export type GestureName = AvatarGesture
export type PerformanceActionName = 'walk_to' | 'return_home' | 'face' | 'gaze' | 'gesture' | 'emotion' | 'wait' | 'camera' | 'idle'

export interface PerformanceAction {
  action: PerformanceActionName
  target?: string
  name?: GestureName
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

// 房间几何：与 studio-scene.ts 的 ROOM_RADIUS / wallPlacement 保持一致。
// 直径已缩小到原 2/3（ROOM_RADIUS 18 → 12）：水平坐标与水平尺寸均 ×2/3，垂直（y）保持不变。
const ROOM_RADIUS = 12

// ===== 一体化大屏：正面一整块弧面，固定三个独立显示分区。
// 左 4:3（人物视频）· 中 16:9（主画面）· 右 4:3（预留）。
// 分区尺寸与位置固定，不再有布局切换；每个分区有内容就显示内容，否则显示 PerfXLab Logo。
// 分区按「沿墙弧长」定位（相对大屏中心，米），弯曲后三个分区落在同一块圆柱面上。
export type ScreenZoneId = 'left' | 'center' | 'right'

export const SCREEN_CENTER_Y = 3.35
export const SCREEN_ZONE_HEIGHT = 2.81
export const SCREEN_ZONE_GAP = 0.1
export const SCREEN_WALL_RADIUS = ROOM_RADIUS - 0.35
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
export const POSITIONS: Record<PositionId, BodyPosition> = {
  host: { x: 0.03, y: -0.23, z: -3.33 },
  // 左区左沿再往左 0.9 m、离墙 1.3 m（弧长 -7.24 → 弦坐标约 -6.03 / -8.40）。
  human: { x: -6.03, y: -0.23, z: -8.4 },
}

// 站位 → 到位后该用的机位。动作导演按这张表配对，
// 避免「人已经走出画面，却还在对着画外的东西做指向手势」。
export const STATION_SHOTS: Record<PositionId, StudioShot[]> = {
  host: ['wide', 'ai'],
  human: ['dialogue'],
}

export const PERFORMANCE_LIMITS = {
  walkSpeed: 1.25,
  maxActions: 32,
  maxWait: 10,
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
  { action: 'camera', target: 'dialogue' },
  { action: 'face', target: 'human' },
  { action: 'gesture', name: 'open', duration: 2.2 },
  { action: 'walk_to', target: 'host' },
  { action: 'camera', target: 'wide' },
  { action: 'face', target: 'audience' },
  { action: 'gesture', name: 'wave', duration: 2.2 },
  { action: 'idle' },
]
