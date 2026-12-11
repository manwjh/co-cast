const path = require('path')
const { createStudioPerformance } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-performance.js'))
const { CENTER, DEMO_SEQUENCE, PERFORMANCE_LIMITS, OBSTACLES, ARC_LANE_RADIUS, arcPoint, arcS } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-capabilities.js'))

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name + (detail ? '  ' + detail : '')) }
}
const events = []
const transforms = []
const scene = {
  setAvatarTransform: (position, yaw) => transforms.push({ position, yaw }),
  setAvatarWalk: () => {},
  setAvatarGesture: () => {},
  setAvatarGaze: () => {},
  setAvatarLookAt: () => {},
  setAvatarMotion: () => {},
  setAvatarSemantic: () => true,
  setShot: () => {},
}
// 唯一一个焦点物件：大屏中区（走道 s=0）
const focusPlace = { anchor: { x: 0, y: 3.35, z: -11.65 }, approach: arcPoint(0) }
const resolver = (id) => (id === 'screen.center' ? focusPlace : null)

const performance = createStudioPerformance(scene, (event) => events.push(event), [], resolver)
performance.execute([{ action: 'walk_focus', focus: 'screen.center' }, { action: 'gesture', name: 'point', duration: 0.3 }])
for (let i = 0; i < 300; i += 1) performance.update(0.1)
const state = performance.getState()
check('走到物件站位点', Math.hypot(state.position.x - focusPlace.approach.x, state.position.z - focusPlace.approach.z) < 0.001)
check('路径结束后节目完成', state.status === 'done')
check('执行事件包含 started/step/done', ['started', 'step', 'done'].every((status) => events.some((event) => event.status === status)))
check('执行器保留完整节目', DEMO_SEQUENCE.length >= 12, String(DEMO_SEQUENCE.length))
check('位置变化是连续路径', transforms.length > 20 && transforms[0].position.x !== transforms[transforms.length - 1].position.x)

{
  const badEvents = []
  const invalid = createStudioPerformance(scene, (event) => badEvents.push(event), [], resolver)
  const beforeInvalid = transforms.length
  invalid.execute([{ action: 'walk_focus', focus: 'moon' }])
  invalid.update(0.1)
  check('未知物件返回 failed', badEvents.some((event) => event.status === 'failed'))
  check('非法计划不会写人物坐标', transforms.length === beforeInvalid)
}

// 排练序列不能被 maxActions 截断，否则界面 STEP n / N 会和实际不符
check('排练序列不被动作上限截断', DEMO_SEQUENCE.length <= PERFORMANCE_LIMITS.maxActions)
check('排练序列包含新走位', DEMO_SEQUENCE.some((s) => s.action === 'walk_center') && DEMO_SEQUENCE.some((s) => s.action === 'walk_focus'))
check('排练序列没有旧动作', !DEMO_SEQUENCE.some((s) => ['walk_to', 'return_home', 'gaze', 'idle'].includes(s.action)))

// 避障：把障碍放在中心 → 物件站位点的连线上，路径必须绕开且仍精确到站
{
  const obstacle = {
    x: (CENTER.x + focusPlace.approach.x) / 2,
    z: (CENTER.z + focusPlace.approach.z) / 2,
    r: 0.8,
  }
  const seen = []
  const detourScene = { ...scene, setAvatarTransform: (position, yaw) => seen.push(position) }
  const detour = createStudioPerformance(detourScene, () => {}, [obstacle], resolver)
  detour.execute([{ action: 'walk_focus', focus: 'screen.center' }])
  check('穿障路径插入绕行点', detour.getState().pathLength > 2, String(detour.getState().pathLength))
  let nearest = Infinity
  for (let i = 0; i < 400; i += 1) {
    detour.update(0.05)
    const pos = detour.getState().position
    nearest = Math.min(nearest, Math.hypot(pos.x - obstacle.x, pos.z - obstacle.z))
  }
  check('行走全程不进入障碍', nearest >= obstacle.r - 1e-6, nearest.toFixed(3))
  const end = detour.getState()
  check('绕行后仍精确到站', Math.hypot(end.position.x - focusPlace.approach.x, end.position.z - focusPlace.approach.z) < 0.001)
}

// 默认障碍表：展台桌子已移除，地面无障碍，点到物件走直线即可
{
  const plain = createStudioPerformance({ ...scene, setAvatarTransform: () => {} }, () => {}, [], resolver)
  plain.execute([{ action: 'walk_focus', focus: 'screen.center' }])
  check('默认无障碍走直线不误伤', plain.getState().pathLength === 2, String(plain.getState().pathLength))
  check('展台移除后障碍表已清空', Array.isArray(OBSTACLES) && OBSTACLES.length === 0)
}

