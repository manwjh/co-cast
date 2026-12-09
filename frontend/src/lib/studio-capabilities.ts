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
  host: { x: 0.05, y: -0.23, z: -0.65 },
  exhibit: { x: 10.1, y: -0.23, z: -9.8 },
  human: { x: -5.8, y: -0.23, z: -12.4 },
  tech: { x: 5.8, y: -0.23, z: -12.4 },
}

export const PERFORMANCE_LIMITS = {
  walkSpeed: 0.8,
  maxActions: 24,
  maxWait: 10,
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
