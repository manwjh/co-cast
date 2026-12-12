// 惯性化 + 足部锁定：重构里唯一直接修"跳舞脚滑"的模块。
//
// 守的不是"能跑"，而是四条可观测的性质：
//   1. 锁住时脚不动（即使输入在抖）
//   2. 该解锁时解得开（输入跑远 / 抬脚 / 跑太快）
//   3. 锁定与解锁之间没有位置跳变（惯性化的意义）
//   4. 锚点在地面高度，且存的是世界坐标

const path = require('path')
const { vec } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'anim', 'vec.js'))
const {
  cubicWeights, createInertialState, inertialTransition, inertialUpdate, damp,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'anim', 'inertialize.js'))
const {
  DEFAULT_FOOT_LOCK, createFoot, updateFootLock,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'anim', 'footlock.js'))

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name + (detail ? '  ' + detail : '')) }
}

const DT = 1 / 60
const CONFIG = { ...DEFAULT_FOOT_LOCK, groundY: 0 }

function run(foot, inputAt, frames, out = { toe: vec(), weight: 0, planted: false }) {
  const trace = []
  for (let i = 0; i < frames; i += 1) {
    const t = i * DT
    updateFootLock(foot, inputAt(t), DT, CONFIG, out)
    trace.push({ t, toe: { ...out.toe }, weight: out.weight, planted: out.planted })
  }
  return trace
}

console.log('三次惯性化权重')
console.log('-'.repeat(46))
{
  const w0 = cubicWeights(0, 0.15)
  check('t=0：位置权重 1、速度权重 0', Math.abs(w0.w0 - 1) < 1e-9 && Math.abs(w0.w1) < 1e-9
    && Math.abs(w0.w2) < 1e-9 && Math.abs(w0.w3 - 1) < 1e-9)
  const w1 = cubicWeights(1, 0.15)
  check('t=1：全部衰减到 0', Math.abs(w1.w0) < 1e-9 && Math.abs(w1.w1) < 1e-9
    && Math.abs(w1.w2) < 1e-9 && Math.abs(w1.w3) < 1e-9)
  const mid = cubicWeights(0.5, 0.15)
  check('t=0.5：位置权重 0.5', Math.abs(mid.w0 - 0.5) < 1e-9, String(mid.w0))
  check('blendTime 为 0 时不除零', Number.isFinite(cubicWeights(0.5, 0).w2))

  const state = createInertialState(vec(0, 0, 0), 0.15)
  const out = vec()
  inertialUpdate(state, vec(1, 0, 0), vec(), DT, out)
  check('没有 offset 时输出等于输入', Math.abs(out.x - 1) < 1e-9)

  // 切换源：输出必须从"当前位置"接上，而不是跳到新目标
  const s2 = createInertialState(vec(0, 0, 0), 0.15)
  const o2 = vec()
  inertialUpdate(s2, vec(0, 0, 0), vec(), DT, o2)
  inertialTransition(s2, vec(0, 0, 0), vec(), vec(1, 0, 0), vec())
  inertialUpdate(s2, vec(1, 0, 0), vec(), 0, o2)
  check('惯性化切换瞬间位置连续', Math.abs(o2.x) < 1e-6, String(o2.x))

  for (let i = 0; i < 60; i += 1) inertialUpdate(s2, vec(1, 0, 0), vec(), DT, o2)
  check('过渡结束后收敛到新目标', Math.abs(o2.x - 1) < 1e-3, String(o2.x))
  check('阻尼器收敛', Math.abs(damp(0, 1, 12, 0.5) - 1) < 0.01)
}

