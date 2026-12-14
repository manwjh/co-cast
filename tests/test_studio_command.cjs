// 命令边界（studio-command.ts）单测：策略只有一份，来源不改变规则。
//
// 这条测试存在的理由很具体：MCP 不能拿到 ok:true、而前端因为"排练中"悄悄丢掉
// 指令。所以这里逐条盯住"谁能动、谁不能动、拒绝理由能不能对上"。
// 动作与直播阶段无关：prep / live / pause / end 都必须放行。

const path = require('path')
const {
  decide, createCommandGate, createGateContext, describeReject,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-command.js'))

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name + (detail ? '  ' + detail : '')) }
}

const ctx = (o) => createGateContext(o)

console.log('命令边界：策略')
console.log('-'.repeat(46))
{
  const idle = ctx()
  check('空闲：SSE 放行', decide('sse', idle).ok)
  check('空闲：MCP 放行', decide('mcp', idle).ok)
  check('空闲：CLI 放行', decide('cli', idle).ok)
  check('排练面板自己放行', decide('rehearsal', idle).ok)
  check('调试通道永远放行', decide('debug', ctx({ rehearsal: true, ready: false })).ok)
  check('阶段不参与判定（prep/live/pause/end 全放行）',
    ['prep', 'live', 'pause', 'end'].every((phase) =>
      decide('mcp', { phase, rehearsal: false, ready: true }).ok))
}

console.log('\n命令边界：谁被挡下')
console.log('-'.repeat(46))
{
  const rehearsing = ctx({ rehearsal: true })
  const d = decide('mcp', rehearsing)
  check('排练中 MCP 被挡下', d.ok === false)
  check('排练中被挡下时理由是 rehearsal', d.reason === 'rehearsal', String(d.reason))
  check('排练中 SSE 同样被挡下', decide('sse', rehearsing).ok === false)
  check('排练中 CLI 同样被挡下', decide('cli', rehearsing).ok === false)
  check('排练中排练面板仍然放行', decide('rehearsal', rehearsing).ok)

  const notReady = ctx({ ready: false })
  check('未就绪时理由是 not-ready', decide('mcp', notReady).reason === 'not-ready')
  check('未就绪时调试通道也放行', decide('debug', notReady).ok)
}

console.log('\n命令边界：执行与拒绝')
console.log('-'.repeat(46))
{
  const gate = createCommandGate({ rehearsal: true })
  let ran = 0
  const r1 = gate.run('mcp', () => { ran += 1; return 'done' })
  check('被拒绝时不执行动作', r1.ok === false && ran === 0)
  check('被拒绝时带回原因', r1.reason === 'rehearsal', String(r1.reason))

  gate.update({ rehearsal: false })
  const r2 = gate.run('mcp', () => { ran += 1; return 'done' })
  check('放行时执行并回传结果', r2.ok === true && r2.value === 'done' && ran === 1)

  gate.update({ rehearsal: true })
  const r3 = gate.run('sse', () => { ran += 1 })
  check('进入排练后立刻生效（上下文可变）', r3.ok === false && ran === 1)
  check('上下文读取一致', gate.context.rehearsal === true)
}

console.log('\n命令边界：拒绝理由的文案')
console.log('-'.repeat(46))
{
  check('rehearsal 有可读文案', describeReject('rehearsal').includes('排练'))
  check('not-ready 有可读文案', describeReject('not-ready').includes('就绪'))
  check('null 返回空串', describeReject(null) === '')
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
