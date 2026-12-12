// 动画层栈地基：姿态缓冲 + 旋转代数 + 遮罩 + 层求值。
//
// 这些是全项目的数学基础，任何一条错了都会在视觉上放大成"人变形"。
// 所以这里守的不是"代码跑得通"，而是**数学恒等式**：端点、半角、最短弧、
// 零权重恒等、满权重恒等、权重预算。

const path = require('path')
const {
  createPose, copyPose, resetPose, boneIndex, writeQuat, readQuat,
  slerpAt, quatExpAt, quatLogAt, scaleAngleAt, multiplyAt,
  poseAngleBetween, poseMaxAngle,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'anim', 'pose.js'))
const {
  createMask, maskWeight, fullBodyMask, branchMask, mergeMasks, maskBones,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'anim', 'mask.js'))
const {
  evaluateLayers, findWriterConflicts, findBudgetOverflow, effectiveWeight, findOwnerOverflow,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'anim', 'layers.js'))

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name + (detail ? '  ' + detail : '')) }
}
const d2r = (deg) => (deg * Math.PI) / 180
const r2d = (rad) => (rad * 180) / Math.PI

const BONES = ['Hips', 'Spine', 'Spine1', 'Neck', 'Head', 'LeftArm', 'RightArm']

/** 绕 Y 轴转 angle（弧度）的四元数。 */
function quatY(angle) {
  return { x: 0, y: Math.sin(angle / 2), z: 0, w: Math.cos(angle / 2) }
}

function poseWith(test, bone, angle) {
  const pose = createPose(BONES)
  const i = boneIndex(pose, bone)
  writeQuat(pose, i, quatY(angle))
  return pose
}

function angleOf(pose, bone) {
  const base = createPose(BONES)
  return r2d(poseAngleBetween(base, pose, bone))
}

console.log('姿态缓冲')
console.log('-'.repeat(46))
{
  const pose = createPose(BONES)
  check('新建姿态是单位旋转', BONES.every((b) => angleOf(pose, b) < 1e-6))
  check('骨骼索引可查', boneIndex(pose, 'Head') === 4 && boneIndex(pose, 'nope') === -1)
  const q = { x: 0, y: 0, z: 0, w: 1 }
  readQuat(pose, 0, q)
  check('读回的初始四元数是单位', q.w === 1 && q.x === 0)

  const a = poseWith('test', 'Spine', d2r(30))
  const b = createPose(BONES)
  copyPose(b, a)
  check('拷贝姿态', Math.abs(angleOf(b, 'Spine') - 30) < 1e-4, String(angleOf(b, 'Spine')))
  resetPose(b)
  check('重置姿态回单位', angleOf(b, 'Spine') < 1e-6)
  try {
    createPose(['Hips', 'Hips'])
    check('重名骨骼被拒绝', false)
  } catch {
    check('重名骨骼被拒绝', true)
  }
}

console.log('\n四元数代数')
console.log('-'.repeat(46))
{
  const out = new Float32Array(4)
  const a = new Float32Array([...Object.values(quatY(0))])
  quatExpAt(out, 0, 0, 0, 0)
  check('exp(0) = 单位', Math.abs(out[3] - 1) < 1e-9)

  quatExpAt(out, 0, 0, d2r(90), 0)
  check('exp(90° 绕 Y)', Math.abs(r2d(2 * Math.atan2(out[1], out[3])) - 90) < 1e-4)

  const v = { x: 0, y: 0, z: 0 }
  quatLogAt(v, out, 0)
  check('log 往返', Math.abs(r2d(v.y) - 90) < 1e-4 && Math.abs(v.x) < 1e-9 && Math.abs(v.z) < 1e-9)

  // 小角度：不能因为 sin(θ)/θ 的 0/0 而 NaN
  quatExpAt(out, 0, 0, 1e-9, 0)
  check('极小角度不产生 NaN', Number.isFinite(out[0]) && Number.isFinite(out[1]) && Number.isFinite(out[3]))

  // 最短弧：q 与 -q 是同一个旋转
  const q90 = quatY(d2r(90))
  const A = new Float32Array([q90.x, q90.y, q90.z, q90.w])
  const negated = new Float32Array([-q90.x, -q90.y, -q90.z, -q90.w])
  slerpAt(out, 0, A, 0, negated, 0, 0.5)
  check('q 与 -q 插值不绕远路', Math.abs(r2d(2 * Math.atan2(Math.abs(out[1]), Math.abs(out[3]))) - 90) < 1e-3,
    String(r2d(2 * Math.atan2(Math.abs(out[1]), Math.abs(out[3])))))

  // 半程插值
  const zero = new Float32Array([0, 0, 0, 1])
  slerpAt(out, 0, zero, 0, A, 0, 0.5)
  check('半程插值 = 一半角度', Math.abs(r2d(2 * Math.atan2(out[1], out[3])) - 45) < 1e-4)

  // 端点必须精确
  slerpAt(out, 0, zero, 0, A, 0, 0)
  check('t=0 精确等于起点', out[3] === 1 && out[1] === 0)

  // 按权取幂
  scaleAngleAt(out, 0, A, 0, 0.5)
  check('半权重取幂 = 一半角度', Math.abs(r2d(2 * Math.atan2(out[1], out[3])) - 45) < 1e-4)
  scaleAngleAt(out, 0, A, 0, 0)
  check('零权重取幂 = 单位旋转（加法层的恒等）', Math.abs(out[3] - 1) < 1e-9 && Math.abs(out[1]) < 1e-9)

  // 乘法不可交换：绕 Y 90° 与绕 X 90° 顺序不同结果不同
  const y90 = new Float32Array([...Object.values(quatY(d2r(90)))])
  const x90 = new Float32Array([Math.sin(d2r(45)), 0, 0, Math.cos(d2r(45))])
  const yx = new Float32Array(4)
  const xy = new Float32Array(4)
  multiplyAt(yx, 0, y90, 0, x90, 0)
  multiplyAt(xy, 0, x90, 0, y90, 0)
  const dot = Math.abs(yx[0] * xy[0] + yx[1] * xy[1] + yx[2] * xy[2] + yx[3] * xy[3])
  check('四元数乘法不可交换（左乘 ≠ 右乘）', dot < 0.999, String(dot))
}

