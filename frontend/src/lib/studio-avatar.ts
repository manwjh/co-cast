import * as THREE from 'three'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { MeshoptDecoder } from 'three/addons/libs/meshopt_decoder.module.js'
import { FBXLoader } from 'three/addons/loaders/FBXLoader.js'
import { AVATAR_GAZE_LIMITS, type AvatarMood, type AvatarGesture, type AvatarGaze, type AvatarPoint, type AvatarMotion, type AvatarDance, type AvatarPhase } from '@/lib/studio-types'
import { DANCE_MOVES, DANCE_POSE_KEYS, dancePose, zeroDancePose, type DancePose } from '@/lib/studio-dance'
import {
  IDENTITY_QUAT,
  RIG_CONTRACT,
  RIG_STAND_POSE,
  checkRigContract,
  normalizeDirection,
  poseFromBind,
  quatFromEuler,
  quatMultiply,
  type Quat,
  type RigAxis,
  type RigAxisMeasurement,
} from '@/lib/studio-rig'
import { createHeadFollow } from '@/lib/studio-head'
import { parseUalClips, ualClipTimes, type UalClipData } from '@/lib/studio-ual'
import { checkAvatarParts, describeContractIssues } from '@/lib/avatar-contract'
import {
  DEFAULT_FOOT_LOCK, createFoot, updateFootLock,
  type FootState, type FootTarget,
} from '@/lib/anim/footlock'
import { vec } from '@/lib/anim/vec'
import { ACCEPTANCE, TURN, valuesOf } from '@/lib/anim/tuning'
import { calibrateTracks } from '@/lib/anim/clipcal'
import {
  effectiveWeight, evaluateLayers, findOwnerOverflow,
  type Layer, type OwnerClaim,
} from '@/lib/anim/layers'
import { createPoseRig, createRigPose, readPose, writePose, type PoseRig } from '@/lib/anim/bridge'
import { resetPose, type PoseBuffer } from '@/lib/anim/pose'
import { advancePhase, turnSteps } from '@/lib/anim/locomotion'
import { createMask, fullBodyMask, type BoneMask } from '@/lib/anim/mask'
import {
  baseClip, createBodyMachine, endAction, endDance, playAction, setPose,
  setWalk as markWalking,
  startDance, updateMachine, type BodyMachine, type StandPose,
} from '@/lib/anim/state'
import { SEMANTICS, createSemanticRunner, isMotionSemantic, type MotionSemantic, type SemanticFrame, type SemanticPose } from '@/lib/studio-semantics'
import { solveLegReach, swingToward } from '@/lib/studio-ik'

/** 模型未加载时的眼睛高度（相对 root），只用于第一帧的俯仰估算。 */
const EYE_HEIGHT_FALLBACK = 1.55

export type { AvatarHead, AvatarMood, AvatarGesture, AvatarGaze, AvatarMotion, AvatarPhase } from '@/lib/studio-types'
export type { MotionSemantic } from '@/lib/studio-semantics'

/** 服装变体：程序化换色/图案，不改模型几何。 */
export type OutfitVariant = 'studio' | 'classic' | 'jk' | 'scholar' | 'casual' | 'formal' | 'sport'

/** 体型变体：程序化调整骨骼比例（身高/肩宽/躯干）。 */
export type BodyShape = 'standard' | 'tall' | 'petite' | 'athletic'
/** 肤色变体：程序化调整皮肤贴图色调（脸 + 身体）。 */
export type SkinTone = 'fair' | 'natural' | 'tan' | 'deep'

/**
 * 对外契约。单位与范围写在注释里，越界一律钳制、不抛错——
 * 直播中一个非法参数不应该让画面停住。
 */
export type AvatarEventName = 'modeChange' | 'actionEnd'

/** 生产可用的状态快照（?debug 之外的宿主也能读）。宿主据此编排，而不是猜时间。 */
export interface AvatarStateSnapshot {
  ready: boolean
  mode: 'stand' | 'walk' | 'act' | 'dance'
  pose: 'idle' | 'listen' | 'think' | 'speak'
  /** 正在播的一次性动作名（mode==='act' 时非空）。 */
  action: string | null
  /** 走路量（0..1）；mode 仍是 stand 时也可能 >0（淡入中）。 */
  walking: number
  /** 动作或舞蹈正在占用身体。 */
  busy: boolean
  /** 状态机变更计数，宿主可用来去重。 */
  revision: number
}

export interface AvatarEventPayload {
  modeChange: AvatarStateSnapshot
  actionEnd: { action: string; state: AvatarStateSnapshot }
}

export interface StudioAvatarHandle {
  /** 世界锚点。**位移由调用方负责**：数字人读它的位移算步频、读它的偏航算转身滞后。 */
  root: THREE.Group
  /** 模型、bind、片段全部就绪后解析 true。就绪前调用任何 setter 都是安全的（被忽略）。 */
  ready: Promise<boolean>
  /** 语音能量，0..1（越大嘴张得越大）。 */
  setLevel: (level: number) => void
  setPhase: (phase: AvatarPhase) => void
  setGaze: (target: AvatarGaze) => void
  /** 看向一个**世界坐标**点。非有限值会被忽略。 */
  setGazePoint: (point: AvatarPoint) => void
  /** 走路量，0..1。只改变姿态；实际位移由调用方移动 root 完成。 */
  setWalk: (amount: number) => void
  setGesture: (gesture: AvatarGesture) => void
  /** 统一运动系统的语义入口：站 / 走 / 转身 / 弯腰 / 行礼；null 交还控制权。 */
  setSemantic: (semantic: MotionSemantic | null) => boolean
  setMotion: (motion: AvatarMotion | null) => void
  /** 暖场舞蹈：`beat` 是**连续拍数**（浮点，可跨小节）；`intensity` 0..1。null 平滑收回归位。 */
  setDance: (dance: AvatarDance | null) => void
  setOutfit: (variant: OutfitVariant) => void
  setBodyShape: (shape: BodyShape) => void
  setSkinTone: (tone: SkinTone) => void
  update: (elapsed: number, delta: number) => void
  /** 摆放数字人（世界坐标 + 朝向）。位移的唯一写入点——宿主不再直接改 root。 */
  setTransform: (position: { x: number; y: number; z: number }, yaw: number) => void
  /** 读当前状态（生产可用，不需要 ?debug）。 */
  state: () => AvatarStateSnapshot
  /** 订阅状态变化；返回取消订阅函数。 */
  on: <K extends AvatarEventName>(name: K, cb: (payload: AvatarEventPayload[K]) => void) => () => void
  /**
   * 释放这只数字人：停 mixer、断根节点、dispose 几何/材质/贴图、清空映射。
   * 调用后再调 update/setter 都是安全的空操作。宿主卸载 3D 区或换形象时必须调它，
   * 否则 GPU 资源会一直挂着。
   */
  dispose: () => void
}

// ---------------------------------------------------------------------------
// 自主行为（无 DSH 驱动时的「自持动作」）：情绪状态机 + 每态的表情/姿态/手势组合。
// ---------------------------------------------------------------------------
type AutoMood = 'calm' | 'curious' | 'thoughtful' | 'warm' | 'engaged'
type HandPose = 'relax' | 'open' | 'fist' | 'point' | 'grasp'

interface MoodProfile {
  smile: number
  browInnerUp: number
  browOuterUp: number
  eyeWide: number
  eyeSquint: number
  headTilt: number
  headTurnBias: number
  nodRate: number
  handPose: HandPose
  gestureEnergy: number
  holdMin: number
  holdMax: number
}

/** MoodProfile 里可平滑插值的数值字段。 */
type MoodBlend = Omit<MoodProfile, 'handPose' | 'holdMin' | 'holdMax'>

const MOODS: Record<AutoMood, MoodProfile> = {
  calm: {
    smile: 0.10, browInnerUp: 0.02, browOuterUp: 0.0, eyeWide: 0.0, eyeSquint: 0.0,
    headTilt: 0.015, headTurnBias: 0.0, nodRate: 0.55,
    handPose: 'relax', gestureEnergy: 0.05, holdMin: 5, holdMax: 11,
  },
  curious: {
    smile: 0.06, browInnerUp: 0.10, browOuterUp: 0.16, eyeWide: 0.22, eyeSquint: 0.0,
    headTilt: 0.07, headTurnBias: 0.06, nodRate: 0.0,
    handPose: 'open', gestureEnergy: 0.14, holdMin: 4, holdMax: 8,
  },
  thoughtful: {
    smile: 0.03, browInnerUp: 0.22, browOuterUp: 0.0, eyeWide: 0.0, eyeSquint: 0.05,
    headTilt: -0.05, headTurnBias: -0.04, nodRate: 0.0,
    handPose: 'grasp', gestureEnergy: 0.03, holdMin: 5, holdMax: 10,
  },
  warm: {
    smile: 0.34, browInnerUp: 0.05, browOuterUp: 0.04, eyeWide: 0.04, eyeSquint: 0.16,
    headTilt: 0.03, headTurnBias: 0.02, nodRate: 1.1,
    handPose: 'open', gestureEnergy: 0.20, holdMin: 4, holdMax: 9,
  },
  engaged: {
    smile: 0.16, browInnerUp: 0.06, browOuterUp: 0.02, eyeWide: 0.10, eyeSquint: 0.06,
    headTilt: 0.02, headTurnBias: 0.0, nodRate: 1.6,
    handPose: 'relax', gestureEnergy: 0.10, holdMin: 3, holdMax: 7,
  },
}

const MOTION_MOOD_PROFILES: Record<AvatarMood, {
  smile: number
  browInnerUp: number
  browOuterUp: number
  eyeWide: number
  eyeSquint: number
  headTilt: number
  gesture: number
}> = {
  warm: { smile: 0.32, browInnerUp: 0.05, browOuterUp: 0.04, eyeWide: 0.04, eyeSquint: 0.14, headTilt: 0.025, gesture: 0.55 },
  neutral: { smile: 0.08, browInnerUp: 0.03, browOuterUp: 0, eyeWide: 0.02, eyeSquint: 0.02, headTilt: 0, gesture: 0.3 },
  serious: { smile: 0, browInnerUp: 0.12, browOuterUp: 0, eyeWide: 0, eyeSquint: 0.14, headTilt: -0.015, gesture: 0.12 },
  excited: { smile: 0.38, browInnerUp: 0.18, browOuterUp: 0.2, eyeWide: 0.2, eyeSquint: 0, headTilt: 0.035, gesture: 0.9 },
  curious: { smile: 0.07, browInnerUp: 0.24, browOuterUp: 0.16, eyeWide: 0.18, eyeSquint: 0.02, headTilt: 0.075, gesture: 0.38 },
  empathetic: { smile: 0.18, browInnerUp: 0.12, browOuterUp: 0.02, eyeWide: 0.03, eyeSquint: 0.09, headTilt: 0.045, gesture: 0.24 },
}

const MOOD_ORDER: AutoMood[] = ['calm', 'curious', 'thoughtful', 'warm', 'engaged']

// 说话嘴型循环序列（模块级常量，避免每帧重复创建数组）。
const VOWELS = ['viseme_aa', 'viseme_E', 'viseme_O', 'viseme_U']

// 服装调色板：hue/sat/light 用 CSS filter 语义；pattern 只作用于下装（裙/裤）。
interface OutfitStyle {
  top?: { hue: number; sat: number; light: number }
  bottom?: { hue: number; sat: number; light: number }
  footwear?: { hue: number; sat: number; light: number }
  hair?: { hue: number; sat: number; light: number }
  pattern?: 'none' | 'plaid' | 'stripe'
  patternColor?: string
}

const OUTFITS: Record<OutfitVariant, OutfitStyle> = {
  studio: {
    top: { hue: 205, sat: 0.48, light: 0.68 },
    bottom: { hue: 210, sat: 0.34, light: 0.58 },
    footwear: { hue: 205, sat: 0.25, light: 0.42 },
    pattern: 'none',
  },
  classic: {},
  jk: {
    top: { hue: -8, sat: 0.9, light: 1.12 },        // 亮白衬衫
    bottom: { hue: -40, sat: 1.35, light: 0.9 },    // 深藏青格裙
    footwear: { hue: 0, sat: 0.5, light: 0.75 },    // 深色鞋
    pattern: 'plaid', patternColor: '#c0392b',      // 红格纹
  },
  scholar: {
    top: { hue: 15, sat: 0.95, light: 0.98 },
    bottom: { hue: -28, sat: 1.2, light: 0.86 },
    footwear: { hue: 0, sat: 0.4, light: 0.7 },
    pattern: 'plaid', patternColor: '#8e44ad',      // 紫格纹
  },
  casual: {
    top: { hue: 190, sat: 0.8, light: 1.05 },       // 浅蓝 T
    bottom: { hue: 200, sat: 1.5, light: 0.8 },     // 牛仔裤蓝
    footwear: { hue: 0, sat: 0.3, light: 0.85 },
    pattern: 'none',
  },
  formal: {
    top: { hue: 0, sat: 0.25, light: 0.6 },         // 深灰西装
    bottom: { hue: 0, sat: 0.2, light: 0.55 },
    footwear: { hue: 0, sat: 0.2, light: 0.5 },
    pattern: 'none',
  },
  sport: {
    top: { hue: 120, sat: 1.4, light: 1.0 },        // 亮绿运动
    bottom: { hue: 120, sat: 1.1, light: 0.82 },
    footwear: { hue: 0, sat: 0.5, light: 0.9 },
    pattern: 'stripe', patternColor: '#ffffff',
  },
}

// 体型：骨骼 scale 编辑（相对 bind pose 的 scale）。Armature 整体缩放改身高（原点在脚底，脚位几乎不动）；
// 肩/臂/躯干横向缩放改体宽。切换时先整体恢复 bind pose，再应用目标体型，避免叠加。
const BODY_BONE_NAMES = ['Armature', 'LeftShoulder', 'RightShoulder', 'LeftArm', 'RightArm', 'Spine', 'Spine1', 'Spine2']

const BODY_SHAPES: Record<BodyShape, Record<string, [number, number, number]>> = {
  standard: {},
  tall: { Armature: [1.045, 1.045, 1.045] },
  petite: { Armature: [0.945, 0.945, 0.945] },
  athletic: {
    LeftShoulder: [1.14, 1, 1], RightShoulder: [1.14, 1, 1],
    LeftArm: [1.06, 1, 1], RightArm: [1.06, 1, 1],
    Spine: [1.05, 1, 1], Spine1: [1.05, 1, 1], Spine2: [1.03, 1, 1],
  },
}

// 肤色：hue/sat/light（CSS filter 语义），作用于脸（Wolf3D_Head）与身体（Wolf3D_Body）两张皮肤贴图。
const SKIN_TONES: Record<SkinTone, { hue: number; sat: number; light: number }> = {
  fair: { hue: 0, sat: 0.82, light: 1.1 },     // 白皙
  natural: { hue: 0, sat: 1, light: 1 },       // 自然（默认，恢复原贴图）
  tan: { hue: 12, sat: 1.15, light: 0.9 },     // 小麦
  deep: { hue: 16, sat: 1.3, light: 0.72 },    // 深肤色
}

/**
 * 各阶段在 idle 动画之上的「相位修正」（弧度，骨骼局部轴）。
 * 站立基线由 idle 动画负责，这里只做阶段差异：
 *   手臂 / 前臂 +X = 往身侧收（左右同号），−X = 外展上抬；
 *   左臂 +Z / 右臂 −Z = 往前抬，屈肘同理（左右 Z 反号）。
 */
interface PoseState {
  leftArmX: number
  leftArmZ: number
  rightArmX: number
  rightArmZ: number
  leftForeX: number
  leftForeZ: number
  rightForeX: number
  rightForeZ: number
  headYaw: number
  headTilt: number
}

const POSES: Record<AvatarPhase, PoseState> = {
  idle: { leftArmX: 0, leftArmZ: 0, rightArmX: 0, rightArmZ: 0, leftForeX: 0, leftForeZ: 0, rightForeX: 0, rightForeZ: 0, headYaw: 0, headTilt: 0.01 },
  listening: { leftArmX: 0.02, leftArmZ: 0.03, rightArmX: 0.02, rightArmZ: -0.03, leftForeX: 0.03, leftForeZ: 0.06, rightForeX: 0.03, rightForeZ: -0.06, headYaw: -0.035, headTilt: 0.025 },
  thinking: { leftArmX: 0.06, leftArmZ: 0.1, rightArmX: 0.04, rightArmZ: -0.06, leftForeX: 0.12, leftForeZ: 0.42, rightForeX: 0.08, rightForeZ: -0.2, headYaw: 0.06, headTilt: 0.075 },
  speaking: { leftArmX: 0.02, leftArmZ: 0.05, rightArmX: 0.02, rightArmZ: -0.05, leftForeX: 0.04, leftForeZ: 0.1, rightForeX: 0.04, rightForeZ: -0.1, headYaw: 0, headTilt: 0.015 },
  interrupted: { leftArmX: -0.06, leftArmZ: -0.02, rightArmX: -0.06, rightArmZ: 0.02, leftForeX: -0.04, leftForeZ: 0, rightForeX: -0.04, rightForeZ: 0, headYaw: -0.04, headTilt: -0.06 },
}

const POSE_KEYS = Object.keys(POSES.idle) as (keyof PoseState)[]

/** 默认模型：换形象的槽位在 avatar-presets 的 AVATAR_MODELS，这里只收最终地址。 */
const DEFAULT_MODEL_URL = '/avatars/brunette.glb'

