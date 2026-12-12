// 点击焦点：准备阶段点物件只转头看，到点红点消失、身体回正。
// 直播阶段的「走过去站住」由 StudioApp 的走位编排接管，这里只负责朝向计算。
// 纯逻辑，零运行时依赖（单测编译后直接跑）。
//
// 设计约束：
// 1. 这里只有策略和状态机，没有任何物件坐标。物件表由 studio-scene 在搭场景时登记，
//    锚点来自场景几何，角度按主播当前位置现算 —— 换站位、加物件都不用改这个文件。
// 2. 只认点击：不做悬停/轨迹追踪，指针移动不产生任何焦点事件。
// 3. 可调参数集中在 DEFAULT_FOCUS_SETTINGS，单物件差异用 FocusTarget 的字段表达，
//    不写 if (id === 'xxx')。
//
// 身体怎么转不在这里：这里只给「目标朝向」，实际转的曲线由 studio-turn.ts 负责。

import { angleDelta, clamp } from './studio-math'
import { AVATAR_GAZE_LIMITS, type AvatarPoint, type StudioShot } from './studio-types'

/** 物件类型：只影响呈现与调试，不参与角度计算。 */
export type FocusKind = 'screen' | 'art' | 'light' | 'stage'

export interface FocusTarget {
  /** 稳定 id（场景内唯一），状态机只认 id。 */
  id: string
  /** 给人看的名字，日志/编排用。 */
  label: string
  kind: FocusKind
  /** 物件在世界里的聚焦点（大屏是分区中心，挂画是画心，灯带是灯带中心）。 */
  anchor: AvatarPoint
  /** 点击后站到哪（世界坐标）。不填时由锚点推：墙面物件取同方位角的走道点。 */
  approach?: AvatarPoint
  /** 覆盖全局身体转角上限（弧度）；不填用 settings.bodyCapRad。 */
  bodyCapRad?: number
  /** 该物件建议的机位。当前只是数据，供导演/后续编排读取。 */
  shot?: StudioShot
}

export interface FocusSettings {
  /** 一次点击保持多久（毫秒），到点开始收口。 */
  holdMs: number
  /** 红点淡出时长（毫秒）。 */
  fadeMs: number
  /** 身体相对起始朝向的最大转角（弧度）。 */
  bodyCapRad: number
  /** 头 + 眼能补的转角（弧度），由 AVATAR_GAZE_LIMITS 推出。 */
  reachRad: number
  /** 按下到抬起的位移超过多少像素就不算点击。 */
  clickSlopPx: number
  /** 按下到抬起超过多少毫秒就不算点击。 */
  clickMaxMs: number
}

/** 头 + 眼最多能补的角度：低头/抬头、转眼都算在这。 */
export const FOCUS_REACH_RAD = AVATAR_GAZE_LIMITS.headYaw + AVATAR_GAZE_LIMITS.yaw * AVATAR_GAZE_LIMITS.eyeYawShare

export const DEFAULT_FOCUS_SETTINGS: FocusSettings = {
  // 点一下看这么久；到点红点淡出、身体回正。再点别处会重新计时。
  holdMs: 3500,
  fadeMs: 220,
  // 100°：有效视线约 152°，是「侧身回望」；中区在正后方，场景给那个物件单独放宽。
  bodyCapRad: (100 * Math.PI) / 180,
  reachRad: FOCUS_REACH_RAD,
  clickSlopPx: 5,
  clickMaxMs: 300,
}

export interface FocusPose {
  /** 目标在世界里的方位角（+z 为 0）。 */
  yaw: number
  /** 身体应该转到的世界 yaw。 */
  bodyYaw: number
  /** 视线落点（直接交给数字人做 look-at）。 */
  lookAt: AvatarPoint
}

/**
 * 把「物件 + 主播位置」算成一次朝向。
 * homeYaw 是主播这次聚焦前的站姿朝向：身体转角的夹取是相对它算的，
 * 所以站在不同站位上点同一个物件，转法是合理的。
 */
export function focusPoseFor(
  target: FocusTarget,
  avatar: AvatarPoint,
  settings: FocusSettings = DEFAULT_FOCUS_SETTINGS,
  homeYaw = 0,
): FocusPose {
  const yaw = Math.atan2(target.anchor.x - avatar.x, target.anchor.z - avatar.z)
  const delta = angleDelta(yaw, homeYaw)
  const reach = Math.max(0, settings.reachRad)
  // 头 + 眼够得着就不动身体；够不着就把「差的那段」留给颈眼。
  const wantedBodyYaw = Math.abs(delta) <= reach
    ? homeYaw
    : yaw - Math.sign(delta) * reach
  const cap = Math.max(0, target.bodyCapRad ?? settings.bodyCapRad)
  const bodyYaw = homeYaw + clamp(angleDelta(wantedBodyYaw, homeYaw), -cap, cap)
  return { yaw, bodyYaw, lookAt: { ...target.anchor } }
}

export type FocusPhase = 'idle' | 'active' | 'releasing'

export interface FocusSnapshot {
  phase: FocusPhase
  /** 当前聚焦的物件 id；releasing 时保留到淡出结束。 */
  targetId: string | null
  /** 红点不透明度 0..1。 */
  alpha: number
}

export interface StudioFocusController {
  /** 点击物件：null = 点空白，立即收口。 */
  focus: (id: string | null, now: number) => void
  /** 立即清空（切表演/排练/换场时用）。 */
  abort: () => void
  /** 推进状态机，返回当前快照。 */
  update: (now: number) => FocusSnapshot
  /** 最近一次 update 的结果。 */
  state: () => FocusSnapshot
}

/**
 * 点击焦点状态机：点击 → 保持 holdMs → 淡出 fadeMs → idle。
 * 不碰场景、不碰定时器，所有时间由调用方用 now（毫秒）推进，所以可以单测。
 */
export function createStudioFocus(settings: FocusSettings = DEFAULT_FOCUS_SETTINGS): StudioFocusController {
  let activeId: string | null = null
  let holdUntil = 0
  let releaseAt = 0
  let snapshot: FocusSnapshot = { phase: 'idle', targetId: null, alpha: 0 }

  function startRelease(now: number) {
    if (!activeId || releaseAt) return
    releaseAt = now
  }

  function focus(id: string | null, now: number) {
    if (id === null) {
      startRelease(now)
      return
    }
    // 点新物件 = 重新计时并换目标；点同一个物件也重新计时。
    activeId = id
    holdUntil = now + settings.holdMs
    releaseAt = 0
  }

  function abort() {
    activeId = null
    holdUntil = 0
    releaseAt = 0
    snapshot = { phase: 'idle', targetId: null, alpha: 0 }
  }

  function update(now: number): FocusSnapshot {
    if (activeId && !releaseAt && now >= holdUntil) startRelease(now)
    if (releaseAt && now - releaseAt >= settings.fadeMs) {
      activeId = null
      releaseAt = 0
    }

    let phase: FocusPhase = 'idle'
    let alpha = 0
    if (activeId && !releaseAt) {
      phase = 'active'
      alpha = 1
    } else if (activeId && releaseAt) {
      phase = 'releasing'
      alpha = clamp(1 - (now - releaseAt) / settings.fadeMs, 0, 1)
    }
    snapshot = { phase, targetId: activeId, alpha }
    return snapshot
  }

  return { focus, abort, update, state: () => snapshot }
}
