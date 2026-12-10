// 转身曲线的纯逻辑测试：起步速度、峰值上限、蓄力方向、重定向连续性、帧率无关。
// 这些断言是「动作读起来对不对」的数值化：起步不能是最大速度，重定向不能断。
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

function run(turn, dt, limit = 400) {
  const frames = []
  for (let i = 0; i < limit; i += 1) {
    const frame = turn.update(dt)
    frames.push(frame)
    if (!frame.active) break
  }
  return frames
}

console.log('预备 / 主转')
{
  const turn = createStudioTurn()
  turn.aim(0, HALF_PI)
  const early = turn.update(0.02)
  check('预备期反向蓄力（不是干等）', early.phase === 'anticipate' && early.yaw < 0)
  check('预备期角速度方向与主转相反', early.rate < 0)
}

{
  const turn = createStudioTurn()
  turn.aim(0, HALF_PI)
  const frames = run(turn, 1 / 120)
  const firstTurn = frames.find((frame) => frame.phase === 'turn')
  const maxRate = Math.max(...frames.map((frame) => Math.abs(frame.rate)))
  const maxYaw = Math.max(...frames.map((frame) => frame.yaw))
  const end = frames[frames.length - 1]
  check('主转第一帧接近 0 速度', firstTurn && Math.abs(firstTurn.rate) < 0.6)
  check('峰值角速度有上限', maxRate <= DEFAULT_TURN_SETTINGS.peakRate * 1.15)
  check('90° 峰值不是「瞬间最大」', maxRate > 3 && maxRate < 5.5)
  check('root 过冲 < 1°', (maxYaw - HALF_PI) * DEG >= 0 && (maxYaw - HALF_PI) * DEG < 1)
  check('终点精确落在目标', Math.abs(angleDelta(end.yaw, HALF_PI)) < 1e-9)
  check('结束时 phase 归 idle', end.phase === 'idle' && !end.active)
}

{
  const turn = createStudioTurn()
  turn.aim(0, Math.PI)
  const frames = run(turn, 1 / 120, 800)
  const maxRate = Math.max(...frames.map((frame) => Math.abs(frame.rate)))
  const total = frames.length / 120
  check('180° 峰值受 peakRate 约束', maxRate <= DEFAULT_TURN_SETTINGS.peakRate * 1.15)
  check('180° 不会一帧甩过', maxRate < 6.5)
  check('180° 用更长时间（>1s）', total > 1)
  check('180° 终点朝向正确', Math.abs(angleDelta(frames[frames.length - 1].yaw, Math.PI)) < 1e-9)
}

{
  const small = createStudioTurn()
  small.aim(0, 0.4)
  const smallFrames = run(small, 1 / 120)
  const large = createStudioTurn()
  large.aim(0, 2.4)
  const largeFrames = run(large, 1 / 120)
  check('大角度用更长时长', largeFrames.length > smallFrames.length)
}

console.log('分档 / 过冲 / 回正')
{
  const glance = createStudioTurn()
  glance.aim(0, 0.1)
  check('小角度归 glance', glance.update(1 / 120).kind === 'glance')
  const pivot = createStudioTurn()
  pivot.aim(0, 0.6)
  check('中角度归 pivot', pivot.update(1 / 120).kind === 'pivot')
  const step = createStudioTurn()
  step.aim(0, 1.8)
  check('大角度归 step', step.update(1 / 120).kind === 'step')
}

{
  const turn = createStudioTurn()
  turn.aim(0, 1.6)
  const frames = run(turn, 1 / 120)
  check('正向转身正常完成', Math.abs(angleDelta(frames[frames.length - 1].yaw, 1.6)) < 1e-9)

  function returnFrom(stopAtYaw) {
    const back = createStudioTurn()
    back.aim(0, 1.6)
    let frame = back.update(1 / 120)
    for (let i = 0; i < 400 && frame.yaw < stopAtYaw; i += 1) frame = back.update(1 / 120)
    back.aim(frame.yaw, 0, { anticipate: false, returning: true })
    return run(back, 1 / 120)
  }
  const shortBack = returnFrom(0.2)
  const longBack = returnFrom(1.2)
  check('回正时长随剩余角度变化', longBack.length > shortBack.length + 15)
  check('小角度回正不拖（<0.3s）', shortBack.length / 120 < 0.3)
  check('回正不过冲、终点归零', Math.abs(angleDelta(longBack[longBack.length - 1].yaw, 0)) < 1e-9)
}

console.log('重定向 / 跨 ±π')
{
  const turn = createStudioTurn()
  turn.aim(0, HALF_PI)
  run(turn, 1 / 120, 45)
  const before = turn.update(1 / 120)
  turn.aim(before.yaw, -HALF_PI)
  const after = turn.update(1 / 120)
  check('重定向不跳 yaw', Math.abs(angleDelta(after.yaw, before.yaw)) < 0.2)
  check('重定向角速度连续', Math.abs(after.rate - before.rate) < 4)
  const rest = run(turn, 1 / 120)
  check('重定向终点朝向正确', Math.abs(angleDelta(rest[rest.length - 1].yaw, -HALF_PI)) < 1e-9)
}

{
  const turn = createStudioTurn()
  turn.aim(3.0, -3.0)
  const frames = run(turn, 1 / 120)
  const maxStep = Math.max(...frames.map((frame, index) => index ? Math.abs(angleDelta(frame.yaw, frames[index - 1].yaw)) : 0))
  check('跨 ±π 走最短弧（每帧不跳）', maxStep < 0.2)
  check('跨 ±π 终点朝向正确', Math.abs(angleDelta(frames[frames.length - 1].yaw, -3.0)) < 1e-9)
}

console.log('帧率无关 / 生命周期')
{
  const fast = createStudioTurn()
  fast.aim(0, 1.6)
  const fastFrames = run(fast, 1 / 120)
  const slow = createStudioTurn()
  slow.aim(0, 1.6)
  const slowFrames = run(slow, 1 / 30)
  const fastRate = Math.max(...fastFrames.map((frame) => Math.abs(frame.rate)))
  const slowRate = Math.max(...slowFrames.map((frame) => Math.abs(frame.rate)))
  check('30fps 与 120fps 终点一致', Math.abs(angleDelta(fastFrames[fastFrames.length - 1].yaw, slowFrames[slowFrames.length - 1].yaw)) < 1e-6)
  check('30fps 与 120fps 峰值差 < 10%', Math.abs(fastRate - slowRate) / fastRate < 0.1)
}

{
  const turn = createStudioTurn()
  turn.aim(0, HALF_PI)
  const progress = []
  for (let i = 0; i < 200; i += 1) {
    const frame = turn.update(1 / 120)
    progress.push(frame.progress)
    if (!frame.active) break
  }
  check('progress 单调递增', progress.every((value, index) => index === 0 || value >= progress[index - 1] - 1e-9))
  check('progress 收在 1', Math.abs(progress[progress.length - 1] - 1) < 1e-9)
}

{
  const turn = createStudioTurn()
  turn.aim(1.0, 1.0)
  const frame = turn.update(1 / 120)
  check('零角度转身立即完成', !frame.active && frame.yaw === 1.0)
  turn.aim(0, 1.0)
  turn.update(0.1)
  turn.cancel(0.4)
  const stopped = turn.update(1 / 120)
  check('cancel 停在指定朝向', !stopped.active && stopped.yaw === 0.4)
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
if (fail > 0) process.exitCode = 1