console.log('\n骨骼遮罩')
console.log('-'.repeat(46))
{
  const mask = createMask({ Head: 1, Neck: 0.5, Spine: 2, Hips: -1 })
  check('权重被夹到 0..1', maskWeight(mask, 'Spine') === 1 && maskWeight(mask, 'Hips') === 0)
  check('没出现的骨权重为 0', maskWeight(mask, 'LeftArm') === 0)
  check('全 bone 遮罩', fullBodyMask(BONES).size === BONES.length)
  // Spine 的 2 被夹成 1，Hips 的 -1 被夹成 0：清单只留正权重
  check('骨骼清单只含正权重', maskBones(mask).join(',') === 'Head,Neck,Spine', maskBones(mask).join(','))

  const hierarchy = new Map([
    ['Spine', ['Spine1']],
    ['Spine1', ['Neck']],
    ['Neck', ['Head']],
  ])
  const branch = branchMask(hierarchy, 'Spine', 2, 0.5)
  check('分支遮罩按深度衰减', maskWeight(branch, 'Spine') === 1
    && maskWeight(branch, 'Spine1') === 0.5
    && maskWeight(branch, 'Neck') === 0.25
    && maskWeight(branch, 'Head') === 0)
  const merged = mergeMasks(createMask({ Head: 0.3 }), createMask({ Head: 0.8, Neck: 0.2 }))
  check('合并取较大值', maskWeight(merged, 'Head') === 0.8 && maskWeight(merged, 'Neck') === 0.2)
}

