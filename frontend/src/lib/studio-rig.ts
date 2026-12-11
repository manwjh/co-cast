// 数字人骨骼契约：受控骨骼、每个局部轴的解剖语义、以及「偏移怎么合成」的规则。
// 纯逻辑、零运行时依赖（单测编译后直接跑）；数字人在 studio-avatar.ts 里按这份契约写骨骼。
//
// 契约只有一条：所有偏移都相对 bind（静止姿态）定义，不相对「上一层写完的结果」。
// 于是同一组偏移在站立、行走、舞蹈里是同一个解剖含义，不需要为每种状态写补丁；
// 需要接管某根骨骼时，用 overrideDelta 显式把基线收敛回 bind，而不是「在别人结果上再乘一次」。
//
// 轴向语义不靠注释保证：studio-avatar 加载模型后会实测一遍（绕某轴转一小角，看末端往哪边动），
// 与这里声明的方向不符就报警。实测与声明都写在 RIG_CONTRACT 里，改动作幅度不用再翻注释。

export interface Quat { x: number; y: number; z: number; w: number }
export interface Vec3 { x: number; y: number; z: number }

export const IDENTITY_QUAT: Quat = { x: 0, y: 0, z: 0, w: 1 }

export function quatMultiply(a: Quat, b: Quat): Quat {
  return {
    x: a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y,
    y: a.w * b.y - a.x * b.z + a.y * b.w + a.z * b.x,
    z: a.w * b.z + a.x * b.y - a.y * b.x + a.z * b.w,
    w: a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z,
  }
}

/** 单位四元数的逆就是共轭。 */
export function quatConjugate(q: Quat): Quat {
  return { x: -q.x, y: -q.y, z: -q.z, w: q.w }
}

export function quatNormalize(q: Quat): Quat {
  const length = Math.hypot(q.x, q.y, q.z, q.w) || 1
  return { x: q.x / length, y: q.y / length, z: q.z / length, w: q.w / length }
}

/** 与 three.js 的 Euler 'XYZ' 一致（q = qx ⊗ qy ⊗ qz），两边可以互换。 */
export function quatFromEuler(x: number, y: number, z: number): Quat {
  const c1 = Math.cos(x / 2)
  const c2 = Math.cos(y / 2)
  const c3 = Math.cos(z / 2)
  const s1 = Math.sin(x / 2)
  const s2 = Math.sin(y / 2)
  const s3 = Math.sin(z / 2)
  return {
    x: s1 * c2 * c3 + c1 * s2 * s3,
    y: c1 * s2 * c3 - s1 * c2 * s3,
    z: c1 * c2 * s3 + s1 * s2 * c3,
    w: c1 * c2 * c3 - s1 * s2 * s3,
  }
}

/** 最短路径球面插值；t=0 得 a，t=1 得 b。 */
export function quatSlerp(a: Quat, b: Quat, t: number): Quat {
  let bx = b.x
  let by = b.y
  let bz = b.z
  let bw = b.w
  let cos = a.x * bx + a.y * by + a.z * bz + a.w * bw
  if (cos < 0) {
    cos = -cos
    bx = -bx
    by = -by
    bz = -bz
    bw = -bw
  }
  if (cos > 0.9995) {
    return quatNormalize({
      x: a.x + (bx - a.x) * t,
      y: a.y + (by - a.y) * t,
      z: a.z + (bz - a.z) * t,
      w: a.w + (bw - a.w) * t,
    })
  }
  const theta = Math.acos(cos)
  const sin = Math.sin(theta)
  const wa = Math.sin((1 - t) * theta) / sin
  const wb = Math.sin(t * theta) / sin
  return { x: a.x * wa + bx * wb, y: a.y * wa + by * wb, z: a.z * wa + bz * wb, w: a.w * wa + bw * wb }
}

// —— 组合规则 ——

/** 骨骼最终姿态 = bind × delta。delta 一律相对 bind 定义。 */
export function poseFromBind(bind: Quat, delta: Quat): Quat {
  return quatMultiply(bind, delta)
}

/** 当前姿态相对 bind 的偏移（bind⁻¹ × pose）。 */
export function deltaFromPose(bind: Quat, pose: Quat): Quat {
  return quatMultiply(quatConjugate(bind), pose)
}

