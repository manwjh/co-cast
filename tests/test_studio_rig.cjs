/**
 * 骨骼契约（studio-rig.ts）纯逻辑单测：四元数组合、接管规则、轴向核对。
 *
 * 生产模块在 frontend/src/lib/studio-rig.ts，零运行时依赖，所以这里先把 TS 编译成 CommonJS 再跑。
 *
 * 跑之前先编译（CI 里由 npm run test:client 代劳）：
 *
 *   cd frontend
 *   npx tsc -p tsconfig.client.json
 *   node ../tests/test_studio_rig.cjs
 *
 * 守四组不变量：
 *   1 欧拉 → 四元数与 three.js 的 'XYZ' 一致
 *   2 bind 相对：pose = bind × delta，delta = bind⁻¹ × pose，两者互逆
 *   3 接管：weight = 1 时结果与 base 无关（静止 / 运动状态下同一组偏移结果相同）
 *   4 轴向核对：相符放行、不符报错、缺实测报错
 */
const path = require('path')

const JS = path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-rig.js')
const {
  IDENTITY_QUAT,
  RIG_CONTRACT,
  RIG_STAND_POSE,
  checkRigContract,
  composeDeltas,
  deltaFromPose,
  normalizeDirection,
  overrideToward,
  poseFromBind,
  quatConjugate,
  quatFromEuler,
  quatMultiply,
} = require(JS)

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) {
    pass++
    console.log('  ✓ ' + name + (detail ? '  ' + detail : ''))
  } else {
    fail++
    console.log('  ✗ ' + name + (detail ? '  ' + detail : ''))
  }
}

/** 用四元数旋转向量（测试里自己算，免得再引 three）。 */
function rotate(q, v) {
  const { x, y, z, w } = q
  const ix = w * v.x + y * v.z - z * v.y
  const iy = w * v.y + z * v.x - x * v.z
  const iz = w * v.z + x * v.y - y * v.x
  const iw = -x * v.x - y * v.y - z * v.z
  return {
    x: ix * w + iw * -x + iy * -z - iz * -y,
    y: iy * w + iw * -y + iz * -x - ix * -z,
    z: iz * w + iw * -z + ix * -y - iy * -x,
  }
}

function close(a, b, eps = 1e-6) {
  return Math.abs(a.x - b.x) < eps && Math.abs(a.y - b.y) < eps && Math.abs(a.z - b.z) < eps
}

console.log('骨骼契约（TS 编译后）')

// ---- 1 欧拉 → 四元数 ----
{
  const qx = quatFromEuler(Math.PI / 2, 0, 0)
  check('绕 X 转 90°：+Y 转到 +Z', close(rotate(qx, { x: 0, y: 1, z: 0 }), { x: 0, y: 0, z: 1 }),
    JSON.stringify(rotate(qx, { x: 0, y: 1, z: 0 })))
  const qz = quatFromEuler(0, 0, Math.PI / 2)
  check('绕 Z 转 90°：+X 转到 +Y', close(rotate(qz, { x: 1, y: 0, z: 0 }), { x: 0, y: 1, z: 0 }))
  // XYZ 顺序：先绕 Z 再绕 Y 最后绕 X（q = qx ⊗ qy ⊗ qz）
  const combined = quatFromEuler(0.3, 0.2, 0.1)
  const manual = quatMultiply(quatFromEuler(0.3, 0, 0), quatMultiply(quatFromEuler(0, 0.2, 0), quatFromEuler(0, 0, 0.1)))
  check('欧拉顺序与 three 的 XYZ 一致',
    Math.abs(combined.x - manual.x) < 1e-9 && Math.abs(combined.w - manual.w) < 1e-9)
}

