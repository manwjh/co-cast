// 暖场舞蹈：动作数学（节拍 → 骨骼偏移）、两段编排、按拍推进的播放器。
// 纯逻辑、零运行时依赖（单测编译后直接跑）；数字人在 studio-avatar.ts 里把偏移叠到骨骼上。
//
// 轴向约定与 studio-avatar.ts 的程序化层一致（模型面朝 +Z）：
//   上臂 / 前臂 +X = 往身侧收，−X = 外展上抬；左臂 +Z / 右臂 −Z = 往前抬（屈肘同理，左右 Z 反号）；
//   大腿 +X = 往前抬，小腿 +X = 屈膝，脚 +X = 绷脚；头 x = 低头、y = 转头、z = 侧倾；脊柱 y = 扭转、z = 侧倾。
import type { AvatarDance, DanceMove, StudioShot } from './studio-types'

export interface DancePose {
  hipsX: number
  hipsY: number
  hipsRotY: number
  hipsRotZ: number
  spineX: number
  spineY: number
  spineZ: number
  spine1Y: number
  headX: number
  headY: number
  headZ: number
  leftArmX: number
  leftArmZ: number
  rightArmX: number
  rightArmZ: number
  leftForeX: number
  leftForeZ: number
  rightForeX: number
  rightForeZ: number
  leftUpLegX: number
  leftLegX: number
  leftFootX: number
  rightUpLegX: number
  rightLegX: number
  rightFootX: number
}

export function zeroDancePose(): DancePose {
  return {
    hipsX: 0, hipsY: 0, hipsRotY: 0, hipsRotZ: 0,
    spineX: 0, spineY: 0, spineZ: 0, spine1Y: 0,
    headX: 0, headY: 0, headZ: 0,
    leftArmX: 0, leftArmZ: 0, rightArmX: 0, rightArmZ: 0,
    leftForeX: 0, leftForeZ: 0, rightForeX: 0, rightForeZ: 0,
    leftUpLegX: 0, leftLegX: 0, leftFootX: 0,
    rightUpLegX: 0, rightLegX: 0, rightFootX: 0,
  }
}

export const DANCE_POSE_KEYS = Object.keys(zeroDancePose()) as (keyof DancePose)[]

export const DANCE_MOVES: DanceMove[] = [
  'bounce', 'sway', 'clap', 'wave', 'step', 'point', 'twist', 'flow', 'slow_sway', 'pose',
]

const TAU = Math.PI * 2

function clamp01(value: number) {
  return Math.max(0, Math.min(1, value))
}

/**
 * 屈膝下蹲：大小腿各转 theta，脚踝反向补偿让脚掌贴地，髋部按腿长估算下沉量。
 * 数字人还会按实际落脚点再校正一次（见 studio-avatar.ts），这里只是让姿态自身自洽。
 */
const LEG_LENGTH = 0.9

function squat(pose: DancePose, theta: number) {
  pose.leftUpLegX += theta
  pose.rightUpLegX += theta
  pose.leftLegX += theta * 2
  pose.rightLegX += theta * 2
  pose.leftFootX -= theta
  pose.rightFootX -= theta
  pose.hipsY -= LEG_LENGTH * (1 - Math.cos(theta))
}

/**
 * 一个动作在某一拍的骨骼偏移（弧度；hipsX / hipsY 是模型单位）。
 * beat 是连续节拍：1 = 一拍。偶数拍 side = +1、奇数拍 −1（两拍一个来回）；
 * bar / barSin 四拍一个来回；down 在拍点取 1、半拍取 0（"踩在拍上"）。
 */
