// 腿部两骨 IK 的纯逻辑：髋骨被挪动（弯腰配重、语义叠加层）时，把脚踝拉回它该在的位置。
// 纯逻辑、零运行时依赖（单测编译后直接跑）；studio-avatar 负责把解出来的方向写回骨骼。
//
// 只解「够不够得着」和「膝盖弯多少」：给定髋到踝的距离与大小腿长度，
// 用余弦定理算出大腿相对「髋 → 踝」连线要朝前摆多少、膝关节要屈多少。
// 方向怎么写回骨骼（用最小旋转把骨骼轴对准目标方向）属于 three 的活，不在这里。

export interface Vec3Like { x: number; y: number; z: number }

export interface LegReach {
  /** 髋到踝的距离（夹取到可达范围之后）。 */
  distance: number
  /** 目标够不着或太近，距离被夹取过。 */
  clamped: boolean
  /** 大腿相对「髋 → 踝」连线朝前摆出的角度（弧度，0 = 腿伸直）。 */
  thighSwing: number
  /** 膝关节屈曲角（弧度，0 = 伸直）。 */
  kneeFlex: number
}

/** 腿最多伸到这么满：留一点余量，完全伸直锁死时方向会抖。 */
export const MAX_STRETCH = 0.999
/** 大小腿折叠到最近也留这么多（米），免得两骨重合、方向无解。 */
export const MIN_GAP = 0.02

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v))
}

/** 可达范围：最短 = |上 − 下| + MIN_GAP，最长 = (上 + 下) × MAX_STRETCH。 */
export function legReachLimits(upper: number, lower: number): { min: number; max: number } {
  return { min: Math.abs(upper - lower) + MIN_GAP, max: (upper + lower) * MAX_STRETCH }
}

/**
 * 解一条腿的可达性。upper / lower 是大腿 / 小腿长度，distance 是髋到目标脚踝的距离。
 * 目标超出可达范围时距离被夹取（clamped = true），调用方据此知道脚其实没到位。
 */
export function solveLegReach(distance: number, upper: number, lower: number): LegReach {
  const { min, max } = legReachLimits(upper, lower)
  const clamped = distance > max || distance < min
  const d = clamp(distance, min, max)
  const cosKnee = clamp((upper * upper + lower * lower - d * d) / (2 * upper * lower), -1, 1)
  const cosSwing = clamp((upper * upper + d * d - lower * lower) / (2 * upper * d), -1, 1)
  return {
    distance: d,
    clamped,
    // 膝关节内角 = acos(cosKnee)，屈曲角 = π − 内角。
    kneeFlex: Math.PI - Math.acos(cosKnee),
    thighSwing: Math.acos(cosSwing),
  }
}

export function cross(a: Vec3Like, b: Vec3Like): Vec3Like {
  return {
    x: a.y * b.z - a.z * b.y,
    y: a.z * b.x - a.x * b.z,
    z: a.x * b.y - a.y * b.x,
  }
}

export function dot(a: Vec3Like, b: Vec3Like): number {
  return a.x * b.x + a.y * b.y + a.z * b.z
}

/** 归一化；长度过小（方向不可靠）返回 null。 */
export function normalize(v: Vec3Like, minLength = 1e-6): Vec3Like | null {
  const length = Math.hypot(v.x, v.y, v.z)
  if (length < minLength) return null
  return { x: v.x / length, y: v.y / length, z: v.z / length }
}

/** 绕单位轴 axis 转 angle 弧度（右手定则，罗德里格斯公式）。 */
export function rotateAbout(v: Vec3Like, axis: Vec3Like, angle: number): Vec3Like {
  const c = Math.cos(angle)
  const s = Math.sin(angle)
  const k = dot(axis, v) * (1 - c)
  const x = cross(axis, v)
  return {
    x: v.x * c + x.x * s + axis.x * k,
    y: v.y * c + x.y * s + axis.y * k,
    z: v.z * c + x.z * s + axis.z * k,
  }
}

/**
 * 把单位向量 u 朝 forward 方向摆 swing 弧度（膝盖往前顶）。
 * u 与 forward 平行时转轴无解，返回 null —— 调用方自己挑一根备用转轴。
 */
export function swingToward(u: Vec3Like, forward: Vec3Like, swing: number): Vec3Like | null {
  const axis = normalize(cross(u, forward), 1e-4)
  if (!axis) return null
  return normalize(rotateAbout(u, axis, swing))
}

/** 向量夹角（弧度）。 */
export function angleBetween(a: Vec3Like, b: Vec3Like): number {
  const na = normalize(a)
  const nb = normalize(b)
  if (!na || !nb) return 0
  return Math.acos(clamp(dot(na, nb), -1, 1))
}
