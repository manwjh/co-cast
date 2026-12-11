const path = require('path')
const JS = path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-motion.js')
const { createMotionGate } = require(JS)

let pass = 0
let fail = 0
function check(name, ok) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name) }
}
const now = 1000000
const event = (session, turn, issued = now - 1) => ({
  session_id: session,
  turn_id: turn,
  issued_at: issued,
  mood: 'warm',
  head: 'nod',
  arms: 0.4,
  smile: 0.3,
  brows: 0.1,
})
const accept = (gate, session, turn, issued) => gate.accept(event(session, turn, issued), now)

const gate = createMotionGate()
gate.setSession('s1')
check('场次已设置但回合未开始时不接收', !accept(gate, 's1', 1, now))
gate.start(1)
check('当前回合动作可接收', accept(gate, 's1', 1, now))
check('同回合重复动作被拒绝', !accept(gate, 's1', 1, now))
gate.start(2)
check('上一回合动作被拒绝', !accept(gate, 's1', 1, now))
check('新回合动作可接收', accept(gate, 's1', 2, now))
gate.setSession('s2')
check('跨场次动作被拒绝', !accept(gate, 's1', 3, now))
gate.start(3)
check('新场次动作可接收', accept(gate, 's2', 3, now))
gate.start(4)
check('超过 120 秒的动作被拒绝', !accept(gate, 's2', 4, now - 121))
check('明显未来时间的动作被拒绝', !accept(gate, 's2', 4, now + 6))

// 外部（MCP）指令：只查时间戳，不占用当前回合
const external = (issued, source = 'mcp') => ({ ...event('s1', 99, issued), source })
check('外部指令不要求对上回合', gate.acceptExternal(external(now - 1), now))
check('非外部指令走不了外部通道', !gate.acceptExternal(external(now - 1, 'dsh'), now))
check('没有 source 的指令走不了外部通道', !gate.acceptExternal(event('s1', 99, now - 1), now))
check('过期外部指令被拒绝', !gate.acceptExternal(external(now - 121), now))
check('明显未来时间的外部指令被拒绝', !gate.acceptExternal(external(now + 6), now))

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