console.log('\n层栈求值')
console.log('-'.repeat(46))
{
  const base = createPose(BONES)
  const out = createPose(BONES)
  const full = fullBodyMask(BONES)

  // 覆盖层：满权重 = 完全替换
  const fullOverride = {
    name: 'talk', kind: 'override', mask: full, weight: 1,
    pose: poseWith('t', 'Spine', d2r(90)),
  }
  evaluateLayers(base, [fullOverride], out)
  check('满权重覆盖层完全替换', Math.abs(angleOf(out, 'Spine') - 90) < 1e-4)

  // 半权重 = 一半角度
  evaluateLayers(base, [{ ...fullOverride, weight: 0.5 }], out)
  check('半权重覆盖层 = 一半角度', Math.abs(angleOf(out, 'Spine') - 45) < 1e-4)

  // 零权重 = 不动
  evaluateLayers(base, [{ ...fullOverride, weight: 0 }], out)
  check('零权重覆盖层不改变姿态', angleOf(out, 'Spine') < 1e-6)

  // 遮罩生效：只动 Spine，不碰 Head
  const masked = {
    name: 'upper', kind: 'override', weight: 1,
    mask: createMask({ Spine: 1 }),
    pose: (() => {
      const p = createPose(BONES)
      writeQuat(p, boneIndex(p, 'Spine'), quatY(d2r(90)))
      writeQuat(p, boneIndex(p, 'Head'), quatY(d2r(90)))
      return p
    })(),
  }
  evaluateLayers(base, [masked], out)
  check('遮罩内的骨被覆盖', Math.abs(angleOf(out, 'Spine') - 90) < 1e-4)
  check('遮罩外的骨不受影响', angleOf(out, 'Head') < 1e-6)

  // 加法层：零权重 = 恒等（这是最容易写错的一条）
  const additive = {
    name: 'breathe', kind: 'additive', mask: full, weight: 0,
    pose: poseWith('a', 'Spine1', d2r(20)),
  }
  // 加法层存的是增量：这里假装 Spine1 相对参考的增量是 20°
  const deltaPose = createPose(BONES)
  writeQuat(deltaPose, boneIndex(deltaPose, 'Spine1'), quatY(d2r(20)))
  evaluateLayers(base, [{ ...additive, pose: deltaPose }], out)
  check('零权重加法层 = 完全不叠加', angleOf(out, 'Spine1') < 1e-6)

  // 加法层的权重按角度缩放
  evaluateLayers(base, [{ ...additive, pose: deltaPose, weight: 1 }], out)
  check('满权重加法 = 完整增量', Math.abs(angleOf(out, 'Spine1') - 20) < 1e-4)
  evaluateLayers(base, [{ ...additive, pose: deltaPose, weight: 0.5 }], out)
  check('半权重加法 = 一半增量', Math.abs(angleOf(out, 'Spine1') - 10) < 1e-4)

  // 加法叠在覆盖之上：结果 = 覆盖 × 增量
  evaluateLayers(base, [
    { name: 'base-override', kind: 'override', mask: full, weight: 1, pose: poseWith('o', 'Spine', d2r(30)) },
    { name: 'nod', kind: 'additive', mask: full, weight: 1, pose: poseWith('n', 'Spine', d2r(15)) },
  ], out)
  check('加法叠在覆盖之上', Math.abs(angleOf(out, 'Spine') - 45) < 1e-3, String(angleOf(out, 'Spine')))

  // 骨骼数不一致必须报错，不能悄悄写半截
  try {
    evaluateLayers(base, [{ name: 'bad', kind: 'override', mask: full, weight: 1, pose: createPose(['Hips']) }], out)
    check('骨骼数不一致被拒绝', false)
  } catch {
    check('骨骼数不一致被拒绝', true)
  }
}

console.log('\n单写入者约束')
console.log('-'.repeat(46))
{
  const full = fullBodyMask(BONES)
  const layer = (name, weight) => ({
    name, kind: 'override', mask: full, weight, pose: createPose(BONES),
  })
  check('一个覆盖层没有冲突', findWriterConflicts([layer('a', 1)]).length === 0)

  const conflict = findWriterConflicts([layer('a', 1), layer('b', 1)])
  check('两个满权重覆盖层被判定为冲突', conflict.length === BONES.length
    && conflict[0].owners.length === 2, JSON.stringify(conflict[0]))

  check('两个弱权重覆盖层不算冲突', findWriterConflicts([layer('a', 0.4), layer('b', 0.4)]).length === 0)
  check('0.6 + 0.6 既是冲突也超预算', findWriterConflicts([layer('a', 0.6), layer('b', 0.6)]).length > 0
    && findBudgetOverflow([layer('a', 0.6), layer('b', 0.6)]).length > 0)
  check('0.5 + 0.5 不超预算', findBudgetOverflow([layer('a', 0.5), layer('b', 0.5)]).length === 0)
  check('加法层不占覆盖预算', findBudgetOverflow([
    layer('a', 1),
    { name: 'add', kind: 'additive', mask: full, weight: 1, pose: createPose(BONES) },
  ]).length === 0)

  const half = { name: 'half', kind: 'override', weight: 0.5, mask: createMask({ Spine: 0.5 }), pose: createPose(BONES) }
  check('有效权重 = 层权重 × 遮罩权重', Math.abs(effectiveWeight(half, 'Spine') - 0.25) < 1e-9)
}