// ---- 2 bind 相对 ----
{
  const bind = quatFromEuler(0.4, -0.2, 0.7)
  const delta = quatFromEuler(0.1, 0.3, -0.5)
  const pose = poseFromBind(bind, delta)
  const back = deltaFromPose(bind, pose)
  check('pose = bind × delta，delta = bind⁻¹ × pose',
    Math.abs(back.x - delta.x) < 1e-9 && Math.abs(back.y - delta.y) < 1e-9 && Math.abs(back.z - delta.z) < 1e-9 && Math.abs(back.w - delta.w) < 1e-9)
  const stacked = composeDeltas(delta, quatFromEuler(0.2, 0, 0))
  const expected = quatMultiply(delta, quatFromEuler(0.2, 0, 0))
  check('多层偏移按顺序右乘', Math.abs(stacked.x - expected.x) < 1e-9 && Math.abs(stacked.w - expected.w) < 1e-9)
  check('单位元是恒等', quatMultiply(IDENTITY_QUAT, delta).x === delta.x && quatMultiply(delta, quatConjugate(delta)).w > 0.999999)
}

// ---- 3 接管：与 base 无关 ----
{
  const stand = quatFromEuler(0.2, 0.1, 0.05)
  const dance = quatFromEuler(1.3, 0, 0.4)
  const baseA = IDENTITY_QUAT
  const baseB = quatFromEuler(-0.9, 0.6, 0.3) // 另一层（片段 / 程序化）写进来的偏移
  const a = overrideToward(baseA, stand, dance, 1)
  const b = overrideToward(baseB, stand, dance, 1)
  check('weight = 1：结果与 base 无关', Math.abs(a.x - b.x) < 1e-9 && Math.abs(a.y - b.y) < 1e-9 && Math.abs(a.z - b.z) < 1e-9 && Math.abs(a.w - b.w) < 1e-9)
  const reference = quatMultiply(stand, dance)
  check('weight = 1：结果 = 站姿 × 舞蹈偏移', Math.abs(a.x - reference.x) < 1e-9 && Math.abs(a.w - reference.w) < 1e-9)
  const zero = overrideToward(baseB, stand, dance, 0)
  const untouched = quatMultiply(baseB, dance)
  check('weight = 0：不接管，只是在 base 上叠', Math.abs(zero.x - untouched.x) < 1e-9 && Math.abs(zero.w - untouched.w) < 1e-9)
}

// ---- 4 轴向核对 ----
{
  const contract = [{ bone: 'LeftArm', end: 'LeftForeArm', axes: { z: 'forward' } }]
  const good = [{ bone: 'LeftArm', axis: 'z', direction: { x: 0, y: 0.2, z: 0.98 } }]
  check('方向相符：放行', checkRigContract(contract, good).length === 0)
  const bad = [{ bone: 'LeftArm', axis: 'z', direction: { x: 0, y: 0.2, z: -0.98 } }]
  const issues = checkRigContract(contract, bad)
  check('方向相反：报错', issues.length === 1 && issues[0].includes('LeftArm.z'), issues[0])
  check('缺实测：报错', checkRigContract(contract, []).length === 1)
  check('normalizeDirection：太短返回 null', normalizeDirection({ x: 1e-9, y: 0, z: 0 }) === null)
  const unit = normalizeDirection({ x: 0, y: 0, z: 3 })
  check('normalizeDirection：归一化', unit && Math.abs(unit.z - 1) < 1e-9)
}

// ---- 5 契约表自身 ----
{
  check('每条契约都有末端参考骨骼和至少一个轴',
    RIG_CONTRACT.every((entry) => typeof entry.end === 'string' && Object.keys(entry.axes).length > 0))
  check('左右成对', ['Arm', 'ForeArm', 'UpLeg', 'Leg', 'Foot'].every((part) =>
    RIG_CONTRACT.some((e) => e.bone === 'Left' + part) && RIG_CONTRACT.some((e) => e.bone === 'Right' + part)))
  check('站姿覆盖了手臂与腿', ['LeftArm', 'RightArm', 'LeftForeArm', 'RightForeArm', 'LeftUpLeg', 'RightUpLeg']
    .every((bone) => Array.isArray(RIG_STAND_POSE[bone]) && RIG_STAND_POSE[bone].length === 3))
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)