// 语义动作：下发后进入语义层，播完（或被停掉）交还控制权
{
  const semantics = []
  const semanticScene = { ...scene, setAvatarSemantic: (value) => { semantics.push(value); return true } }
  const run = createStudioPerformance(semanticScene, () => {})
  run.execute([{ action: 'semantic', semantic: 'bow' }, { action: 'semantic', semantic: 'stand', duration: 0.5 }])
  check('语义动作下发到场景', semantics[0] === 'bow')
  for (let i = 0; i < 80; i += 1) run.update(0.05)
  // 播完先交还（null）再下发下一个语义：bow → null → stand
  check('一次性动作播完自动交还', semantics[0] === 'bow' && semantics[1] === null && semantics[2] === 'stand', JSON.stringify(semantics))
  check('序列结束时再交还一次', semantics[semantics.length - 1] === null && run.getState().status === 'done')
  const stopped = createStudioPerformance(semanticScene, () => {})
  stopped.execute([{ action: 'semantic', semantic: 'salute' }])
  stopped.update(0.1)
  stopped.stop()
  check('停掉表演时交还语义', semantics[semantics.length - 1] === null)
  const bad = createStudioPerformance(semanticScene, (event) => events.push(event))
  bad.execute([{ action: 'semantic', semantic: 'dance' }])
  check('未知语义返回 failed', events.some((event) => event.status === 'failed'))
}

// ===== 新走位模型：沿墙弧线 + 点物件走过去 =====
{
  const center = CENTER
  const arcScene = { ...scene, setAvatarTransform: () => {} }

  // 从中心沿墙走 5 米：先上道（同方位角），再沿弧；终点是 arcPoint(上道 s + 5)
  const along = createStudioPerformance(arcScene, () => {}, [], resolver)
  along.execute([{ action: 'arc_walk', mode: 'along', delta: 5 }])
  for (let i = 0; i < 400; i += 1) along.update(0.05)
  const entryS = arcS(center)
  const expected = arcPoint(entryS + 5)
  check('沿墙走 5 米终点在走道上', Math.hypot(along.getState().position.x - expected.x, along.getState().position.z - expected.z) < 0.01)
  check('沿墙走 5 米包含上道段', along.getState().pathLength > 11, String(along.getState().pathLength))

  // 绝对弧长：从中心直接斜插到 arcPoint(5)，不绕入口
  const absolute = createStudioPerformance(arcScene, () => {}, [], resolver)
  absolute.execute([{ action: 'arc_walk', mode: 'absolute', s: 5 }])
  for (let i = 0; i < 400; i += 1) absolute.update(0.05)
  const target = arcPoint(5)
  check('绝对弧长终点', Math.hypot(absolute.getState().position.x - target.x, absolute.getState().position.z - target.z) < 0.01)
  check('绝对弧长走直线不绕入口', absolute.getState().pathLength < 12, String(absolute.getState().pathLength))

  // 点物件：走到锚点同方位角的走道点，再面向物件
  const focus = createStudioPerformance(arcScene, () => {}, [], resolver)
  focus.execute([{ action: 'walk_focus', focus: 'screen.center' }, { action: 'face', target: 'object:screen.center' }])
  check('点击后可打断走位', focus.canInterrupt() === true)
  for (let i = 0; i < 500; i += 1) focus.update(0.05)
  check('点物件走到站位点', Math.hypot(focus.getState().position.x - focusPlace.approach.x, focus.getState().position.z - focusPlace.approach.z) < 0.01)
  const wantYaw = Math.atan2(focusPlace.anchor.x - focusPlace.approach.x, focusPlace.anchor.z - focusPlace.approach.z)
  const dy = Math.atan2(Math.sin(focus.getState().yaw - wantYaw), Math.cos(focus.getState().yaw - wantYaw))
  check('点物件后面向物件', Math.abs(dy) < 0.05, String(dy))

  // 回中心
  const home = createStudioPerformance(arcScene, () => {}, [], resolver)
  home.execute([{ action: 'walk_focus', focus: 'screen.center' }, { action: 'walk_center' }])
  for (let i = 0; i < 500; i += 1) home.update(0.05)
  check('walk_center 回中心', Math.hypot(home.getState().position.x - CENTER.x, home.getState().position.z - CENTER.z) < 0.01)

  // 一次性姿态不被打断
  const pose = createStudioPerformance(arcScene, () => {}, [], resolver)
  pose.execute([{ action: 'semantic', semantic: 'bow' }])
  pose.update(0.1)
  check('鞠躬期间点击不打断', pose.canInterrupt() === false)
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
