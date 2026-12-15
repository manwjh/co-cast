// 统一运动系统语义层的纯逻辑测试：语义表合法性、一次性动作的包络、打断、链式延迟、帧率无关。
// 这些断言是「语义映射读起来对不对」的数值化：一次性动作必须回到上一个语义，打断不能跳变，
// 末端骨骼必须比躯干晚半拍。
const path = require('path')
const {
  SEMANTICS,
  SEMANTIC_NAMES,
  INTERRUPT_EXIT,
  CHAIN_DELAY,
  chainDelay,
  poseChainDelay,
  isMotionSemantic,
  createSemanticRunner,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-semantics.js'))

let pass = 0
let fail = 0
function check(name, ok, extra) {
  if (ok) { pass++; console.log('  ✓ ' + name + (extra ? '  ' + extra : '')) }
  else { fail++; console.log('  ✗ ' + name + (extra ? '  ' + extra : '')) }
}

const ONE_SHOTS = SEMANTIC_NAMES.filter((n) => SEMANTICS[n].oneShot)
const totalOf = (name) => SEMANTICS[name].enter + SEMANTICS[name].hold + SEMANTICS[name].exit + poseChainDelay(SEMANTICS[name].pose)

console.log('语义表')
check('五个语义都在', ['stand', 'walk', 'turn', 'bow', 'salute'].every((n) => SEMANTIC_NAMES.includes(n)))
check('字段齐全', SEMANTIC_NAMES.every((n) => {
  const s = SEMANTICS[n]
  return typeof s.label === 'string' && (s.base === 'auto' || typeof s.base === 'string')
    && s.walk >= 0 && s.walk <= 1 && typeof s.oneShot === 'boolean' && typeof s.heading === 'boolean'
}))
check('一次性动作有进入 / 保持 / 退出时长', ONE_SHOTS.length >= 2 && ONE_SHOTS.every((n) => SEMANTICS[n].enter > 0 && SEMANTICS[n].hold > 0 && SEMANTICS[n].exit > 0))
check('一次性动作带叠加姿态且只能站着做', ONE_SHOTS.every((n) => SEMANTICS[n].pose && SEMANTICS[n].standOnly))
check('叠加姿态的骨骼名与偏移合法', ONE_SHOTS.every((n) => Object.entries(SEMANTICS[n].pose.bones).every(
  ([bone, e]) => bone.length > 0 && e.length === 3 && e.every(Number.isFinite),
) && SEMANTICS[n].pose.hipsBack >= 0))
check('转身由外部驱动朝向、不带叠加姿态', SEMANTICS.turn.heading === true && SEMANTICS.turn.pose === null)
check('站 / 走不带叠加姿态', SEMANTICS.stand.pose === null && SEMANTICS.walk.pose === null)
check('isMotionSemantic 认得对', isMotionSemantic('bow') && !isMotionSemantic('dance') && !isMotionSemantic(null) && !isMotionSemantic(3))

console.log('链式延迟表')
{
  check('躯干与髋骨不延迟', chainDelay('Hips') === 0 && chainDelay('Spine') === 0)
  check('越靠末端越晚', chainDelay('Spine1') < chainDelay('Spine2') && chainDelay('Spine2') < chainDelay('Neck') && chainDelay('Neck') < chainDelay('Head'))
  check('手臂比躯干晚、手比前臂晚', chainDelay('LeftArm') > chainDelay('Spine') && chainDelay('LeftForeArm') > chainDelay('LeftArm') && chainDelay('LeftHand') > chainDelay('LeftForeArm'))
  check('左右对称', chainDelay('LeftArm') === chainDelay('RightArm') && chainDelay('LeftHand') === chainDelay('RightHand'))
  check('没声明的骨骼按 0 算', chainDelay('LeftUpLeg') === 0 && chainDelay('不存在的骨骼') === 0)
  check('姿态的最长延迟 = 它的骨骼里最大的那个', poseChainDelay(SEMANTICS.bow.pose) === Math.max(...Object.keys(SEMANTICS.bow.pose.bones).map(chainDelay)))
  check('没有姿态就没有延迟', poseChainDelay(null) === 0)
  check('延迟都小于保持时长（打断时末端骨骼不会卡在进入段）', Object.values(CHAIN_DELAY).every((d) => d < SEMANTICS.bow.hold))
}

console.log('基础语义')
{
  const r = createSemanticRunner()
  const s0 = r.getState()
  check('初始是站立', s0.name === 'stand' && s0.walk === 0 && s0.weight === 0 && s0.pose === null && s0.active === false)
  check('请求走路', r.set('walk') === true && r.update(1 / 60).walk === 1)
  check('请求站立', r.set('stand') === true && r.update(1 / 60).walk === 0)
  const turn = (r.set('turn'), r.update(1 / 60))
  check('请求转身', turn.name === 'turn' && turn.heading === true && turn.walk === 0 && turn.active === false)
  check('不认识的语义返回 false 且不改状态', r.set('dance') === false && r.getState().name === 'turn')
}

console.log('一次性动作（弯腰）')
{
  const r = createSemanticRunner()
  r.set('bow')
  const spec = SEMANTICS.bow
  const frames = []
  const times = []
  let t = 0
  for (let i = 0; i < 4000; i += 1) {
    const f = r.update(1 / 60)
    t += 1 / 60
    frames.push(f)
    times.push(t)
    if (f.done) break
  }
  const last = frames[frames.length - 1]
  check('播完只在一帧报 done', frames.filter((f) => f.done).length === 1 && last.done === true)
  check('播完回到上一个语义', last.name === 'stand' && last.active === false && last.pose === null && last.weight === 0)
  check('总时长 = 进入 + 保持 + 退出 + 链式延迟', Math.abs(t - totalOf('bow')) < 1 / 60 + 1e-6, '实测 ' + t.toFixed(3) + ' s')
  check('权重到过 1', Math.abs(Math.max(...frames.map((f) => f.weight)) - 1) < 1e-9)
  let mono = true
  for (let i = 1; i < times.length; i += 1) {
    const a = frames[i - 1]
    const b = frames[i]
    if (times[i] <= spec.enter && b.weight < a.weight - 1e-9) mono = false
    if (times[i] > spec.enter + spec.hold && b.weight > a.weight + 1e-9) mono = false
  }
  check('进入段单调上升、退出段单调下降', mono)
  check('保持段权重恒为 1', times.every((time, i) => time < spec.enter || time > spec.enter + spec.hold || Math.abs(frames[i].weight - 1) < 1e-9))
  check('动作期间不走路、带着叠加姿态', frames.slice(0, -1).every((f) => f.walk === 0 && f.pose === SEMANTICS.bow.pose))
  check('播完可以再来一次', r.set('bow') === true && r.getState().active === true)
}

console.log('链式延迟（弯腰）')
{
  const r = createSemanticRunner()
  r.set('bow')
  const spec = SEMANTICS.bow
  const at = (time) => {
    const runner = createSemanticRunner()
    runner.set('bow')
    let f = runner.getState()
    let t = 0
    while (t + 1e-9 < time) {
      const step = Math.min(1 / 120, time - t)
      f = runner.update(step)
      t += step
    }
    return f
  }
  const entering = at(spec.enter * 0.5)
  check('进入途中：末端骨骼比躯干慢', entering.weights.Head < entering.weights.Spine && entering.weights.LeftArm < entering.weights.Spine,
    '脊柱 ' + entering.weights.Spine.toFixed(3) + ' / 头 ' + entering.weights.Head.toFixed(3) + ' / 臂 ' + entering.weights.LeftArm.toFixed(3))
  const holding = at(spec.enter + spec.hold * 0.6)
  check('保持段：所有骨骼都到 1', Object.values(holding.weights).every((w) => Math.abs(w - 1) < 1e-9) && Math.abs(holding.weight - 1) < 1e-9)
  const leaving = at(spec.enter + spec.hold + spec.exit * 0.5)
  check('退出途中：末端骨骼还比躯干高', leaving.weights.Head > leaving.weights.Spine && leaving.weights.LeftArm > leaving.weights.Spine,
    '脊柱 ' + leaving.weights.Spine.toFixed(3) + ' / 头 ' + leaving.weights.Head.toFixed(3) + ' / 臂 ' + leaving.weights.LeftArm.toFixed(3))
  const ended = at(totalOf('bow') + 0.05)
  check('播完后所有骨骼权重归零', ended.active === false && ended.weight === 0 && Object.keys(ended.weights).length === 0)
  let jump = 0
  {
    const runner = createSemanticRunner()
    runner.set('bow')
    let prev = runner.getState()
    for (let i = 0; i < 600; i += 1) {
      const f = runner.update(1 / 60)
      for (const bone of Object.keys(f.weights)) {
        const before = prev.weights[bone] ?? 0
        jump = Math.max(jump, Math.abs(f.weights[bone] - before))
      }
      prev = f
      if (f.done) break
    }
  }
  check('逐帧权重变化有界（不会一帧跳到位）', jump < 0.08, '单帧最大变化 ' + jump.toFixed(4))
}

console.log('走路时请求一次性动作')
{
  const r = createSemanticRunner()
  r.set('walk')
  r.update(1 / 60)
  r.set('salute')
  const first = r.update(1 / 60)
  check('先回到站立再开始', first.name === 'salute' && first.walk === 0 && first.active === true)
  let f = first
  for (let i = 0; i < 4000 && !f.done; i += 1) f = r.update(1 / 60)
  check('播完回到站立而不是走路', f.name === 'stand' && f.walk === 0)
}

console.log('打断')
{
  const r = createSemanticRunner()
  r.set('bow')
  for (let i = 0; i < 30; i += 1) r.update(1 / 60)
  const before = r.getState()
  r.set('walk')
  const frames = []
  let t = 0
  for (let i = 0; i < 2000; i += 1) {
    const f = r.update(1 / 60)
    t += 1 / 60
    frames.push(f)
    if (f.done) break
  }
  const last = frames[frames.length - 1]
  check('打断后先退出再切到新语义', last.name === 'walk' && last.walk === 1 && last.active === false)
  check('退出段被缩短', t <= INTERRUPT_EXIT + poseChainDelay(SEMANTICS.bow.pose) + 2 / 60, '实测 ' + t.toFixed(3) + ' s')
  let jump = 0
  let headJump = 0
  for (let i = 1; i < frames.length; i += 1) {
    jump = Math.max(jump, frames[i - 1].weight - frames[i].weight)
    const a = frames[i - 1].weights.Head ?? 0
    const b = frames[i].weights.Head ?? 0
    headJump = Math.max(headJump, Math.abs(a - b))
  }
  check('退出过程基准权重不跳变', before.weight > 0.5 && jump < 0.12, '单帧最大下降 ' + jump.toFixed(4))
  check('打断那一帧末端骨骼不掉权重', headJump < 0.12, '头单帧最大变化 ' + headJump.toFixed(4))
}

console.log('帧率无关')
{
  const total = totalOf('salute')
  const measured = [1 / 30, 1 / 60, 1 / 144].map((dt) => {
    const r = createSemanticRunner()
    r.set('salute')
    let t = 0
    for (let i = 0; i < 100000; i += 1) {
      const f = r.update(dt)
      t += dt
      if (f.done) break
    }
    return t
  })
  check('不同帧率下总时长一致', measured.every((d) => Math.abs(d - total) <= 1 / 30 + 1e-6))
}

// avatar 的 setSemantic(null) 通过 set('stand') 复用打断分支交还控制权：
// 在播的一次性动作必须只走短退出段，然后回到站立、权重归零。
console.log('交还控制权（setSemantic(null) 路径）')
{
  const r = createSemanticRunner()
  r.set('salute')
  for (let i = 0; i < 30; i += 1) r.update(1 / 60)
  const before = r.getState()
  r.set('stand')
  const frames = []
  let t = 0
  let last = r.getState()
  for (let i = 0; i < 400; i += 1) {
    last = r.update(1 / 60)
    t += 1 / 60
    frames.push(last)
    if (last.done) break
  }
  check('交还前一次性动作正在播', before.active === true && before.name === 'salute')
  check('交还后先走退出段而不是停在原包络', frames[0].active === true && frames[0].name === 'salute')
  check('退出段被缩短', t <= INTERRUPT_EXIT + poseChainDelay(SEMANTICS.salute.pose) + 2 / 60, '实测 ' + t.toFixed(3) + ' s')
  check('退出后权重归零并停在站立', last.name === 'stand' && last.active === false && last.weight === 0 && Object.keys(last.weights).length === 0)
}

console.log('--------------------------------------------')
console.log('通过 ' + pass + ' 项，失败 ' + fail + ' 项')
process.exit(fail ? 1 : 0)
