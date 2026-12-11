// 调参表：守"每个常数都有单位与出处"这条不变量。
//
// 数字写死不可怕，写死且没人知道它为什么是这个值才可怕。
// 这个测试就是防止后来的人往表里塞一个孤零零的 0.37。

const path = require('path')
const {
  FOOT_LOCK, TURN, ACCEPTANCE, valuesOf,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'anim', 'tuning.js'))

// 表清单就在测试里，不放在生产代码里（生产只需要这几张表本身）。
const TUNING_TABLES = { footLock: FOOT_LOCK, turn: TURN, acceptance: ACCEPTANCE }
const { DEFAULT_FOOT_LOCK } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'anim', 'footlock.js'))

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name + (detail ? '  ' + detail : '')) }
}

console.log('调参表')
console.log('-'.repeat(46))
{
  const tables = Object.entries(TUNING_TABLES)
  check('至少有三张表', tables.length >= 3, String(tables.length))

  const badUnit = []
  const badSource = []
  const badValue = []
  let count = 0
  for (const [tableName, table] of tables) {
    for (const [key, entry] of Object.entries(table)) {
      count += 1
      const where = tableName + '.' + key
      if (typeof entry.unit !== 'string' || !entry.unit.trim()) badUnit.push(where)
      if (typeof entry.source !== 'string' || entry.source.trim().length < 4) badSource.push(where)
      if (!Number.isFinite(entry.value)) badValue.push(where)
    }
  }
  check('每个常数都有单位', badUnit.length === 0, badUnit.join(','))
  check('每个常数都有出处', badSource.length === 0, badSource.join(','))
  check('每个常数都是有限数', badValue.length === 0, badValue.join(','))
  check('常数总量合理（没有退化成空表）', count >= 15, String(count))

  const experience = []
  for (const [, table] of tables) {
    for (const [key, entry] of Object.entries(table)) {
      if (entry.source.includes('经验')) experience.push({ key, entry })
    }
  }
  const missingCalibration = experience.filter((row) => !row.entry.calibration)
  check('经验值必须写清标定方法', missingCalibration.length === 0,
    missingCalibration.map((row) => row.key).join(','))

  check('valuesOf 抽出纯数字', (() => {
    const values = valuesOf(FOOT_LOCK)
    return Object.values(values).every((v) => Number.isFinite(v))
      && Object.keys(values).length === Object.keys(FOOT_LOCK).length
  })())

  // 阈值里包含"0 违规"与浮点容差，所以只要求非负；真正该收紧的几项单独断言。
  check('验收阈值非负', Object.values(ACCEPTANCE).every((entry) => entry.value >= 0))
  check('姿态阈值是真的正数', ACCEPTANCE.walkSpineLeanDeg.value > 0
    && ACCEPTANCE.walkSpineRollDeg.value > 0
    && ACCEPTANCE.supportFootSlidePerSec.value > 0)
  check('single-writer 违规阈值就是 0', ACCEPTANCE.singleWriterViolations.value === 0)
}

console.log('\n消费方与表一致')
console.log('-'.repeat(46))
{
  check('足锁默认值取自调参表', DEFAULT_FOOT_LOCK.blendTime === FOOT_LOCK.blendTime.value
    && DEFAULT_FOOT_LOCK.lockDistance === FOOT_LOCK.lockDistance.value
    && DEFAULT_FOOT_LOCK.unlockDistance === FOOT_LOCK.unlockDistance.value
    && DEFAULT_FOOT_LOCK.contactSpeed === FOOT_LOCK.contactSpeed.value
    && DEFAULT_FOOT_LOCK.contactHeight === FOOT_LOCK.contactHeight.value
    && DEFAULT_FOOT_LOCK.weightRate === FOOT_LOCK.weightRate.value
    && DEFAULT_FOOT_LOCK.velocityRate === FOOT_LOCK.velocityRate.value)
  check('解锁阈值大于锁定阈值（迟滞）', DEFAULT_FOOT_LOCK.unlockDistance > DEFAULT_FOOT_LOCK.lockDistance)
  check('转身侧倾上限小于滞后上限', TURN.maxLean.value < TURN.maxLag.value)
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
