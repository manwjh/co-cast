// 骨骼所有权预算：同一根骨上覆盖层权重之和不能超过 1。
//
// 这条判据把"多写入者"从口头约束变成可测指标。它也是 layers.ts 那套通用层栈
// 求值器被删掉之后唯一保留下来的一半——因为只有它在生产里真的被调用。

const path = require('path')
const { findOwnerOverflow } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'anim', 'ownership.js'))

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name + (detail ? '  ' + detail : '')) }
}

const claim = (name, bones, weight) => ({ name, bones, weight })

console.log('骨骼所有权预算')
console.log('-'.repeat(46))
{
  check('单层满权重不溢出',
    findOwnerOverflow([claim('a', ['Spine', 'Head'], 1)]).length === 0)

  // 语义动作与舞蹈权重天然互补（semantic = 1 - danceLevel），和恰为 1 是合法的。
  check('两个半权重叠在一起合法（和 = 1）',
    findOwnerOverflow([claim('semantic', ['Spine'], 0.5), claim('dance', ['Spine'], 0.5)]).length === 0)

  const over = findOwnerOverflow([claim('a', ['Spine'], 0.6), claim('b', ['Spine'], 0.6)])
  check('和超过 1 判为溢出', over.length === 1 && over[0].bone === 'Spine',
    JSON.stringify(over))

  check('不同骨骼互不影响',
    findOwnerOverflow([claim('a', ['Spine'], 1), claim('b', ['Head'], 1)]).length === 0)

  check('零权重层不计入',
    findOwnerOverflow([claim('a', ['Spine'], 1), claim('b', ['Spine'], 0)]).length === 0)

  check('非法权重不炸（NaN / 负数按 0 处理）',
    findOwnerOverflow([claim('a', ['Spine'], NaN), claim('b', ['Spine'], -1)]).length === 0)

  check('溢出结果按骨骼名排序', (() => {
    const rows = findOwnerOverflow([
      claim('a', ['Spine', 'Head'], 0.8),
      claim('b', ['Spine', 'Head'], 0.8),
    ])
    return rows.length === 2 && rows[0].bone === 'Head' && rows[1].bone === 'Spine'
  })())
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