export function dancePose(move: DanceMove, beat: number, intensity = 1): DancePose {
  const k = clamp01(intensity)
  const pose = zeroDancePose()
  const phase = beat - Math.floor(beat)
  const down = 0.5 + 0.5 * Math.cos(TAU * phase)
  const side = Math.cos(Math.PI * beat)
  const bar = Math.cos((Math.PI * beat) / 2)
  const barSin = Math.sin((Math.PI * beat) / 2)

  switch (move) {
    case 'bounce': {
      // 律动：拍点深蹲下沉，双臂屈肘随拍 pumping。
      squat(pose, 0.3 * k * down)
      pose.spineX = 0.06 * k * down
      pose.headX = 0.08 * k * down
      pose.leftArmX = -0.16 * k
      pose.rightArmX = -0.16 * k
      pose.leftArmZ = 0.32 * k
      pose.rightArmZ = -0.32 * k
      pose.leftForeZ = (0.5 + 0.65 * down) * k
      pose.rightForeZ = -(0.5 + 0.65 * down) * k
      pose.leftForeX = 0.15 * k
      pose.rightForeX = 0.15 * k
      break
    }
    case 'sway': {
      // 左右摆：重心两拍一个来回，摆到哪侧就抬哪侧手臂。
      pose.hipsX = 0.07 * k * side
      pose.hipsRotZ = 0.08 * k * side
      pose.spineZ = -0.12 * k * side
      pose.spine1Y = 0.1 * k * side
      pose.headZ = 0.12 * k * side
      pose.leftArmX = -0.95 * k * Math.max(0, side)
      pose.rightArmX = -0.95 * k * Math.max(0, -side)
      pose.leftArmZ = 0.22 * k
      pose.rightArmZ = -0.22 * k
      pose.leftForeZ = 0.55 * k
      pose.rightForeZ = -0.55 * k
      squat(pose, 0.14 * k * down)
      break
    }
    case 'clap': {
      // 拍手：拍点合掌。
      pose.leftArmZ = 0.5 * k
      pose.rightArmZ = -0.5 * k
      pose.leftArmX = 0.3 * k
      pose.rightArmX = 0.3 * k
      pose.leftForeZ = (0.8 + 0.4 * down) * k
      pose.rightForeZ = -(0.8 + 0.4 * down) * k
      pose.leftForeX = 0.25 * k * down
      pose.rightForeX = 0.25 * k * down
      pose.headX = 0.05 * k * down
      squat(pose, 0.14 * k * down)
      break
    }
    case 'wave': {
      // 双臂挥舞：双臂上举，前臂两拍一个来回。
      const swing = Math.sin(Math.PI * beat)
      pose.leftArmZ = 1.35 * k
      pose.rightArmZ = -1.35 * k
      pose.leftArmX = -0.4 * k
      pose.rightArmX = -0.4 * k
      pose.leftForeZ = (0.5 + 0.45 * swing) * k
      pose.rightForeZ = -(0.5 - 0.45 * swing) * k
      pose.spineZ = 0.08 * k * swing
      pose.hipsX = 0.04 * k * swing
      squat(pose, 0.12 * k * down)
      break
    }
    case 'step': {
      // 踏步：偶数拍抬左脚、奇数拍抬右脚，手臂与腿反向摆。
      const liftLeft = Math.max(0, side)
      const liftRight = Math.max(0, -side)
      pose.leftUpLegX = 0.62 * k * liftLeft
      pose.leftLegX = 1.0 * k * liftLeft
      pose.leftFootX = -0.25 * k * liftLeft
      pose.rightUpLegX = 0.62 * k * liftRight
      pose.rightLegX = 1.0 * k * liftRight
      pose.rightFootX = -0.25 * k * liftRight
      pose.hipsX = -0.05 * k * side
      pose.spineY = 0.14 * k * side
      pose.leftArmX = -0.12 * k
      pose.rightArmX = -0.12 * k
      pose.leftArmZ = 0.7 * k * (liftRight - liftLeft)
      pose.rightArmZ = -0.7 * k * (liftRight - liftLeft)
      pose.leftForeZ = 0.65 * k
      pose.rightForeZ = -0.65 * k
      break
    }
    case 'point': {
      // 指向：偶数拍右手、奇数拍左手举高，另一侧叉腰。
      const upRight = Math.max(0, side)
      const upLeft = Math.max(0, -side)
      pose.rightArmZ = -(1.3 + 0.4 * down) * k * upRight
      pose.rightArmX = -0.35 * k * upRight
      pose.rightForeZ = -(0.25 + 0.2 * down) * k * upRight
      pose.leftArmZ = (1.3 + 0.4 * down) * k * upLeft
      pose.leftArmX = -0.35 * k * upLeft
      pose.leftForeZ = (0.25 + 0.2 * down) * k * upLeft
      pose.leftArmX = 0.12 * k * upRight
      pose.leftArmZ = 0.1 * k * upRight
      pose.leftForeZ = 0.95 * k * upRight
      pose.rightArmX = 0.12 * k * upLeft
      pose.rightArmZ = -0.1 * k * upLeft
      pose.rightForeZ = -0.95 * k * upLeft
      pose.hipsX = 0.04 * k * side
      pose.spineZ = -0.08 * k * side
      pose.headZ = 0.08 * k * side
      squat(pose, 0.14 * k * down)
      break
    }
    case 'twist': {
      // 扭腰：上身与髋部反向扭转，头保持朝前，双肘外展随拍摆。
      pose.spineY = 0.42 * k * side
      pose.spine1Y = 0.18 * k * side
      pose.hipsRotY = -0.24 * k * side
      pose.headY = -0.2 * k * side
      pose.leftArmX = -0.45 * k
      pose.rightArmX = -0.45 * k
      pose.leftArmZ = 0.45 * k
      pose.rightArmZ = -0.45 * k
      pose.leftForeZ = (0.9 - 0.35 * side) * k
      pose.rightForeZ = -(0.9 + 0.35 * side) * k
      squat(pose, 0.18 * k * down)
      break
    }
    case 'flow': {
      // 手臂流动（慢）：双臂四拍一个来回地画弧。
      pose.leftArmZ = (0.95 + 0.6 * barSin) * k
      pose.leftArmX = -0.45 * k * bar
      pose.leftForeZ = (0.55 + 0.35 * bar) * k
      pose.rightArmZ = -(0.95 - 0.6 * barSin) * k
      pose.rightArmX = 0.45 * k * bar
      pose.rightForeZ = -(0.55 - 0.35 * bar) * k
      pose.spineZ = 0.1 * k * barSin
      pose.spineY = 0.14 * k * bar
      pose.headZ = 0.08 * k * barSin
      pose.hipsX = 0.05 * k * barSin
      squat(pose, 0.1 * k * (0.5 + 0.5 * bar))
      break
    }
    case 'slow_sway': {
      // 慢摇：重心四拍一个来回，每拍轻微屈膝。
      const soft = 0.5 + 0.5 * Math.cos(Math.PI * beat)
      pose.hipsX = 0.09 * k * bar
      pose.hipsRotZ = 0.07 * k * bar
      pose.spineZ = -0.15 * k * bar
      pose.spineY = 0.14 * k * bar
      pose.headZ = 0.1 * k * bar
      pose.leftArmX = -0.55 * k * Math.max(0, bar)
      pose.rightArmX = -0.55 * k * Math.max(0, -bar)
      pose.leftArmZ = 0.25 * k
      pose.rightArmZ = -0.25 * k
      pose.leftForeZ = 0.5 * k
      pose.rightForeZ = -0.5 * k
      squat(pose, 0.12 * k * soft)
      break
    }
    case 'pose': {
      // 定格：右手高举，左手叉腰，重心偏右。
      pose.rightArmZ = -1.9 * k
      pose.rightArmX = -0.25 * k
      pose.rightForeZ = -0.25 * k
      pose.leftArmX = 0.12 * k
      pose.leftArmZ = 0.15 * k
      pose.leftForeZ = 0.95 * k
      pose.hipsX = -0.03 * k
      pose.hipsRotZ = 0.04 * k
      pose.spineZ = 0.05 * k
      pose.headZ = -0.07 * k
      pose.headY = 0.08 * k
      squat(pose, 0.05 * k)
      break
    }
  }
  return pose
}

