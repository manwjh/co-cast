/**
 * 暖场舞蹈（studio-dance.ts）纯逻辑单测：动作数学、两段编排、按拍推进。
 *
 * 生产模块在 frontend/src/lib/studio-dance.ts，只有 import type（编译后零运行时依赖），
 * 所以这里先把 TS 编译成 CommonJS，再用真实代码跑断言。
 *
 * 跑之前先编译（CI 里由 npm run test:client 代劳）：
 *
 *   cd frontend
 *   npx tsc -p tsconfig.client.json
 *   node ../tests/test_studio_dance.cjs
 *
 * 守五组不变量：
 *   1 两段编排各约 30 秒，动作都在词汇表内、都有中文名
 *   2 动作数学：拍点下沉最深、强度 0 归零、所有拍上都是有限数
 *   3 拍点归属：danceStepAt 的边界
 *   4 播放器：跨步切机位、事件顺序、播完自动结束、stop 后不推进
 *   5 机位只在人看得见的 wide / ai 之间切（跳舞时不走位）
 */
const path = require('path')

const JS = path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-dance.js')
const {
  DANCE_MOVES,
  DANCE_MOVE_LABELS,
  DANCE_POSE_KEYS,
  DANCE_ROUTINES,
  createDancePlayer,
  dancePose,
  danceStepAt,
  routineBeats,
  zeroDancePose,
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

console.log('暖场舞蹈（TS 编译后）')

// ---- 1 编排 ----
{
  check('两段编排', DANCE_ROUTINES.length === 2, String(DANCE_ROUTINES.length))
  for (const routine of DANCE_ROUTINES) {
    const beats = routineBeats(routine)
    const seconds = (beats * 60) / routine.bpm
    check(routine.id + ' 约 30 秒', Math.abs(seconds - 30) < 0.5, seconds.toFixed(2) + ' s / ' + beats + ' 拍')
    check(routine.id + ' 动作都在词汇表内', routine.steps.every((step) => DANCE_MOVES.includes(step.move)))
    check(routine.id + ' 每个动作都有中文名',
      routine.steps.every((step) => typeof DANCE_MOVE_LABELS[step.move] === 'string' && DANCE_MOVE_LABELS[step.move]))
    const cameras = routine.steps.map((step) => step.camera).filter(Boolean)
    check(routine.id + ' 机位只在 wide / ai',
      cameras.length > 0 && cameras.every((shot) => shot === 'wide' || shot === 'ai'), cameras.join(','))
    check(routine.id + ' 第一步就定机位', !!routine.steps[0].camera)
  }
  const fast = DANCE_ROUTINES[0]
  const slow = DANCE_ROUTINES[1]
  check('一快一慢', fast.bpm > slow.bpm, fast.bpm + ' / ' + slow.bpm)
}

// ---- 2 动作数学 ----
{
  const onBeat = dancePose('bounce', 4, 1)
  const offBeat = dancePose('bounce', 4.5, 1)
  check('律动：拍点下沉最深', onBeat.hipsY < 0 && onBeat.hipsY < offBeat.hipsY,
    onBeat.hipsY.toFixed(4) + ' / ' + offBeat.hipsY.toFixed(4))
  check('律动：半拍站直', Math.abs(offBeat.hipsY) < 1e-9)

  const zero = zeroDancePose()
  check('强度 0 = 零姿态', DANCE_POSE_KEYS.every((key) => dancePose('bounce', 4, 0)[key] === 0 && zero[key] === 0))

  let finite = true
  for (const move of DANCE_MOVES) {
    for (let beat = 0; beat < 16; beat += 0.25) {
      const pose = dancePose(move, beat, 1)
      if (!DANCE_POSE_KEYS.every((key) => Number.isFinite(pose[key]))) finite = false
    }
  }
  check('所有动作在所有拍上都是有限数', finite)

  const left = dancePose('step', 2, 1)
  const right = dancePose('step', 3, 1)
  check('踏步：偶数拍抬左脚、奇数拍抬右脚',
    left.leftUpLegX > 0.3 && right.rightUpLegX > 0.3 && left.rightUpLegX === 0 && right.leftUpLegX === 0)
}

// ---- 3 拍点归属 ----
{
  const routine = DANCE_ROUTINES[0]
  check('第 0 拍落在第 1 步', danceStepAt(routine, 0).index === 0)
  check('第 8 拍落到第 2 步', danceStepAt(routine, 8).index === 1)
  check('负拍归第 1 步', danceStepAt(routine, -1).index === 0)
  check('超出总拍数归最后一步', danceStepAt(routine, 9999).index === routine.steps.length - 1)
}

// ---- 4 播放器 ----
{
  const routine = DANCE_ROUTINES[0]
  const total = routineBeats(routine)
  const shots = []
  const events = []
  const player = createDancePlayer(routine, {
    setShot: (shot) => shots.push(shot),
    onEvent: (event) => events.push(event.status),
  })
  player.start()
  let last = null
  for (let beat = 0; beat < total - 0.01; beat += 0.25) last = player.update(beat)
  check('推进中一直有动作', !!last && typeof last.move === 'string' && last.beat >= 0)
  check('跨步切了机位', shots.length >= 2, shots.join(','))
  const done = player.update(total)
  check('播完返回 null 并报 done', done === null && events[events.length - 1] === 'done' && !player.active, events.join(','))
  check('事件顺序 started → step… → done', events[0] === 'started' && events.includes('step'))

  const stopped = []
  const second = createDancePlayer(routine, { onEvent: (event) => stopped.push(event.status) })
  second.start()
  second.update(1)
  second.stop()
  check('stop 后不再推进', second.update(2) === null && !second.active && stopped[stopped.length - 1] === 'stopped')
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
