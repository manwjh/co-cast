// 3D 演播室的共享类型（纯类型，零运行时依赖）。
// 单独抽出来：studio-director.ts 是纯逻辑，单测编译时不该拖进 three / camera-controls。

export type StudioShot = 'wide' | 'human' | 'ai' | 'content' | 'dialogue' | 'telemetry' | 'exhibit'
export type AvatarMood = 'warm' | 'neutral' | 'serious' | 'excited' | 'curious' | 'empathetic'
export type AvatarHead = 'nod' | 'shake' | 'tilt' | 'neutral'
export type AvatarGesture = 'point' | 'wave' | 'open' | 'neutral'
export type AvatarGaze = 'camera' | 'human' | 'content'
export interface AvatarPoint { x: number; y: number; z: number }
export interface AvatarMotion {
  mood: AvatarMood
  head: AvatarHead
  arms: number
  smile: number
  brows: number
  reason?: string
}
export type ExhibitMode = 'object' | 'data' | 'story'
export type StudioLight = 'neutral' | 'warm' | 'cool' | 'violet' | 'cyan' | 'mint' | 'rose'