export interface DanceStep {
  move: DanceMove
  /** 这一步占几拍。 */
  beats: number
  intensity?: number
  /** 进入这一步时切到的机位（不填就保持当前机位）。 */
  camera?: StudioShot
}

export interface DanceRoutine {
  id: string
  name: string
  hint: string
  bpm: number
  /** 首拍相对音频起点的偏移（秒），用来抵消 mp3 编码延迟。 */
  offset: number
  track: string
  steps: DanceStep[]
}

// 两段暖场：一快一慢，各约 30 秒（快 128 BPM × 64 拍、慢 96 BPM × 48 拍）。
export const DANCE_ROUTINES: DanceRoutine[] = [
  {
    id: 'warmup-fast',
    name: '暖场 · 活力开场',
    hint: '128 BPM · 约 30 秒 · 律动 / 踏步 / 拍手 / 挥舞',
    bpm: 128,
    offset: 0,
    track: '/music/warmup-fast.mp3',
    steps: [
      { move: 'bounce', beats: 8, camera: 'ai' },
      { move: 'step', beats: 8 },
      { move: 'clap', beats: 8, camera: 'wide' },
      { move: 'sway', beats: 8, camera: 'ai' },
      { move: 'wave', beats: 8, camera: 'wide' },
      { move: 'twist', beats: 8, camera: 'ai' },
      { move: 'point', beats: 8 },
      { move: 'bounce', beats: 4, camera: 'wide' },
      { move: 'pose', beats: 4 },
    ],
  },
  {
    id: 'warmup-slow',
    name: '暖场 · 优雅慢摇',
    hint: '96 BPM · 约 30 秒 · 慢摇 / 手臂流动',
    bpm: 96,
    offset: 0,
    track: '/music/warmup-slow.mp3',
    steps: [
      { move: 'slow_sway', beats: 8, camera: 'ai' },
      { move: 'flow', beats: 8, camera: 'wide' },
      { move: 'slow_sway', beats: 8, camera: 'ai' },
      { move: 'flow', beats: 8 },
      { move: 'slow_sway', beats: 8, camera: 'wide' },
      { move: 'flow', beats: 4, camera: 'ai' },
      { move: 'pose', beats: 4 },
    ],
  },
]