export function mountStudioAvatar(
  position: THREE.Vector3,
  modelUrl: string = DEFAULT_MODEL_URL,
): StudioAvatarHandle {
  const angleDelta = (target: number, current: number) => Math.atan2(Math.sin(target - current), Math.cos(target - current))
  const root = new THREE.Group()
  root.position.copy(position)
  // 走路片段与模型并行加载：模型（~4.7MB）远慢于走路片段（~372KB），
  // 等模型就绪时走路片段早已 ready，避免 walkAction 未就绪期间走路退化成僵尸滑行。
  const walkClipPromise = new FBXLoader().loadAsync('/animations/walking.fbx').catch((cause) => {
    // 走路片段加载失败不能静默：没有 walkAction 会退化成僵尸滑行（只有手动腿摆动）。
    console.error('[avatar] 走路动画 walking.fbx 加载失败：', cause)
    return null
  })
  let level = 0
  let shownLevel = 0
  let phase: AvatarPhase = 'listening'
  // 标定 / 验收时把体态或电平钉住，忽略外部（SSE）覆盖。
  let pinnedPhase: AvatarPhase | null = null
  let pinnedLevel: number | null = null
  let gaze: AvatarGaze = 'camera'
  let gazePoint: AvatarPoint | null = null
  let gazeYaw = 0
  let gazePitch = 0
  // 转身过渡：根节点转速带动上身的滞后与侧倾（真正「转」的曲线在 studio-turn）。
  let lastRootYaw: number | null = null
  let turnRateShown = 0
  let pose: PoseState = { ...POSES.listening }
  let poseFrom: PoseState = { ...POSES.listening }
  let poseTarget: PoseState = { ...POSES.listening }
  let poseStarted = 0
  let poseDuration = 0.7
  let lastElapsed = 0
  let gestureStarted = -10
  let nextGesture = 2.4
  let gestureIndex = 0
  let walkAmount = 0
  let walkShown = 0
  let walkCycle = 0
  let avatarGesture: AvatarGesture = 'neutral'
  // 动作层：离散手势（指向 / 挥手 / 摊手）带权重交叉淡入，切换时不会瞬跳。
  const GESTURE_KEYS = ['point', 'wave', 'open'] as const
  type GestureKey = typeof GESTURE_KEYS[number]
  const gestureWeights: Record<GestureKey, number> = { point: 0, wave: 0, open: 0 }
  const actionDelta = new THREE.Quaternion()
  const actionScaled = new THREE.Quaternion()

  /** 在骨骼当前姿态上叠一个按权重缩放的欧拉偏移（权重 0 不动，1 全量）。 */
  function applyActionDelta(bone: THREE.Object3D | null, x: number, y: number, z: number, weight: number) {
    if (!bone || weight < 0.002) return
    actionDelta.setFromEuler(euler.set(x, y, z))
    actionScaled.identity().slerp(actionDelta, weight)
    bone.quaternion.multiply(actionScaled)
  }

  // 暖场舞蹈：目标姿态按拍算，逐帧阻尼逼近，切换动作不会跳帧；null 时回正。
  let dance: AvatarDance | null = null
  let danceLevel = 0
  let danceShown = false
  const danceNow: DancePose = zeroDancePose()
  const danceTarget: DancePose = zeroDancePose()

  // 语义动作（动作导演下发）：持续 MOTION_LIFE 秒后自然衰减回程序化基线。
  let motion: AvatarMotion | null = null
  let motionAt = -1
  const MOTION_LIFE = 6.0

  // 头部惯性：目标角可以阶跃（动作/情绪切换），实际头角由跟随器带过去，绝不单帧甩到位。
  const headFollow = createHeadFollow()
  // 点头/呼吸的相位累加器：频率（moodValue.nodRate、说话/待机切换）会变，
  // 直接写 sin(elapsed × 频率) 会在改频率时把相位也改掉，头会高频抖。
  let autoNodPhase = 0
  let breathNodPhase = 0

  // 自主情绪状态机（无 DSH 驱动时）。
  let autoMood: AutoMood = 'calm'
  let autoHoldUntil = 0
  // 调试出口（仅 ?debug）：头部各分量每帧的最终值，用来定位「跳一下」来自哪一项。
  const DEBUG = typeof location !== 'undefined' && new URLSearchParams(location.search).has('debug')
  const headDebug: Record<string, number | string | boolean> = {}
  const moodValue: MoodBlend = {
    smile: MOODS.calm.smile,
    browInnerUp: MOODS.calm.browInnerUp,
    browOuterUp: MOODS.calm.browOuterUp,
    eyeWide: MOODS.calm.eyeWide,
    eyeSquint: MOODS.calm.eyeSquint,
    headTilt: MOODS.calm.headTilt,
    headTurnBias: MOODS.calm.headTurnBias,
    nodRate: MOODS.calm.nodRate,
    gestureEnergy: MOODS.calm.gestureEnergy,
  }

  let model: THREE.Group | null = null
  let disposed = false
  /** 调试用：关掉动画片段，让骨骼停在 bind，用来验证「静止与运动状态下同一组偏移结果相同」。 */
  let clipsEnabled = true
  /** 调试用：直接喂一份舞蹈姿态（跳过按拍计算），用来标定幅度。 */
  let debugPose: DancePose | null = null
  let mixer: THREE.AnimationMixer | null = null
  let walkAction: THREE.AnimationAction | null = null
  let idleAction: THREE.AnimationAction | null = null
  /** 基础层片段表：名字 → 动作与当前权重。新片段（弯腰 / 行礼 / 挥手…）注册进来，setBase 就能交叉淡入。 */
  const baseClips = new Map<string, { action: THREE.AnimationAction; weight: number; loop: boolean }>()
  let baseFade: { to: string; from: Map<string, number>; t: number; duration: number } | null = null
  /** true = 基础层回到「idle ↔ walk 按走路量自动混合」；false = 停在 setBase 指定的片段上。 */
  let baseAuto = true
  // —— 统一运动系统的语义层：站 / 走 / 转身 / 弯腰 / 行礼（映射表在 studio-semantics.ts）。——
  const semantic = createSemanticRunner()
  /** 语义层是否接管；没接管时基础层和走路量仍由 setBase / setWalk 决定，现有调用方不受影响。 */
  let semanticEngaged = false
  let semanticBase: string | null = null
  let semanticWeight = 0
  let semanticFrame: SemanticFrame = semantic.getState()
  /** 仅调试：把某个语义姿态钉在满权重（标定手位、定点截图用），不推进包络。 */
  let semanticPin: MotionSemantic | null = null
  const semanticVecA = new THREE.Vector3()
  const semanticVecB = new THREE.Vector3()
  const semanticQuatA = new THREE.Quaternion()
  const semanticQuatB = new THREE.Quaternion()
  /** 走路片段在 timeScale=1 时每秒走过的场景单位（步幅 ÷ 周期），用来对齐实际移动速度。 */
  let walkCycleSpeed = 1.2
  /** 每个步态周期对应的地面距离（米，世界尺度）。里程驱动的唯一标定参数。 */
  let walkStride = 1.6
  /** 每只脚的支撑相曲线：phase 0..1 → 接触 0/1（离线采样片段姿态得到）。 */
  let walkContactL: Float32Array | null = null
  let walkContactR: Float32Array | null = null
  /** 上一帧足锁主人：主人切换时复位左右脚状态，避免陈旧锚点跨模式污染。 */
  let lastFootOwner: string | null = null
  /** 步态相位 0..1（一圈 = 一个周期）。 */
  let walkPhase = 0
  /** 上一帧根节点的水平位置与平滑后的移动速度（场景单位/秒）。 */
  let lastRootX = position.x
  let lastRootZ = position.z
  let walkGroundSpeed = 0
  /** 每根骨骼的 bind 姿态：程序化层「无动画」时的基线，也是 mixer 记下的原始状态。 */
  const bindQuats = new Map<string, THREE.Quaternion>()
  /** 每根骨骼的 bind 位置：还原 bind 时一起还原（只还原旋转会留下上一帧的落脚校正）。 */
  const bindPositions = new Map<string, THREE.Vector3>()
  /** 被动画片段驱动的骨骼名：这些骨骼每帧以动画结果为基线叠加，其余以 bind 为基线。 */
  const clipBones = new Set<string>()
  /** 骨骼名 → 骨骼对象（片段轨道按名字找骨骼）。 */
  const boneObjects = new Map<string, THREE.Bone>()
  // —— 姿态层栈 ——
  // 每帧只有 composeFrame() 调 writePose 写骨骼。生产者（身体/语义/舞蹈）只填姿态缓冲，
  // 它们的签名里没有骨骼参数，所以想"顺手改一下骨骼"都没有入口。
  let rig: PoseRig | null = null
  let clipPose: PoseBuffer | null = null
  let bodyDelta: PoseBuffer | null = null
  let outPose: PoseBuffer | null = null
  let standAbs: PoseBuffer | null = null
  let semPose: PoseBuffer | null = null
  let danceOffset: PoseBuffer | null = null
  let fullMask: BoneMask | null = null
  let danceMask: BoneMask | null = null
  let semMask: BoneMask | null = null
  let semActive = false
  let danceActive = false
  const poseLayers: Layer[] = []
  // 身体状态机：回答"现在在干什么"。它不参与权重计算（权重是包络与交叉淡化），
  // 它负责的是**所有权**——谁能写、谁必须让位，以及基础层该用哪个片段。
  const bodyMachine: BodyMachine = createBodyMachine()
  // —— 观察面 ——
  // 观察面：生产宿主通过事件与快照读内部状态，不用 ?debug 钩子，也不用猜动作时长。
  const listeners = new Map<AvatarEventName, Set<(payload: unknown) => void>>()
  let lastMode: AvatarStateSnapshot['mode'] | null = null
  let lastAction: string | null = null
  let lastReady = false
  let stateRevision = 0

  function snapshot(): AvatarStateSnapshot {
    return {
      ready: standReady,
      mode: bodyMachine.mode,
      pose: bodyMachine.pose,
      action: bodyMachine.action,
      walking: walkShown,
      busy: bodyMachine.mode === 'act' || bodyMachine.mode === 'dance',
      revision: stateRevision,
    }
  }

  function emit<K extends AvatarEventName>(name: K, payload: AvatarEventPayload[K]) {
    const set = listeners.get(name)
    if (!set) return
    for (const cb of [...set]) {
      try { (cb as (p: AvatarEventPayload[K]) => void)(payload) } catch { /* 订阅者出错不能拖垮动画 */ }
    }
  }

  function subscribe<K extends AvatarEventName>(name: K, cb: (payload: AvatarEventPayload[K]) => void) {
    let set = listeners.get(name)
    if (!set) { set = new Set(); listeners.set(name, set) }
    set.add(cb as (payload: unknown) => void)
    return () => { set?.delete(cb as (payload: unknown) => void) }
  }

  /**
   * 每帧在状态机推进之后调用：只在**模式真的变了**时广播。
   * actionEnd 在离开 act 的那一刻触发一次——完成、被打断、被舞蹈顶掉都算"结束"，
   * 宿主据此做编排（"鞠躬播完再切机位"），不用再 setTimeout 猜。
   */
  function publishState() {
    const snap = snapshot()
    if (snap.action && snap.mode === 'act' && snap.action !== lastAction) lastAction = snap.action
    // 就绪也是一次状态变化：宿主与后端都靠它判断"能不能下发"。
    // 少了这一条，页面刷新后 avatar.ready 会一直停在 false（模式没变就没有广播）。
    if (snap.ready !== lastReady) {
      lastReady = snap.ready
      stateRevision += 1
      emit('modeChange', snap)
    }
    if (snap.mode !== lastMode) {
      if (lastMode !== null) {
        stateRevision += 1
        emit('modeChange', snap)
        if (lastAction && snap.mode !== 'act') {
          emit('actionEnd', { action: lastAction, state: snap })
          lastAction = null
        }
      }
      lastMode = snap.mode
    }
  }
  const STAND_OF_PHASE: Record<string, StandPose> = {
    idle: 'idle', listening: 'listen', thinking: 'think', speaking: 'speak', interrupted: 'listen',
  }
  const deltaIndex = new Map<THREE.Object3D, number>()

  /** 把一根骨的旋转偏移写进 bodyDelta（层栈以加法层应用）。 */
  function setDelta(bone: THREE.Object3D | null, q: THREE.Quaternion) {
    if (!bone || !bodyDelta) return
    const i = deltaIndex.get(bone)
    if (i === undefined) return
    const o = i * 4
    bodyDelta.quats[o] = q.x
    bodyDelta.quats[o + 1] = q.y
    bodyDelta.quats[o + 2] = q.z
    bodyDelta.quats[o + 3] = q.w
  }

  /** 建姿态栈：一个 rig、六块缓冲、两张遮罩。 */
  function buildPoseStack() {
    if (!root || boneObjects.size === 0) return
    const names = [...boneObjects.keys()]
    rig = createPoseRig(root, names)
    clipPose = createRigPose(rig)
    bodyDelta = createRigPose(rig)
    outPose = createRigPose(rig)
    standAbs = createRigPose(rig)
    semPose = createRigPose(rig)
    danceOffset = createRigPose(rig)
    fullMask = fullBodyMask(names)
    deltaIndex.clear()
    rig.nodes.forEach((node, i) => { if (node) deltaIndex.set(node as unknown as THREE.Object3D, i) })
    // 绝对站姿 = bind ⊗ RIG_STAND_POSE，舞蹈的 offset 层拿它当 anchor。
    for (const [name, e] of Object.entries(RIG_STAND_POSE)) {
      const bind = bindQuats.get(name)
      if (!bind || !standAbs) continue
      const q = poseFromBind(bind, quatFromEuler(e[0], e[1], e[2]))
      const i = standAbs.bones.indexOf(name)
      if (i < 0) continue
      const o = i * 4
      standAbs.quats[o] = q.x
      standAbs.quats[o + 1] = q.y
      standAbs.quats[o + 2] = q.z
      standAbs.quats[o + 3] = q.w
    }
    danceMask = createMask(Object.fromEntries(DANCE_OWNED_BONES.map((bone) => [bone, 1])))
  }
  /** 动画片段的输出。mixer 只在累计值变化时才写回骨骼；没写时骨骼会停在程序化层上一次的结果上，
   *  所以每帧先把骨骼摆回这份输出、mixer 之后再读回来，程序化层才不会把偏移逐帧累加。 */
  const clipOut = new Map<string, THREE.Quaternion>()
  const clipOutPosition = new Map<string, THREE.Vector3>()
  const noteClipTracks = (clip: THREE.AnimationClip) => {
    for (const track of clip.tracks) {
      const [bone, prop] = track.name.split('.')
      clipBones.add(bone)
      const object = boneObjects.get(bone)
      if (!object) continue
      if (prop === 'quaternion' && !clipOut.has(bone)) clipOut.set(bone, object.quaternion.clone())
      else if (prop === 'position' && !clipOutPosition.has(bone)) clipOutPosition.set(bone, object.position.clone())
    }
  }
  /** mixer 之前：把被片段驱动的骨骼摆回上一次的动画输出，去掉程序化层的叠加。 */
  function primeClipBones() {
    for (const [bone, out] of clipOut) {
      const object = boneObjects.get(bone)
      if (object) object.quaternion.copy(out)
    }
    for (const [bone, out] of clipOutPosition) {
      const object = boneObjects.get(bone)
      if (object) object.position.copy(out)
    }
  }
  /** mixer 之后：记下动画输出（mixer 没写回时保持上一次的值）。 */
  function captureClipBones() {
    for (const [bone, out] of clipOut) {
      const object = boneObjects.get(bone)
      if (object) out.copy(object.quaternion)
    }
    for (const [bone, out] of clipOutPosition) {
      const object = boneObjects.get(bone)
      if (object) out.copy(object.position)
    }
  }
  /** 程序化层写回的骨骼与它当前的基线（每帧由 refreshBases 刷新）。 */
  const layers: [THREE.Object3D | null, THREE.Quaternion | null][] = []
  let head: THREE.Object3D | null = null
  let neck: THREE.Object3D | null = null
  let spine: THREE.Object3D | null = null
  let spine1: THREE.Object3D | null = null
  let hips: THREE.Object3D | null = null
  let leftArm: THREE.Object3D | null = null
  let rightArm: THREE.Object3D | null = null
  let leftForeArm: THREE.Object3D | null = null
  let rightForeArm: THREE.Object3D | null = null
  let leftUpLeg: THREE.Object3D | null = null
  let rightUpLeg: THREE.Object3D | null = null
  let leftLeg: THREE.Object3D | null = null
  let rightLeg: THREE.Object3D | null = null
  let leftFoot: THREE.Object3D | null = null
  let rightFoot: THREE.Object3D | null = null
  // 趾骨：足锁锁的是趾（脚掌前缘），不是整只脚。模型没有趾骨时退回脚踝。
  let leftToe: THREE.Object3D | null = null
  let rightToe: THREE.Object3D | null = null
  let baseHead: THREE.Quaternion | null = null
  let baseNeck: THREE.Quaternion | null = null
  let baseSpine: THREE.Quaternion | null = null
  let baseSpine1: THREE.Quaternion | null = null
  let baseHips: THREE.Quaternion | null = null
  let baseHipsPosition: THREE.Vector3 | null = null
  let baseLeftArm: THREE.Quaternion | null = null
  let baseRightArm: THREE.Quaternion | null = null
  let baseLeftForeArm: THREE.Quaternion | null = null
  let baseRightForeArm: THREE.Quaternion | null = null
  let baseLeftUpLeg: THREE.Quaternion | null = null
  let baseRightUpLeg: THREE.Quaternion | null = null
  let baseLeftLeg: THREE.Quaternion | null = null
  let baseRightLeg: THREE.Quaternion | null = null
  let baseLeftFoot: THREE.Quaternion | null = null
  let baseRightFoot: THREE.Quaternion | null = null

  let nextBlink = 2.4
  let blinkStarted = -1
  let nextWink = 6.0
  let winkSide: 'left' | 'right' = 'left'
  let winkStarted = -1

  const morphIndices = new Map<string, { mesh: THREE.Mesh; index: number }[]>()
  const outfitMeshes = new Map<string, THREE.Mesh>()
  const target = new THREE.Quaternion()
  const euler = new THREE.Euler()
  const eyeWorld = new THREE.Vector3()

  // 手指关节（每指 4 节），用于手势。
  const fingers: Record<string, THREE.Object3D[]> = {}
  const fingerBase: Record<string, THREE.Quaternion[]> = {}
  const fingerBind: Record<string, THREE.Quaternion[]> = {}
  const FINGER_NAMES = ['Thumb', 'Index', 'Middle', 'Ring', 'Pinky']

  // 换装缓存：原贴图（每次从原图生成变体，避免反复叠加失真）。
  const originalMaps = new Map<string, THREE.Texture>()
  // 程序化生成的 CanvasTexture 集合：换装/换肤色替换贴图时，把旧的生成纹理 dispose，避免 GPU 显存泄漏。
  const generatedMaps = new Set<THREE.Texture>()
  let pendingOutfit: OutfitVariant = 'studio'
  // 肤色缓存：皮肤原贴图（脸 + 身体），独立于服装贴图缓存。
  const skinOriginalMaps = new Map<string, THREE.Texture>()
  // 体型缓存：受控骨骼的 bind pose scale。
  const boneBaseScales = new Map<string, THREE.Vector3>()
  let pendingBodyShape: BodyShape = 'standard'
  let pendingSkinTone: SkinTone = 'natural'

  /** 释放程序化生成的贴图；原贴图（不在 generatedMaps 里）不受影响。 */
  function releaseMap(texture: THREE.Texture | null | undefined) {
    if (texture && generatedMaps.has(texture)) {
      generatedMaps.delete(texture)
      texture.dispose()
    }
  }

  function morph(name: string, value: number) {
    const targets = morphIndices.get(name)
    if (!targets) return
    for (const { mesh, index } of targets) {
      if (mesh.morphTargetInfluences) {
        mesh.morphTargetInfluences[index] = THREE.MathUtils.clamp(value, 0, 1)
      }
    }
  }

  // -------------------------------------------------------------------------
  // 材质细化：按 material.name 把关键材质升级为物理材质（皮肤光泽/眼睛高光/眼镜反光）。
  // 用「找材质 → 升级 → 全模型替换引用」的方式，正确处理共享材质（如左右眼共用 Wolf3D_Eye）。
  // -------------------------------------------------------------------------
  function upgradeByMaterial(matName: string, makeMat: (old: THREE.MeshStandardMaterial) => THREE.MeshPhysicalMaterial) {
    let old: THREE.MeshStandardMaterial | null = null
    model?.traverse((item) => {
      if (!old && item instanceof THREE.Mesh && (item.material as THREE.MeshStandardMaterial).name === matName) {
        old = item.material as THREE.MeshStandardMaterial
      }
    })
    if (!old) return
    const mat = makeMat(old)
    model?.traverse((item) => {
      if (item instanceof THREE.Mesh && item.material === old) item.material = mat
    })
    ;(old as THREE.MeshStandardMaterial).dispose()
  }

  function copyTextures(dst: THREE.MeshPhysicalMaterial, src: THREE.MeshStandardMaterial) {
    dst.name = src.name
    dst.color.copy(src.color)
    if (src.map) dst.map = src.map
    if (src.normalMap) dst.normalMap = src.normalMap
    if (src.roughnessMap) dst.roughnessMap = src.roughnessMap
    if (src.metalnessMap) dst.metalnessMap = src.metalnessMap
    if (src.aoMap) dst.aoMap = src.aoMap
    dst.roughness = src.roughness
    dst.metalness = src.metalness
  }

  function polishMaterials() {
    // —— 皮肤（Wolf3D_Skin）：写实关键 ——
    // 真人的皮肤不是不透明塑料，而是「半透明 + 次表面散射（SSS）」：
    // 光打进表皮，在真皮层被血液吸收、再偏红地透出来，耳垂/鼻翼/指尖尤其明显。
    // three 没有内置 BSSRDF，用 transmission(透射) + attenuationColor(衰减色) 做近似，
    // 配合 sheen(表面绒毛散射) 柔化高光，去掉 CG 塑料感。
    upgradeByMaterial('Wolf3D_Skin', (old) => {
      const mat = new THREE.MeshPhysicalMaterial()
      copyTextures(mat, old)
      // 次表面散射近似：透射进来的光被血液「吃掉」后偏红地渗出。
      mat.transmission = 0.18           // 透射强度：低值即可，太高会透出内部几何
      mat.thickness = 1.0               // 表观厚度（皮肤薄，数值小）
      mat.attenuationColor = new THREE.Color('#7d1118') // 深红：血液/真皮层吸收色
      mat.attenuationDistance = 0.6     // 光在介质里的平均穿透距离，越小红得越重
      // 表面绒毛散射：柔化高光、给皮肤一层暖调，是「真皮感」的主要来源。
      mat.sheen = 0.75
      mat.sheenColor = new THREE.Color('#ffe0d0')
      mat.sheenRoughness = 0.5
      // 皮肤 Fresnel：F0≈0.028，高光偏白、强度温和，不油腻。
      mat.specularIntensity = 0.4
      mat.specularColor = new THREE.Color('#ffffff')
      mat.ior = 1.4
      mat.roughness = Math.max(old.roughness, 0.62)
      return mat
    })
    // —— 眼球（Wolf3D_Eye）：角膜是湿润的曲面，高光要锐、要有折射感。 ——
    upgradeByMaterial('Wolf3D_Eye', (old) => {
      const mat = new THREE.MeshPhysicalMaterial()
      copyTextures(mat, old)
      mat.ior = 1.4                  // 角膜折射率
      mat.clearcoat = 1.0            // 覆盖一层「泪膜」清漆
      mat.clearcoatRoughness = 0.06  // 更锐的高光（原 0.12 偏糊）
      mat.roughness = 0.1
      mat.specularIntensity = 0.95   // 眼球高光接近全反射
      mat.specularColor = new THREE.Color('#ffffff')
      return mat
    })
    upgradeByMaterial('Wolf3D_Glasses', (old) => {
      const mat = new THREE.MeshPhysicalMaterial()
      copyTextures(mat, old)
      mat.clearcoat = 1.0
      mat.clearcoatRoughness = 0.2
      mat.roughness = 0.25
      mat.metalness = 0.4
      return mat
    })
    // —— 头发（Wolf3D_Hair）：发丝有各向异性的条状高光，标准材质没有 anisotropy，
    // 用 sheen 模拟发丝的柔光 + 适度 specular 提升层次。 ——
    upgradeByMaterial('Wolf3D_Hair', (old) => {
      const mat = new THREE.MeshPhysicalMaterial()
      copyTextures(mat, old)
      mat.sheen = 0.7
      mat.sheenColor = new THREE.Color('#ffffff')
      mat.sheenRoughness = 0.35
      mat.roughness = 0.45
      mat.specularIntensity = 0.5
      mat.specularColor = new THREE.Color('#ffffff')
      return mat
    })
  }

  // -------------------------------------------------------------------------
  // 服装换装：程序化换色 + 图案（格纹/条纹）。
  // -------------------------------------------------------------------------
  function applyOutfit(variant: OutfitVariant) {
    const style = OUTFITS[variant]
    if (!style) return
    const setMap = (meshName: string, tint: { hue: number; sat: number; light: number } | undefined, pattern: boolean) => {
      const mesh = outfitMeshes.get(meshName)
      if (!mesh) return
      const mat = mesh.material as THREE.MeshStandardMaterial
      if (!originalMaps.has(meshName)) originalMaps.set(meshName, mat.map as THREE.Texture)
      const src = originalMaps.get(meshName)
      if (!src?.image) return
      // classic（无 tint 无 pattern）直接恢复原贴图，避免无谓的 canvas 重绘。
      if (!tint && !pattern) {
        releaseMap(mat.map)
        mat.map = src
        mat.needsUpdate = true
        return
      }
      const tex = transformTexture(src, (ctx, w, h) => {
        if (tint) recolor(ctx, w, h, tint.hue, tint.sat, tint.light)
        if (pattern && style.pattern === 'plaid') drawPlaid(ctx, w, h, style.patternColor || '#c0392b')
        if (pattern && style.pattern === 'stripe') drawStripes(ctx, w, h, style.patternColor || '#ffffff')
      })
      releaseMap(mat.map)
      mat.map = tex
      mat.needsUpdate = true
    }
    setMap('Wolf3D_Outfit_Top', style.top, false)
    setMap('Wolf3D_Outfit_Bottom', style.bottom, true)
    setMap('Wolf3D_Outfit_Footwear', style.footwear, false)
    setMap('Wolf3D_Hair', style.hair, false)
  }

  function transformTexture(src: THREE.Texture, paint: (ctx: CanvasRenderingContext2D, w: number, h: number) => void): THREE.Texture {
    const img = src.image as HTMLImageElement
    const canvas = document.createElement('canvas')
    canvas.width = img.width || 1024
    canvas.height = img.height || 1024
    const ctx = canvas.getContext('2d')!
    ctx.drawImage(img, 0, 0)
    paint(ctx, canvas.width, canvas.height)
    const tex = new THREE.CanvasTexture(canvas)
    tex.colorSpace = THREE.SRGBColorSpace
    tex.flipY = src.flipY
    tex.wrapS = src.wrapS
    tex.wrapT = src.wrapT
    tex.repeat.copy(src.repeat)
    tex.offset.copy(src.offset)
    tex.anisotropy = src.anisotropy
    generatedMaps.add(tex)
    return tex
  }

  function recolor(ctx: CanvasRenderingContext2D, w: number, h: number, hue: number, sat: number, light: number) {
    if (hue === 0 && sat === 1 && light === 1) return
    const tmp = document.createElement('canvas')
    tmp.width = w
    tmp.height = h
    const tctx = tmp.getContext('2d')!
    tctx.filter = `hue-rotate(${hue}deg) saturate(${sat}) brightness(${light})`
    tctx.drawImage(ctx.canvas, 0, 0)
    ctx.clearRect(0, 0, w, h)
    ctx.drawImage(tmp, 0, 0)
  }

  function drawPlaid(ctx: CanvasRenderingContext2D, w: number, h: number, color: string) {
    // 苏格兰格纹：粗细不一的横竖线，半透明叠加，保留原贴图明暗。
    const cell = Math.max(24, Math.round(w / 22))
    ctx.save()
    ctx.globalAlpha = 0.42
    ctx.fillStyle = color
    for (let x = 0; x < w; x += cell) ctx.fillRect(x, 0, cell * 0.42, h)
    for (let y = 0; y < h; y += cell) ctx.fillRect(0, y, w, cell * 0.42)
    ctx.globalAlpha = 0.24
    for (let x = 0; x < w; x += cell * 3) ctx.fillRect(x, 0, cell * 0.16, h)
    for (let y = 0; y < h; y += cell * 3) ctx.fillRect(0, y, w, cell * 0.16)
    ctx.restore()
  }

  function drawStripes(ctx: CanvasRenderingContext2D, w: number, h: number, color: string) {
    const band = Math.max(18, Math.round(h / 16))
    ctx.save()
    ctx.globalAlpha = 0.28
    ctx.fillStyle = color
    for (let y = 0; y < h; y += band * 2) ctx.fillRect(0, y, w, band)
    ctx.restore()
  }

  // -------------------------------------------------------------------------
  // 体型：骨骼 scale（改身高/肩宽/躯干）。切换时先恢复 bind pose 再应用，避免叠加。
  // -------------------------------------------------------------------------
  function captureBodyBones() {
    for (const name of BODY_BONE_NAMES) {
      const bone = root.getObjectByName(name)
      if (bone) boneBaseScales.set(name, bone.scale.clone())
    }
  }

  function applyBodyShape(shape: BodyShape) {
    for (const [name, base] of boneBaseScales) {
      const bone = root.getObjectByName(name)
      if (bone) bone.scale.copy(base)
    }
    const edits = BODY_SHAPES[shape]
    for (const [name, s] of Object.entries(edits)) {
      const bone = root.getObjectByName(name)
      if (bone) bone.scale.set(s[0], s[1], s[2])
    }
  }

  // -------------------------------------------------------------------------
  // 肤色：对脸（Wolf3D_Head）+ 身体（Wolf3D_Body）两张皮肤贴图做色调调整。
  // -------------------------------------------------------------------------
  function applySkinTone(tone: SkinTone) {
    const tint = SKIN_TONES[tone]
    for (const meshName of ['Wolf3D_Head', 'Wolf3D_Body']) {
      const mesh = outfitMeshes.get(meshName)
      if (!mesh) continue
      const mat = mesh.material as THREE.MeshStandardMaterial
      if (!skinOriginalMaps.has(meshName)) skinOriginalMaps.set(meshName, mat.map as THREE.Texture)
      const src = skinOriginalMaps.get(meshName)
      if (!src?.image) continue
      if (tone === 'natural') {
        releaseMap(mat.map)
        mat.map = src
        mat.needsUpdate = true
        continue
      }
      const tex = transformTexture(src, (ctx, w, h) => {
        recolor(ctx, w, h, tint.hue, tint.sat, tint.light)
      })
      releaseMap(mat.map)
      mat.map = tex
      mat.needsUpdate = true
    }
  }

  // -------------------------------------------------------------------------
  // 手势：手指骨骼弯曲。
  // -------------------------------------------------------------------------
  /** 每根手指当前的弯曲量：换手势时逐指阻尼逼近，拇指最快、小指最慢，五指错开到位。 */
  const fingerCurl = new Map<string, number>()
  const FINGER_RATE: Record<string, number> = { Thumb: 16, Index: 14, Middle: 12, Ring: 10, Pinky: 8 }

  function applyHandPose(hand: 'Left' | 'Right', pose: HandPose, strength: number, delta: number) {
    for (const finger of FINGER_NAMES) {
      const joints = fingers[hand + finger]
      const bases = fingerBase[hand + finger]
      if (!joints || !bases) continue
      let curl = 0
      if (pose === 'fist') curl = 1.0
      else if (pose === 'point') curl = finger === 'Index' ? 0.15 : 0.85
      else if (pose === 'grasp') curl = finger === 'Thumb' ? 0.6 : 0.35
      else if (pose === 'open') curl = 0.05
      else curl = 0.25 // relax：自然微弯
      // 手指各节弯曲：近端大、远端小，模拟真实握拳。
      const per = finger === 'Thumb' ? [0.0, 0.5, 0.35, 0.25] : [0.45, 0.35, 0.22, 0.12]
      const key = hand + finger
      const wanted = curl * strength
      const current = fingerCurl.get(key) ?? wanted
      const shown = THREE.MathUtils.damp(current, wanted, FINGER_RATE[finger] ?? 12, delta)
      fingerCurl.set(key, shown)
      joints.forEach((joint, i) => {
        const base = bases[i]
        if (!base) return
        const angle = -shown * per[i]
        target.setFromEuler(euler.set(angle, 0, 0))
        joint.quaternion.copy(base).multiply(target)
      })
    }
  }

  function setupHands() {
    for (const side of ['Left', 'Right']) {
      for (const finger of FINGER_NAMES) {
        const key = side + finger
        fingers[key] = []
        fingerBase[key] = []
        fingerBind[key] = []
        for (let i = 1; i <= 4; i += 1) {
          const joint = root.getObjectByName(`${side}Hand${finger}${i}`)
          if (joint) {
            fingers[key].push(joint)
            fingerBase[key].push(joint.quaternion.clone())
            fingerBind[key].push(joint.quaternion.clone())
          }
        }
      }
    }
  }

  // -------------------------------------------------------------------------
  // bind 快照 / 基线刷新
  // -------------------------------------------------------------------------
  function captureBind() {
    model?.traverse((item) => {
      if (item instanceof THREE.Bone) {
        bindQuats.set(item.name, item.quaternion.clone())
        bindPositions.set(item.name, item.position.clone())
        boneObjects.set(item.name, item)
      }
    })
  }

  /** 把所有骨骼还原到 bind：mixer 在动作第一次 play 时快照「原始状态」，必须先还原。 */
  function restoreBind() {
    model?.traverse((item) => {
      const bind = bindQuats.get(item.name)
      if (bind) item.quaternion.copy(bind)
      const bindPosition = bindPositions.get(item.name)
      if (bindPosition) item.position.copy(bindPosition)
    })
    // 动画输出也要跟着回到 bind，否则下一帧会被摆回旧值。
    for (const [bone, out] of clipOut) {
      const object = boneObjects.get(bone)
      if (object) out.copy(object.quaternion)
    }
    for (const [bone, out] of clipOutPosition) {
      const object = boneObjects.get(bone)
      if (object) out.copy(object.position)
    }
  }

  function collectLayers() {
    layers.push(
      [head, baseHead], [neck, baseNeck], [spine, baseSpine], [spine1, baseSpine1], [hips, baseHips],
      [leftArm, baseLeftArm], [rightArm, baseRightArm], [leftForeArm, baseLeftForeArm], [rightForeArm, baseRightForeArm],
      [leftUpLeg, baseLeftUpLeg], [rightUpLeg, baseRightUpLeg], [leftLeg, baseLeftLeg], [rightLeg, baseRightLeg],
      [leftFoot, baseLeftFoot], [rightFoot, baseRightFoot],
    )
  }

  /** 动画跑完后刷新程序化层的基线：有动画的骨骼取动画结果，其余回到 bind。 */
  function refreshBases() {
    for (const [bone, base] of layers) {
      if (!bone || !base) continue
      const bind = bindQuats.get(bone.name)
      if (clipBones.has(bone.name)) base.copy(bone.quaternion)
      else if (bind) base.copy(bind)
    }
    for (const key of Object.keys(fingers)) {
      const joints = fingers[key]
      const bases = fingerBase[key]
      const binds = fingerBind[key]
      if (!joints || !bases || !binds) continue
      joints.forEach((joint, i) => {
        const bind = binds[i]
        const base = bases[i]
        if (!bind || !base) return
        if (clipBones.has(joint.name)) base.copy(joint.quaternion)
        else base.copy(bind)
      })
    }
  }

  // -------------------------------------------------------------------------
  // idle 动画：按本模型骨骼约定在代码里烘焙关键帧，不依赖外部片段。
  // 每条轨道都是「bind 姿态 × 偏移」的绝对四元数，与程序化层同一套约定，
  // 所以天然对得上骨架；以后换成外部录制的 idle，只需换掉这个片段。
  // -------------------------------------------------------------------------
  const IDLE_SECONDS = 12
  const IDLE_FPS = 15

  function buildIdleClip(): THREE.AnimationClip {
    const times: number[] = []
    for (let i = 0; i <= IDLE_SECONDS * IDLE_FPS; i += 1) times.push(i / IDLE_FPS)
    const tracks: THREE.KeyframeTrack[] = []
    const euler = new THREE.Euler()
    const delta = new THREE.Quaternion()
    const out = new THREE.Quaternion()
    const key = (bone: string, fn: (t: number, e: THREE.Euler) => void) => {
      const bind = bindQuats.get(bone)
      if (!bind) return
      const values = new Float32Array(times.length * 4)
      times.forEach((t, i) => {
        euler.set(0, 0, 0)
        fn(t, euler)
        delta.setFromEuler(euler)
        out.copy(bind).multiply(delta)
        values[i * 4] = out.x
        values[i * 4 + 1] = out.y
        values[i * 4 + 2] = out.z
        values[i * 4 + 3] = out.w
      })
      tracks.push(new THREE.QuaternionKeyframeTrack(`${bone}.quaternion`, times, values))
    }
    // 12 秒循环：呼吸 3 次（4 秒一次）、重心 1 次、手臂微漂 2 次（错相）。
    // 叠一个二倍频（整数倍才能首尾接上），纯正弦看起来像钟摆。
    const wave = (t: number, cycles: number, phase = 0) => {
      const x = (t / IDLE_SECONDS) * Math.PI * 2 * cycles + phase
      return (Math.sin(x) + 0.28 * Math.sin(2 * x + 1.1)) / 1.28
    }
    const breath = (t: number) => wave(t, 3)
    const sway = (t: number) => wave(t, 1)
    const drift = (t: number) => wave(t, 2, 0.7)

    // 站姿本身来自契约里的 RIG_STAND_POSE（主持人站姿：双手自然下垂在体侧、掌心朝大腿），
    // 这里只叠呼吸 / 重心 / 手臂微漂。站姿只有一份，动作层接管骨骼时也往它收敛。
    const stand = (bone: string) => RIG_STAND_POSE[bone] || [0, 0, 0]
    // 幅度比动作层小一个量级：呼吸可见，但不会和手势抢。
    key('LeftShoulder', (t, e) => { const s = stand('LeftShoulder'); e.x = s[0] - breath(t) * 0.020; e.z = s[2] })
    key('RightShoulder', (t, e) => { const s = stand('RightShoulder'); e.x = s[0] - breath(t) * 0.020; e.z = s[2] })
    key('LeftArm', (t, e) => { const s = stand('LeftArm'); e.x = s[0] + drift(t) * 0.018 + sway(t) * 0.008; e.y = s[1]; e.z = s[2] + breath(t) * 0.010 })
    key('RightArm', (t, e) => { const s = stand('RightArm'); e.x = s[0] - drift(t) * 0.018 - sway(t) * 0.008; e.y = s[1]; e.z = s[2] - breath(t) * 0.010 })
    key('LeftForeArm', (t, e) => { const s = stand('LeftForeArm'); e.x = s[0] + drift(t) * 0.020; e.y = s[1]; e.z = s[2] + breath(t) * 0.012 + sway(t) * 0.014 })
    key('RightForeArm', (t, e) => { const s = stand('RightForeArm'); e.x = s[0] - drift(t) * 0.020; e.y = s[1]; e.z = s[2] - breath(t) * 0.012 + sway(t) * 0.014 })
    key('LeftHand', (_t, e) => { const s = stand('LeftHand'); e.x = s[0]; e.y = s[1]; e.z = s[2] })
    key('RightHand', (_t, e) => { const s = stand('RightHand'); e.x = s[0]; e.y = s[1]; e.z = s[2] })
    key('LeftUpLeg', (_t, e) => { const s = stand('LeftUpLeg'); e.x = s[0]; e.y = s[1]; e.z = s[2] })
    key('RightUpLeg', (_t, e) => { const s = stand('RightUpLeg'); e.x = s[0]; e.y = s[1]; e.z = s[2] })
    key('Spine', (t, e) => { const s = stand('Spine'); e.x = s[0] + breath(t) * 0.008; e.z = -sway(t) * 0.010 })
    key('Spine1', (t, e) => { const s = stand('Spine1'); e.x = s[0] + breath(t) * 0.009; e.y = s[1] + sway(t) * 0.012 })
    key('Spine2', (t, e) => { const s = stand('Spine2'); e.x = s[0] + breath(t) * 0.012; e.z = -sway(t) * 0.012 })
    key('Hips', (t, e) => { const s = stand('Hips'); e.y = s[1] - sway(t) * 0.016; e.z = s[2] + sway(t) * 0.018 })
    key('Neck', (_t, e) => { const s = stand('Neck'); e.x = s[0]; e.y = s[1]; e.z = s[2] })
    key('Head', (_t, e) => { const s = stand('Head'); e.x = s[0]; e.y = s[1]; e.z = s[2] })
    return new THREE.AnimationClip('studio-idle', IDLE_SECONDS, tracks)
  }

  /**
   * 注册一个基础层片段。注册前把骨骼还原到 bind：mixer 在动作第一次 play 时快照「原始状态」，
   * 不还原的话程序化层已经写进去的偏移会被当成原始值。
   */
  function registerBaseClip(name: string, clip: THREE.AnimationClip, weight = 0, loop = true): THREE.AnimationAction | null {
    if (!model) return null
    restoreBind()
    mixer = mixer || new THREE.AnimationMixer(model)
    const action = mixer.clipAction(clip)
    // 一次性片段播完停在末帧（clampWhenFinished），等 setBase 淡走；循环片段一直转。
    action.setLoop(loop ? THREE.LoopRepeat : THREE.LoopOnce, loop ? Infinity : 1)
    action.clampWhenFinished = !loop
    action.setEffectiveWeight(weight)
    action.setEffectiveTimeScale(1)
    action.play()
    noteClipTracks(clip)
    baseClips.set(name, { action, weight, loop })
    return action
  }

  /**
   * 重建基础动作：three.js 对绑定失败的轨道是静默跳过的，而动作在模型/片段就绪顺序
   * 不同的情况下可能绑不上（实测约一半的启动里 idle 的手骨轨道没有生效，骨骼被
   * primeClipBones 永久冻在 bind）。这里在所有片段都注册完之后统一重建一次，
   * 强制重新解析绑定；重建前后权重与循环方式保持不变。
   */
  function rebindBaseClips() {
    if (!model) return
    // 只重置动作不够：three.js 把"骨骼名 → 绑定"缓存在 mixer 上，绑定失败也会缓存，
    // 换掉整个 mixer 才能保证所有轨道重新解析一次。
    const entries = [...baseClips.entries()].map(([name, e]) => ({
      name, clip: e.action.getClip(), weight: e.weight, loop: e.loop,
    }))
    if (mixer) { mixer.stopAllAction(); mixer.uncacheRoot(model) }
    mixer = new THREE.AnimationMixer(model)
    baseClips.clear()
    for (const e of entries) registerBaseClip(e.name, e.clip, e.weight, e.loop)
    // 所有缓存的 action 引用都要跟着换——只换 idle 的话，walk 会指着旧 mixer 上的
    // 废动作：手动设 time / paused 全部无效，mixer 实际按时钟播另一份。
    idleAction = baseClips.get('idle')?.action ?? null
    walkAction = baseClips.get('walk')?.action ?? null
  }


  /**
   * 交叉淡入到某个基础片段（duration 秒）并停在上面；传 'auto' 则淡回「idle ↔ walk 自动混合」。
   * 不认识的片段名返回 false。
   */
  function setBase(name: string, duration = 0.4): boolean {
    if (name !== 'auto' && !baseClips.has(name)) return false
    // 一次性片段注册后权重一直是 0，mixer 照样推进它，早就播完并停在末帧（clampWhenFinished → paused）。
    // 重新激活时必须 reset，否则切过去只会看到末帧、不会重播。
    const target = baseClips.get(name)
    if (target && !target.loop) {
      target.action.reset()
      target.action.play()
    }
    const from = new Map<string, number>()
    for (const [key, entry] of baseClips) from.set(key, entry.weight)
    baseFade = { to: name, from, t: 0, duration: Math.max(duration, 0.01) }
    baseAuto = name === 'auto'
    return true
  }

  // -------------------------------------------------------------------------
  // UAL 片段（Quaternius Universal Animation Library，CC0）：离线重定向后烘焙成 ual-clips.bin，
  // 这里按需造成 AnimationClip 注册进基础层。每条轨道都是骨骼的绝对局部旋转、髋骨位置是
  // 髋骨父节点的局部单位，与 idle / walk 片段同一套约定；手指不烘焙，仍由程序化层负责。
  // -------------------------------------------------------------------------
  let ualState: { loaded: boolean; clips: string[]; error: string | null } = { loaded: false, clips: [], error: null }

  function buildUalClip(data: UalClipData, bones: string[], fps: number, prefix: string): THREE.AnimationClip {
    const times = ualClipTimes(data, fps)
    const tracks: THREE.KeyframeTrack[] = []
    const boneCount = bones.length
    for (let b = 0; b < boneCount; b += 1) {
      const values = new Float32Array(data.frames * 4)
      for (let frame = 0; frame < data.frames; frame += 1) {
        const src = (frame * boneCount + b) * 4
        values[frame * 4] = data.quaternions[src]
        values[frame * 4 + 1] = data.quaternions[src + 1]
        values[frame * 4 + 2] = data.quaternions[src + 2]
        values[frame * 4 + 3] = data.quaternions[src + 3]
      }
      tracks.push(new THREE.QuaternionKeyframeTrack(`${bones[b]}.quaternion`, times, values))
    }
    tracks.push(new THREE.VectorKeyframeTrack('Hips.position', times, data.hipsPositions))
    return new THREE.AnimationClip(prefix + data.name, data.duration, tracks)
  }

  /** UAL 片段来源：UAL1 / UAL2 都是 CC0、骨架相同，片段名会重名（A_TPose），靠各自的前缀区分。 */
  const UAL_SOURCES = ['/avatars/ual-clips.bin', '/avatars/ual2-clips.bin']

  /** 加载并注册全部 UAL 片段；单个来源失败只记录并报警，不能让模型本身加载失败。 */
  async function loadUalClips(): Promise<void> {
    const loaded: string[] = []
    const errors: string[] = []
    for (const url of UAL_SOURCES) {
      try {
        const response = await fetch(url)
        if (!response.ok) throw new Error('HTTP ' + response.status)
        const set = parseUalClips(await response.arrayBuffer())
        for (const data of set.clips) {
          registerBaseClip(set.prefix + data.name, buildUalClip(data, set.bones, set.fps, set.prefix), 0, data.loop)
        }
        loaded.push(...set.clips.map((clip) => set.prefix + clip.name))
      } catch (cause) {
        errors.push(url + '：' + String(cause))
        console.error('[avatar] UAL 片段加载失败：', url, cause)
      }
    }
    ualState = { loaded: loaded.length > 0, clips: loaded, error: errors.length ? errors.join(' | ') : null }
  }

  function startIdle() {
    if (!model) return
    const clip = buildIdleClip()
    if (!clip.tracks.length) return
    idleAction = registerBaseClip('idle', clip, 1)
  }

  // 站姿（RIG_STAND_POSE）要先采到，才能做"片段→站姿"标定。
  // FBX 比 GLB 小得多，通常会先加载完，所以这里要等一下就绪信号。
  let standReady = false
  let pendingWalk: { clip: THREE.AnimationClip; stride: number } | null = null

  function setupWalkClip() {
    if (!model) return
    void walkClipPromise.then((fbx) => {
      if (!model || !fbx || !fbx.animations.length) return
      const clip = fbx.animations[0]
      // 片段用 Mixamo 命名（mixamorigHips…），本模型骨骼没有这个前缀，剥掉才绑得上。
      for (const track of clip.tracks) track.name = track.name.replace(/^mixamorig/, '')
      // 髋部位移是厘米，而且带前向根运动（每周期约 1.6m）：换算到本模型单位，
      // 保留上下起伏与左右重心摆动，去掉前向位移（人物由场景代码移动）。
      let strideDistance = 0
      const hipsTrack = clip.tracks.find((track) => track.name === 'Hips.position')
      if (hipsTrack) {
        const values = hipsTrack.values as Float32Array
        const frames = Math.max(1, values.length / 3)
        const restY = fbx.getObjectByName('mixamorigHips')?.position.y || 0
        let sumX = 0
        let minZ = Infinity
        let maxZ = -Infinity
        for (let i = 0; i < values.length; i += 3) {
          sumX += values[i]
          minZ = Math.min(minZ, values[i + 2])
          maxZ = Math.max(maxZ, values[i + 2])
        }
        const scale = baseHipsPosition && restY > 1e-6 ? baseHipsPosition.y / restY : 0.01
        const avgX = sumX / frames
        strideDistance = (maxZ - minZ) * scale
        const baseX = baseHipsPosition?.x ?? 0
        const baseY = baseHipsPosition?.y ?? restY * scale
        const baseZ = baseHipsPosition?.z ?? 0
        for (let i = 0; i < values.length; i += 3) {
          values[i] = baseX + (values[i] - avgX) * scale
          values[i + 1] = baseY + (values[i + 1] - restY) * scale
          values[i + 2] = baseZ
        }
      }
      pendingWalk = { clip, stride: strideDistance }
      registerWalkIfReady()
    })
  }

  /**
   * 离线采样走路片段的脚趾世界 Y，推导支撑相。片段无脚位置轨道，只能演一遍读世界 Y。
   */
  function sampleWalkContact(clip: THREE.AnimationClip, samples = 64) {
    if (!walkAction || !leftToe || !rightToe || !mixer) return null
    const idle = baseClips.get('idle')
    const savedPaused = walkAction.paused
    const savedTime = walkAction.time
    const savedWeight = walkAction.getEffectiveWeight()
    const savedIdle = idle ? idle.action.getEffectiveWeight() : 0
    walkAction.paused = false
    walkAction.setEffectiveWeight(1)
    if (idle) idle.action.setEffectiveWeight(0)
    const ysL = new Float32Array(samples)
    const ysR = new Float32Array(samples)
    const probe = new THREE.Vector3()
    for (let s = 0; s < samples; s += 1) {
      walkAction.time = (s / samples) * clip.duration
      mixer.update(0)
      root.updateMatrixWorld(true)
      leftToe.getWorldPosition(probe); ysL[s] = probe.y
      rightToe.getWorldPosition(probe); ysR[s] = probe.y
    }
    walkAction.time = savedTime
    walkAction.paused = savedPaused
    walkAction.setEffectiveWeight(savedWeight)
    if (idle) idle.action.setEffectiveWeight(savedIdle)
    mixer.update(0); root.updateMatrixWorld(true)
    const minL = Math.min(...ysL); const minR = Math.min(...ysR)
    const margin = 0.03
    const cL = new Float32Array(samples); const cR = new Float32Array(samples)
    for (let s = 0; s < samples; s += 1) {
      cL[s] = ysL[s] < minL + margin ? 1 : 0
      cR[s] = ysR[s] < minR + margin ? 1 : 0
    }
    return { left: cL, right: cR }
  }

  /** 相位 → 接触（0/1）。 */
  function supportAt(table: Float32Array, phase: number): number {
    const n = table.length
    const s = ((phase % 1) + 1) % 1
    return table[Math.min(n - 1, Math.floor(s * n))]
  }

  /** 站姿与片段都就绪时，做标定并注册成基础片段。 */
  function registerWalkIfReady() {
    if (!standReady || !pendingWalk || walkAction) return
    const { clip, stride } = pendingWalk
    pendingWalk = null
    calibrateClipToStand(clip)
    // mixer 在动作第一次 play 时快照「原始状态」：先把骨骼还原到 bind，
    // 否则程序化层已经写进去的偏移会被当成原始值，权重 0 时会被叠加两次。
    // stride 已经换算到世界尺度（baseHipsPosition 取自骨骼，含模型缩放），
    // 这里不能再乘缩放——多乘一次会让片段被放慢，脚就拖在地上打滑。
    walkStride = Math.max(stride, 0.6)
    walkCycleSpeed = clip.duration > 0 ? walkStride / clip.duration : 1.2
    // 时间缩放不在这里设：步态走里程驱动，每帧在 updateBaseLayer 里把它钉成 0。
    walkAction = registerBaseClip('walk', clip, 0)
    const contact = sampleWalkContact(clip)
    if (contact) { walkContactL = contact.left; walkContactR = contact.right }
  }

  // 只对上半身做标定：腿/髋的平均姿态本来就该接近站姿，强拉会改掉步态。
  const CLIP_STAND_BONES = new Set([
    'Spine', 'Spine1', 'Spine2', 'Neck', 'Head',
    'LeftShoulder', 'RightShoulder', 'LeftArm', 'RightArm',
    'LeftForeArm', 'RightForeArm', 'LeftHand', 'RightHand',
  ])

  /** 片段 → 站姿标定：把片段的平均姿态对齐到 RIG_STAND_POSE（数学在 anim/clipcal.ts）。 */
  function calibrateClipToStand(clip: THREE.AnimationClip) {
    calibrateTracks(clip.tracks as unknown as { name: string; values: ArrayLike<number> }[], (bone) => {
      if (!CLIP_STAND_BONES.has(bone)) return null
      const bind = bindQuats.get(bone)
      if (!bind) return null
      const stand = standDeltas.get(bone) || IDENTITY_QUAT
      return {
        bind: { x: bind.x, y: bind.y, z: bind.z, w: bind.w },
        stand: { x: stand.x, y: stand.y, z: stand.z, w: stand.w },
      }
    })
  }

  // -------------------------------------------------------------------------
  // 加载模型。
  // -------------------------------------------------------------------------
  // meshopt 压缩的模型（VRoid 导出、以及先用 gltf-transform 压过的）不解码就报错，
  // 这里的解码器对普通 GLB 无副作用。
  const gltfLoader = new GLTFLoader()
  gltfLoader.setMeshoptDecoder(MeshoptDecoder)
  const ready = gltfLoader.loadAsync(modelUrl).then(async (gltf) => {
    model = gltf.scene
    model.rotation.y = -0.08
    root.add(model)
    model.traverse((item) => {
      if (item instanceof THREE.Mesh) {
        item.castShadow = true
        item.receiveShadow = false
        if (item.morphTargetDictionary) {
          for (const [name, index] of Object.entries(item.morphTargetDictionary)) {
            const targets = morphIndices.get(name) || []
            targets.push({ mesh: item, index })
            morphIndices.set(name, targets)
          }
        }
        outfitMeshes.set(item.name, item)
      }
    })
    polishMaterials()

    // 接入契约：换模型时先看骨架和表情齐不齐。不合格不阻止加载（人还在），
    // 但必须留下可读清单——否则只会表现为「骨骼不动 / 嘴不动」。
    const bones = new Set<string>()
    gltf.scene.traverse((item) => { if (item instanceof THREE.Bone) bones.add(item.name) })
    const report = checkAvatarParts(bones, new Set(morphIndices.keys()))
    if (!report.ok) console.warn('[avatar] 模型不满足接入契约：' + describeContractIssues(report))

    head = root.getObjectByName('Head') || null
    neck = root.getObjectByName('Neck') || null
    spine = root.getObjectByName('Spine2') || null
    spine1 = root.getObjectByName('Spine1') || null
    hips = root.getObjectByName('Hips') || null
    leftArm = root.getObjectByName('LeftArm') || null
    rightArm = root.getObjectByName('RightArm') || null
    leftForeArm = root.getObjectByName('LeftForeArm') || null
    rightForeArm = root.getObjectByName('RightForeArm') || null
    leftUpLeg = root.getObjectByName('LeftUpLeg') || null
    rightUpLeg = root.getObjectByName('RightUpLeg') || null
    leftLeg = root.getObjectByName('LeftLeg') || null
    rightLeg = root.getObjectByName('RightLeg') || null
    leftFoot = root.getObjectByName('LeftFoot') || null
    rightFoot = root.getObjectByName('RightFoot') || null
    leftToe = root.getObjectByName('LeftToeBase') || null
    rightToe = root.getObjectByName('RightToeBase') || null
    baseHead = head?.quaternion.clone() || null
    baseNeck = neck?.quaternion.clone() || null
    baseSpine = spine?.quaternion.clone() || null
    baseSpine1 = spine1?.quaternion.clone() || null
    baseHips = hips?.quaternion.clone() || null
    baseHipsPosition = hips?.position.clone() || null
    baseLeftArm = leftArm?.quaternion.clone() || null
    baseRightArm = rightArm?.quaternion.clone() || null
    baseLeftForeArm = leftForeArm?.quaternion.clone() || null
    baseRightForeArm = rightForeArm?.quaternion.clone() || null
    baseLeftUpLeg = leftUpLeg?.quaternion.clone() || null
    baseRightUpLeg = rightUpLeg?.quaternion.clone() || null
    baseLeftLeg = leftLeg?.quaternion.clone() || null
    baseRightLeg = rightLeg?.quaternion.clone() || null
    baseLeftFoot = leftFoot?.quaternion.clone() || null
    baseRightFoot = rightFoot?.quaternion.clone() || null
    setupHands()
    captureBodyBones()
    captureBind()
    collectLayers()
    captureStandPose()
    buildPoseStack()
    standReady = true
    registerWalkIfReady()
    captureBindFeet()
    measureRig()
    startIdle()
    setupWalkClip()
    await loadUalClips()
    rebindBaseClips()
    if (pendingBodyShape !== 'standard') applyBodyShape(pendingBodyShape)
    if (pendingSkinTone !== 'natural') applySkinTone(pendingSkinTone)
    if (pendingOutfit !== 'classic') applyOutfit(pendingOutfit)
    return true
  }).catch((cause) => {
    // 加载链里任何一步失败都不能静默：没有 mixer / 没有换装时页面看起来只是「姿势不对」。
    console.error('[avatar] 加载失败：', cause)
    return false
  })

  function setLevel(value: number) {
    if (pinnedLevel !== null) return
    level = THREE.MathUtils.clamp(value, 0, 1)
  }

  function setPhase(value: AvatarPhase) {
    if (pinnedPhase) return
    if (value === phase) return
    phase = value
    poseFrom = { ...pose }
    poseTarget = { ...POSES[value] }
    poseStarted = lastElapsed
    poseDuration = value === 'interrupted' ? 0.28 : 0.72
  }

  function setGaze(value: AvatarGaze) {
    gaze = value
    gazePoint = null
  }

  function setGazePoint(value: AvatarPoint) {
    if (!value) return
    const { x, y, z } = value
    // 非有限值（NaN/Infinity）会把视线算成 NaN，进而污染整条头部链——直接忽略。
    if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(z)) return
    gazePoint = { x, y, z }
  }

  function setWalk(value: number) {
    walkAmount = THREE.MathUtils.clamp(value, 0, 1)
  }

  /**
   * 语义层入口：站 / 走 / 转身 / 弯腰 / 行礼。接管后基础层与走路量由语义表决定；
   * 传 null 交还控制权（setBase / setWalk 重新生效）。不认识的语义返回 false。
   */
  function setSemantic(value: MotionSemantic | null): boolean {
    if (value === null) {
      semanticEngaged = false
      semanticBase = null
      // 立刻反映「交还」：不等下一帧，否则读到的还是上一帧的弯腰状态。
      semanticFrame = semantic.getState()
      return true
    }
    if (!isMotionSemantic(value)) return false
    semanticEngaged = true
    const ok = semantic.set(value)
    // 立刻反映新请求：调用方（探针 / 表演层）读到的是「已经开始」，而不是上一帧的旧状态。
    semanticFrame = semantic.getState()
    return ok
  }

  /**
   * 语义叠加层：把骨骼往「bind × 站姿 × 语义偏移」收敛（overrideToward），
   * 权重 1 时结果只由语义姿态决定，与基础片段写了什么无关。
   * 髋骨后移配重按父空间换算；腿按实测腿长倾斜，脚留在原地。
   */
  /**
   * 语义层：把「bind × 站姿 × 语义偏移」写成绝对姿态（override 层）。
   * 只写 semPose 与遮罩权重，不碰骨骼——骨骼由 composeFrame 统一写。
   */
  function fillSemanticLayer(pose: SemanticPose, weightOf: (bone: string) => number) {
    if (!semPose) return
    resetPose(semPose)
    const weights: Record<string, number> = {}
    for (const [name, e] of Object.entries(pose.bones)) {
      const bind = bindQuats.get(name)
      const k = weightOf(name)
      if (!bind || k <= 0.002) continue
      const stand = standDeltas.get(name) || IDENTITY_QUAT
      const target = poseFromBind(bind, quatMultiply(stand, quatFromEuler(e[0], e[1], e[2])))
      const i = semPose.bones.indexOf(name)
      if (i < 0) continue
      const o = i * 4
      semPose.quats[o] = target.x
      semPose.quats[o + 1] = target.y
      semPose.quats[o + 2] = target.z
      semPose.quats[o + 3] = target.w
      weights[name] = k
    }
    semMask = createMask(weights)
    semActive = Object.keys(weights).length > 0
  }

  /**
   * 语义动作的髋部位移 + 足锁。
   * 必须在 composeFrame 之后调用：它要基于**最终姿态**把脚锁住，而不是基于片段输出。
   */
  function applySemanticHips(pose: SemanticPose, weightOf: (bone: string) => number) {
    if (!hips || !hips.parent || !model) return
    const back = pose.hipsBack * weightOf('Hips')
    if (back <= 0) return
    // 髋骨位置从「片段输出 / bind」这份明确基线算，不读当前值：同一帧里被套两次会累加。
    const hipsBaseline = clipOutPosition.get('Hips') || baseHipsPosition
    if (hipsBaseline) hips.position.copy(hipsBaseline)
    // 模型空间的「往后」换算到髋骨父空间：父节点可能带旋转，不能直接写 z。
    model.getWorldQuaternion(semanticQuatA)
    hips.parent.getWorldQuaternion(semanticQuatB).invert()
    const scale = hips.parent.getWorldScale(semanticVecA).x || 1
    semanticVecB.set(0, 0, -1).applyQuaternion(semanticQuatA).applyQuaternion(semanticQuatB)
    hips.position.addScaledVector(semanticVecB, back / scale)
    // 髋后移只负责位置；脚锁交给 update 尾部的单调用点（footLockOwner），
    // 这里不再调 applyFootLock，避免一帧两次锁同一只脚。
  }

  /**
   * 足锁的唯一调用点（§7.5）：一帧只由"当前模式"选出一个主人。
   * 返回值里 settle>0 表示先 settleFeet 落平，再锁。
   */
  function footLockOwner() {
    if (debugPose) return { mode: 'dance', sl: debugPose.supportLeft, sr: debugPose.supportRight, level: 1, settle: 1, unlock: 0.16 }
    if (danceShown) return { mode: 'dance', sl: danceNow.supportLeft, sr: danceNow.supportRight, level: danceLevel, settle: danceLevel, unlock: 0.16 }
    if (semActive) return { mode: 'act', sl: 1, sr: 1, level: 1, settle: 0, unlock: 0.16 }
    if (walkShown > 0.02 && walkContactL && walkContactR) {
      return { mode: 'walk', sl: supportAt(walkContactL, walkPhase), sr: supportAt(walkContactR, walkPhase), level: walkShown, settle: 0, unlock: 0.7 }
    }
    return null
  }

  // —— IK 解腿：足锁把"脚该在哪"算出来后，由这里把两条腿解到位。 ——
  const ikHip = new THREE.Vector3()
  const ikKnee = new THREE.Vector3()
  const ikAnkle = new THREE.Vector3()
  const ikGoal = new THREE.Vector3()
  const ikCurrent = new THREE.Vector3()
  const ikDesired = new THREE.Vector3()
  const ikForward = new THREE.Vector3()
  const ikQuat = new THREE.Quaternion()
  const ikWorld = new THREE.Quaternion()
  const ikParent = new THREE.Quaternion()
  const ikModelQuat = new THREE.Quaternion()
  /** 上一帧 IK 有没有够不着的目标（调试 / 探针读）。 */
  let ikClamped = false

  /** 用最小旋转把「骨骼 → 子骨」的方向对准世界方向 dir（原有扭转保持不变）。 */
  function aimBone(bone: THREE.Object3D, child: THREE.Object3D, dir: THREE.Vector3) {
    bone.getWorldPosition(ikHip)
    child.getWorldPosition(ikKnee)
    ikCurrent.copy(ikKnee).sub(ikHip)
    if (ikCurrent.lengthSq() < 1e-8) return
    ikCurrent.normalize()
    ikQuat.setFromUnitVectors(ikCurrent, dir)
    bone.getWorldQuaternion(ikWorld).premultiply(ikQuat)
    if (!bone.parent) return
    bone.parent.getWorldQuaternion(ikParent).invert()
    bone.quaternion.copy(ikParent.multiply(ikWorld))
    bone.updateWorldMatrix(false, true)
  }

  /** 两骨 IK：大腿朝前摆、小腿对准目标，脚踝落在 goal 上（够不着时夹到最长）。 */
  function solveLeg(upLeg: THREE.Object3D | null, leg: THREE.Object3D | null, foot: THREE.Object3D | null, goal: THREE.Vector3) {
    if (!upLeg || !leg || !foot || !model) return
    upLeg.getWorldPosition(ikHip)
    leg.getWorldPosition(ikKnee)
    foot.getWorldPosition(ikAnkle)
    const upper = ikHip.distanceTo(ikKnee)
    const lower = ikKnee.distanceTo(ikAnkle)
    const toGoal = ikGoal.copy(goal).sub(ikHip)
    const distance = toGoal.length()
    if (distance < 1e-4 || upper < 1e-4 || lower < 1e-4) return
    const reach = solveLegReach(distance, upper, lower)
    if (reach.clamped) ikClamped = true
    // 膝盖往前顶：模型 +Z 是正前方。
    model.getWorldQuaternion(ikModelQuat)
    ikForward.set(0, 0, 1).applyQuaternion(ikModelQuat)
    const swung = swingToward(
      { x: toGoal.x / distance, y: toGoal.y / distance, z: toGoal.z / distance },
      { x: ikForward.x, y: ikForward.y, z: ikForward.z },
      reach.thighSwing,
    )
    if (!swung) return
    aimBone(upLeg, leg, ikDesired.set(swung.x, swung.y, swung.z))
    // 大腿摆到位后再定小腿：膝盖到目标的方向就是小腿方向。
    leg.getWorldPosition(ikKnee)
    ikDesired.copy(goal).sub(ikKnee)
    if (ikDesired.lengthSq() < 1e-8) return
    aimBone(leg, foot, ikDesired.normalize())
  }

  function setGesture(value: AvatarGesture) {
    avatarGesture = value
  }

  function setMotion(value: AvatarMotion | null) {
    if (!value) {
      motion = null
      motionAt = -1
      return
    }
    // 表情权重一律 0..1；mood/head 是枚举，认不出就退回 neutral。
    const clamp01 = (n: number | undefined, fallback: number) =>
      Number.isFinite(n) ? Math.max(0, Math.min(1, n as number)) : fallback
    motion = {
      mood: value.mood || 'neutral',
      head: value.head || 'neutral',
      arms: clamp01(value.arms, 0.3),
      smile: clamp01(value.smile, 0.2),
      brows: clamp01(value.brows, 0.05),
      reason: value.reason,
    }
    motionAt = -1
  }

  function setDance(value: AvatarDance | null) {
    if (!value) {
      dance = null
      return
    }
    if (!DANCE_MOVES.includes(value.move)) return
    if (!Number.isFinite(value.beat)) return
    // intensity 越界钳到 0..1：舞蹈偏移是乘性的，>1 会把身体掰过头。
    dance = {
      move: value.move,
      beat: Math.max(0, value.beat),
      intensity: Math.max(0, Math.min(1, value.intensity)),
    }
  }

  /**
   * 舞蹈层：接管它管的骨骼 —— 基线先按 level 收敛回 bind，再叠舞蹈偏移（相对 bind）。
   * 同一组偏移因此在站立 / 行走 / 任意常规层状态下结果完全一样（契约见 studio-rig.ts）。
   */
  // —— 足锁（舞蹈层）——
  // 舞蹈的髋部会左右移、转胯；脚是髋的子节点，髋动脚必动，于是"站着的脚在地上蹭"。
  // 这里把支撑脚的水平位置钉在世界坐标里，靠膝髋吸收髋部的位移。
  // 三条约定：锁趾不锁跟、锚点存世界坐标、锁定用逐脚权重 + 惯性化（不硬切）。
  let leftLock: FootState | null = null
  let rightLock: FootState | null = null
  const lockConfig = { ...DEFAULT_FOOT_LOCK }
  const lockToeWorld = new THREE.Vector3()
  const lockAnkleWorld = new THREE.Vector3()
  const lockGoal = new THREE.Vector3()
  const lockTarget = new THREE.Vector3()
  const leftTarget: FootTarget = { toe: vec(), weight: 0, planted: false }
  const rightTarget: FootTarget = { toe: vec(), weight: 0, planted: false }

  function stepFootLock(
    side: 'left' | 'right',
    foot: THREE.Object3D | null,
    toe: THREE.Object3D | null,
    state: FootState | null,
    out: FootTarget,
    delta: number,
    contactHint: number,
  ): FootState | null {
    const toeBone = toe || foot
    if (!toeBone) return state
    toeBone.getWorldPosition(lockToeWorld)
    const input = vec(lockToeWorld.x, lockToeWorld.y, lockToeWorld.z)
    const current = state || createFoot(side, lockConfig, input)
    updateFootLock(current, input, delta, lockConfig, out, contactHint)
    return current
  }

  function applyOneFoot(
    upLeg: THREE.Object3D | null,
    leg: THREE.Object3D | null,
    foot: THREE.Object3D | null,
    toe: THREE.Object3D | null,
    state: FootState | null,
    target: FootTarget,
    level: number,
  ) {
    if (!state || !foot) return
    const weight = state.weight * level
    if (weight <= 0.002) return
    const toeBone = toe || foot
    if (toeBone) toeBone.getWorldPosition(lockToeWorld)
    foot.getWorldPosition(lockAnkleWorld)
    // 锁定的是趾；IK 解的是踝。用当前姿态里"趾→踝"的相对位置把目标换算回去，
    // 这样脚掌朝向不被动，脚跟仍有自由度。
    lockGoal.set(
      target.toe.x + (lockAnkleWorld.x - lockToeWorld.x),
      target.toe.y + (lockAnkleWorld.y - lockToeWorld.y),
      target.toe.z + (lockAnkleWorld.z - lockToeWorld.z),
    )
    lockTarget.lerpVectors(lockAnkleWorld, lockGoal, weight)
    solveLeg(upLeg, leg, foot, lockTarget)
  }

  function applyFootLock(delta: number, level: number, supportLeft = 1, supportRight = 1, unlockDistance?: number) {
    if (level <= 0.002 || footRestY === null) {
      leftLock = null
      rightLock = null
      return
    }
    lockConfig.unlockDistance = unlockDistance ?? DEFAULT_FOOT_LOCK.unlockDistance
    lockConfig.groundY = toeRestY ?? footRestY
    leftLock = stepFootLock('left', leftFoot, leftToe, leftLock, leftTarget, delta, supportLeft)
    rightLock = stepFootLock('right', rightFoot, rightToe, rightLock, rightTarget, delta, supportRight)
    // 注意：不要对双脚权重做归一。两条腿各自解自己的锚点，互不竞争；
    // 归一成 0.5/0.5 只会让每只脚只做一半修正（实测鞠躬滑 13cm→6.9cm 就是这个原因）。
    // "两脚同时满权重会撕髋"那类问题属于骨盆补偿，不属于逐腿 IK。
    applyOneFoot(leftUpLeg, leftLeg, leftFoot, leftToe, leftLock, leftTarget, level)
    applyOneFoot(rightUpLeg, rightLeg, rightFoot, rightToe, rightLock, rightTarget, level)
  }

  /** 舞蹈层显式拥有的骨骼（与 applyDancePose 里的 own(...) 一一对应）。 */
  const DANCE_OWNED_BONES = [
    'Hips', 'Spine', 'Spine1', 'Neck', 'Head',
    'LeftShoulder', 'RightShoulder', 'LeftHand', 'RightHand',
    'LeftArm', 'RightArm', 'LeftForeArm', 'RightForeArm',
    'LeftUpLeg', 'LeftLeg', 'LeftFoot', 'RightUpLeg', 'RightLeg', 'RightFoot',
  ]

  /**
   * 骨骼所有权审计：把当前生效的覆盖层摊成"谁写了哪些骨、权重多少"，
   * 检查是否有骨骼的覆盖预算超过 1。这是 layers.ts 在运行期唯一的使用点，
   * 也是"多写入者"从口头约束变成可测指标的地方。
   */
  function ownershipAudit() {
    // 审计的输入就是 composeFrame 用过的层清单——同一份数据，
    // 不会出现"改了求值忘了改审计"的静默失配。
    const claims: OwnerClaim[] = []
    for (const layer of poseLayers) {
      if (layer.kind === 'additive') continue
      for (const bone of layer.pose.bones) {
        const weight = effectiveWeight(layer, bone)
        if (weight <= 0) continue
        claims.push({ name: layer.name, bones: [bone], weight })
      }
    }
    return { claims, overflow: findOwnerOverflow(claims) }
  }

  /**
   * 舞蹈层：把动作偏移写成 offset 层（先回站姿，再乘偏移）。
   * 只写 danceOffset 与激活标志，不碰骨骼。
   */
  function fillDanceLayer(pose: DancePose, level: number) {
    if (!danceOffset) return
    resetPose(danceOffset)
    danceActive = level > 0.002
    if (!danceActive) return
    const put = (name: string, x: number, y: number, z: number) => {
      const i = danceOffset!.bones.indexOf(name)
      if (i < 0) return
      const q = quatFromEuler(x, y, z)
      const o = i * 4
      danceOffset!.quats[o] = q.x
      danceOffset!.quats[o + 1] = q.y
      danceOffset!.quats[o + 2] = q.z
      danceOffset!.quats[o + 3] = q.w
    }
    // 舞蹈层要接管整条链：肩、颈、手腕不接管的话，它们会跟着片段走，
    // 同一个舞蹈姿态在「有片段 / 片段全关」下结果就不一样了。
    // 写 0 偏移不是"不写"：offset 层会把它们收敛到站姿，这正是接管的意思。
    put('Hips', 0, pose.hipsRotY, pose.hipsRotZ)
    put('LeftShoulder', 0, 0, 0)
    put('RightShoulder', 0, 0, 0)
    put('Neck', 0, 0, 0)
    put('LeftHand', 0, 0, 0)
    put('RightHand', 0, 0, 0)
    put('Spine', pose.spineX, pose.spineY, pose.spineZ)
    put('Spine1', 0, pose.spine1Y, 0)
    put('Head', pose.headX, pose.headY, pose.headZ)
    put('LeftArm', pose.leftArmX, 0, pose.leftArmZ)
    put('RightArm', pose.rightArmX, 0, pose.rightArmZ)
    put('LeftForeArm', pose.leftForeX, 0, pose.leftForeZ)
    put('RightForeArm', pose.rightForeX, 0, pose.rightForeZ)
    put('LeftUpLeg', pose.leftUpLegX, 0, 0)
    put('LeftLeg', pose.leftLegX, 0, 0)
    put('LeftFoot', pose.leftFootX, 0, 0)
    put('RightUpLeg', pose.rightUpLegX, 0, 0)
    put('RightLeg', pose.rightLegX, 0, 0)
    put('RightFoot', pose.rightFootX, 0, 0)
  }

  /**
   * 每帧唯一的骨骼写入点：读片段 → 组装层 → 求值 → 写回。
   * 这里不含任何角色语义，只有层清单；层清单也是所有权审计的输入。
   */
  function composeFrame() {
    if (!rig || !clipPose || !bodyDelta || !outPose || !fullMask || !standAbs) return
    readPose(rig, clipPose)
    poseLayers.length = 0
    poseLayers.push({ name: 'body', kind: 'additive', mask: fullMask, weight: 1, pose: bodyDelta })
    if (semActive && semPose && semMask) {
      poseLayers.push({ name: 'semantic', kind: 'override', mask: semMask, weight: 1, pose: semPose })
    }
    if (danceActive && danceOffset && danceMask) {
      poseLayers.push({
        name: 'dance', kind: 'offset', mask: danceMask, weight: danceLevel,
        pose: danceOffset, anchor: standAbs,
      })
    }
    evaluateLayers(clipPose, poseLayers, outPose)
    writePose(rig, outPose)
  }

  const footProbe = new THREE.Vector3()
  const rootWorldQuat = new THREE.Quaternion()
  const parentWorldQuat = new THREE.Quaternion()
  const desiredQuat = new THREE.Quaternion()
  /** 两只脚在 bind 姿态下相对 root 的朝向：落脚求解用它把脚掌放平。 */
  const bindFootRootQuat = new Map<THREE.Object3D, THREE.Quaternion>()
  let footRestY: number | null = null
  /** 脚踝离站姿高度不超过这么多，就算踩在地上（米）。 */
  const PLANT_TOLERANCE = 0.04
  /**
   * 站姿时趾骨的世界高度。足锁锁的是趾，所以判定"贴不贴地"必须用趾的高度，
   * 拿踝的高度当基准会让整只脚被高估几厘米——抬脚时误判成还在地上，锁住不放。
   */
  let toeRestY: number | null = null

  function lowestToeY(): number | null {
    const a = leftToe || leftFoot
    const b = rightToe || rightFoot
    if (!a || !b) return null
    a.getWorldPosition(footProbe)
    const left = footProbe.y
    b.getWorldPosition(footProbe)
    return Math.min(left, footProbe.y)
  }

  /** 两只脚踝里较低那只的世界高度（读的是本帧已经写完的骨骼）。 */
  function lowestFootY(): number | null {
    if (!leftFoot || !rightFoot) return null
    leftFoot.getWorldPosition(footProbe)
    const left = footProbe.y
    rightFoot.getWorldPosition(footProbe)
    return Math.min(left, footProbe.y)
  }

  function captureBindFeet() {
    root.updateWorldMatrix(true, true)
    const rootQuat = root.getWorldQuaternion(new THREE.Quaternion())
    for (const foot of [leftFoot, rightFoot]) {
      if (!foot) continue
      const world = foot.getWorldQuaternion(new THREE.Quaternion())
      bindFootRootQuat.set(foot, rootQuat.clone().invert().multiply(world))
    }
  }

  const settleOffset = new THREE.Vector3()
  const parentWorldScale = new THREE.Vector3()
  /** 世界位移 → 髋骨父节点的局部单位（除以模型世界缩放、绕 Y 偏 −0.08）。 */
  function worldToHipsLocal(offset: THREE.Vector3): THREE.Vector3 {
    if (!hips?.parent) return offset
    hips.parent.updateWorldMatrix(true, false)
    hips.parent.getWorldQuaternion(parentWorldQuat)
    hips.parent.getWorldScale(parentWorldScale)
    return offset.applyQuaternion(parentWorldQuat.invert()).divide(parentWorldScale)
  }

  /**
   * 落脚求解：把踩在地上的脚掌放平（回到 bind 时相对 root 的朝向），
   * 再把最低的脚踝放回站姿高度。蹲得再深、抬腿再高，支撑脚都贴地、不穿地。
   */
  function settleFeet(level: number) {
    if (level <= 0.001 || !hips) return
    root.updateWorldMatrix(true, true)
    const low = lowestFootY()
    if (low !== null && footRestY !== null) {
      settleOffset.set(0, (footRestY - low) * level, 0)
      hips.position.add(worldToHipsLocal(settleOffset))
    }
    root.updateWorldMatrix(true, true)
    root.getWorldQuaternion(rootWorldQuat)
    for (const foot of [leftFoot, rightFoot]) {
      if (!foot || !foot.parent || footRestY === null) continue
      const bindRoot = bindFootRootQuat.get(foot)
      if (!bindRoot) continue
      foot.getWorldPosition(footProbe)
      if (footProbe.y > footRestY + PLANT_TOLERANCE) continue
      foot.parent.getWorldQuaternion(parentWorldQuat)
      desiredQuat.copy(rootWorldQuat).multiply(bindRoot)
      foot.quaternion.slerp(parentWorldQuat.invert().multiply(desiredQuat), level)
    }
  }

  /** 静止站姿相对 bind 的偏移（来自 RIG_STAND_POSE）：动作层接管骨骼时往它收敛。 */
  const standDeltas = new Map<string, Quat>()

  function captureStandPose() {
    for (const [bone, e] of Object.entries(RIG_STAND_POSE)) {
      standDeltas.set(bone, quatFromEuler(e[0], e[1], e[2]))
    }
  }

  const rigMeasurements: RigAxisMeasurement[] = []
  let rigIssues: string[] = []
  /** 实测轴向时绕轴转的角度（弧度）。 */
  const RIG_PROBE_ANGLE = 0.2

  /**
   * 加载后实测一次轴向语义：绕每个声明的轴转一小角，看末端往模型空间的哪边动，
   * 再和 studio-rig.ts 的声明核对。不符就报警 —— 契约从此不靠注释维持。
   */
  function measureRig() {
    if (!model) return
    root.updateWorldMatrix(true, true)
    const modelQuatInv = model.getWorldQuaternion(new THREE.Quaternion()).invert()
    const before = new THREE.Vector3()
    const after = new THREE.Vector3()
    const probe = new THREE.Vector3()
    for (const entry of RIG_CONTRACT) {
      const bone = boneObjects.get(entry.bone)
      const end = boneObjects.get(entry.end)
      const bind = bindQuats.get(entry.bone)
      if (!bone || !end || !bind) continue
      for (const axis of ['x', 'y', 'z'] as RigAxis[]) {
        if (!entry.axes[axis]) continue
        bone.quaternion.copy(bind)
        root.updateWorldMatrix(true, true)
        end.getWorldPosition(before)
        target.setFromEuler(euler.set(
          axis === 'x' ? RIG_PROBE_ANGLE : 0,
          axis === 'y' ? RIG_PROBE_ANGLE : 0,
          axis === 'z' ? RIG_PROBE_ANGLE : 0,
        ))
        bone.quaternion.copy(bind).multiply(target)
        root.updateWorldMatrix(true, true)
        end.getWorldPosition(after)
        bone.quaternion.copy(bind)
        probe.copy(after).sub(before).applyQuaternion(modelQuatInv)
        const direction = normalizeDirection({ x: probe.x, y: probe.y, z: probe.z })
        if (direction) rigMeasurements.push({ bone: entry.bone, axis, direction })
      }
    }
    root.updateWorldMatrix(true, true)
    rigIssues = checkRigContract(RIG_CONTRACT, rigMeasurements)
    if (rigIssues.length) console.warn('[avatar] 骨骼契约与实测不符：\n' + rigIssues.join('\n'))
  }

  function setOutfit(variant: OutfitVariant) {
    pendingOutfit = variant
    if (model) applyOutfit(variant)
  }

  function setBodyShape(shape: BodyShape) {
    pendingBodyShape = shape
    if (model) applyBodyShape(shape)
  }

  function setSkinTone(tone: SkinTone) {
    pendingSkinTone = tone
    if (model) applySkinTone(tone)
  }

  // -------------------------------------------------------------------------
  // 每帧：协调呼吸 / 眨眼 / 表情 / 头部 / 手势 / 身体。
  // -------------------------------------------------------------------------
  /** 身体层：头 / 颈 / 脊柱 / 髋 / 腿 / 手臂与手势。 */
  interface BodyCtx {
    delta: number
    speaking: boolean
    idleWeight: number
    standFactor: number
    turnLag: number
    turnLean: number
    mArms: number
    mNod: number
    mShake: number
    mTilt: number
  }

  /** 身体层：把呼吸/点头/手势/程序化腿写成加法层偏移。不碰骨骼（没有骨骼参数）。 */
  function fillBodyDeltas(ctx: BodyCtx) {
    const {
      delta, speaking, idleWeight, standFactor, turnLag, turnLean,
      mArms, mNod, mShake, mTilt,
    } = ctx
    if (bodyDelta) resetPose(bodyDelta)
    // —— 头部姿态。 ——
    if (head && baseHead) {
      const listenNod = phase === 'listening' ? Math.pow((1 + Math.sin(lastElapsed * 0.6)) / 2, 4) * 0.018 : 0
      // 待机点头的频率由情绪给（0~1.6 rad/s）；用相位累加而不是 sin(lastElapsed × 频率)：
      // 后者在情绪切换、频率渐变的那一秒会把相位整段改写，头会在原地高频抖动。
      if (!motion && !speaking) autoNodPhase += delta * Math.max(0, moodValue.nodRate)
      const autoNod = (!motion && !speaking) ? Math.sin(autoNodPhase) * 0.008 : 0
      // 说话时点头更快、幅度更大；频率切换同样走相位累加。
      breathNodPhase += delta * (speaking ? 0.82 : 0.4)
      const nod = Math.sin(breathNodPhase) * (speaking ? 0.013 : 0.006)
        + listenNod + autoNod
        + (mNod > 0 ? Math.sin(lastElapsed * 3.2) * 0.05 * mNod : 0)
      const tilt = pose.headTilt * standFactor
        + (!motion && !speaking ? moodValue.headTilt : 0)
        + (mTilt > 0 ? 0.1 * mTilt : 0)
        + (motion ? MOTION_MOOD_PROFILES[motion.mood].headTilt : 0)
        + turnLean * 0.35
      const turn = gazeYaw + pose.headYaw * standFactor
        + (!motion && !speaking ? moodValue.headTurnBias : 0)
        + (mShake > 0 ? Math.sin(lastElapsed * 4.5) * 0.07 * mShake : 0)
      const pitch = -gazePitch * AVATAR_GAZE_LIMITS.headPitchShare
      // 先夹取目标，再让实际头角跟过去：动作/情绪切换只会在 0.2~0.4s 内转到位，
      // 单帧最多走 1.8°，观感上不会「头猛抖一下」。
      const shown = headFollow.update(delta, {
        nod: THREE.MathUtils.clamp(nod, -0.4, 0.4),
        turn: THREE.MathUtils.clamp(turn, -AVATAR_GAZE_LIMITS.headYaw, AVATAR_GAZE_LIMITS.headYaw),
        tilt: THREE.MathUtils.clamp(tilt, -0.22, 0.22),
      })
      euler.set(
        THREE.MathUtils.clamp(shown.nod + pitch, -0.4, 0.4),
        shown.turn,
        shown.tilt,
      )
      target.setFromEuler(euler)
      setDelta(head, target)
      if (DEBUG) {
        headDebug.phase = phase
        headDebug.speaking = speaking
        headDebug.motion = !!motion
        headDebug.mood = autoMood
        headDebug.nod = nod
        headDebug.tilt = tilt
        headDebug.turn = turn
        headDebug.gazeYaw = gazeYaw
        headDebug.poseTilt = pose.headTilt
        headDebug.poseTurn = pose.headYaw
        headDebug.moodTilt = (!motion && !speaking ? moodValue.headTilt : 0)
        headDebug.moodTurn = (!motion && !speaking ? moodValue.headTurnBias : 0)
        headDebug.nodRate = moodValue.nodRate
        headDebug.turnLean = turnLean
        headDebug.mNod = mNod
        headDebug.mShake = mShake
        headDebug.mTilt = mTilt
        headDebug.shownNod = shown.nod
        headDebug.shownTurn = shown.turn
        headDebug.shownTilt = shown.tilt
      }
    }
    if (neck && baseNeck) {
      euler.set(0, Math.sin(lastElapsed * 0.4) * 0.01, 0)
      target.setFromEuler(euler)
      setDelta(neck, target)
    }

    // —— 身体 / 重心 / 呼吸。 ——
    if (spine && baseSpine) {
      const breathe = Math.sin(lastElapsed * 1.1) * 0.006
      const sway = Math.sin(lastElapsed * 0.3) * 0.006
      euler.set(
        Math.sin(lastElapsed * 0.85) * 0.008 + breathe,
        sway + turnLag * standFactor,
        Math.sin(lastElapsed * 0.4) * 0.006 + turnLean * standFactor,
      )
      target.setFromEuler(euler)
      setDelta(spine, target)
    }
    if (spine1 && baseSpine1) {
      euler.set(Math.sin(lastElapsed * 0.85) * 0.005, turnLag * 0.35 * standFactor, turnLean * 0.4 * standFactor)
      target.setFromEuler(euler)
      setDelta(spine1, target)
    }
    if (hips && baseHips && baseHipsPosition) {
      // 重心摆动交给 idle 动画；这里只在动画没驱动髋部时用 bind 位置。
      const weight = Math.sin(lastElapsed * 0.42) * idleWeight
      // 髋部位置每帧由 primeClipBones 摆回动画输出（见 update 开头），这里只在动画结果上叠加。
      // walkAction 未就绪时 mixer 不驱动髋部位置、primeClipBones 也无输出可回摆：
      // 必须先回到 bind 再叠加，否则 y 的 += 会逐帧累积，髋部一路飘上天。
      if (!walkAction) hips.position.copy(baseHipsPosition)
      hips.position.x += weight * 0.006
      if (!walkAction) hips.position.y += Math.abs(Math.sin(walkCycle)) * 0.022 * walkShown
      euler.set(0, weight * 0.006, weight * 0.008)
      target.setFromEuler(euler)
      setDelta(hips, target)
    }

    const legSwing = walkAction ? 0 : Math.sin(walkCycle) * 0.34 * walkShown
    // 转身垫步：转身方向外侧的脚抬起、内侧脚支撑；转速降下来脚就落回，
    // 所以不需要知道「这次转到哪」——曲线本身由 studio-turn 给。
    // 转身垫步也归 locomotion：方向、幅值、走路时归零，都在 turnSteps 里。
    const { left: stepLeft, right: stepRight } = turnSteps(turnRateShown, standFactor)
    if (!walkAction || walkShown < 0.02) {
      if (leftUpLeg && baseLeftUpLeg) {
      euler.set(legSwing + stepLeft * 0.22, 0, 0)
      target.setFromEuler(euler)
      setDelta(leftUpLeg, target)
    }
    if (rightUpLeg && baseRightUpLeg) {
      euler.set(-legSwing + stepRight * 0.22, 0, 0)
      target.setFromEuler(euler)
      setDelta(rightUpLeg, target)
    }
    if (leftLeg && baseLeftLeg) {
      // 屈膝是 −X（实测：+X 会把脚踝往前甩成伸膝）。
      euler.set(-(Math.max(0, -legSwing) * 0.72 + stepLeft * 0.34 + stepRight * 0.06), 0, 0)
      target.setFromEuler(euler)
      setDelta(leftLeg, target)
    }
    if (rightLeg && baseRightLeg) {
      euler.set(-(Math.max(0, legSwing) * 0.72 + stepRight * 0.34 + stepLeft * 0.06), 0, 0)
      target.setFromEuler(euler)
      setDelta(rightLeg, target)
    }
    if (leftFoot && baseLeftFoot) {
      // 脚 +X 是勾脚、−X 是绷脚（实测），所以这里整体取反才是原本想写的方向。
      euler.set(legSwing * 0.42 + stepLeft * 0.18, 0, 0)
      target.setFromEuler(euler)
      setDelta(leftFoot, target)
    }
    if (rightFoot && baseRightFoot) {
      euler.set(-legSwing * 0.42 + stepRight * 0.18, 0, 0)
      target.setFromEuler(euler)
      setDelta(rightFoot, target)
    }
    }

    // —— 手臂手势。 ——
    // 轴向（模型面朝 +Z）：上臂 / 前臂 +X = 往身侧收（左右同号），−X = 外展上抬；
    // 左臂 +Z / 右臂 −Z = 往前抬，屈肘同理（左右 Z 反号）。
    // 站立基线由 idle 动画负责：相位修正按 idleWeight 叠加，手势始终叠加。
    const gestureAmp = (motion
      ? mArms * (0.08 + MOTION_MOOD_PROFILES[motion.mood].gesture * 0.2)
      : speaking ? 0.14 + shownLevel * 0.14 : 0.05) * (1 - danceLevel)
    if (lastElapsed >= nextGesture) {
      gestureStarted = lastElapsed
      gestureIndex += 1
      nextGesture = lastElapsed + (speaking ? 2.4 + Math.random() * 2.5 : 5 + Math.random() * 4)
    }
    const gestureProgress = (lastElapsed - gestureStarted) / 1.8
    const gestureEnvelope = gestureProgress <= 0 || gestureProgress >= 1
      ? 0
      : gestureProgress < 0.22
        ? THREE.MathUtils.smoothstep(gestureProgress, 0, 0.22)
        : gestureProgress < 0.68
          ? 1
          : 1 - THREE.MathUtils.smoothstep(gestureProgress, 0.68, 1)
    const gestureVariant = [0.8, 1, 0.55][gestureIndex % 3]
    const gesture = gestureEnvelope * gestureVariant * gestureAmp
    if (leftArm && baseLeftArm) {
      euler.set(
        THREE.MathUtils.clamp(pose.leftArmX * idleWeight + gesture * 0.3, -0.3, 0.55),
        0,
        THREE.MathUtils.clamp(pose.leftArmZ * idleWeight + gesture * 0.8, -0.4, 0.6),
      )
      target.setFromEuler(euler)
      setDelta(leftArm, target)
    }
    if (rightArm && baseRightArm) {
      euler.set(
        THREE.MathUtils.clamp(pose.rightArmX * idleWeight + gesture * 0.3, -0.3, 0.55),
        0,
        THREE.MathUtils.clamp(pose.rightArmZ * idleWeight - gesture * 0.8, -0.6, 0.4),
      )
      target.setFromEuler(euler)
      setDelta(rightArm, target)
    }
    if (leftForeArm && baseLeftForeArm) {
      euler.set(
        THREE.MathUtils.clamp(pose.leftForeX * idleWeight + gesture * 0.35, -0.3, 0.5),
        0,
        THREE.MathUtils.clamp(pose.leftForeZ * idleWeight + gesture * 1.5 + (speaking ? shownLevel * 0.2 : 0), -0.35, 1.2),
      )
      target.setFromEuler(euler)
      setDelta(leftForeArm, target)
    }
    if (rightForeArm && baseRightForeArm) {
      euler.set(
        THREE.MathUtils.clamp(pose.rightForeX * idleWeight + gesture * 0.35, -0.3, 0.5),
        0,
        THREE.MathUtils.clamp(pose.rightForeZ * idleWeight - gesture * 1.5 - (speaking ? shownLevel * 0.2 : 0), -1.2, 0.35),
      )
      target.setFromEuler(euler)
      setDelta(rightForeArm, target)
    }
    // —— 动作层：手势按权重交叉淡入。 ——
    for (const key of GESTURE_KEYS) {
      gestureWeights[key] = THREE.MathUtils.damp(gestureWeights[key], avatarGesture === key ? 1 : 0, 10, delta)
    }
    const waveSwing = Math.sin(lastElapsed * 6) * 0.22
    // 指向目标：上臂前抬，前臂屈起
    applyActionDelta(rightArm, 0.1, 0, -0.55, gestureWeights.point)
    applyActionDelta(rightForeArm, 0.1, 0, -0.75, gestureWeights.point)
    // 挥手：上臂外展前抬，前臂来回摆
    applyActionDelta(rightArm, -0.12, 0, -0.8, gestureWeights.wave)
    applyActionDelta(rightForeArm, -0.2, 0, -1.0 + waveSwing, gestureWeights.wave)
    // 摊手：前臂外展 + 屈肘（左右 Z 反号）
    applyActionDelta(leftForeArm, -0.12, 0, 0.45, gestureWeights.open)
    applyActionDelta(rightForeArm, -0.12, 0, -0.45, gestureWeights.open)

  }

  interface FaceCtx {
    delta: number
    speaking: boolean
    energy: number
  }

  /**
   * 表情层：自主情绪轮换、口型、情绪表情、眨眼。只写 morph 通道，不碰骨骼。
   * 返回值是身体层要用的几个"表情派生的手势幅度"。
   */
  function applyFace(ctx: FaceCtx) {
    const { delta, speaking, energy } = ctx
    // —— 自主状态机：无 DSH motion 且非说话时，随机切换情绪。 ——
    if (!motion && !speaking) {
      if (lastElapsed >= autoHoldUntil) {
        const cur = MOOD_ORDER.indexOf(autoMood)
        const next = MOOD_ORDER[(cur + 1 + Math.floor(Math.random() * (MOOD_ORDER.length - 1))) % MOOD_ORDER.length]
        autoMood = next
        const prof = MOODS[next]
        autoHoldUntil = lastElapsed + prof.holdMin + Math.random() * (prof.holdMax - prof.holdMin)
      }
      // 平滑逼近目标情绪 profile。
      const prof = MOODS[autoMood]
      for (const key of Object.keys(moodValue) as (keyof MoodBlend)[]) {
        moodValue[key] = THREE.MathUtils.damp(moodValue[key], prof[key], 2.2, delta)
      }
    }

    // —— 语义动作（DSH）衰减。 ——
    let mSmile = 0
    let mBrows = 0
    let mArms = 0
    let mNod = 0
    let mShake = 0
    let mTilt = 0
    if (motion) {
      if (motionAt < 0) motionAt = lastElapsed
      const k = Math.max(0, 1 - (lastElapsed - motionAt) / MOTION_LIFE)
      if (k <= 0) {
        motion = null
        motionAt = -1
      } else {
        mSmile = motion.smile * k
        mBrows = motion.brows * k
        mArms = motion.arms * k
        if (motion.head === 'nod') mNod = k
        else if (motion.head === 'shake') mShake = k
        else if (motion.head === 'tilt') mTilt = k
      }
    }

    // —— 嘴型 viseme（说话）。 ——
    const vowel = Math.floor(lastElapsed * 7) % 4
    VOWELS.forEach((name, index) => {
      const modulation = 0.7 + Math.sin(lastElapsed * 15 + index) * 0.18
      morph(name, index === vowel ? energy * modulation : energy * 0.08)
    })
    morph('mouthOpen', energy * 0.32)

    // —— 表情（优先级：DSH motion > phase > 自主情绪）。 ——
    let smile = 0
    let browInnerUp = 0
    let browOuterUp = 0
    let eyeWide = 0
    let eyeSquint = 0
    if (motion) {
      const profile = MOTION_MOOD_PROFILES[motion.mood] || MOTION_MOOD_PROFILES.neutral
      smile = mSmile * 0.55 + profile.smile * 0.45
      browInnerUp = mBrows * 0.65 + profile.browInnerUp * 0.35
      browOuterUp = profile.browOuterUp
      eyeWide = profile.eyeWide
      eyeSquint = profile.eyeSquint
    } else if (phase === 'thinking') {
      smile = 0.02
      browInnerUp = 0.24
      browOuterUp = 0.0
      eyeWide = 0.0
      eyeSquint = 0.08
    } else if (phase === 'interrupted') {
      smile = 0.0
      browInnerUp = 0.3
      browOuterUp = 0.2
      eyeWide = 0.2
    } else if (phase === 'speaking') {
      smile = 0.14
      browInnerUp = 0.06
      eyeWide = 0.06
    } else {
      // idle / listening：用自主情绪 profile。
      smile = moodValue.smile
      browInnerUp = moodValue.browInnerUp
      browOuterUp = moodValue.browOuterUp
      eyeWide = moodValue.eyeWide
      eyeSquint = moodValue.eyeSquint
    }
    if (danceLevel > 0.01) {
      smile = Math.max(smile, 0.5 * danceLevel)
      eyeWide = Math.max(eyeWide, 0.06 * danceLevel)
    }
    morph('mouthSmileLeft', smile)
    morph('mouthSmileRight', smile)
    morph('mouthSmile', smile * 0.5)
    morph('browInnerUp', browInnerUp)
    morph('browOuterUpLeft', browOuterUp)
    morph('browOuterUpRight', browOuterUp)
    morph('eyeWideLeft', eyeWide)
    morph('eyeWideRight', eyeWide)
    morph('eyeSquintLeft', eyeSquint)
    morph('eyeSquintRight', eyeSquint)
    morph('cheekSquintLeft', smile * 0.55)
    morph('cheekSquintRight', smile * 0.55)

    // —— 眨眼 + 偶尔单眼眨眼（wink）。 ——
    if (lastElapsed >= nextBlink) {
      blinkStarted = lastElapsed
      nextBlink = lastElapsed + 2.2 + Math.random() * 3.2
    }
    const blinkProgress = blinkStarted < 0 ? 1 : (lastElapsed - blinkStarted) / 0.16
    const blink = blinkProgress < 1 ? Math.sin(blinkProgress * Math.PI) : 0
    if (lastElapsed >= nextWink && !speaking) {
      winkStarted = lastElapsed
      winkSide = Math.random() < 0.5 ? 'left' : 'right'
      nextWink = lastElapsed + 9 + Math.random() * 12
    }
    const winkProgress = winkStarted < 0 ? 1 : (lastElapsed - winkStarted) / 0.22
    const wink = winkProgress < 1 ? Math.sin(winkProgress * Math.PI) : 0
    morph('eyeBlinkLeft', Math.max(blink, winkSide === 'left' ? wink : 0))
    morph('eyeBlinkRight', Math.max(blink, winkSide === 'right' ? wink : 0))
    const eyeTurn = gazeYaw * AVATAR_GAZE_LIMITS.eyeYawShare
    morph('eyeLookOutLeft', eyeTurn < 0 ? -eyeTurn : 0)
    morph('eyeLookInRight', eyeTurn < 0 ? -eyeTurn : 0)
    morph('eyeLookInLeft', eyeTurn > 0 ? eyeTurn : 0)
    morph('eyeLookOutRight', eyeTurn > 0 ? eyeTurn : 0)
    // 俯仰：头骨先抬/低一部分，剩下的交给眼球（GLB 有 eyeLookUp/Down 四组 morph）。
    const eyePitch = THREE.MathUtils.clamp(gazePitch * 0.6, -0.5, 0.5)
    morph('eyeLookUpLeft', Math.max(0, eyePitch))
    morph('eyeLookUpRight', Math.max(0, eyePitch))
    morph('eyeLookDownLeft', Math.max(0, -eyePitch))
    morph('eyeLookDownRight', Math.max(0, -eyePitch))

    return { mArms, mNod, mShake, mTilt }
  }

  /**
   * 基础层：片段权重混合（idle ↔ walk，或 setBase 指定的片段）+ 时间同步。
   * 返回走路权重，供身体层判断"站着多少成分"。
   */
  function updateBaseLayer(delta: number) {
    // 动画片段先跑（idle 与 walk 按权重交叉淡入），程序化层再在动画结果上叠加。
    const walkWeight = walkAction ? THREE.MathUtils.smoothstep(walkShown, 0, 1) : 0
    const idleWeight = 1 - walkWeight
    // 基础层权重：淡入中按进度走；淡完停在 setBase 指定的片段上；auto 时 idle ↔ walk 按走路量混合。
    const autoWeight = (key: string) => (key === 'idle' ? idleWeight : key === 'walk' ? walkWeight : 0)
    if (baseFade) {
      baseFade.t = Math.min(1, baseFade.t + delta / baseFade.duration)
      const ease = baseFade.t * baseFade.t * (3 - 2 * baseFade.t)
      for (const [key, entry] of baseClips) {
        const target = baseFade.to === 'auto' ? autoWeight(key) : (key === baseFade.to ? 1 : 0)
        entry.weight = THREE.MathUtils.lerp(baseFade.from.get(key) ?? 0, target, ease)
        entry.action.setEffectiveWeight(entry.weight)
      }
      if (baseFade.t >= 1) baseFade = null
    } else if (baseAuto) {
      const idle = baseClips.get('idle')
      const walk = baseClips.get('walk')
      if (idle) { idle.weight = idleWeight; idle.action.setEffectiveWeight(idleWeight) }
      if (walk) { walk.weight = walkWeight; walk.action.setEffectiveWeight(walkWeight) }
    }
    // —— 里程驱动步态 ——
    // 相位跟"走过的米数"走，不跟时间走：走完一个步幅，步态正好走完一个周期，
    // 脚就必然落在它该落的位置。用 speed→timeScale 是间接的：阻尼有滞后、
    // 钳位会放弃匹配、中间任何一处单位错都变成打滑。
    const dx = root.position.x - lastRootX
    const dz = root.position.z - lastRootZ
    lastRootX = root.position.x
    lastRootZ = root.position.z
    const moved = Math.hypot(dx, dz)
    walkGroundSpeed = THREE.MathUtils.damp(walkGroundSpeed, delta > 1e-4 ? Math.min(moved / delta, 4) : 0, 6, delta)
    // 有符号前进量：沿角色朝向投影，倒退时相位倒放。
    const forwardX = Math.sin(root.rotation.y)
    const forwardZ = Math.cos(root.rotation.y)
    const advance = dx * forwardX + dz * forwardZ
    // 相位推进是 locomotion 的唯一计算：瞬移守卫、折回、倒退都在那个模块里。
    walkPhase = advancePhase(walkPhase, advance, walkStride)
    if (walkAction) {
      walkAction.paused = true
      walkAction.setEffectiveTimeScale(0)
      walkAction.time = walkPhase * walkAction.getClip().duration
    }
    if (clipsEnabled) {
      primeClipBones()
      mixer?.update(delta)
      captureClipBones()
    } else {
      restoreBind()
    }
    refreshBases()
    return { idleWeight, walkWeight }
  }

  /** 位移的唯一写入点：世界坐标 + 朝向。scene 与 performance 都经它，不直接改 root。 */
  function setTransform(position: { x: number; y: number; z: number }, yaw: number) {
    root.position.set(position.x, position.y, position.z)
    root.rotation.y = yaw
  }

  function update(elapsed: number, delta: number) {
    if (disposed) return
    lastElapsed = elapsed
    const poseT = THREE.MathUtils.clamp((elapsed - poseStarted) / poseDuration, 0, 1)
    const poseEase = poseT * poseT * (3 - 2 * poseT)
    for (const key of POSE_KEYS) {
      pose[key] = THREE.MathUtils.lerp(poseFrom[key], poseTarget[key], poseEase)
    }
    // 根节点转速：转身时上身比胯慢半拍，并朝转身方向侧倾；没有这根曲线，转身就是转盘。
    const rootYaw = root.rotation.y
    if (lastRootYaw === null) lastRootYaw = rootYaw
    const rawTurnRate = delta > 1e-4 ? angleDelta(rootYaw, lastRootYaw) / delta : 0
    lastRootYaw = rootYaw
    turnRateShown = THREE.MathUtils.damp(turnRateShown, THREE.MathUtils.clamp(rawTurnRate, -8, 8), 14, delta)
    const turnLag = THREE.MathUtils.clamp(
      -turnRateShown * TURN.lagPerRate.value, -TURN.maxLag.value, TURN.maxLag.value)
    const turnLean = THREE.MathUtils.clamp(
      -turnRateShown * TURN.leanPerRate.value, -TURN.maxLean.value, TURN.maxLean.value)

    let gazeTarget = gaze === 'human' ? -0.16 : gaze === 'content' ? 0.14 : 0
    let gazePitchTarget = 0
    if (gazePoint) {
      const dx = gazePoint.x - root.position.x
      const dz = gazePoint.z - root.position.z
      const worldYaw = Math.atan2(dx, dz)
      gazeTarget = THREE.MathUtils.clamp(angleDelta(worldYaw, root.rotation.y), -AVATAR_GAZE_LIMITS.yaw, AVATAR_GAZE_LIMITS.yaw)
      // 眼睛的高度取头骨世界坐标（模型没加载时用固定估值），再按水平距离算俯仰。
      const eyeY = head ? head.getWorldPosition(eyeWorld).y : root.position.y + EYE_HEIGHT_FALLBACK
      const flat = Math.hypot(dx, dz)
      gazePitchTarget = THREE.MathUtils.clamp(
        Math.atan2(gazePoint.y - eyeY, Math.max(flat, 0.25)),
        -AVATAR_GAZE_LIMITS.pitch,
        AVATAR_GAZE_LIMITS.pitch,
      )
    }
    gazeYaw = THREE.MathUtils.damp(gazeYaw, gazeTarget, 3.5, delta)
    gazePitch = THREE.MathUtils.damp(gazePitch, gazePitchTarget, 3.5, delta)
    if (semanticPin) {
      const spec = SEMANTICS[semanticPin]
      semanticFrame = {
        name: semanticPin,
        requested: semanticPin,
        base: spec.base,
        walk: 0,
        weight: 1,
        weights: {},
        pose: spec.pose,
        heading: spec.heading,
        active: true,
        done: false,
      }
      walkAmount = 0
    } else {
      // 语义执行器每帧都推进：交还控制权后，已经在播的一次性动作仍要把退出段走完，
      // 否则叠加层会停在最后一帧上（姿势被冻在弯腰里）。
      semanticFrame = semantic.update(delta)
      if (semanticEngaged) {
        walkAmount = semanticFrame.walk
        if (semanticFrame.base !== semanticBase) {
          semanticBase = semanticFrame.base
          setBase(semanticBase, 0.4)
        }
      }
    }
    walkShown = THREE.MathUtils.damp(walkShown, walkAmount, 8, delta)
    walkCycle += delta * (3 + walkShown * 3)
    // 站立成分：1 = 站着，0 = 在走。手写的躯干侧倾/扭转只服务于「站立转身」，
    // 叠在走路片段上会把脊柱一直压歪（尤其走弧线时 turnRate 持续非零）。
    // 走路时上半身全权交给片段，这是本次修「走路身体弯曲」的开关。
    const standFactor = 1 - THREE.MathUtils.smoothstep(walkShown, 0, 1)
    if (!model) return
    const base = updateBaseLayer(delta)
    const idleWeight = base.idleWeight

    shownLevel = THREE.MathUtils.damp(shownLevel, level, 12, delta)
    const speaking = phase === 'speaking'
    const energy = speaking ? shownLevel : 0

        const face = applyFace({ delta, speaking, energy })
    fillBodyDeltas({
      delta, speaking, idleWeight, standFactor, turnLag, turnLean,
      mArms: face.mArms, mNod: face.mNod, mShake: face.mShake, mTilt: face.mTilt,
    })


    // —— 语义叠加层：弯腰 / 行礼。权重来自语义层的包络（每根骨骼按链式延迟错开），舞蹈接管时让位。 ——
    // 包络本身已经是平滑曲线，再叠一层阻尼只会让末端骨骼拖得更久。
    const semanticShare = 1 - danceLevel
    semanticWeight = semanticFrame.weight * semanticShare
    const semWeightOf = (bone: string) => (semanticFrame.weights[bone] ?? semanticFrame.weight) * semanticShare
    if (semanticWeight > 0.002 && semanticFrame.pose) fillSemanticLayer(semanticFrame.pose, semWeightOf)
    else semActive = false

    // —— 舞蹈层：按拍摆位，叠在常规层之上。 ——
    danceLevel = THREE.MathUtils.damp(danceLevel, dance ? 1 : 0, 8, delta)
    if (dance) {
      const next = dancePose(dance.move, dance.beat, dance.intensity)
      for (const key of DANCE_POSE_KEYS) {
        danceTarget[key] = next[key]
        danceNow[key] = THREE.MathUtils.damp(danceNow[key], next[key], 16, delta)
      }
      danceShown = true
    } else if (danceShown) {
      let rest = 0
      for (const key of DANCE_POSE_KEYS) {
        danceTarget[key] = 0
        danceNow[key] = THREE.MathUtils.damp(danceNow[key], 0, 9, delta)
        rest = Math.max(rest, Math.abs(danceNow[key]))
      }
      if (rest < 0.002) {
        danceShown = false
        for (const key of DANCE_POSE_KEYS) danceNow[key] = 0
      }
    }
    // 站姿时记下脚踝高度，舞蹈层的落脚校正以它为基准。
    if (!dance && !danceShown) {
      footRestY = lowestFootY()
      toeRestY = lowestToeY()
    }
    // —— 状态机推进：只记时间与模式，不为权重做任何隐式转移 ——
    updateMachine(bodyMachine, delta)
    if (dance) {
      // 已经在舞蹈模式时 startDance 会拒绝，所以每帧调用是安全的；
      // routine 只是给调试看的标签，用一个稳定的值即可。
      if (bodyMachine.mode !== 'dance') startDance(bodyMachine, 'routine')
    } else if (bodyMachine.mode === 'dance') {
      endDance(bodyMachine)
    }
    if (semanticFrame.active && semanticWeight > 0.002) {
      // 只在动作名变化时进入 act，否则每帧都会重置 elapsed。
      if (bodyMachine.mode !== 'act' || bodyMachine.action !== semanticFrame.name) {
        playAction(bodyMachine, semanticFrame.name)
      }
    } else if (bodyMachine.mode === 'act') {
      endAction(bodyMachine)
    }
    markWalking(bodyMachine, walkAmount > 0.05)
    setPose(bodyMachine, STAND_OF_PHASE[phase] || 'idle')
    publishState()

    if (debugPose) fillDanceLayer(debugPose, 1)
    else if (danceShown) fillDanceLayer(danceNow, danceLevel)
    else danceActive = false

    // —— 唯一的骨骼写入点 ——
    composeFrame()

    // 语义动作的髋部位移 + 足锁：必须在合成之后，基于最终姿态。
    if (semActive && semanticFrame.pose) applySemanticHips(semanticFrame.pose, semWeightOf)

    // —— 手指手势（说话时随能量张合；非说话时按情绪 profile）。 ——
    const handPose: HandPose = motion
      ? (face.mArms > 0.5 ? 'open' : 'relax')
      : speaking
        ? (energy > 0.4 ? 'open' : 'relax')
        : (phase === 'thinking' ? 'grasp' : (MOODS[autoMood]?.handPose || 'relax'))
    const handStrength = speaking ? 0.4 + energy * 0.6 : 1.0
    const fingerPose: HandPose = danceLevel > 0.3 ? 'open' : handPose
    applyHandPose('Left', fingerPose, handStrength, delta)
    applyHandPose('Right', fingerPose, handStrength, delta)

    // —— 足锁单调用点（§7.5）：合成之后，由当前模式决定唯一的脚锁主人。 ——
    const owner = footLockOwner()
    if (owner) {
      // 主人切换（走→鞠躬、站→走）时，上一模式的脚锁状态（锚点/惯性）不复用：
      // 陈旧锚点会污染新动作的落脚。
      if (owner.mode !== lastFootOwner) {
        leftLock = null
        rightLock = null
        lastFootOwner = owner.mode
      }
      if (owner.settle > 0) settleFeet(owner.settle)
      applyFootLock(delta, owner.level, owner.sl, owner.sr, owner.unlock)
    } else {
      lastFootOwner = null
    }
  }

  // 调试出口（仅 ?debug）：读动画权重与骨骼世界坐标，验证姿态时不必靠截图猜。
  if (typeof location !== 'undefined' && new URLSearchParams(location.search).has('debug')) {
    ;(window as unknown as Record<string, unknown>).__avatar = {
      root,
      head: () => ({ ...headDebug }),
      rig: () => ({ issues: rigIssues, measurements: rigMeasurements }),
      setClips: (on: boolean) => { clipsEnabled = on },
      setBase: (name: string, duration = 0.4) => setBase(name, duration),
      ual: () => ({ ...ualState }),
      /** 把某个基础片段钉到指定时间（定点采样用）。 */
      setClipTime: (name: string, time: number) => {
        const entry = baseClips.get(name)
        if (!entry) return false
        // 先 reset 再钉时间：播完的动作是 paused，不复位的话钉了时间也不会生效
        entry.action.reset()
        entry.action.time = time
        return true
      },
      /** 某个基础片段的动作状态（一次性片段是否停在末帧）。 */
      clipState: (name: string) => {
        const entry = baseClips.get(name)
        if (!entry) return null
        const action = entry.action
        return {
          time: action.time,
          duration: action.getClip().duration,
          paused: action.paused,
          enabled: action.enabled,
          weight: action.getEffectiveWeight(),
          loop: action.loop,
        }
      },
      /** 冻结 / 恢复基础层时间推进（定点采样用）。 */
      setMixerScale: (value: number) => {
        if (mixer) mixer.timeScale = value
        return !!mixer
      },
      setGesture: (value: AvatarGesture) => setGesture(value),
      setGaze: (value: AvatarGaze) => setGaze(value),
      setGazePoint: (point: AvatarPoint) => setGazePoint(point),
      /** 定点设表情指令（情绪/头部/手臂/微笑/眉）。 */
      setMotion: (value: AvatarMotion | null) => setMotion(value),
      /** 姿态验收阈值（唯一真源在 anim/tuning.ts 的 ACCEPTANCE 表）。 */
      acceptance: () => valuesOf(ACCEPTANCE),
      /** 走路的速度口径：片子步幅推出的期望地面速度、实测地面速度、当前时间缩放。 */
      walkInfo: () => ({
        cycleSpeed: Number(walkCycleSpeed.toFixed(3)),
        groundSpeed: Number(walkGroundSpeed.toFixed(3)),
        timeScale: walkAction ? Number(walkAction.getEffectiveTimeScale().toFixed(3)) : 0,
        stride: Number((walkCycleSpeed * (walkAction ? walkAction.getClip().duration : 0)).toFixed(3)),
        duration: walkAction ? Number(walkAction.getClip().duration.toFixed(3)) : 0,
        shown: Number(walkShown.toFixed(3)),
        phase: Number(walkPhase.toFixed(3)),
        strideM: Number(walkStride.toFixed(3)),
      }),
      /** 骨骼所有权审计：当前各覆盖层的声明与预算溢出。 */
      layers: () => ownershipAudit(),
      /** 片段层的内部状态：排查"某根骨被冻在 bind"用。 */
      clipDebug: (name = 'RightHand') => {
        const bone = boneObjects.get(name)
        const out = clipOut.get(name)
        return {
          bone: bone ? [bone.quaternion.x, bone.quaternion.y, bone.quaternion.z, bone.quaternion.w] : null,
          clipOut: out ? [out.x, out.y, out.z, out.w] : null,
          inClipBones: clipBones.has(name),
          base: (() => { const b = bindQuats.get(name); return b ? [b.x, b.y, b.z, b.w] : null })(),
          actions: [...baseClips.entries()].map(([key, entry]) => ({
            key,
            weight: entry.weight,
            effective: entry.action.getEffectiveWeight(),
            running: entry.action.isRunning(),
            time: Number(entry.action.time.toFixed(3)),
          })),
          mixerTime: mixer ? Number(mixer.time.toFixed(3)) : null,
          clipsEnabled,
          // 排查用：同名骨骼数量 > 1 说明场景里还留着上一具数字人，
          // getObjectByName 与 mixer 绑定的可能不是同一个对象。
          handCount: (() => { let n = 0; root.traverse((o) => { if (o.name === name) n += 1 }); return n })(),
          modelCount: root.children.length,
        }
      },
      /** 身体状态机：模式、体态细分、动作名、基础片段。 */
      mode: () => ({
        mode: bodyMachine.mode,
        pose: bodyMachine.pose,
        action: bodyMachine.action,
        routine: bodyMachine.routine,
        elapsed: bodyMachine.elapsed,
        baseClip: baseClip(bodyMachine),
        semanticLayer: semActive,
        danceLayer: danceActive,
      }),
      /** 立刻触发一次眨眼（眨眼是随机定时的，验收需要确定性入口）。 */
      forceBlink: () => { blinkStarted = lastElapsed },
      /** 模型实际带的 morph 通道名（排查"通道缺失"用）。 */
      morphs: () => [...morphIndices.keys()].sort(),
      /** 表情通道的当前权重（morph 输出），表情层验收用。 */
      face: () => {
        const read = (name: string) => {
          const list = morphIndices.get(name)
          if (!list || !list.length) return 0
          const entry = list[0]
          const influences = entry.mesh.morphTargetInfluences
          return influences ? influences[entry.index] ?? 0 : 0
        }
        return {
          blinkL: read('eyeBlinkLeft'),
          blinkR: read('eyeBlinkRight'),
          smileL: read('mouthSmileLeft'),
          smile: read('mouthSmile'),
          brow: read('browInnerUp'),
          aa: read('viseme_aa'),
          ee: read('viseme_E'),
          oh: read('viseme_O'),
          ou: read('viseme_U'),
        }
      },
      /** 舞蹈足锁当前状态（探针用：确认它真的在跑）。 */
      footLock: () => ({
        toeRestY,
        footRestY,
        level: danceLevel,
        shown: danceShown,
        hasToe: { left: !!leftToe, right: !!rightToe },
        left: leftLock ? {
          state: leftLock.state, weight: leftLock.weight, contact: leftLock.contact,
          speed: Math.hypot(leftLock.inputVelocity.x, leftLock.inputVelocity.z),
          height: leftLock.lastInput.y - (toeRestY ?? 0),
          anchor: [leftLock.anchor.x, leftLock.anchor.y, leftLock.anchor.z],
          out: [leftLock.inertial.position.x, leftLock.inertial.position.y, leftLock.inertial.position.z],
        } : null,
        right: rightLock ? {
          state: rightLock.state, weight: rightLock.weight,
          anchor: [rightLock.anchor.x, rightLock.anchor.y, rightLock.anchor.z],
          out: [rightLock.inertial.position.x, rightLock.inertial.position.y, rightLock.inertial.position.z],
        } : null,
      }),
      /** 定点设走路量（0=站，1=走）：配合 setBase 对比不同走路片段。 */
      setWalk: (value: number) => setWalk(value),
      /** 定点设体态阶段（idle / listening / thinking / speaking / interrupted）。 */
      setPhase: (value: AvatarPhase) => setPhase(value),
      /** 定点设语音电平（口型）。 */
      setLevel: (value: number) => setLevel(value),
      /** 钉住体态阶段：之后外部的 setPhase 一律忽略（验收/标定用）。 */
      pinPhase: (value: AvatarPhase | null) => {
        // 先放开、设置、再钉住：setPhase 本身会看 pinnedPhase 早退。
        pinnedPhase = null
        if (value) { setPhase(value); pinnedPhase = value }
      },
      /** 钉住语音电平：之后外部的 setLevel 一律忽略（验收/标定用）。 */
      pinLevel: (value: number | null) => {
        pinnedLevel = value
        if (value !== null) level = Math.max(0, Math.min(1, value))
      },
      setSemantic: (value: MotionSemantic | null) => setSemantic(value),
      /**
       * 标定用：直接套一组语义姿态（骨骼偏移 + 髋后移）并立刻读关键骨骼的世界坐标。
       * 同步执行，不受下一帧影响；下一帧骨骼照常回到片段输出。
       */
      probeSemanticPose: (bones: Record<string, [number, number, number]>, hipsBack = 0) => {
        if (!model) return null
        fillSemanticLayer({ bones, hipsBack }, () => 1)
        composeFrame()
        applySemanticHips({ bones, hipsBack }, () => 1)
        root.updateWorldMatrix(true, true)
        return Object.fromEntries(['Hips', 'Spine', 'Spine1', 'Spine2', 'Neck', 'Head', 'LeftShoulder', 'LeftArm',
          'LeftForeArm', 'LeftHand', 'RightShoulder', 'RightArm', 'RightForeArm', 'RightHand',
          'LeftUpLeg', 'LeftFoot', 'RightUpLeg', 'RightFoot'].map((name) => {
          const bone = root.getObjectByName(name)
          const el = bone?.matrixWorld.elements
          return [name, el ? [el[12], el[13], el[14]] : null]
        }))
      },
      /** 把某个语义姿态钉在满权重（标定 / 定点截图用）；null 取消。 */
      pinSemantic: (value: MotionSemantic | null) => {
        if (value !== null && !isMotionSemantic(value)) return false
        semanticPin = value
        semanticEngaged = value !== null
        return true
      },
      semantic: () => ({ ...semanticFrame, engaged: semanticEngaged, shownWeight: semanticWeight }),
      /** IK 落脚状态：脚踝目标（root 局部）与上一帧有没有够不着。 */
      ik: () => ({
        clamped: ikClamped,
        left: leftLock ? { state: leftLock.state, weight: leftLock.weight } : null,
        right: rightLock ? { state: rightLock.state, weight: rightLock.weight } : null,
      }),
      /** 调试：把所有骨骼摆到「bind × 站姿」并记下脚踝落点（关掉片段层标定时用）。 */
      standPose: () => {
        for (const [name, bone] of boneObjects) {
          const bind = bindQuats.get(name)
          if (!bind) continue
          const next = poseFromBind(bind, standDeltas.get(name) || IDENTITY_QUAT)
          bone.quaternion.set(next.x, next.y, next.z, next.w)
        }
        if (hips && baseHipsPosition) hips.position.copy(baseHipsPosition)
        // 足锁的锚点由下一帧按"落地那一刻"重新采，这里只需要清掉旧锚点。
        leftLock = null
        rightLock = null
        return true
      },
      gestureWeights: () => ({ ...gestureWeights }),
      baseClips: () => ({ auto: baseAuto, fading: !!baseFade, clips: [...baseClips].map(([name, entry]) => ({ name, weight: entry.weight })) }),
      setDance: (value: AvatarDance | null) => setDance(value),
      setPose: (value: Partial<DancePose> | null) => { debugPose = value ? { ...zeroDancePose(), ...value } : null },
      internals: () => ({
        danceLevel,
        danceShown,
        footRestY,
        low: lowestFootY(),
        hipsLocal: hips ? hips.position.toArray() : null,
        baseHips: baseHipsPosition ? baseHipsPosition.toArray() : null,
        clipHips: clipOutPosition.get('Hips')?.toArray() ?? null,
        clipPositionBones: [...clipOutPosition.keys()],
        walk: !!walkAction,
        parentScale: hips?.parent ? hips.parent.getWorldScale(new THREE.Vector3()).toArray() : null,
        parentQuat: hips?.parent ? hips.parent.getWorldQuaternion(new THREE.Quaternion()).toArray() : null,
      }),
      /** 同步套一份舞蹈姿态并立刻读骨骼（标定幅度用，不等下一帧）。 */
      poseNow: (value: Partial<DancePose>) => {
        // 标定探针也走同一条路径：填层 → 合成，不另开一条写骨骼的捷径。
        fillDanceLayer({ ...zeroDancePose(), ...value }, 1)
        composeFrame()
        return Object.fromEntries(['LeftHand', 'RightHand', 'LeftFoot', 'RightFoot', 'LeftToeBase', 'Hips', 'Head'].map((name) => {
          const bone = root.getObjectByName(name)
          const e = bone?.matrixWorld.elements
          return [name, e ? [e[12], e[13], e[14]] : null]
        }))
      },
      /**
       * 从 bind 出发实测某根骨骼某个轴的末端位移方向（模型空间），给 RIG_CONTRACT 补声明用。
       * 与 measureRig 同一套测法：bind × 欧拉偏移，不叠站姿。
       */
      measureAxis: (boneName: string, endName: string, axis: RigAxis, angle = RIG_PROBE_ANGLE) => {
        const bone = boneObjects.get(boneName)
        const end = boneObjects.get(endName)
        const bind = bindQuats.get(boneName)
        if (!bone || !end || !bind || !model) return null
        const modelQuatInv = model.getWorldQuaternion(new THREE.Quaternion()).invert()
        const before = new THREE.Vector3()
        const after = new THREE.Vector3()
        bone.quaternion.copy(bind)
        root.updateWorldMatrix(true, true)
        end.getWorldPosition(before)
        target.setFromEuler(euler.set(axis === 'x' ? angle : 0, axis === 'y' ? angle : 0, axis === 'z' ? angle : 0))
        bone.quaternion.copy(bind).multiply(target)
        root.updateWorldMatrix(true, true)
        end.getWorldPosition(after)
        bone.quaternion.copy(bind)
        root.updateWorldMatrix(true, true)
        const probe = after.clone().sub(before).applyQuaternion(modelQuatInv)
        const direction = normalizeDirection({ x: probe.x, y: probe.y, z: probe.z })
        return direction ? { length: probe.length(), direction } : { length: probe.length(), direction: null }
      },
      /** 站姿之上给单根骨骼加一个欧拉偏移，返回末端骨骼前后的世界坐标（标定幅度用）。 */
      probe: (boneName: string, x: number, y: number, z: number, endName: string) => {
        const bone = boneObjects.get(boneName)
        const end = boneObjects.get(endName)
        const bind = bindQuats.get(boneName)
        if (!bone || !end || !bind) return null
        const saved = bone.quaternion.clone()
        const stand = standDeltas.get(boneName) || IDENTITY_QUAT
        root.updateWorldMatrix(true, true)
        const before = end.getWorldPosition(new THREE.Vector3())
        const next = poseFromBind(bind, quatMultiply(stand, quatFromEuler(x, y, z)))
        bone.quaternion.set(next.x, next.y, next.z, next.w)
        root.updateWorldMatrix(true, true)
        const after = end.getWorldPosition(new THREE.Vector3())
        bone.quaternion.copy(saved)
        root.updateWorldMatrix(true, true)
        return { before: before.toArray(), after: after.toArray() }
      },
      state: () => ({
        model: !!model,
        mixer: !!mixer,
        bindCount: bindQuats.size,
        idleWeight: idleAction?.getEffectiveWeight() ?? null,
        walkWeight: walkAction?.getEffectiveWeight() ?? null,
        walkAmount,
        walkShown,
        clipBones: [...clipBones],
        bones: Object.fromEntries(['LeftArm', 'LeftForeArm', 'LeftHand', 'RightArm', 'RightForeArm', 'RightHand', 'LeftFoot', 'RightFoot', 'LeftToeBase', 'RightToeBase', 'Hips', 'Head']
          .map((name) => {
            const bone = root.getObjectByName(name)
            const e = bone?.matrixWorld.elements
            return [name, e ? [e[12], e[13], e[14]].map((v) => Number(v.toFixed(3))) : null]
          })),
      }),
    }
  }

  /** 释放模型占用的 GPU 资源与所有引用；可重复调用。 */
  function dispose() {
    if (disposed) return
    disposed = true
    if (mixer) {
      mixer.stopAllAction()
      if (model) { try { mixer.uncacheRoot(model) } catch { /* 已经摘掉的根 */ } }
      mixer = null
    }
    idleAction = null
    walkAction = null
    root.traverse((item) => {
      const mesh = item as THREE.Mesh
      const geometry = mesh.geometry
      if (geometry) geometry.dispose()
      const material = mesh.material
      const list = Array.isArray(material) ? material : material ? [material] : []
      for (const mat of list) {
        // 贴图可能是共享的，但换下来的模型没有别的使用者——一并释放。
        for (const value of Object.values(mat as unknown as Record<string, unknown>)) {
          if (value && typeof value === 'object' && (value as THREE.Texture).isTexture) {
            (value as THREE.Texture).dispose()
          }
        }
        mat.dispose()
      }
    })
    root.clear()
    boneObjects.clear()
    bindQuats.clear()
    clipOut.clear()
    clipOutPosition.clear()
    baseClips.clear()
    standDeltas.clear()
    fingerCurl.clear()
    model = null
  }

  return { root, ready, setTransform, setLevel, setPhase, setGaze, setGazePoint, setWalk, setGesture, setSemantic, setMotion, setDance, setOutfit, setBodyShape, setSkinTone, update, state: snapshot, on: subscribe, dispose }
}
