// 3D 演播室的共享类型与几何常量（零运行时依赖，不引 three）。
// 单独抽出来：studio-director.ts 是纯逻辑，单测编译时不该拖进 three / camera-controls。

export type StudioShot = 'wide' | 'ai' | 'orbit'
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

/** 数字人的体态阶段：由对话引擎的回合状态驱动，口型另由 level 驱动。 */
export type AvatarPhase = 'idle' | 'listening' | 'thinking' | 'speaking' | 'interrupted'

// 数字人视线的物理上限（弧度）。颈/头分摊 yaw 和 pitch，焦点系统用同一组数算「身体要转多少」。
// 改这里等于改「头 + 眼最多能补多少」，studio-focus 的 reachRad 会跟着变。
export const AVATAR_GAZE_LIMITS = {
  /** 视线 yaw 的夹取上限；头 + 眼的总可达范围由 studio-focus 的 reachRad 算。 */
  yaw: 0.65,
  /** 头骨 yaw 的夹取上限。 */
  headYaw: 0.45,
  /** 眼睛 yaw 占 gazeYaw 的比例（剩余交给头）。 */
  eyeYawShare: 0.7,
  /** 头 + 眼的俯仰上限。 */
  pitch: 0.4,
  /** 俯仰里分给头的比例（剩余给眼）。 */
  headPitchShare: 0.6,
} as const

// 暖场舞蹈：动作名 + 节拍相位。节拍由 BGM 时钟给出（beat 是连续值，1 = 一拍）。
// 动作本身在 studio-dance.ts 里按 beat 算出一组骨骼偏移，数字人只负责叠加。
export type DanceMove = 'bounce' | 'sway' | 'clap' | 'wave' | 'step' | 'point' | 'twist' | 'flow' | 'slow_sway' | 'pose'
export interface AvatarDance {
  move: DanceMove
  beat: number
  intensity: number
}