/** 依次叠加多层偏移：后一层建立在前一层之上（与骨骼局部轴的语义一致）。 */
export function composeDeltas(...deltas: Quat[]): Quat {
  let out = IDENTITY_QUAT
  for (const delta of deltas) out = quatMultiply(out, delta)
  return out
}

/**
 * 接管：把 base 往 target 收敛 weight，再叠 override。
 * weight = 1 时结果只由 target × override 决定，与 base（片段 / 程序化层写了什么）无关 ——
 * 这就是「同一组偏移在静止和运动状态下含义相同」的保证。
 */
export function overrideToward(base: Quat, target: Quat, override: Quat, weight: number): Quat {
  const k = Math.max(0, Math.min(1, weight))
  return quatMultiply(quatSlerp(base, target, k), override)
}

/**
 * 静止站姿：相对 bind 的欧拉偏移（XYZ，弧度）。
 *
 * 模型的 bind 是 A 字姿态（手臂张开），不是「自然站着」。动作层的偏移一律相对这份站姿定义，
 * 所以「把手举到这么高」在站立、行走、舞蹈里是同一个量。idle 片段也由它加呼吸 / 重心生成，
 * 两边不会各写一份数。
 */
export const RIG_STAND_POSE: Record<string, [number, number, number]> = {
  LeftShoulder: [0.05, 0, 0.04],
  RightShoulder: [0.05, 0, -0.04],
  // 手臂角度是用骨骼正运动学数值求解出来的（目标：手 x≈±0.235 / y≈0.93 / z≈0.035，
  // 肘贴身、手指朝下、掌心朝大腿），带 Y 的分量是上臂 / 前臂的旋内。
  LeftArm: [0.236, 0.256, 0.034],
  RightArm: [0.351, -0.065, 0.009],
  LeftForeArm: [0.146, -0.052, -0.275],
  RightForeArm: [-0.038, 0.023, 0.245],
  LeftHand: [0.091, -0.164, 0.016],
  RightHand: [0.173, -0.066, 0.077],
  // 两脚并拢（bind 是 ±0.155），右脚略往前错开半步。
  LeftUpLeg: [0, 0, -0.07],
  RightUpLeg: [0.07, 0, 0.07],
  Spine: [0.01, 0, 0],
  Spine2: [-0.02, 0, 0],
  // 头微侧：头顶向主播左侧（观众右侧）倾约 5°，颈部和头部分摊。
  Neck: [0, 0, -0.035],
  Head: [0, 0, -0.06],
}

// —— 轴向语义 ——

export type RigAxis = 'x' | 'y' | 'z'

/** 模型空间方向：模型面朝 +Z、头顶 +Y，所以它的左手边是 +X。 */
export type RigDirection = 'forward' | 'back' | 'left' | 'right' | 'up' | 'down'

export const RIG_DIRECTION_VECTORS: Record<RigDirection, Vec3> = {
  forward: { x: 0, y: 0, z: 1 },
  back: { x: 0, y: 0, z: -1 },
  left: { x: 1, y: 0, z: 0 },
  right: { x: -1, y: 0, z: 0 },
  up: { x: 0, y: 1, z: 0 },
  down: { x: 0, y: -1, z: 0 },
}

export interface RigBoneContract {
  /** 骨骼名（与模型里的节点名一致）。 */
  bone: string
  /** 末端参考骨骼：绕某个轴转一小角，看它的世界位置往哪边动。 */
  end: string
  /** 只校验声明了的轴；没声明的轴（自转等看不出末端位移的）不校验。 */
  axes: Partial<Record<RigAxis, RigDirection>>
}

/**
 * 动作层依赖的轴向语义。改这里等于改「+X / +Z 到底是往哪边」；
 * 加载模型时会被实测校验一次，不符会在控制台报警并出现在 ?debug 的 rig() 里。
 */
