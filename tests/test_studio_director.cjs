/**
 * 3D 演播室「语义导播」纯逻辑单测。
 *
 * 生产模块在 frontend/src/lib/studio-director.ts。它只有 import type
 * （编译后零运行时依赖），只用到 performance.now()，所以这里先把 TS 编译成
 * CommonJS，再用受控时钟跑真实代码。
 *
 * 跑之前先编译（CI 里由 `npm run test:client` 代劳）：
 *
 *   cd frontend
 *   npx tsc -p tsconfig.client.json
 *   node ../tests/test_studio_director.cjs
 *
 * 守四组导播不变量：
 *   1 初始自动导播、机位 wide；手动接管后事件不再抢机位
 *   2 语音事件不「立刻」切，排队到期才切；MIN_HOLD 冷却窗挡住连跳
 *   3 同机位请求去重；非 live 阶段自动回 wide
 *   4 非 live 阶段语音/内容事件静默；idle 按有没有内容选 content / wide
 */
const path = require('path')

// 受控时钟：request 用 performance.now()，update 收显式 now，两处共用它。
let now = 10000
global.performance = { now: () => now }
function advance(ms) {
  now += ms
}

const JS = path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-director.js')
const { createStudioDirector } = require(JS)

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) {
    pass++
    console.log('  ✓ ' + name + (detail ? '  ' + detail : ''))
  } else {
    fail++
    console.log('  ✗ ' + name + '  ' + (detail || ''))
  }
}

console.log('演播室语义导播（TS 编译后）')

// ---- 1 初始状态 + 手动接管 ----
{
  const calls = []
  const d = createStudioDirector((shot) => calls.push(shot))
  check('初始自动导播', d.auto === true)
  check('初始机位 wide', d.focus === 'wide')

  d.manual('human')
  check('手动切机位生效', d.focus === 'human' && calls.join(',') === 'human', calls.join(','))
  check('手动后关自动', d.auto === false)

  d.phase('live')
  d.human()
  d.ai()
  d.content()
  check('手动时事件不接管', d.focus === 'human' && calls.join(',') === 'human', calls.join(','))

  d.setAuto(true)
  check('setAuto 恢复自动', d.auto === true)
  check('setAuto 不擅自切机位', d.focus === 'human')
}

// ---- 2 排队 + 冷却窗（MIN_HOLD）----
{
  const calls = []
  const d = createStudioDirector((shot) => calls.push(shot))
  d.phase('live')
  d.human()
  check('human 排队不立刻切', d.focus === 'wide' && calls.length === 0, calls.join(','))
  advance(900)
  d.update(now)
  check('到期才切 human', d.focus === 'human' && calls.join(',') === 'human', calls.join(','))

  d.ai()
  check('冷却窗内排队但不切', d.focus === 'human' && calls.join(',') === 'human', calls.join(','))
  advance(6000)
  d.ai()
  advance(250)
  d.update(now)
  check('冷却过后 ai 切机位', d.focus === 'ai' && calls.join(',') === 'human,ai', calls.join(','))
}

// ---- 3 同机位去重 + 非 live 回 wide ----
{
  const calls = []
  const d = createStudioDirector((shot) => calls.push(shot))
  d.phase('live')
  d.human()
  d.human()
  check('同机位请求去重', d.focus === 'wide' && calls.length === 0, calls.join(','))

  d.phase('end')
  check('非 live 不额外切机位', calls.length === 0 && d.focus === 'wide', calls.join(','))

  d.phase('live')
  advance(10000)
  d.content()
  advance(200)
  d.update(now)
  check('content 切机位', d.focus === 'content', d.focus)

  d.phase('prep')
  check('非 live 自动回 wide', d.focus === 'wide', d.focus)
  check('回 wide 也算一次切换', calls.join(',') === 'content,wide', calls.join(','))
}

// ---- 4 非 live 静默 + idle 按内容选机位 ----
{
  const calls = []
  const d = createStudioDirector((shot) => calls.push(shot))
  d.human()
  d.ai()
  d.content()
  d.idle(true)
  check('非 live 事件静默', calls.length === 0 && d.focus === 'wide', calls.join(','))

  d.phase('live')
  now = 10000
  d.idle(false)
  check('idle 无内容不排队', d.focus === 'wide' && calls.length === 0, calls.join(','))
  d.idle(true)
  advance(1200)
  d.update(now)
  check('idle 有内容切 content', d.focus === 'content' && calls.join(',') === 'content', calls.join(','))
}

// ---- 5 冷却期保留一次性内容事件 ----
{
  const calls = []
  const d = createStudioDirector((shot) => calls.push(shot))
  d.phase('live')
  d.human()
  advance(900)
  d.update(now)
  d.content()
  advance(100)
  d.update(now)
  check('冷却期内容不抢镜', d.focus === 'human' && calls.join(',') === 'human', calls.join(','))
  advance(6000)
  d.update(now)
  check('冷却结束后内容仍被送达', d.focus === 'content' && calls.join(',') === 'human,content', calls.join(','))
}

// ---- 6 当前机位的新事件取消候选机位 ----
{
  const calls = []
  const d = createStudioDirector((shot) => calls.push(shot))
  d.phase('live')
  d.human()
  advance(900)
  d.update(now)
  advance(6000)
  d.ai()
  advance(250)
  d.update(now)
  d.human()
  d.ai()
  advance(6000)
  d.update(now)
  check('继续当前发言会取消旧候选', d.focus === 'ai' && calls.join(',') === 'human,ai', calls.join(','))
}

// ---- 7 动作导演持有机位（hold / release）----
{
  const calls = []
  const d = createStudioDirector((shot) => calls.push(shot))
  d.phase('live')
  d.hold('telemetry')
  check('hold 接管机位且不回调 onChange', d.held === true && d.focus === 'telemetry' && calls.length === 0, calls.join(','))

  advance(10000)
  d.human()
  d.ai()
  d.content()
  advance(6000)
  d.update(now)
  check('hold 期间语义导播不抢机位', d.focus === 'telemetry' && calls.length === 0, calls.join(','))

  d.phase('prep')
  check('hold 期间非 live 也不回 wide', d.focus === 'telemetry' && calls.length === 0, calls.join(','))

  d.release()
  check('release 交还机位', d.held === false)

  d.phase('live')
  advance(6000)
  d.human()
  advance(900)
  d.update(now)
  check('release 后语义导播恢复', d.focus === 'human' && calls.join(',') === 'human', calls.join(','))

  d.hold('telemetry')
  d.manual('wide')
  check('手动接管清除 hold', d.held === false && d.focus === 'wide' && calls.join(',') === 'human,wide', calls.join(','))
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