console.log('\noffset 层（先收敛到 anchor，再乘偏移）')
console.log('-'.repeat(46))
{
  const full = fullBodyMask(BONES)
  const anchor = poseWith('x', 'Spine', d2r(20))
  const offset = poseWith('y', 'Spine', d2r(30))

  // 满权重时与 override 完全等价：收敛到 anchor 后乘偏移 = 直接取 anchor⊗offset。
  const asOffset = createPose(BONES)
  evaluateLayers(createPose(BONES), [
    { name: 'o', kind: 'offset', mask: full, weight: 1, pose: offset, anchor },
  ], asOffset)
  const asOverride = createPose(BONES)
  const absolute = createPose(BONES)
  for (let i = 0; i < anchor.bones.length; i += 1) {
    const o = i * 4
    multiplyAt(absolute.quats, o, anchor.quats, o, offset.quats, o)
  }
  evaluateLayers(createPose(BONES), [
    { name: 'v', kind: 'override', mask: full, weight: 1, pose: absolute },
  ], asOverride)
  // 判据用 0.05°：acos 在 dot≈1 附近本身的精度就是 1e-3 量级，不是真差异。
  check('满权重时与 override 等价', r2d(poseMaxAngle(asOffset, asOverride)) < 0.05)

  // 半权重：先走一半到 anchor，再整份乘上偏移（偏移不被缩）。
  const half = createPose(BONES)
  evaluateLayers(createPose(BONES), [
    { name: 'o', kind: 'offset', mask: full, weight: 0.5, pose: offset, anchor },
  ], half)
  const expectHalf = createPose(BONES)
  for (let i = 0; i < anchor.bones.length; i += 1) {
    const o = i * 4
    slerpAt(expectHalf.quats, o, expectHalf.quats, o, anchor.quats, o, 0.5)
    multiplyAt(expectHalf.quats, o, expectHalf.quats, o, offset.quats, o)
  }
  check('半权重：偏移不被缩掉', r2d(poseMaxAngle(half, expectHalf)) < 0.05)

  // 与 override 的差别正是"过渡中偏移满额"——这是保留原始观感的关键。
  const asOverrideHalf = createPose(BONES)
  for (let i = 0; i < anchor.bones.length; i += 1) {
    const o = i * 4
    const abs = new Float32Array(4)
    multiplyAt(abs, 0, anchor.quats, o, offset.quats, o)
    slerpAt(asOverrideHalf.quats, o, asOverrideHalf.quats, o, abs, 0, 0.5)
  }
  check('半权重与 override 确有差别（不是同一件事）',
    r2d(poseMaxAngle(half, asOverrideHalf)) > 1)

  check('offset 层参与预算（两个 0.5 合法）',
    findBudgetOverflow([
      { name: 'a', kind: 'offset', mask: full, weight: 0.5, pose: offset, anchor },
      { name: 'b', kind: 'offset', mask: full, weight: 0.5, pose: offset, anchor },
    ]).length === 0)
  check('offset 层缺 anchor 直接报错', (() => {
    try {
      evaluateLayers(createPose(BONES), [
        { name: 'bad', kind: 'offset', mask: full, weight: 1, pose: offset },
      ], createPose(BONES))
      return false
    } catch { return true }
  })())
}

console.log('\n求值顺序就是语义')
console.log('-'.repeat(46))
{
  const full = fullBodyMask(BONES)
  const a = poseWith('x', 'Spine', d2r(20))
  const b = poseWith('x', 'Spine', d2r(-20))
  const forward = createPose(BONES)
  evaluateLayers(createPose(BONES), [
    { name: 'a', kind: 'additive', mask: full, weight: 1, pose: a },
    { name: 'b', kind: 'override', mask: full, weight: 1, pose: b },
  ], forward)
  const backward = createPose(BONES)
  evaluateLayers(createPose(BONES), [
    { name: 'b', kind: 'override', mask: full, weight: 1, pose: b },
    { name: 'a', kind: 'additive', mask: full, weight: 1, pose: a },
  ], backward)
  check('加法层在覆盖层之前/之后结果不同（顺序真的生效）',
    r2d(poseMaxAngle(forward, backward)) > 5)
}

console.log('\n骨骼所有权预算')
console.log('-'.repeat(46))
{
  const claim = (name, bones, weight) => ({ name, bones, weight })
  check('单层满权重不溢出',
    findOwnerOverflow([claim('a', ['Spine', 'Head'], 1)]).length === 0)
  check('两个半权重叠在一起是合法的（和 = 1）',
    findOwnerOverflow([claim('a', ['Spine'], 0.5), claim('b', ['Spine'], 0.5)]).length === 0)
  const over = findOwnerOverflow([claim('a', ['Spine'], 0.6), claim('b', ['Spine'], 0.6)])
  check('和超过 1 判为溢出', over.length === 1 && over[0].bone === 'Spine',
    JSON.stringify(over))
  check('不同骨骼互不影响',
    findOwnerOverflow([claim('a', ['Spine'], 1), claim('b', ['Head'], 1)]).length === 0)
  check('零权重层不计入',
    findOwnerOverflow([claim('a', ['Spine'], 1), claim('b', ['Spine'], 0)]).length === 0)
}

console.log('\n姿态夹角')
console.log('-'.repeat(46))
{
  const a = createPose(BONES)
  const b = poseWith('x', 'Head', d2r(60))
  check('单骨夹角', Math.abs(r2d(poseAngleBetween(a, b, 'Head')) - 60) < 1e-4)
  check('整段最大夹角', Math.abs(r2d(poseMaxAngle(a, b)) - 60) < 1e-4)
  check('同一姿态夹角为 0', poseMaxAngle(a, a) < 1e-6)
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
