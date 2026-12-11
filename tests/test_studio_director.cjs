/**
 * 3D 演播室「手动机位导演」纯逻辑单测。
 *
 * 自动导播已删除，只剩手动切换 + 动作序列持锁：
 *   1 初始 wide；manual 立即回调并改 focus
 *   2 hold 只记账、不回调；release 解除持锁
 *   3 持锁期间 manual 仍可打断
 */
const path = require('path')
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

const calls = []
const d = createStudioDirector((shot) => calls.push(shot))
check('初始 wide、不持锁', d.focus === 'wide' && d.held === false)

d.manual('ai')
check('manual 立即生效并回调', d.focus === 'ai' && calls.length === 1 && calls[0] === 'ai')

d.hold('orbit')
check('hold 只记账不回调', d.focus === 'orbit' && d.held === true && calls.length === 1)

d.release()
check('release 解除持锁', d.held === false && d.focus === 'orbit')

d.manual('wide')
check('持锁/释放后仍可手动切', d.focus === 'wide' && calls.length === 2 && calls[1] === 'wide')

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
