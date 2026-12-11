import type { AvatarMotion, AvatarGesture, AvatarGaze, StudioShot } from './studio-types'
import type { BodyPosition, Obstacle, PerformanceAction, PositionId } from './studio-capabilities'
import { ARC_LANE_RADIUS, ARC_S_LIMIT, CUE_LIMITS, OBSTACLES, PERFORMANCE_LIMITS, POSITIONS, TARGETS, arcPoint, arcS, clampArcS } from './studio-capabilities'
import { SEMANTICS, isMotionSemantic, poseChainDelay, type MotionSemantic } from './studio-semantics'

export interface PerformanceScene {
  setAvatarTransform: (position: BodyPosition, yaw: number) => void
  setAvatarWalk: (amount: number) => void
  setAvatarGesture: (gesture: AvatarGesture) => void
  setAvatarGaze: (target: AvatarGaze) => void
  setAvatarLookAt: (position: BodyPosition) => void
  setAvatarMotion: (motion: AvatarMotion | null) => void
  /** 统一运动系统的语义入口：站 / 走 / 转身 / 弯腰 / 行礼；null 交还控制权。 */
  setAvatarSemantic: (semantic: MotionSemantic | null) => boolean
  setShot: (shot: StudioShot, animate?: boolean) => void
}

export interface PerformanceEvent {
  status: 'started' | 'step' | 'done' | 'stopped' | 'failed'
  action?: PerformanceAction
  index: number
  position: BodyPosition
  message?: string
}

const CAMERA_SHOTS: StudioShot[] = ['wide', 'ai', 'orbit']
const ACTIONS = ['walk_to', 'return_home', 'arc_walk', 'walk_focus', 'face', 'gaze', 'gesture', 'emotion', 'semantic', 'wait', 'camera', 'idle']
const GESTURES = ['point', 'wave', 'open', 'neutral']
const GAZE_TARGETS = ['audience', 'human', 'content', 'camera']
const MOODS = ['warm', 'neutral', 'serious', 'excited', 'curious', 'empathetic']
const HEADS = ['nod', 'shake', 'tilt', 'neutral']
const DETOUR_MARGIN = 0.35

function validateSequence(sequence: PerformanceAction[]) {
  if (!Array.isArray(sequence)) throw new Error('动作序列不是数组')
  return sequence.slice(0, PERFORMANCE_LIMITS.maxActions).map((item) => {
    if (!item || typeof item !== 'object' || !ACTIONS.includes(item.action)) throw new Error('未知动作')
    if (item.target !== undefined && typeof item.target !== 'string') throw new Error('目标不是字符串')
    if (item.action === 'walk_to' && !(item.target && Object.prototype.hasOwnProperty.call(POSITIONS, item.target))) throw new Error('未知站位')
    if (item.action === 'arc_walk') {
      if (item.mode !== 'absolute' && item.mode !== 'along') throw new Error('未知走弧模式')
      const value = item.mode === 'absolute' ? item.s : item.delta
      if (!Number.isFinite(value)) throw new Error('弧线走位缺少米数')
      if (Math.abs(Number(value)) > (item.mode === 'absolute' ? ARC_S_LIMIT + 1 : CUE_LIMITS.maxMove)) throw new Error('弧线走位超出范围')
    }
    if (item.action === 'walk_focus') {
      if (!item.focus || !/^[A-Za-z0-9._-]{1,64}$/.test(item.focus)) throw new Error('未知物件')
    }
    if ((item.action === 'face' || item.action === 'gaze') &&
        !GAZE_TARGETS.includes(item.target || '') && !(item.target || '').startsWith('object:')) throw new Error('未知朝向目标')
    if (item.action === 'camera' && !CAMERA_SHOTS.includes(item.target as StudioShot)) throw new Error('未知机位')
    if (item.action === 'gesture' && item.name !== undefined && !GESTURES.includes(item.name)) throw new Error('未知手势')
    if (item.action === 'semantic' && !isMotionSemantic(item.semantic)) throw new Error('未知语义')
    if (item.duration !== undefined && (!Number.isFinite(item.duration) || item.duration <= 0 || item.duration > PERFORMANCE_LIMITS.maxWait)) throw new Error('动作时长非法')
    if (item.mood !== undefined && !MOODS.includes(item.mood)) throw new Error('未知情绪')
    if (item.head !== undefined && !HEADS.includes(item.head)) throw new Error('未知头部动作')
    for (const key of ['arms', 'smile', 'brows'] as const) {
      if (item[key] !== undefined && !Number.isFinite(item[key] as number)) throw new Error(`非法数值：${key}`)
    }
    return item
  })
}

