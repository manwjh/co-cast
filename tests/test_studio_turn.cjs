// 转身过渡的纯逻辑测试：预备、时长随转角、末端过冲、回正、跨 ±π。
const path = require('path')
const {
  DEFAULT_TURN_SETTINGS,
  createStudioTurn,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-turn.js'))
const { angleDelta } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-math.js'))

let pass = 0
let fail = 0
function check(name, ok) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name) }
}
const DEG = 180 / Math.PI
const HALF_PI = Math.PI / 2

console.log('转身曲线')
{
  const turn = createStudioTurn(DEFAULT_TURN_SETTINGS)
  turn.aim(0, HALF_PI)
  check('预备期内身体不动', turn.update(0.05).yaw === 0 && turn.isActive())
  const mid = turn.update(0.3)
  check('正转中朝向在两端之间', mid.yaw > 0 && mid.yaw < HALF_PI)
  check('正转中角速度非零', Math.abs(mid.rate) > 0.1)
}
{
  const turn = createStudioTurn({ ...DEFAULT_TURN_SETTINGS, overshoot: 1.2 })
  turn.aim(0, HALF_PI)
  let maxYaw = 0
  let end = null
  for (let i = 0; i < 200; i += 1) {
    const frame = turn.update(0.016)
    maxYaw = Math.max(maxYaw, frame.yaw)
    if (!frame.active) { end = frame; break }
  }
  check('末端有过冲（收势）', maxYaw * DEG > 90.5)
  check('终点精确落在目标', end && Math.abs(end.yaw - HALF_PI) < 1e-9)
}
{
  const turn = createStudioTurn(DEFAULT_TURN_SETTINGS)
  turn.aim(0, HALF_PI, { anticipate: false })
  const first = turn.update(0.016)
  check('anticipate=false 立即开始转', first.yaw > 0)
}
{
  const small = createStudioTurn(DEFAULT_TURN_SETTINGS)
  small.aim(0, 0.4)
  let smallFrames = 0
  while (small.isActive() && smallFrames < 400) { small.update(0.016); smallFrames += 1 }

  const large = createStudioTurn(DEFAULT_TURN_SETTINGS)
  large.aim(0, 2.4)
  let largeFrames = 0
  while (large.isActive() && largeFrames < 400) { large.update(0.016); largeFrames += 1 }

  check('大角度用更长时长', largeFrames > smallFrames)
  check('转身会结束', largeFrames > 0 && largeFrames < 200)
}
{
  const turn = createStudioTurn(DEFAULT_TURN_SETTINGS)
  turn.aim(3.0, -3.0)
  let last = 3.0
  let maxStep = 0
  for (let i = 0; i < 200; i += 1) {
    const frame = turn.update(0.016)
    maxStep = Math.max(maxStep, Math.abs(angleDelta(frame.yaw, last)))
    last = frame.yaw
    if (!frame.active) break
  }
  check('跨 ±π 走最短弧（每帧不跳）', maxStep < 0.6)
  check('终点落在 -3.0', Math.abs(last + 3.0) < 1e-9)
}
{
  const turn = createStudioTurn(DEFAULT_TURN_SETTINGS)
  turn.aim(1.0, 1.0)
  const frame = turn.update(0.016)
  check('零角度转身立即完成', !frame.active && frame.yaw === 1.0)
}
{
  const turn = createStudioTurn(DEFAULT_TURN_SETTINGS)
  turn.aim(0, HALF_PI)
  turn.cancel(0.4)
  const frame = turn.update(0.016)
  check('cancel 停在指定朝向', !frame.active && frame.yaw === 0.4 && !turn.isActive())
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
if (fail > 0) process.exitCode = 1
