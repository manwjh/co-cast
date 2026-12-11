// 腿部两骨 IK 的纯逻辑测试：可达范围、余弦定理解出的角度、摆动方向。
// 关键断言是「按解出来的角度摆腿，脚踝真的落在目标上」—— 数值对不上，IK 就是假的。
const path = require('path')
const {
  MAX_STRETCH,
  MIN_GAP,
  angleBetween,
  cross,
  legReachLimits,
  normalize,
  rotateAbout,
  solveLegReach,
  swingToward,
} = require(path.resolve(__dirname, "..", ".vc-test", "lib", "studio-ik.js"))

let pass = 0
let fail = 0
function check(name, ok, extra) {
  if (ok) { pass++; console.log('  ✓ ' + name + (extra ? '  ' + extra : '')) }
  else { fail++; console.log('  ✗ ' + name + (extra ? '  ' + extra : '')) }
}

const UPPER = 0.45
const LOWER = 0.43
const FULL = UPPER + LOWER
const near = (a, b, eps = 1e-6) => Math.abs(a - b) <= eps

console.log("可达范围")
{
  const { min, max } = legReachLimits(UPPER, LOWER)
  check("最长略小于伸直长度", max < FULL && near(max, FULL * MAX_STRETCH))
  check("最短 = 两骨长度差 + 间隙", near(min, Math.abs(UPPER - LOWER) + MIN_GAP))
  check("长度非法时也不返回 NaN", Number.isFinite(legReachLimits(0, 0).max) && Number.isFinite(legReachLimits(0, 0).min))
}

console.log("解角度")
{
  const straight = solveLegReach(FULL, UPPER, LOWER)
  // 伸到 99.9% 时膝关节还留约 5° 屈曲（留这点余量是为了不锁死），不是完全伸直。
  check("伸直时只留一点屈膝余量", straight.clamped === true && straight.kneeFlex < 0.12, "屈膝 " + straight.kneeFlex.toFixed(4))
  check("伸直时大腿几乎不摆", straight.thighSwing < 0.06, "摆角 " + straight.thighSwing.toFixed(4))

  const bent = solveLegReach(FULL * 0.9, UPPER, LOWER)
  check("够得着时不被夹取", bent.clamped === false && near(bent.distance, FULL * 0.9))
  check("距离变短 → 屈膝变大", bent.kneeFlex > straight.kneeFlex && bent.thighSwing > straight.thighSwing)

  const far = solveLegReach(FULL * 1.5, UPPER, LOWER)
  check("够不着时距离被夹到最长", far.clamped === true && near(far.distance, FULL * MAX_STRETCH))
  const close = solveLegReach(0.01, UPPER, LOWER)
  check("太近时距离被夹到最短", close.clamped === true && near(close.distance, Math.abs(UPPER - LOWER) + MIN_GAP))
}

console.log("摆腿后脚踝落点")
{
  // 髋在原点、目标脚踝在正下方 d 米；按解出的角度把大腿朝前摆，再接小腿。
  const hip = { x: 0, y: 0, z: 0 }
  const forward = { x: 0, y: 0, z: 1 }
  let worst = 0
  let worstKnee = Infinity
  for (const ratio of [0.5, 0.7, 0.85, 0.95, 0.999]) {
    const d = FULL * ratio
    const reach = solveLegReach(d, UPPER, LOWER)
    const down = { x: 0, y: -1, z: 0 }
    const thighDir = swingToward(down, forward, reach.thighSwing)
    if (!thighDir) { worst = Infinity; break }
    const knee = { x: thighDir.x * UPPER, y: thighDir.y * UPPER, z: thighDir.z * UPPER }
    const ankle = { x: 0, y: -d, z: 0 }
    const shin = Math.hypot(ankle.x - knee.x, ankle.y - knee.y, ankle.z - knee.z)
    worst = Math.max(worst, Math.abs(shin - LOWER))
    // 膝盖必须往前（+Z）顶，不能往后或往侧面。
    worstKnee = Math.min(worstKnee, knee.z)
  }
  check("小腿长度与实际一致（脚踝落在目标上）", worst < 1e-6, "最大误差 " + worst.toExponential(2))
  check("膝盖始终朝前", worstKnee > 0)
}

console.log("向量工具")
{
  const x = { x: 1, y: 0, z: 0 }
  const y = { x: 0, y: 1, z: 0 }
  const z = { x: 0, y: 0, z: 1 }
  check("叉乘方向", cross(x, y).z === 1 && cross(y, x).z === -1 && cross(x, x).x === 0)
  const rotated = rotateAbout(x, y, Math.PI / 2)
  check("绕 Y 转 90° 把 +X 转到 −Z", near(rotated.x, 0) && near(rotated.y, 0) && near(rotated.z, -1))
  const back = rotateAbout(rotated, y, -Math.PI / 2)
  check("反着转回来回到原处", near(back.x, 1) && near(back.z, 0))
  check("归一化保持长度 1", near(Math.hypot(...Object.values(normalize({ x: 3, y: 0, z: 4 }))), 1))
  check("零向量返回 null", normalize({ x: 0, y: 0, z: 0 }) === null)
  const swung = swingToward({ x: 0, y: -1, z: 0 }, z, 0.5)
  check("摆动后仍是单位向量", near(Math.hypot(swung.x, swung.y, swung.z), 1))
  check("摆动角度等于给定值", near(angleBetween({ x: 0, y: -1, z: 0 }, swung), 0.5, 1e-9))
  check("摆动朝前（+Z 分量为正）", swung.z > 0)
  check("平行时无解返回 null", swingToward(z, z, 0.3) === null)
}

console.log("--------------------------------------------")
console.log('通过 ' + pass + ' 项，失败 ' + fail + ' 项')
process.exit(fail ? 1 : 0)
