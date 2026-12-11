// 身体状态机：数字人"现在在干什么"的唯一答案。
//
// 重构前这套东西散在 phase / semantic / dance / motion 四个变量里，互相覆盖，
// 最后由"谁后写"决定。这里把它们收成四个互斥的 mode + 一个站姿细分，
// 并把"能不能打断"写成显式规则，而不是散落在各处的 if。
//
// mode:
//   stand  站着（pose 细分 idle/listen/think/speak）
//   walk   走路（基础层换成走路片段）
//   act    一次性动作（鞠躬 / 行礼 / 手势），播完回 resume
//   dance  暖场舞蹈，独占：压制其它一切

export type BodyMode = 'stand' | 'walk' | 'act' | 'dance'
export type StandPose = 'idle' | 'listen' | 'think' | 'speak'

/** act 结束要回到的"底层"状态（act 不能再嵌套 act）。 */
export interface ResumePoint {
  mode: 'stand' | 'walk'
  pose: StandPose
}

export interface BodyMachine {
  mode: BodyMode
  /** mode === 'stand' 时的体态细分。 */
  pose: StandPose
  /** mode === 'act' 时的动作名。 */
  action: string | null
  /** 这次动作能不能被别的动作打断。 */
  actionInterruptible: boolean
  /** mode === 'dance' 时的曲目 id。 */
  routine: string | null
  resume: ResumePoint
  /** 距上一次 **mode** 变化的时间（秒）。站姿细分变化不重置它——那是子状态。 */
  elapsed: number
  /** 状态变化计数，供调试/去重。 */
  revision: number
}

export function createBodyMachine(pose: StandPose = 'idle'): BodyMachine {
  return {
    mode: 'stand',
    pose,
    action: null,
    actionInterruptible: true,
    routine: null,
    resume: { mode: 'stand', pose },
    elapsed: 0,
    revision: 0,
  }
}

function remember(machine: BodyMachine): ResumePoint {
  if (machine.mode === 'walk') return { mode: 'walk', pose: machine.pose }
  return { mode: 'stand', pose: machine.pose }
}

function enter(machine: BodyMachine, mode: BodyMode): void {
  machine.mode = mode
  machine.elapsed = 0
  machine.revision += 1
}

/** 只想改站姿细分时用；走路/动作/舞蹈期间不允许偷偷改。 */
export function setPose(machine: BodyMachine, pose: StandPose): boolean {
  if (machine.mode !== 'stand') return false
  if (machine.pose === pose) return false
  machine.pose = pose
  machine.revision += 1
  return true
}

/** 起走/停走。动作和舞蹈期间拒绝——它们自己有更强的所有权。 */
export function setWalk(machine: BodyMachine, walking: boolean): boolean {
  if (walking) {
    if (machine.mode !== 'stand' && machine.mode !== 'walk') return false
    if (machine.mode === 'walk') return false
    enter(machine, 'walk')
    return true
  }
  if (machine.mode !== 'walk') return false
  enter(machine, 'stand')
  return true
}

/**
 * 播一次性动作。
 *
 * 舞蹈期间一律拒绝（独占）；已经在做动作时，如果当前动作不可打断，也拒绝。
 * 被打断的动作不记录 resume——它本来就没播完，回退的目标由新动作接续。
 */
export function playAction(machine: BodyMachine, action: string, interruptible = true): boolean {
  if (machine.mode === 'dance') return false
  if (machine.mode === 'act' && !machine.actionInterruptible) return false
  if (machine.mode !== 'act') machine.resume = remember(machine)
  machine.action = action
  machine.actionInterruptible = interruptible
  enter(machine, 'act')
  return true
}

/** 动作播完（或被外部停掉）：回到发起前的状态。 */
export function endAction(machine: BodyMachine): boolean {
  if (machine.mode !== 'act') return false
  machine.action = null
  machine.mode = machine.resume.mode
  machine.pose = machine.resume.pose
  machine.elapsed = 0
  machine.revision += 1
  return true
}

/** 开始一支舞：记住当前状态，跳完回这里。 */
export function startDance(machine: BodyMachine, routine: string): boolean {
  if (machine.mode === 'dance') return false
  machine.resume = remember(machine)
  machine.routine = routine
  machine.action = null
  enter(machine, 'dance')
  return true
}

export function endDance(machine: BodyMachine): boolean {
  if (machine.mode !== 'dance') return false
  machine.routine = null
  machine.mode = machine.resume.mode
  machine.pose = machine.resume.pose
  machine.elapsed = 0
  machine.revision += 1
  return true
}

/** 每帧推进：只记时间，不做隐式状态转移（转移必须由调用方显式触发）。 */
export function updateMachine(machine: BodyMachine, delta: number): void {
  machine.elapsed += Math.max(0, delta)
}

/**
 * 当前 mode 对应的基础层片段名。
 * dance / act 的片段由各自的层提供，基础层仍然保持站或走的姿态。
 */
export function baseClip(machine: BodyMachine): 'idle' | 'walk' {
  if (machine.mode === 'walk') return 'walk'
  if (machine.mode === 'stand') return 'idle'
  // act / dance：基础层沿用回退目标，避免动作结束时"从走路突然站住"。
  return machine.resume.mode === 'walk' ? 'walk' : 'idle'
}

/** 当前是否处于"有更强所有权"的状态（动作/舞蹈），此时手写叠加层应让位。 */
export function holdsOwnership(machine: BodyMachine): boolean {
  return machine.mode === 'act' || machine.mode === 'dance'
}