console.log('\n足部锁定：锁住')
console.log('-'.repeat(46))
{
  const foot = createFoot('left', CONFIG, vec(0, 0, 0))
  const trace = run(foot, () => vec(0, 0, 0), 60)
  const last = trace[trace.length - 1]
  check('静止接触 → 进入锁定', last.planted === true)
  check('支撑权重升到 1', last.weight > 0.99, String(last.weight))
  check('锁住时输出在锚点', Math.abs(last.toe.x) < 1e-6 && Math.abs(last.toe.z) < 1e-6)

  // 输入抖动 ±1cm：脚不能被带着抖
  let maxDeviation = 0
  for (let i = 0; i < 120; i += 1) {
    const jitter = (i % 2 === 0 ? 0.01 : -0.01)
    updateFootLock(foot, vec(jitter, 0, jitter), DT, CONFIG)
    maxDeviation = Math.max(maxDeviation, Math.hypot(foot.inertial.position.x, foot.inertial.position.z))
  }
  check('输入抖动 1cm 时不带动脚', maxDeviation < 0.005, maxDeviation.toFixed(4))

  // 缓慢滑 5cm（速度低于阈值）：仍算接触，脚钉住
  for (let i = 1; i <= 60; i += 1) {
    updateFootLock(foot, vec((0.05 * i) / 60, 0, 0), DT, CONFIG)
  }
  check('慢速位移 5cm 内仍钉住', Math.hypot(foot.inertial.position.x, foot.inertial.position.z) < 0.005,
    Math.hypot(foot.inertial.position.x, foot.inertial.position.z).toFixed(4))
  check('锚点在地面高度', Math.abs(foot.anchor.y - CONFIG.groundY) < 1e-9)
}

console.log('\n足部锁定：解开')
console.log('-'.repeat(46))
{
  // 输入跑远 → 强制解锁
  const foot = createFoot('left', CONFIG, vec(0, 0, 0))
  run(foot, () => vec(0, 0, 0), 30)
  check('先锁住', foot.state === 'planted')
  for (let i = 0; i < 30; i += 1) updateFootLock(foot, vec(0.4 + i * 0.02, 0, 0), DT, CONFIG)
  check('输入跑远后解锁', foot.state === 'lifted', foot.state)

  // 抬脚 → 解锁
  const lift = createFoot('left', CONFIG, vec(0, 0, 0))
  run(lift, () => vec(0, 0, 0), 30)
  check('抬脚前是锁住的', lift.state === 'planted')
  for (let i = 0; i < 20; i += 1) updateFootLock(lift, vec(0, 0.3, 0), DT, CONFIG)
  check('抬脚后解锁', lift.state === 'lifted', lift.state)

  // 贴地但跑得很快 → 不算接触，不锁
  const fast = createFoot('left', CONFIG, vec(0, 0, 0))
  const fastTrace = run(fast, (t) => vec(2.0 * t, 0, 0), 60)
  check('高速贴地移动不触发锁定', fastTrace.every((row) => !row.planted))
}

console.log('\n足部锁定：连续性')
console.log('-'.repeat(46))
{
  // 让脚先锁住，再让输入以恒定速度跑开：解锁不该产生位置跳变
  const foot = createFoot('left', CONFIG, vec(0, 0, 0))
  run(foot, () => vec(0, 0, 0), 30)
  const trace = []
  let lastToe = vec(foot.inertial.position.x, foot.inertial.position.y, foot.inertial.position.z)
  const speed = 1.2
  const out = { toe: vec(), weight: 0, planted: false }
  for (let i = 0; i < 40; i += 1) {
    const x = speed * (i + 1) * DT
    updateFootLock(foot, vec(x, 0, 0), DT, CONFIG, out)
    const step = Math.hypot(out.toe.x - lastToe.x, out.toe.y - lastToe.y, out.toe.z - lastToe.z)
    trace.push({ step, planted: out.planted, weight: out.weight })
    lastToe = { ...out.toe }
  }
  const inputStep = speed * DT
  const maxStep = Math.max(...trace.map((row) => row.step))
  check('解锁瞬间没有位置跳变', maxStep < inputStep * 3, maxStep.toFixed(4) + ' vs 输入步长 ' + inputStep.toFixed(4))
  check('整个过程数值有限', trace.every((row) => Number.isFinite(row.step)))
  check('解锁后脚开始跟输入', trace[trace.length - 1].weight < 0.2, String(trace[trace.length - 1].weight))
}

