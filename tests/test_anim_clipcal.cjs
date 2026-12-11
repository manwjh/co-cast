// 片段→站姿标定：守"标定之后平均姿态落在站姿上，且动作本身不被改"。
//
// 这条数学如果错了，表现是"人整体被扭了一个固定角度"——很难靠肉眼定位，
// 所以必须用数组直接验。

const path = require('path')
const {
  meanQuat, standCorrection, applyRightCorrection, calibrateTracks, normalizeQuat, quatMultiply,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'anim', 'clipcal.js'))

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name + (detail ? '  ' + detail : '')) }
}

const EPS = 1e-6
const IDENTITY = { x: 0, y: 0, z: 0, w: 1 }
const quatY = (angle) => ({ x: 0, y: Math.sin(angle / 2), z: 0, w: Math.cos(angle / 2) })
const angleOf = (q) => 2 * Math.acos(Math.min(1, Math.abs(q.w)))
const sameQuat = (a, b) => {
  const dot = Math.abs(a.x * b.x + a.y * b.y + a.z * b.z + a.w * b.w)
  return Math.abs(1 - dot) < 1e-6
}
const d2r = (d) => (d * Math.PI) / 180

function track(name, quats) {
  const values = []
  for (const q of quats) values.push(q.x, q.y, q.z, q.w)
  return { name, values }
}

console.log('平均四元数')
console.log('-'.repeat(46))
{
  const q = quatY(d2r(40))
  const mean = meanQuat(track('X.quaternion', [q, q, q]).values)
  check('常数轨道平均等于它自己', sameQuat(mean, q), JSON.stringify(mean))

  // q 与 -q 是同一个旋转，平均不能把它们抵消成退化值
  const neg = { x: -q.x, y: -q.y, z: -q.z, w: -q.w }
  const mixed = meanQuat(track('X.quaternion', [q, neg, q, neg]).values)
  check('q 与 −q 混合不会抵消', sameQuat(mixed, q), JSON.stringify(mixed))

  const half = meanQuat(track('X.quaternion', [quatY(0), quatY(d2r(90))]).values)
  check('零与 90° 的平均是 45°', Math.abs(angleOf(half) - d2r(45)) < 1e-4, String(angleOf(half)))

  const empty = meanQuat([])
  check('空轨道退回单位旋转', sameQuat(empty, IDENTITY))
}

console.log('\n修正量')
console.log('-'.repeat(46))
{
  const bind = quatY(d2r(10))
  const stand = quatY(d2r(20))
  const target = quatMultiply(bind, stand)

  const corr = standCorrection(target, bind, stand)
  check('平均姿态已经等于目标时，修正量是单位旋转', sameQuat(corr, IDENTITY), JSON.stringify(corr))

  const mean = quatY(d2r(70))
  const corr2 = standCorrection(mean, bind, stand)
  const fixed = quatMultiply(mean, corr2)
  check('修正后平均姿态落到 bind × 站姿', sameQuat(fixed, target), JSON.stringify(fixed))
}

console.log('\n批量标定')
console.log('-'.repeat(46))
{
  const bind = quatY(d2r(5))
  const stand = quatY(d2r(15))
  const target = quatMultiply(bind, stand)

  // 一条"头"轨道：平均 60°，带 ±10° 的摆动
  const head = track('Head.quaternion', [
    quatY(d2r(50)), quatY(d2r(60)), quatY(d2r(70)), quatY(d2r(60)),
  ])
  const before = meanQuat(head.values)
  const applied = calibrateTracks([head], (bone) => (
    bone === 'Head' ? { bind, stand } : null
  ))
  check('只标定 lookup 里有的骨骼', applied === 1, String(applied))
  const after = meanQuat(head.values)
  check('标定后平均姿态 = bind × 站姿', sameQuat(after, target),
    JSON.stringify({ before, after, target }))

  // 动作幅度不能被改：极值相对平均值的角度差应该保持
  const swingBefore = Math.abs(angleOf(quatY(d2r(50))) - angleOf(quatY(d2r(60))))
  const first = { x: head.values[0], y: head.values[1], z: head.values[2], w: head.values[3] }
  const swingAfter = Math.abs(angleOf(first) - angleOf(after))
  check('摆动幅度保持（动作没被压平）', Math.abs(swingBefore - swingAfter) < 1e-4,
    swingBefore.toFixed(4) + ' vs ' + swingAfter.toFixed(4))

  const nonQuat = track('Head.position', [0, 1, 2])
  check('位置轨道不动', calibrateTracks([nonQuat], () => ({ bind, stand })) === 0)

  const unknown = track('Tail.quaternion', [0, 0, 0, 1])
  check('lookup 里没有的骨骼跳过', calibrateTracks([unknown], () => null) === 0)
}

console.log('\n稳定性')
console.log('-'.repeat(46))
{
  check('单位四元数归一化不变', sameQuat(normalizeQuat(IDENTITY), IDENTITY))
  const scaled = normalizeQuat({ x: 0, y: 0, z: 0, w: 5 })
  check('非单位输入被归一化', Math.abs(scaled.w - 1) < EPS)
  const degenerate = normalizeQuat({ x: 0, y: 0, z: 0, w: 0 })
  check('退化输入退回单位旋转而不是 NaN', sameQuat(degenerate, IDENTITY))
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
