import type { AvatarHead, AvatarMood, AvatarGesture, StudioShot } from '@/lib/studio-types'

export type PositionId = 'host' | 'human' | 'tech'
export type GazeTarget = 'audience' | 'human' | 'content' | 'tech' | 'camera'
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

function wallTarget(x: number, inset = 0.35) {
  const radius = ROOM_RADIUS - inset
  return { x, y: 3.3, z: -Math.sqrt(radius * radius - x * x) }
}

// 站位：每个站位都落在「配对机位」的画内，并且不挡主体。
//   正面墙已一体化成一块大弧屏（内分主画面 / 人物 / 技术三个显示分区），
//   各分区仍落在原位置（主画面 x=0，人物 x=-4.8，技术 x=+4.8），故下述站位坐标不变。
//   host    主持位，wide / ai 机位
//   human   真人交流位，站在大屏人物分区旁（从 dialogue 机位看是画面右侧）
//   tech    技术屏位，站在大屏技术分区旁（从 telemetry 机位看是画面左侧）
export const POSITIONS: Record<PositionId, BodyPosition> = {
  host: { x: 0.03, y: -0.23, z: -3.33 },
  human: { x: -3.15, y: -0.23, z: -9.87 },
  tech: { x: 3.15, y: -0.23, z: -9.87 },
}

// 站位 → 到位后该用的机位。动作导演按这张表配对，
// 避免「人已经走出画面，却还在对着画外的东西做指向手势」。
export const STATION_SHOTS: Record<PositionId, StudioShot[]> = {
  host: ['wide', 'ai'],
  human: ['dialogue'],
  tech: ['telemetry'],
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
  human: wallTarget(-4.8),
  tech: wallTarget(4.8),
  content: { x: 0, y: 3.35, z: -11.65 },
}

export const DEMO_SEQUENCE: PerformanceAction[] = [
  { action: 'walk_to', target: 'host' },
  { action: 'camera', target: 'wide' },
  { action: 'face', target: 'audience' },
  { action: 'gesture', name: 'wave', duration: 2.4 },
  { action: 'gaze', target: 'human', duration: 1.4 },
  { action: 'emotion', mood: 'warm', head: 'nod', arms: 0.35, smile: 0.45, brows: 0.1 },
  { action: 'wait', duration: 1.2 },
  { action: 'walk_to', target: 'tech' },
  { action: 'camera', target: 'telemetry' },
  { action: 'gaze', target: 'tech', duration: 1.2 },
  { action: 'gesture', name: 'point', target: 'tech', duration: 2.4 },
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