console.log('\n作者声明的接触')
console.log('-'.repeat(46))
{
  const out = { toe: vec(), weight: 0, planted: false }
  // 手写舞蹈本身就在把脚往前扫，趾速永远高于阈值：速度启发式判不出接触。
  // 所以作者声明优先——只要高度过关就按声明来。
  const planted = createFoot('left', CONFIG, vec(0, 0, 0))
  updateFootLock(planted, vec(0, 0, 0), DT, CONFIG, out, 1)
  updateFootLock(planted, vec(0.02, 0, 0), DT, CONFIG, out, 1)
  check('声明支撑时，即使趾速很高也会锁定', planted.state === 'planted', planted.state)

  let forced = null
  for (let i = 0; i < 30; i += 1) {
    updateFootLock(planted, vec(0.02 + i * 0.02, 0, 0), DT, CONFIG, out, 1)
    forced = planted.state
  }
  check('声明支撑但跑太远，仍然强制解锁（距离兜底优先）', forced === 'lifted', forced)

  const free = createFoot('right', CONFIG, vec(0, 0, 0))
  for (let i = 0; i < 40; i += 1) updateFootLock(free, vec(0, 0, 0), DT, CONFIG, out, 0)
  check('声明不支撑时不会锁定', free.state === 'lifted', free.state)

  const air = createFoot('left', CONFIG, vec(0, 0, 0))
  for (let i = 0; i < 40; i += 1) updateFootLock(air, vec(0, 0.3, 0), DT, CONFIG, out, 1)
  check('声明支撑但脚离地时不锁（高度仍然要过）', air.state === 'lifted', air.state)
}

console.log('\n释放时长自适应')
console.log('-'.repeat(46))
{
  const config = { ...DEFAULT_FOOT_LOCK, groundY: 0, maxReleaseSpeed: 2.5 }
  const foot = createFoot('left', config, vec(0, 0, 0))
  // 先锁上：接触、贴近输入，跑 30 帧让它 planted
  const out = { toe: vec(), weight: 0, planted: false }
  for (let i = 0; i < 30; i += 1) {
    updateFootLock(foot, vec(0.001 * i, 0, 0), DT, config, out)
  }
  check('先锁上', foot.state === 'planted' && out.planted, foot.state)

  // 让输入突然跑远（模拟走路站相结束，脚离地前的大偏移），同时不再接触
  const gap = 0.7
  foot.lastInput = vec(0, 0, 0)
  foot.inputVelocity = vec(0, 0, 0)
  for (let i = 0; i < 10; i += 1) {
    updateFootLock(foot, vec(gap, 0.1, 0), DT, config, out)
  }
  check('大偏移后释放', foot.state === 'lifted', foot.state)
  check('释放时长被放大到 ≥ gap/maxReleaseSpeed',
    foot.inertial.blendTime >= gap / config.maxReleaseSpeed - 1e-9,
    foot.inertial.blendTime.toFixed(3) + ' vs ' + (gap / config.maxReleaseSpeed).toFixed(3))
  check('小偏移释放时长仍用默认值',
    (() => {
      const f2 = createFoot('right', config, vec(0, 0, 0))
      const o2 = { toe: vec(), weight: 0, planted: false }
      for (let i = 0; i < 30; i += 1) updateFootLock(f2, vec(0.001 * i, 0, 0), DT, config, o2)
      // 偏移 0.16（=unlockDistance 附近）时释放，blendTime 不应被放大太多
      f2.lastInput = vec(0, 0, 0)
      for (let i = 0; i < 10; i += 1) updateFootLock(f2, vec(0.16, 0.1, 0), DT, config, o2)
      return f2.inertial.blendTime < gap / config.maxReleaseSpeed
    })())
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