export function routineBeats(routine: DanceRoutine): number {
  return routine.steps.reduce((total, step) => total + step.beats, 0)
}

/** 某一拍落在第几步（拍点归上一步的起点，负拍归第一步）。 */
export function danceStepAt(routine: DanceRoutine, beat: number): { index: number; step: DanceStep } {
  let cursor = 0
  for (let index = 0; index < routine.steps.length; index += 1) {
    cursor += routine.steps[index].beats
    if (beat < cursor) return { index, step: routine.steps[index] }
  }
  const last = routine.steps.length - 1
  return { index: last, step: routine.steps[last] }
}

export interface DanceEvent {
  status: 'started' | 'step' | 'done' | 'stopped'
  index: number
  step?: DanceStep
  total: number
}

export interface DanceHooks {
  setShot?: (shot: StudioShot, animate?: boolean) => void
  onEvent?: (event: DanceEvent) => void
}

/**
 * 按拍推进一段编排：每帧喂当前拍数，返回这一帧该摆的舞蹈状态；
 * 跨步时按需切机位并报事件。播完整段（beat ≥ 总拍数）自动结束。
 */
export function createDancePlayer(routine: DanceRoutine, hooks: DanceHooks = {}) {
  const total = routine.steps.length
  let active = false
  let index = -1

  function emit(status: DanceEvent['status'], stepIndex: number, step?: DanceStep) {
    hooks.onEvent?.({ status, index: stepIndex, step, total })
  }

  return {
    get active() { return active },
    get index() { return index },
    start() {
      active = true
      index = -1
      emit('started', 0)
    },
    update(beat: number): AvatarDance | null {
      if (!active) return null
      if (beat >= routineBeats(routine)) {
        active = false
        emit('done', total)
        return null
      }
      const found = danceStepAt(routine, Math.max(0, beat))
      if (found.index !== index) {
        index = found.index
        if (found.step.camera) hooks.setShot?.(found.step.camera, true)
        emit('step', index, found.step)
      }
      return { move: found.step.move, beat, intensity: found.step.intensity ?? 1 }
    },
    stop() {
      if (!active) return
      active = false
      emit('stopped', Math.max(index, 0))
    },
  }
}

export type DancePlayer = ReturnType<typeof createDancePlayer>

export const DANCE_MOVE_LABELS: Record<DanceMove, string> = {
  bounce: '律动',
  sway: '左右摆',
  clap: '拍手',
  wave: '挥舞',
  step: '踏步',
  point: '指向',
  twist: '扭腰',
  flow: '手臂流动',
  slow_sway: '慢摇',
  pose: '定格',
}
