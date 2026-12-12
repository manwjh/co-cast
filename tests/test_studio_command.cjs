// 命令边界（studio-command.ts）单测：策略只有一份，来源不改变规则。
//
// 这条测试存在的理由很具体：曾经 MCP 拿到 ok:true、而前端因为"排练中"悄悄丢掉了
// 指令。所以这里逐条盯住"谁能动、谁不能动、拒绝理由能不能对上"。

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
  const live = ctx({ phase: 'live' })
  check('开播且空闲：SSE 放行', decide('sse', live).ok)
  check('开播且空闲：MCP 放行', decide('mcp', live).ok)
  check('开播且空闲：CLI 放行', decide('cli', live).ok)
  check('排练面板自己放行', decide('rehearsal', live).ok)
  check('调试通道永远放行', decide('debug', ctx({ phase: 'prep', rehearsal: true })).ok)
}

console.log('\n命令边界：谁被挡下')
console.log('-'.repeat(46))
{
  const rehearsing = ctx({ phase: 'live', rehearsal: true })
  const d = decide('mcp', rehearsing)
  check('排练中 MCP 被挡下', d.ok === false)
  check('排练中被挡下时理由是 rehearsal', d.reason === 'rehearsal', String(d.reason))
  check('排练中 SSE 同样被挡下', decide('sse', rehearsing).ok === false)
  check('排练中 CLI 同样被挡下', decide('cli', rehearsing).ok === false)
  check('排练中排练面板仍然放行', decide('rehearsal', rehearsing).ok)

  const prep = ctx({ phase: 'prep' })
  check('未开播 MCP 被挡下', decide('mcp', prep).ok === false)
  check('未开播时理由是 not-live', decide('mcp', prep).reason === 'not-live')
  check('未开播调试通道仍放行', decide('debug', prep).ok)

  const notReady = ctx({ phase: 'live', ready: false })
  check('未就绪时理由是 not-ready', decide('mcp', notReady).reason === 'not-ready')
  check('未就绪时调试通道也放行', decide('debug', notReady).ok)
}

console.log('\n命令边界：执行与拒绝')
console.log('-'.repeat(46))
{
  const gate = createCommandGate({ phase: 'prep' })
  let ran = 0
  const r1 = gate.run('mcp', () => { ran += 1; return 'done' })
  check('被拒绝时不执行动作', r1.ok === false && ran === 0)
  check('被拒绝时带回原因', r1.reason === 'not-live', String(r1.reason))

  gate.update({ phase: 'live' })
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
  check('not-live 有可读文案', describeReject('not-live').includes('直播'))
  check('not-ready 有可读文案', describeReject('not-ready').includes('就绪'))
  check('null 返回空串', describeReject(null) === '')
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
