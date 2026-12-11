// 排练目录：设置菜单里那几段编排 + 全动作演练的清单。
//
// 守三件事：
//   1. 目录里写的每一个动作，执行器都认识、能跑完（防手滑改名）；
//   2. 每一项都有明确归属（要么写场景，要么进动作队列，不能两头空）；
//   3. 排练互斥的规则只有一处定义（planRehearsalStart）。

const path = require('path')
const { createStudioPerformance } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-performance.js'))
const { PERFORMANCE_LIMITS, arcPoint } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-capabilities.js'))
const {
  DRILLS,
  DRILL_GROUPS,
  SHOW_REHEARSAL,
  GAIT_REHEARSAL,
  planRehearsalStart,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-rehearsal.js'))

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name + (detail ? '  ' + detail : '')) }
}

const ACTIONS = ['walk_center', 'arc_walk', 'walk_focus', 'face', 'gesture', 'emotion', 'semantic', 'wait', 'camera']
const LEGACY = ['walk_to', 'return_home', 'gaze', 'idle']
const focusPlace = { anchor: { x: 0, y: 3.35, z: -11.65 }, approach: arcPoint(0) }
const resolver = (id) => (id === 'screen.left' || id === 'screen.center' ? focusPlace : null)

function scene() {
  return {
    setAvatarTransform: () => {},
    setAvatarWalk: () => {},
    setAvatarGesture: () => {},
    setAvatarGaze: () => {},
    setAvatarLookAt: () => {},
    setAvatarMotion: () => {},
    setAvatarSemantic: () => true,
    setShot: () => {},
  }
}

function runSequence(sequence) {
  const events = []
  const performance = createStudioPerformance(scene(), (event) => events.push(event), resolver)
  performance.execute(sequence)
  for (let i = 0; i < 800; i += 1) performance.update(0.05)
  return { state: performance.getState(), events }
}

function checkSequence(name, sequence) {
  check(name + ' · 是非空数组', Array.isArray(sequence) && sequence.length > 0)
  check(name + ' · 不超过动作上限', sequence.length <= PERFORMANCE_LIMITS.maxActions, String(sequence.length))
  check(name + ' · 没有执行器不认识的动作', sequence.every((s) => ACTIONS.includes(s.action)))
  check(name + ' · 没有已删除的旧动作', sequence.every((s) => !LEGACY.includes(s.action)))
  const { state, events } = runSequence(sequence)
  check(name + ' · 全部步骤被执行', state.index >= sequence.length - 1, String(state.index))
  check(name + ' · 跑完不报错', state.status === 'done' && !events.some((e) => e.status === 'failed'),
        events.filter((e) => e.status === 'failed').map((e) => e.message).join(','))
}

console.log('现成节目')
console.log('-'.repeat(46))
checkSequence('完整节目排练', SHOW_REHEARSAL)
checkSequence('步态专项', GAIT_REHEARSAL)
check('完整节目排练 · 有回中心和走到物件',
      SHOW_REHEARSAL.some((s) => s.action === 'walk_center') && SHOW_REHEARSAL.some((s) => s.action === 'walk_focus'))
check('步态专项 · 只练一段走位', GAIT_REHEARSAL.filter((s) => s.action === 'walk_focus').length === 1)

console.log('\n全动作演练清单')
console.log('-'.repeat(46))
const groupIds = new Set(DRILL_GROUPS.map((g) => g.id))
check('清单非空', Array.isArray(DRILLS) && DRILLS.length >= 30, String(DRILLS.length))
check('id 不重复', new Set(DRILLS.map((d) => d.id)).size === DRILLS.length)
check('分组都有名字', DRILL_GROUPS.every((g) => g.id && g.name))
check('每一项的分组都在组表里', DRILLS.every((d) => groupIds.has(d.group)),
      JSON.stringify(DRILLS.filter((d) => !groupIds.has(d.group)).map((d) => d.id)))
check('组表里没有空组', DRILL_GROUPS.every((g) => DRILLS.some((d) => d.group === g.id)),
      JSON.stringify(DRILL_GROUPS.filter((g) => !DRILLS.some((d) => d.group === g.id)).map((g) => g.id)))
check('每一项都有名称和说明', DRILLS.every((d) => d.name && d.hint))
check('停留时长合法', DRILLS.every((d) => Number.isFinite(d.seconds) && d.seconds > 0 && d.seconds <= 60),
      JSON.stringify(DRILLS.filter((d) => !(d.seconds > 0 && d.seconds <= 60)).map((d) => d.id)))
check('每项恰好一种驱动（look 或 cue）',
      DRILLS.every((d) => Boolean(d.look) !== Boolean(d.cue)),
      JSON.stringify(DRILLS.filter((d) => Boolean(d.look) === Boolean(d.cue)).map((d) => d.id)))

const badCue = DRILLS.filter((d) => d.cue && d.cue.some((s) => !ACTIONS.includes(s.action)))
check('cue 里没有不认识的动作', badCue.length === 0, JSON.stringify(badCue.map((d) => d.id)))

// 每段 cue 都要能真的跑完：演练本身就是「让人看见它能跑」。
const broken = []
for (const drill of DRILLS.filter((d) => d.cue)) {
  const { state, events } = runSequence(drill.cue)
  if (state.status !== 'done' || events.some((e) => e.status === 'failed')) broken.push(drill.id)
}
check('所有 cue 项都能跑完', broken.length === 0, JSON.stringify(broken))

// 覆盖度：八个组都要有内容，且四类动作词都在清单里出现过。
const covered = new Set(DRILLS.filter((d) => d.cue).flatMap((d) => d.cue.map((s) => s.action)))
check('走位与机位都有样本', covered.has('arc_walk') && covered.has('walk_center') && covered.has('camera'))
check('姿态与手势都有样本', covered.has('semantic') && covered.has('gesture'))

console.log('\n排练互斥')
console.log('-'.repeat(46))
{
  const idle = planRehearsalStart(null, 'drill')
  check('空场启动：不需要收尾', idle.noop === false && idle.previous === null, JSON.stringify(idle))

  const same = planRehearsalStart('drill', 'drill')
  check('同段重复启动：不重入', same.noop === true && same.previous === null, JSON.stringify(same))

  const swap = planRehearsalStart('drill', 'dance')
  check('换段启动：返回要收掉的上一段', swap.noop === false && swap.previous === 'drill', JSON.stringify(swap))

  check('两类排练都能启动', ['drill', 'dance'].every((kind) => planRehearsalStart(null, kind).noop === false))
  check('演练切舞蹈再切回演练是两次换段',
        planRehearsalStart('dance', 'drill').previous === 'dance')
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
