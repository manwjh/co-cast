// 点击焦点的纯逻辑测试：角度分摊、身体上限、点击保持/淡出时序。
// 这些断言都是「从几何算出来的」——如果哪天有人把角度写死，这里会先红。
const path = require('path')
const {
  DEFAULT_FOCUS_SETTINGS,
  FOCUS_REACH_RAD,
  createStudioFocus,
  focusPoseFor,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-focus.js'))

let pass = 0
let fail = 0
function check(name, ok) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name) }
}
const DEG = 180 / Math.PI
const ORIGIN = { x: 0, y: 0, z: 0 }
function target(id, x, z, extra) {
  return { id, label: id, kind: 'screen', anchor: { x, y: 3.35, z }, ...(extra || {}) }
}

console.log('视线可达范围')
check('reach = 头 yaw + 眼 yaw', Math.abs(FOCUS_REACH_RAD - 0.905) < 1e-9)
check('默认身体上限 100°', Math.abs(DEFAULT_FOCUS_SETTINGS.bodyCapRad * DEG - 100) < 1e-9)

console.log('按几何分摊身体 / 颈眼')
{
  const behind = target('behind', 0, -8)
  const pose = focusPoseFor(behind, ORIGIN)
  check('正后方目标：身体转满 100°', Math.abs(pose.bodyYaw * DEG - 100) < 1e-6)
  check('正后方目标：方位角 180°', Math.abs(pose.yaw * DEG - 180) < 1e-6)
}
{
  const near = target('near', 0.4, 4)
  const pose = focusPoseFor(near, ORIGIN)
  check('近处目标：头眼够用，身体不动', Math.abs(pose.bodyYaw) < 1e-9)
}
{
  const side = target('side', -4.4, -7.5)
  const pose = focusPoseFor(side, ORIGIN)
  const expected = pose.yaw + FOCUS_REACH_RAD
  check('侧后方目标：身体 = 方位角 - 可达范围', Math.abs(pose.bodyYaw - expected) < 1e-6)
  check('侧后方目标：没有超过 100°', Math.abs(pose.bodyYaw * DEG) <= 100 + 1e-6)
}
{
  const behind = target('behind', 0, -8, { bodyCapRad: (130 * Math.PI) / 180 })
  const pose = focusPoseFor(behind, ORIGIN)
  check('单物件覆盖上限：130° 时身体真的转到 130° 以内', pose.bodyYaw * DEG > 100 && pose.bodyYaw * DEG <= 130 + 1e-6)
}
{
  const front = target('front', 0, 8)
  const pose = focusPoseFor(front, ORIGIN, DEFAULT_FOCUS_SETTINGS, -0.3)
  check('homeYaw 生效：身体回到站姿而不是世界 0', Math.abs(pose.bodyYaw + 0.3) < 1e-9)
}
{
  const front = target('front', 0, 8)
  const pose = focusPoseFor(front, ORIGIN)
  check('lookAt 是锚点拷贝，不与目标共享引用', pose.lookAt !== front.anchor && pose.lookAt.x === front.anchor.x)
}
{
  const left = target('left', -1, 0)
  const right = target('right', 1, 0)
  const a = focusPoseFor(left, ORIGIN).bodyYaw
  const b = focusPoseFor(right, ORIGIN, DEFAULT_FOCUS_SETTINGS, a).bodyYaw
  check('连续切换目标：身体转角有界', Math.abs(b - a) <= 100 / DEG + 1e-9)
}

console.log('点击焦点状态机')
{
  const focus = createStudioFocus(DEFAULT_FOCUS_SETTINGS)
  focus.focus('a', 0)
  let snap = focus.update(10)
  check('点击立即激活', snap.phase === 'active' && snap.targetId === 'a' && snap.alpha === 1)

  snap = focus.update(DEFAULT_FOCUS_SETTINGS.holdMs - 1)
  check('保持期内仍是 active', snap.phase === 'active' && snap.targetId === 'a')

  snap = focus.update(DEFAULT_FOCUS_SETTINGS.holdMs + 1)
  check('到点进入淡出', snap.phase === 'releasing' && snap.targetId === 'a')

  snap = focus.update(DEFAULT_FOCUS_SETTINGS.holdMs + 1 + DEFAULT_FOCUS_SETTINGS.fadeMs)
  check('淡出结束回到 idle', snap.phase === 'idle' && snap.targetId === null && snap.alpha === 0)
}
{
  const focus = createStudioFocus(DEFAULT_FOCUS_SETTINGS)
  focus.focus('a', 0)
  focus.update(100)
  focus.focus('b', 200)
  let snap = focus.update(210)
  check('点新物件立即换目标', snap.phase === 'active' && snap.targetId === 'b')
  snap = focus.update(200 + DEFAULT_FOCUS_SETTINGS.holdMs - 1)
  check('换目标后重新计时', snap.phase === 'active')
}
{
  const focus = createStudioFocus(DEFAULT_FOCUS_SETTINGS)
  focus.focus('a', 0)
  focus.update(100)
  focus.focus(null, 150)
  const snap = focus.update(200)
  check('点空白立即收口', snap.phase === 'releasing' || snap.phase === 'idle')
}
{
  const focus = createStudioFocus(DEFAULT_FOCUS_SETTINGS)
  focus.focus('a', 0)
  focus.update(100)
  focus.abort()
  const snap = focus.update(200)
  check('abort 立刻清空', snap.phase === 'idle' && snap.targetId === null)
}
{
  const focus = createStudioFocus(DEFAULT_FOCUS_SETTINGS)
  focus.focus('a', 0)
  focus.update(DEFAULT_FOCUS_SETTINGS.holdMs + DEFAULT_FOCUS_SETTINGS.fadeMs)
  focus.focus('a', 5000)
  const snap = focus.update(5010)
  check('淡出后可以再次点同一个物件', snap.phase === 'active' && snap.targetId === 'a')
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
if (fail > 0) process.exitCode = 1
