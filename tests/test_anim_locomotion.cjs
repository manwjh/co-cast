// locomotion 纯计算层单测：相位推进（里程驱动）与转身垫步。
//
// 守的是恒等式：走完一个步幅相位恰好走满一圈；倒退倒放；瞬移不跳相位；
// 垫步方向与转速符号一致、走路时被 standFactor 归零。

const path = require('path')
const { advancePhase, turnSteps, TELEPORT_GUARD_M } =
  require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'anim', 'locomotion.js'))

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name + (detail ? '  ' + detail : '')) }
}

console.log('里程相位')
console.log('-'.repeat(46))
{
  // 相位推进的数学用小步进验证（一帧 > 0.5 m 是瞬移，见下面的守卫用例）。
  const stride = 0.2
  check('走完一个步幅恰好一圈', Math.abs(advancePhase(0.2, 0.2, stride) - 0.2) < 1e-9)
  check('走半个步幅前进半个相位', Math.abs(advancePhase(0, 0.1, stride) - 0.5) < 1e-9)
  check('超过一圈折回', Math.abs(advancePhase(0, 0.5, stride) - 0.5) < 1e-9)
  check('倒退倒放', Math.abs(advancePhase(0.5, -0.05, stride) - 0.25) < 1e-9)
  check('负数跨零折回 [0,1)', advancePhase(0.1, -0.1, stride) > 0)
  check('步幅非法时相位不动', advancePhase(0.4, 0.1, 0) === 0.4)
  check('advance NaN 归零', advancePhase(0.7, NaN, stride) === 0)

  // 瞬移守卫：一帧位移过大不推进。
  check('一帧 0.51 m 视为瞬移，不推进', advancePhase(0.3, TELEPORT_GUARD_M + 0.01, stride) === 0.3)
  check('一帧恰好 0.5 m 仍推进', advancePhase(0.3, TELEPORT_GUARD_M, stride) !== 0.3)
}

console.log('\n转身垫步')
console.log('-'.repeat(46))
{
  const s = turnSteps(2.0, 1)
  check('向右转（正）抬右脚', s.left === 0 && s.right > 0)
  check('向左转（负）抬左脚', turnSteps(-2.0, 1).left > 0)
  check('转速 0 双脚步不抬', turnSteps(0, 1).left === 0 && turnSteps(0, 1).right === 0)
  check('转速越大幅值越大', turnSteps(2.2, 1).right >= turnSteps(0.5, 1).right)
  check('走路时垫步归零（standFactor=0）', turnSteps(2, 0).left === 0 && turnSteps(2, 0).right === 0)
  check('standFactor 按比例缩放', Math.abs(turnSteps(2, 0.5).right - turnSteps(2, 1).right * 0.5) < 1e-9)
  check('turnRate NaN 不抬脚', turnSteps(NaN, 1).left === 0 && turnSteps(NaN, 1).right === 0)
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