export const RIG_CONTRACT: RigBoneContract[] = [
  // 上臂：+X 往身侧收（外展是 −X）；左臂 +Z 往前抬，右臂 −Z 往前抬。
  { bone: 'LeftArm', end: 'LeftForeArm', axes: { x: 'right', z: 'forward' } },
  { bone: 'RightArm', end: 'RightForeArm', axes: { x: 'left', z: 'back' } },
  // 前臂：屈肘与上臂同号（左 +Z / 右 −Z 往前）。
  { bone: 'LeftForeArm', end: 'LeftHand', axes: { x: 'right', z: 'forward' } },
  { bone: 'RightForeArm', end: 'RightHand', axes: { x: 'left', z: 'back' } },
  // 大腿：+X 往前抬。
  { bone: 'LeftUpLeg', end: 'LeftLeg', axes: { x: 'forward' } },
  { bone: 'RightUpLeg', end: 'RightLeg', axes: { x: 'forward' } },
  // 小腿：+X 是伸膝（脚踝往前），屈膝要写 −X。实测如此，别再按「屈膝 = +X」写动作。
  { bone: 'LeftLeg', end: 'LeftFoot', axes: { x: 'forward' } },
  { bone: 'RightLeg', end: 'RightFoot', axes: { x: 'forward' } },
  // 脚：+X 是勾脚（脚尖往上），绷脚要写 −X。
  { bone: 'LeftFoot', end: 'LeftToeBase', axes: { x: 'up' } },
  { bone: 'RightFoot', end: 'RightToeBase', axes: { x: 'up' } },
  // 头：+X 低头（头顶往前倒）。末端在头顶，所以位移方向是「前」而不是「下」。
  { bone: 'Head', end: 'HeadTop_End', axes: { x: 'forward' } },
  // 脊柱链与骨盆：+X 前屈（弯腰 / 行礼靠它），+Z 往右侧屈；+Y 是自转，末端看不出位移，不校验。
  { bone: 'Hips', end: 'Spine', axes: { x: 'forward', z: 'right' } },
  { bone: 'Spine', end: 'Neck', axes: { x: 'forward', z: 'right' } },
  { bone: 'Spine1', end: 'Neck', axes: { x: 'forward', z: 'right' } },
  { bone: 'Spine2', end: 'Neck', axes: { x: 'forward', z: 'right' } },
  // 颈：+X 前屈，+Z 往右侧屈。
  { bone: 'Neck', end: 'Head', axes: { x: 'forward', z: 'right' } },
  // 肩：+X 沉肩（手臂往下）；左肩 +Z 前送、右肩 +Z 后送（与手臂同侧反号）。
  { bone: 'LeftShoulder', end: 'LeftArm', axes: { x: 'down', z: 'forward' } },
  { bone: 'RightShoulder', end: 'RightArm', axes: { x: 'down', z: 'back' } },
]

export interface RigAxisMeasurement {
  bone: string
  axis: RigAxis
  /** 绕该轴正向转一小角后，末端在模型空间里的位移方向（单位向量）。 */
  direction: Vec3
}

/**
 * 拿实测结果核对契约，返回所有不符项（空数组 = 全部相符）。
 * minDot 是方向余弦下限：末端位移方向与声明方向夹角过大就算不符。
 */
export function checkRigContract(
  contract: RigBoneContract[],
  measurements: RigAxisMeasurement[],
  minDot = 0.5,
): string[] {
  const issues: string[] = []
  for (const entry of contract) {
    for (const axis of Object.keys(entry.axes) as RigAxis[]) {
      const expected = RIG_DIRECTION_VECTORS[entry.axes[axis] as RigDirection]
      const measured = measurements.find((item) => item.bone === entry.bone && item.axis === axis)
      if (!measured) {
        issues.push(entry.bone + '.' + axis + '：没有实测数据')
        continue
      }
      const dot = measured.direction.x * expected.x + measured.direction.y * expected.y + measured.direction.z * expected.z
      if (dot < minDot) {
        issues.push(
          entry.bone + '.' + axis + '：声明「' + entry.axes[axis] + '」，实测方向 ('
          + measured.direction.x.toFixed(2) + ', ' + measured.direction.y.toFixed(2) + ', ' + measured.direction.z.toFixed(2) + ')',
        )
      }
    }
  }
  return issues
}

/** 把实测方向归一化成单位向量（位移很小时返回 null，避免把噪声当方向）。 */
export function normalizeDirection(v: Vec3, minLength = 1e-4): Vec3 | null {
  const length = Math.hypot(v.x, v.y, v.z)
  if (length < minLength) return null
  return { x: v.x / length, y: v.y / length, z: v.z / length }
}