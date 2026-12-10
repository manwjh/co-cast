/**
 * 头部跟随（studio-head.ts）纯逻辑单测：目标角阶跃时头不能一帧甩到位，
 * 但正常的点头/摇头幅度不能被「平滑」吃掉。
 *
 * 生产模块在 frontend/src/lib/studio-head.ts，零运行时依赖，编译成 CommonJS 后直接跑。
 * 跑之前先编译（CI 里由 npm run test:client 代劳）：
 *
 *   cd frontend
 *   npx tsc -p tsconfig.client.json
 *   node ../tests/test_studio_head.cjs
 *
 * 背景：动作导演下发 motion、自主情绪被接管、阶段切换时，头部目标角是阶跃的。
 * 修复前直接吃目标角，实测单帧最大 8.6°（一帧甩完，观感就是「头猛抖一下」）；
 * 现在由一阶跟随带过去，单帧不超过 2°，0.5s 内到位。
 */
const path = require('path')

const {
  HEAD_FOLLOW_LAMBDA,
  createHeadFollow,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-head.js'))

let pass = 0
let fail = 0
function check(name, ok, extra = '') {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name + (extra ? '  ' + extra : '')) }
}
const DT = 1 / 60
const DEG = 180 / Math.PI

console.log('阶跃不甩帧')
{
  const follow = createHeadFollow()
  // 修复前最坏的一帧：curious 倾斜 + 情绪偏置同时切换，合计 0.15 rad ≈ 8.6°。
  const step = 0.15
  let last = follow.get()
  let maxFrame = 0
  for (let i = 0; i < 60; i += 1) {
    const next = follow.update(DT, { nod: 0, turn: 0, tilt: step })
    maxFrame = Math.max(maxFrame, Math.abs(next.tilt - last.tilt))
    last = next
  }
  check('单帧跳变 < 2°（不再一帧甩 8.6°）', maxFrame * DEG < 2, (maxFrame * DEG).toFixed(2) + '°')
  check('方向正确、没有过冲', last.tilt > 0 && last.tilt <= step + 1e-9)
  check('0.5s 内基本到位（>95%）', last.tilt > step * 0.95, (last.tilt / step * 100).toFixed(1) + '%')
}

console.log('帧率无关')
{
  function run(fps, seconds = 1) {
    const follow = createHeadFollow()
    const dt = 1 / fps
    for (let i = 0; i < Math.round(seconds * fps); i += 1) {
      follow.update(dt, { nod: 0.1, turn: -0.2, tilt: 0.05 })
    }
    return follow.get()
  }
  const a = run(60)
  const b = run(30)
  const c = run(120)
  check('60/30/120fps 一秒后一致', Math.abs(a.nod - b.nod) < 1e-3 && Math.abs(a.tilt - c.tilt) < 1e-3)
  check('一秒后已收敛到 99.9%', Math.abs(a.tilt - 0.05) < 0.05 * 0.001 + 1e-4)
}

console.log('正常的点头幅度不被吃掉')
{
  const follow = createHeadFollow()
  const freq = 0.7 // Hz：比说话点头（sin(elapsed×0.82) 约 0.13Hz）快，用来卡衰减上限
  const amp = 0.05
  let lo = Infinity
  let hi = -Infinity
  for (let i = 0; i < 60 * 4; i += 1) {
    const t = i * DT
    const out = follow.update(DT, { nod: Math.sin(2 * Math.PI * freq * t) * amp, turn: 0, tilt: 0 })
    if (t > 2) {
      lo = Math.min(lo, out.nod)
      hi = Math.max(hi, out.nod)
    }
  }
  const gain = (hi - lo) / (2 * amp)
  check('0.7Hz 点头增益 > 0.95', gain > 0.95, gain.toFixed(3))
}

console.log('卡帧 / 非法参数')
{
  const follow = createHeadFollow(30)
  const out = follow.update(0.05, { nod: 0.3, turn: 0, tilt: 0 })
  check('一帧 50ms 不过冲', out.nod > 0 && out.nod <= 0.3)
  const bad = createHeadFollow(0)
  const safe = bad.update(DT, { nod: 1, turn: 1, tilt: 1 })
  check('lambda 非法时退回默认、不出 NaN', Number.isFinite(safe.nod) && safe.nod > 0 && safe.nod < 1)
  follow.reset()
  check('reset 归零', follow.get().nod === 0 && follow.get().turn === 0 && follow.get().tilt === 0)
  check('默认 lambda 是 14', HEAD_FOLLOW_LAMBDA === 14)
}

console.log('-'.repeat(54))
console.log('%d/%d 通过', pass, pass + fail)
process.exit(fail === 0 ? 0 : 1)