function angleDelta(target: number, current: number) {
  return Math.atan2(Math.sin(target - current), Math.cos(target - current))
}

function dampAngle(current: number, target: number, lambda: number, delta: number) {
  return current + angleDelta(target, current) * (1 - Math.exp(-lambda * delta))
}

// 走位避障：直线段穿过圆形障碍时，在障碍外沿插一个绕行点。
function detourPoint(from: BodyPosition, to: BodyPosition, obstacles: Obstacle[]): BodyPosition | null {
  const dx = to.x - from.x
  const dz = to.z - from.z
  const lengthSq = dx * dx + dz * dz
  if (lengthSq < 1e-6) return null
  for (const obstacle of obstacles) {
    const t = Math.max(0, Math.min(1, ((obstacle.x - from.x) * dx + (obstacle.z - from.z) * dz) / lengthSq))
    const nearestX = from.x + dx * t
    const nearestZ = from.z + dz * t
    let offsetX = nearestX - obstacle.x
    let offsetZ = nearestZ - obstacle.z
    const distance = Math.hypot(offsetX, offsetZ)
    if (distance >= obstacle.r) continue
    if (distance < 1e-4) {
      // 路径正好穿过圆心：改用线段的法线方向
      const length = Math.sqrt(lengthSq)
      offsetX = -dz / length
      offsetZ = dx / length
    } else {
      offsetX /= distance
      offsetZ /= distance
    }
    const reach = obstacle.r + DETOUR_MARGIN
    return { x: obstacle.x + offsetX * reach, y: from.y, z: obstacle.z + offsetZ * reach }
  }
  return null
}

function planPath(from: BodyPosition, to: BodyPosition, obstacles: Obstacle[]): BodyPosition[] {
  const points: BodyPosition[] = [{ ...from }, { ...to }]
  for (let pass = 0; pass < 6; pass += 1) {
    let inserted = false
    for (let i = 0; i < points.length - 1; i += 1) {
      const detour = detourPoint(points[i], points[i + 1], obstacles)
      if (detour) {
        points.splice(i + 1, 0, detour)
        inserted = true
        break
      }
    }
    if (!inserted) break
  }
  return points
}

export interface FocusPlace {
  /** 物件锚点（站住后朝这里）。 */
  anchor: BodyPosition
  /** 点击后站到的走道点。 */
  approach: BodyPosition
}

/** 物件 id → 站位；由 StudioApp 从场景登记的焦点表提供。 */
export type FocusResolver = (id: string) => FocusPlace | null

