import type { AvatarHead, AvatarMood, AvatarGesture } from '@/lib/studio-types'

export type PositionId = 'host' | 'exhibit' | 'human' | 'tech'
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

export const POSITIONS: Record<PositionId, BodyPosition> = {
  host: { x: 0.05, y: -0.23, z: -5 },
  exhibit: { x: 10.2, y: -0.23, z: -10.5 },
  human: { x: -6, y: -0.23, z: -12.7 },
  tech: { x: 6, y: -0.23, z: -12.7 },
}

export const PERFORMANCE_LIMITS = {
  walkSpeed: 0.8,
  maxActions: 24,
  maxWait: 10,
}

const wallTarget = (x: number, inset = 0.35) => {
  const radius = 18 - inset
  return { x, y: 3.3, z: -Math.sqrt(radius * radius - x * x) }
}

export const TARGETS: Record<string, BodyPosition> = {
  audience: { x: 0, y: 1.65, z: 8 },
  camera: { x: 0, y: 1.65, z: 8 },
  human: wallTarget(-7.2),
  tech: wallTarget(7.2),
  content: { x: 0, y: 3.35, z: -17.65 },
  exhibit: { ...wallTarget(11.8, 0.65), y: 1.55 },
}

export const DEMO_SEQUENCE: PerformanceAction[] = [
  { action: 'walk_to', target: 'host' },
  { action: 'face', target: 'audience' },
  { action: 'gesture', name: 'wave', duration: 2.4 },
  { action: 'gaze', target: 'human', duration: 1.4 },
  { action: 'emotion', mood: 'warm', head: 'nod', arms: 0.35, smile: 0.45, brows: 0.1 },
  { action: 'wait', duration: 1.2 },
  { action: 'gaze', target: 'content', duration: 0.8 },
  { action: 'walk_to', target: 'exhibit' },
  { action: 'face', target: 'audience' },
  { action: 'camera', target: 'content' },
  { action: 'gesture', name: 'point', target: 'content', duration: 3 },
  { action: 'emotion', mood: 'curious', head: 'tilt', arms: 0.55, smile: 0.25, brows: 0.65 },
  { action: 'wait', duration: 1.4 },
  { action: 'walk_to', target: 'tech' },
  { action: 'gaze', target: 'tech', duration: 1.2 },
  { action: 'camera', target: 'telemetry' },
  { action: 'gesture', name: 'point', target: 'tech', duration: 2.4 },
  { action: 'walk_to', target: 'host' },
  { action: 'face', target: 'audience' },
  { action: 'camera', target: 'wide' },
  { action: 'gesture', name: 'wave', duration: 2.2 },
  { action: 'idle' },
]
