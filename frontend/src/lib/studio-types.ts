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
export type StudioLight = 'neutral' | 'warm' | 'cool' | 'violet' | 'cyan' | 'mint' | 'rose'

// 一体化大屏的显示分区布局。
// triple = 主画面居中 + 人物左 + 技术右（默认）；main = 主画面全宽；
// dual = 主画面 + 人物；human = 人物为主。
export type ScreenLayout = 'triple' | 'main' | 'dual' | 'human'