export function createStudioPerformance(
  scene: PerformanceScene,
  emit: (event: PerformanceEvent) => void,
  obstacles: Obstacle[] = OBSTACLES,
  resolveFocus?: FocusResolver,
) {
  let queue: PerformanceAction[] = []
  let index = 0
  let current: PerformanceAction | null = null
  let status: 'idle' | 'running' | 'done' = 'idle'
  let position: BodyPosition = { ...POSITIONS.host }
  let yaw = 0
  let walkFrom: BodyPosition = { ...position }
  let walkTarget: BodyPosition = { ...position }
  let path: BodyPosition[] = []
  let pathStops: number[] = []
  let pathTotal = 0
  let walkElapsed = 0
  let walkDuration = 1
  let faceTarget = 0
  let actionElapsed = 0
  let actionDuration = 0

  function report(eventStatus: PerformanceEvent['status'], message?: string) {
    emit({ status: eventStatus, action: current || undefined, index, position: { ...position }, message })
  }

  function transform() {
    scene.setAvatarTransform(position, yaw)
  }

  function gazeFor(target?: string) {
    if (target === 'human') return 'human' as const
    if (target === 'content') return 'content' as const
    return 'camera' as const
  }

  function focusPlaceFor(target?: string): FocusPlace | null {
    if (!target || !target.startsWith('object:')) return null
    return resolveFocus?.(target.slice('object:'.length)) ?? null
  }

  function yawFor(target?: string) {
    const place = focusPlaceFor(target)
    if (place) return Math.atan2(place.anchor.x - position.x, place.anchor.z - position.z)
    const point = TARGETS[target || 'audience'] || TARGETS.audience
    return Math.atan2(point.x - position.x, point.z - position.z)
  }

  function lookAt(target?: string) {
    const place = focusPlaceFor(target)
    if (place) {
      scene.setAvatarLookAt(place.anchor)
      return
    }
    const point = TARGETS[target || 'audience']
    if (point) scene.setAvatarLookAt(point)
  }

  function pointAt(distance: number): BodyPosition {
    if (path.length === 0) return { ...position }
    if (distance <= 0) return { ...path[0] }
    for (let i = 1; i < path.length; i += 1) {
      if (distance <= pathStops[i]) {
        const span = pathStops[i] - pathStops[i - 1]
        const ratio = span > 1e-9 ? (distance - pathStops[i - 1]) / span : 1
        const from = path[i - 1]
        const to = path[i]
        return {
          x: from.x + (to.x - from.x) * ratio,
          y: from.y + (to.y - from.y) * ratio,
          z: from.z + (to.z - from.z) * ratio,
        }
      }
    }
    return { ...path[path.length - 1] }
  }

  function clearPath() {
    path = []
    pathStops = []
    pathTotal = 0
  }

  /** 沿走道 s0 → s1 的折线，步长 0.25 m；两端都包含。 */
  function arcPathPoints(s0: number, s1: number): BodyPosition[] {
    const distance = Math.abs(s1 - s0)
    const steps = Math.max(1, Math.ceil(distance / 0.25))
    const points: BodyPosition[] = []
    for (let i = 0; i <= steps; i += 1) {
      points.push(arcPoint(s0 + ((s1 - s0) * i) / steps))
    }
    return points
  }

  /** 去掉和上一个点重复的首点，避免零长度段。 */
  function dedupeStart(points: BodyPosition[]): BodyPosition[] {
    if (points.length < 2) return points
    const a = points[0]
    const b = points[1]
    return Math.hypot(a.x - b.x, a.z - b.z) < 1e-4 ? points.slice(1) : points
  }

  function startWalk(target: BodyPosition, points: BodyPosition[]) {
    walkFrom = { ...position }
    walkTarget = { ...target }
    path = points
    pathStops = [0]
    for (let i = 1; i < path.length; i += 1) {
      pathStops.push(pathStops[i - 1] + Math.hypot(path[i].x - path[i - 1].x, path[i].z - path[i - 1].z))
    }
    pathTotal = pathStops[pathStops.length - 1]
    walkDuration = Math.max(0.35, pathTotal / PERFORMANCE_LIMITS.walkSpeed)
    walkElapsed = 0
    scene.setAvatarWalk(pathTotal > 0.02 ? 1 : 0)
  }

  function begin() {
    current = queue[index] || null
    actionElapsed = 0
    if (!current) {
      status = 'done'
      scene.setAvatarWalk(0)
      scene.setAvatarGesture('neutral')
      scene.setAvatarSemantic(null)
      report('done')
      return
    }
    report('step')
    if (current.action === 'walk_to' || current.action === 'return_home') {
      const id = (current.action === 'return_home' ? 'host' : current.target) as PositionId
      const target = { ...POSITIONS[id] }
      startWalk(target, planPath(position, target, obstacles))
      return
    }
    if (current.action === 'arc_walk') {
      const onLane = Math.abs(Math.hypot(position.x, position.z) - ARC_LANE_RADIUS) < 0.6
      const s0 = arcS(position)
      if (current.mode === 'absolute') {
        const s1 = clampArcS(Number(current.s ?? 0))
        const target = arcPoint(s1)
        // 不在走道上：直线插到目标点（不绕圈）；在走道上：沿弧。
        startWalk(target, onLane ? dedupeStart([{ ...position }, ...arcPathPoints(s0, s1)]) : [{ ...position }, target])
      } else {
        const delta = Math.max(-CUE_LIMITS.maxMove, Math.min(CUE_LIMITS.maxMove, Number(current.delta ?? 0)))
        if (onLane) {
          const s1 = clampArcS(s0 + delta)
          startWalk(arcPoint(s1), dedupeStart([{ ...position }, ...arcPathPoints(s0, s1)]))
        } else {
          // 先到入口（同方位角的走道点），再沿弧走 delta 米。
          const entryS = s0
          const s1 = clampArcS(entryS + delta)
          const arcPoints = arcPathPoints(entryS, s1)
          startWalk(arcPoint(s1), dedupeStart([{ ...position }, ...arcPoints]))
        }
      }
      return
    }
    if (current.action === 'walk_focus') {
      const place = resolveFocus?.(current.focus || '') ?? null
      if (!place) {
        status = 'done'
        scene.setAvatarWalk(0)
        report('failed', '未知物件')
        return
      }
      startWalk(place.approach, planPath(position, place.approach, obstacles))
      return
    }
    if (current.action === 'face') {
      faceTarget = yawFor(current.target)
      if (!(current.target || '').startsWith('object:')) scene.setAvatarGaze(gazeFor(current.target))
      lookAt(current.target)
      actionDuration = 0.7
      return
    }
    if (current.action === 'gaze') {
      scene.setAvatarGaze(gazeFor(current.target))
      lookAt(current.target)
      actionDuration = current.duration ?? 0.6
      return
    }
    if (current.action === 'gesture') {
      scene.setAvatarGesture(current.name || 'open')
      actionDuration = current.duration ?? 2
      return
    }
    if (current.action === 'emotion') {
      scene.setAvatarMotion({
        mood: current.mood || 'neutral',
        head: current.head || 'neutral',
        arms: current.arms ?? 0.3,
        smile: current.smile ?? 0.2,
        brows: current.brows ?? 0.05,
        reason: current.reason || '节目动作',
      })
      actionDuration = current.duration ?? 0.35
      return
    }
    if (current.action === 'wait') {
      actionDuration = Math.min(PERFORMANCE_LIMITS.maxWait, current.duration ?? 1)
      return
    }
    if (current.action === 'camera' && CAMERA_SHOTS.includes(current.target as StudioShot)) {
      scene.setShot(current.target as StudioShot, true)
      actionDuration = 0.7
      return
    }
    if (current.action === 'semantic') {
      // 一次性动作（弯腰 / 行礼）按自己的包络走完；持续语义（站 / 走 / 转身）给个默认时长。
      const name = current.semantic as MotionSemantic
      const spec = SEMANTICS[name]
      scene.setAvatarSemantic(name)
      actionDuration = current.duration
        ?? (spec.oneShot ? spec.enter + spec.hold + spec.exit + poseChainDelay(spec.pose) : 2)
      return
    }
    if (current.action === 'idle') {
      scene.setAvatarGesture('neutral')
      scene.setAvatarWalk(0)
      scene.setAvatarSemantic(null)
      actionDuration = 0.2
      return
    }
    actionDuration = 0.2
  }

  function next() {
    // 语义只在这个动作里有效：做完就交还，免得后面的 walk_to 迈不动腿。
    if (current?.action === 'semantic') scene.setAvatarSemantic(null)
    index += 1
    begin()
  }

  function execute(sequence: PerformanceAction[]) {
    try {
      queue = validateSequence(sequence)
    } catch (cause) {
      queue = []
      current = null
      status = 'idle'
      clearPath()
      scene.setAvatarWalk(0)
      report('failed', cause instanceof Error ? cause.message : '动作序列校验失败')
      return
    }
    index = 0
    status = 'running'
    report('started')
    begin()
  }

  function stop() {
    queue = []
    current = null
    status = 'idle'
    clearPath()
    scene.setAvatarWalk(0)
    scene.setAvatarGesture('neutral')
    scene.setAvatarSemantic(null)
    report('stopped')
  }

  function reset() {
    queue = []
    current = null
    status = 'idle'
    position = { ...POSITIONS.host }
    yaw = 0
    walkFrom = { ...position }
    walkTarget = { ...position }
    clearPath()
    scene.setAvatarWalk(0)
    scene.setAvatarGesture('neutral')
    scene.setAvatarSemantic(null)
    transform()
  }

  function update(delta: number) {
    if (status !== 'running' || !current) return
    if (current.action === 'walk_to' || current.action === 'return_home' || current.action === 'arc_walk' || current.action === 'walk_focus') {
      walkElapsed += delta
      const t = Math.min(1, walkElapsed / walkDuration)
      const eased = t * t * (3 - 2 * t)
      position = pointAt(eased * pathTotal)
      // 朝向取路径切线：直线段就是行进方向，弧线段自动变成切线，不用两套。
      const ahead = pointAt(Math.min(pathTotal, eased * pathTotal + 0.3))
      const dx = ahead.x - position.x
      const dz = ahead.z - position.z
      if (Math.hypot(dx, dz) > 1e-4) faceTarget = Math.atan2(dx, dz)
      yaw = dampAngle(yaw, faceTarget, 8, delta)
      transform()
      if (t >= 1) {
        scene.setAvatarWalk(0)
        next()
      }
      return
    }
    if (current.action === 'face') {
      yaw = dampAngle(yaw, faceTarget, 7, delta)
      transform()
    }
    actionElapsed += delta
    if (actionElapsed >= actionDuration) next()
  }

  /** 点击焦点可以打断走位/等待；一次性姿态（鞠躬/行礼）不打断。 */
  function canInterrupt(): boolean {
    if (status !== 'running' || !current) return true
    return !['semantic', 'gesture', 'emotion'].includes(current.action)
  }

  return {
    execute,
    stop,
    reset,
    update,
    canInterrupt,
    getState: () => ({ status, index, current, position: { ...position }, yaw, walkElapsed, walkDuration, pathLength: path.length, arcS: arcS(position) }),
  }
}

export type StudioPerformance = ReturnType<typeof createStudioPerformance>
