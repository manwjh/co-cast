// 一次性迁移：重构前存在浏览器里的演播室设置 → 预设库补丁。
const path = require('path')
const {
  LEGACY_KEYS,
  LEGACY_DONE_KEY,
  readLegacyState,
  legacyIsEmpty,
  legacyDone,
  markLegacyDone,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-preset-legacy.js'))

let pass = 0
let fail = 0
function check(name, ok) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name) }
}

function storage(items) {
  const map = new Map(Object.entries(items || {}))
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    removeItem: (k) => { map.delete(k) },
    setItem: (k, v) => { map.set(k, v) },
    _map: map,
  }
}

const goodShot = { id: 'custom-1', name: '特写', view: { position: [0, 1, 2], target: [0, 1, 0], fov: 40 } }

console.log('读旧值')
check('没有存储就是空的', legacyIsEmpty(readLegacyState(null)) && legacyIsEmpty(readLegacyState(storage({}))))
const full = readLegacyState(storage({
  [LEGACY_KEYS.shots]: JSON.stringify([goodShot, { id: 'bad', name: 'x', view: { position: [0], target: [0, 0, 0], fov: 40 } }]),
  [LEGACY_KEYS.wall]: JSON.stringify({ id: 'dusk', yaw: 1.25 }),
  [LEGACY_KEYS.holo]: 'world:neon-rain',
  [LEGACY_KEYS.art]: JSON.stringify({ 'art.portrait': 'data:image/png;base64,AAA', 'art.ink': '/media/b.png', 'bad id': '/media/c.png' }),
}))
check('好机位留下、坏机位丢掉', full.shots.length === 1 && full.shots[0].id === 'custom-1')
check('墙面旋转归一到一圈内', full.wall && full.wall.id === 'dusk' && full.wall.yaw === 0.25)
check('内层世界（世界库 id）读出来', full.holo === 'world:neon-rain')
check('旧内置 id 不再当世界读', readLegacyState(storage({ [LEGACY_KEYS.holo]: 'city' })).holo === null)
check('画框：DataURL 与站内地址都留、坏 id 丢', Object.keys(full.art).join(',') === 'art.portrait,art.ink')
check('不是空的', !legacyIsEmpty(full))

console.log('坏数据')
check('坏 JSON 不炸', legacyIsEmpty(readLegacyState(storage({
  [LEGACY_KEYS.shots]: '{oops',
  [LEGACY_KEYS.wall]: '[]',
  [LEGACY_KEYS.art]: '3',
}))))
check('自定义墙面图（地址不可恢复）丢掉', readLegacyState(storage({ [LEGACY_KEYS.wall]: JSON.stringify({ id: 'custom', yaw: 0 }) })).wall === null)
check('内层世界不合法丢掉', readLegacyState(storage({ [LEGACY_KEYS.holo]: 'GLB!' })).holo === null)
check('机位超过上限截断', readLegacyState(storage({
  [LEGACY_KEYS.shots]: JSON.stringify(Array.from({ length: 40 }, (_, i) => ({ ...goodShot, id: 'c' + i }))),
})).shots.length === 32)
check('画框超过上限截断', Object.keys(readLegacyState(storage({
  [LEGACY_KEYS.art]: JSON.stringify(Object.fromEntries(Array.from({ length: 20 }, (_, i) => ['a' + i, '/media/a.png']))),
})).art).length === 16)
check('超大 DataURL 丢掉', Object.keys(readLegacyState(storage({
  [LEGACY_KEYS.art]: JSON.stringify({ a: 'data:image/png;base64,' + 'A'.repeat(7 * 1024 * 1024) }),
})).art).length === 0)

console.log('收尾')
const s = storage({
  [LEGACY_KEYS.shots]: '[]',
  [LEGACY_KEYS.wall]: '{}',
  [LEGACY_KEYS.holo]: 'world:neon-rain',
  [LEGACY_KEYS.art]: '{}',
})
check('一开始没迁移过', !legacyDone(s))
markLegacyDone(s)
check('迁移后打上标记', legacyDone(s) && s.getItem(LEGACY_DONE_KEY) === '1')
check('旧键都删了', [LEGACY_KEYS.shots, LEGACY_KEYS.wall, LEGACY_KEYS.holo, LEGACY_KEYS.art].every((k) => s.getItem(k) === null))
const throwing = {
  getItem: () => null,
  removeItem: () => { throw new Error('隐私模式') },
  setItem: () => { throw new Error('隐私模式') },
}
let threw = false
try { markLegacyDone(throwing) } catch { threw = true }
check('存储抛错不往外冒', !threw)
check('没有存储时标记为未迁移', !legacyDone(null))

console.log('')
console.log(pass + ' / ' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
