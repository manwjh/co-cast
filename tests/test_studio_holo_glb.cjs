// 内层全息世界的 GLB：清单自洽 + 摆放适配（含侧边空地）+ 动画片段选择。
// 断言都对着参数算，不写死模型尺寸；换清单或改适配口径就该在这里重新对一遍。
const path = require('path')
const {
  HOLO_GLB_ENTRIES,
  holoGlbEntry,
  holoGlbEntries,
  remoteGlbEntries,
  sanitizeGlbEntry,
  setRemoteGlbEntries,
  glbSpot,
  fitGlb,
  pickGlbClips,
  glbTint,
  DEFAULT_GLB_MAX_HEIGHT,
  GLB_FIT_RATIO,
  GLB_SIDE_MAX_RADIUS,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-holo-glb.js'))
const { segmentDistance } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-holo-layout.js'))

let pass = 0
let fail = 0
function check(name, ok) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name) }
}

// 演播室口径（studio-scene 挂载内层世界时给的值）。
const spec = { center: { x: 0, z: 0 }, radius: 11.4, floorY: -0.28, home: { x: 0.03, z: -3.33 } }
// 站位与镜头走廊的留空口径（studio-holo-world 里的常量，改那边这里要跟着改）。
const HOME_CLEAR = 3.0
const LANE_CLEAR = 2.0
const ZONE_FALLOFF = 2.2
const clearZones = (s) => [
  { ax: s.home.x, az: s.home.z, bx: s.home.x, bz: s.home.z, radius: HOME_CLEAR },
  { ax: s.home.x, az: s.home.z, bx: s.center.x, bz: s.center.z + s.radius, radius: LANE_CLEAR },
]
const spotOf = (place, s = spec) => glbSpot(s, clearZones(s), ZONE_FALLOFF, place)
const near = (a, b) => Math.abs(a - b) < 1e-6

const box = (min, max) => ({ min: { x: min[0], y: min[1], z: min[2] }, max: { x: max[0], y: max[1], z: max[2] } })
// 适配后的包围盒：模型先等比缩放、再平移。
function placed(b, maxHeight, place = 'center') {
  const spot = spotOf(place)
  const fit = fitGlb(b, { ...spot, floorY: spec.floorY }, maxHeight)
  const at = (v) => ({ x: v.x * fit.scale + fit.offset.x, y: v.y * fit.scale + fit.offset.y, z: v.z * fit.scale + fit.offset.z })
  return { fit, spot, lo: at(b.min), hi: at(b.max) }
}
const halfDiagonalOf = (p) => Math.hypot(p.hi.x - p.lo.x, p.hi.z - p.lo.z) / 2

console.log('清单')
// 清单可以为空（还没有模型）；条目一旦加进来，下面这些必须成立。
check('id 唯一', new Set(HOLO_GLB_ENTRIES.map((entry) => entry.id)).size === HOLO_GLB_ENTRIES.length)
check('id 都带 glb: 前缀', HOLO_GLB_ENTRIES.every((entry) => entry.id.startsWith('glb:')))
check('id 不和程序化世界撞', HOLO_GLB_ENTRIES.every((entry) => entry.id !== 'city' && entry.id !== 'desert'))
check('地址都在 /models/ 下且是 .glb', HOLO_GLB_ENTRIES.every((entry) => entry.url.startsWith('/models/') && entry.url.endsWith('.glb')))
check('名字与说明齐全', HOLO_GLB_ENTRIES.every((entry) => entry.name && entry.hint))
check('写了 maxHeight 必须是正数', HOLO_GLB_ENTRIES.every((entry) => entry.maxHeight === undefined || entry.maxHeight > 0))
check('写了 place 只能是 center / left / right', HOLO_GLB_ENTRIES.every((entry) => entry.place === undefined || ['center', 'left', 'right'].includes(entry.place)))
check('按 id 能取到清单项', HOLO_GLB_ENTRIES.every((entry) => holoGlbEntry(entry.id) === entry))
check('程序化世界与未知 id 都不是 GLB', holoGlbEntry('city') === null && holoGlbEntry('desert') === null && holoGlbEntry('nope') === null)

console.log('摆放适配')
const center = spotOf('center')
check('居中：圆心、占地收到圆圈半径的比例', near(center.x, spec.center.x) && near(center.z, spec.center.z) && near(center.radius, spec.radius * GLB_FIT_RATIO))

const cube = placed(box([-0.5, 0, -0.5], [0.5, 1, 0.5]))
check('单位立方体：高度顶到上限', near(cube.hi.y - cube.lo.y, DEFAULT_GLB_MAX_HEIGHT))
check('单位立方体：底面贴地、占地居中', near(cube.lo.y, spec.floorY) && near((cube.lo.x + cube.hi.x) / 2, spec.center.x) && near((cube.lo.z + cube.hi.z) / 2, spec.center.z))

const flat = placed(box([-5, 0, -5], [5, 0.2, 5]))
check('扁宽模型：占地刚好收到圆圈内', near(halfDiagonalOf(flat), center.radius))
check('扁宽模型：高度低于上限（按占地收）', flat.hi.y - flat.lo.y < DEFAULT_GLB_MAX_HEIGHT)

const tall = placed(box([-0.1, 0, -0.1], [0.1, 10, 0.1]))
check('高瘦模型：按高度收', near(tall.hi.y - tall.lo.y, DEFAULT_GLB_MAX_HEIGHT))
check('高瘦模型：占地远小于圆圈', halfDiagonalOf(tall) < center.radius)

const off = placed(box([100, 50, -80], [102, 52, -78]))
check('偏心模型：摆完中心落在圆心', near((off.lo.x + off.hi.x) / 2, spec.center.x) && near((off.lo.z + off.hi.z) / 2, spec.center.z))
check('偏心模型：底面落在地面', near(off.lo.y, spec.floorY))

const capped = placed(box([-0.5, 0, -0.5], [0.5, 1, 0.5]), 1.5)
check('清单指定 maxHeight 时按它收', near(capped.hi.y - capped.lo.y, 1.5))

const degenerate = placed(box([1, 2, 3], [1, 2, 3]))
check('零尺寸模型：不缩放、不出 NaN', degenerate.fit.scale === 1 && [degenerate.fit.offset.x, degenerate.fit.offset.y, degenerate.fit.offset.z].every(Number.isFinite))

function mulberry32(seed) {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}
const random = mulberry32(20261214)
const randomBox = () => {
  const min = [random() * 40 - 20, random() * 40 - 20, random() * 40 - 20]
  return box(min, [min[0] + random() * 12, min[1] + random() * 12, min[2] + random() * 12])
}
let randomOk = true
for (let i = 0; i < 400; i += 1) {
  const p = placed(randomBox())
  const ok = Number.isFinite(p.fit.scale) && p.fit.scale > 0
    && p.hi.y - p.lo.y <= DEFAULT_GLB_MAX_HEIGHT + 1e-6
    && halfDiagonalOf(p) <= center.radius + 1e-6
    && near(p.lo.y, spec.floorY)
    && near((p.lo.x + p.hi.x) / 2, spec.center.x)
    && near((p.lo.z + p.hi.z) / 2, spec.center.z)
    && near(p.fit.height, p.hi.y - p.lo.y)
  if (!ok) randomOk = false
}
check('400 个随机模型：不出圆、不超限高、贴地、居中', randomOk)

console.log('侧边空地')
const right = spotOf('right')
const left = spotOf('left')
const zones = clearZones(spec)
// 空地到淡出带的余量：不能比占地半径小，否则模型会被站位 / 走廊淡掉。
const zoneRoom = (s) => Math.min(...zones.map((z) => segmentDistance(s.x, s.z, z.ax, z.az, z.bx, z.bz) - z.radius - ZONE_FALLOFF))
// 空地到圆圈边缘渐隐带的余量。
const edgeRoom = (s) => spec.radius * GLB_FIT_RATIO - Math.hypot(s.x - spec.center.x, s.z - spec.center.z)

// 这一侧在 (x, z) 最多能放下多大的圆（和 studio-holo-glb 里的口径一致）。
const freeAt = (s, x, z) => {
  let free = s.radius * GLB_FIT_RATIO - Math.hypot(x - s.center.x, z - s.center.z)
  for (const zone of clearZones(s)) {
    free = Math.min(free, segmentDistance(x, z, zone.ax, zone.az, zone.bx, zone.bz) - zone.radius - ZONE_FALLOFF)
  }
  return free
}
// 网格里放得下 radius 的点，离圆心最近能到多近（用来核对取位是不是最靠中间的那个）。
const closestFeasible = (s, place, radius) => {
  const sign = place === 'left' ? -1 : 1
  const limit = s.radius * GLB_FIT_RATIO
  let best = Infinity
  for (let i = 0; i <= 400; i += 1) {
    for (let j = 0; j <= 400; j += 1) {
      const x = s.center.x + sign * (i / 400) * limit
      const z = s.center.z + ((j / 400) * 2 - 1) * limit
      if (freeAt(s, x, z) < radius) continue
      best = Math.min(best, Math.hypot(x - s.center.x, z - s.center.z))
    }
  }
  return best
}
const centerDistance = (s) => Math.hypot(s.x - spec.center.x, s.z - spec.center.z)

check('左右两侧都找得到空地', right.radius > 0 && left.radius > 0)
check('侧边占地不超过收小后的上限', right.radius <= GLB_SIDE_MAX_RADIUS + 1e-6 && left.radius <= GLB_SIDE_MAX_RADIUS + 1e-6)
check('演播室口径下两侧都收到上限', near(right.radius, GLB_SIDE_MAX_RADIUS) && near(left.radius, GLB_SIDE_MAX_RADIUS))
check('侧边空地比居中小', right.radius < center.radius && left.radius < center.radius)
check('取位离圆心最近：网格里没有更靠中间的位置', centerDistance(right) <= closestFeasible(spec, 'right', right.radius) + 0.05 && centerDistance(left) <= closestFeasible(spec, 'left', left.radius) + 0.05)
check('贴着淡出带取位：模型紧挨留空区', zoneRoom(right) - right.radius < 0.05 && zoneRoom(left) - left.radius < 0.05)
check('摆在这一侧：右在 +x、左在 -x', right.x > spec.center.x && left.x < spec.center.x)
check('不碰站位与走廊的淡出带', zoneRoom(right) >= right.radius - 1e-6 && zoneRoom(left) >= left.radius - 1e-6)
check('不出圆圈边缘的渐隐带', edgeRoom(right) >= right.radius - 1e-6 && edgeRoom(left) >= left.radius - 1e-6)
check('结果确定：同一个位置算两遍一样', JSON.stringify(spotOf('right')) === JSON.stringify(right) && JSON.stringify(spotOf('left')) === JSON.stringify(left))

// 站位在中线上时左右应当镜像。
const sym = { center: { x: 0, z: 0 }, radius: 11.4, floorY: -0.28, home: { x: 0, z: -3.33 } }
const symRight = spotOf('right', sym)
const symLeft = spotOf('left', sym)
check('站位居中时左右镜像', Math.abs(symRight.radius - symLeft.radius) < 1e-3 && Math.abs(symRight.x + symLeft.x) < 1e-3 && Math.abs(symRight.z - symLeft.z) < 1e-3)

// 整侧都被占掉：没有空地，radius 不大于 0（调用方据此报错，而不是把模型淡掉）。
const walled = [{ ax: -50, az: 0, bx: 50, bz: 0, radius: 60 }]
check('这一侧没有空地时 radius 不大于 0', glbSpot(sym, walled, ZONE_FALLOFF, 'right').radius <= 0 && glbSpot(sym, walled, ZONE_FALLOFF, 'left').radius <= 0)
// 走廊只占一侧时，另一侧照样有空地。
const laneOnly = [{ ax: 0, az: -3.33, bx: 0, bz: 11.4, radius: 2.0 }]
check('只堵一侧时另一侧仍有空地', glbSpot(sym, laneOnly, ZONE_FALLOFF, 'right').radius > 0 && glbSpot(sym, laneOnly, ZONE_FALLOFF, 'left').radius > 0)

const sideCube = placed(box([-0.5, 0, -0.5], [0.5, 1, 0.5]), undefined, 'right')
check('摆进侧边空地：中心落在空地中心、底面贴地', near((sideCube.lo.x + sideCube.hi.x) / 2, right.x) && near((sideCube.lo.z + sideCube.hi.z) / 2, right.z) && near(sideCube.lo.y, spec.floorY))
check('摆进侧边空地：占地不超空地', halfDiagonalOf(sideCube) <= right.radius + 1e-6)
const sideFlat = placed(box([-5, 0, -5], [5, 0.2, 5]), undefined, 'left')
check('扁宽模型摆到左侧：占地刚好收到空地大小', near(halfDiagonalOf(sideFlat), left.radius))

let sideOk = true
for (let i = 0; i < 200; i += 1) {
  const p = placed(randomBox(), undefined, i % 2 ? 'right' : 'left')
  const ok = Number.isFinite(p.fit.scale) && p.fit.scale > 0
    && p.hi.y - p.lo.y <= DEFAULT_GLB_MAX_HEIGHT + 1e-6
    && halfDiagonalOf(p) <= p.spot.radius + 1e-6
    && near(p.lo.y, spec.floorY)
    && near((p.lo.x + p.hi.x) / 2, p.spot.x)
    && near((p.lo.z + p.hi.z) / 2, p.spot.z)
    && zoneRoom(p.spot) >= p.spot.radius - 1e-6
    && edgeRoom(p.spot) >= p.spot.radius - 1e-6
  if (!ok) sideOk = false
}
check('200 个随机模型摆到两侧：不出空地、不碰淡出带、贴地', sideOk)

console.log('底色')
const fallbackTint = { x: 0.06, y: 0.44, z: 0.59 }
check('没有颜色信息回落全息底色', glbTint(null, fallbackTint) === fallbackTint && glbTint(undefined, fallbackTint) === fallbackTint)
check('白色回落全息底色', glbTint({ r: 1, g: 1, b: 1 }, fallbackTint) === fallbackTint)
check('灰色回落全息底色', glbTint({ r: 0.5, g: 0.5, b: 0.5 }, fallbackTint) === fallbackTint)
check('色差太小的不改色', glbTint({ r: 0.5, g: 0.52, b: 0.5 }, fallbackTint) === fallbackTint)
const orangeTint = glbTint({ r: 0.9, g: 0.35, b: 0.1 }, fallbackTint)
check('暖色材质得到偏暖的底色', orangeTint.x > orangeTint.z && orangeTint.x > fallbackTint.x)
check('底色落在全息底色与材质色之间', orangeTint.x > fallbackTint.x && orangeTint.x < 0.96)
const blueTint = glbTint({ r: 0.1, g: 0.3, b: 0.9 }, fallbackTint)
check('冷色材质得到偏冷的底色', blueTint.z > blueTint.x)

console.log('动画片段')
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b)
check('模型没有动画就不播', same(pickGlbClips([]), []))
check('没点名播第一段', same(pickGlbClips(['Idle', 'Walk']), ['Idle']))
check('点名命中只播点名的', same(pickGlbClips(['Idle', 'Walk', 'Run'], ['Walk']), ['Walk']))
check('点名多段按点的顺序播', same(pickGlbClips(['Idle', 'Walk', 'Run'], ['Run', 'Idle']), ['Run', 'Idle']))
check('点名全不中退回第一段', same(pickGlbClips(['Idle', 'Walk'], ['Nope']), ['Idle']))
check('点名空数组等同没点名', same(pickGlbClips(['Idle'], []), ['Idle']))

console.log('后端自动导出的清单')
// 后端（app/holo_export.py）给的条目：登记前逐条校验，坏条目宁可丢掉也不进面板。
const good = {
  id: 'glb:auto-yuanmingyuan',
  name: '圆明园 · 远瀛观',
  hint: '长春园西洋楼',
  url: '/models/holo/auto/yuanmingyuan.glb',
  place: 'right',
  edge: '#ffd9a0',
  maxHeight: 3,
  clips: ['spin'],
}
const registered = setRemoteGlbEntries([good])
check('合规条目登记得上', registered.length === 1 && registered[0].id === good.id && registered[0].url === good.url)
check('登记后按 id 能取到', holoGlbEntry('glb:auto-yuanmingyuan') === registered[0])
check('登记的字段原样带过来', registered[0].place === 'right' && registered[0].edge === '#ffd9a0' && registered[0].maxHeight === 3 && same(registered[0].clips, ['spin']))
check('仓库清单不受影响', HOLO_GLB_ENTRIES.every((entry) => holoGlbEntry(entry.id) === entry))
check('全部清单 = 仓库清单在前、自动导出在后', same(holoGlbEntries().map((e) => e.id), [...HOLO_GLB_ENTRIES.map((e) => e.id), 'glb:auto-yuanmingyuan']))

const bad = [
  ['不是对象', null],
  ['id 没有 glb: 前缀', { ...good, id: 'auto-x' }],
  ['id 占用调试钩子的 glb:custom', { ...good, id: 'glb:custom' }],
  ['地址不在 /models/ 下', { ...good, url: 'https://example.com/a.glb' }],
  ['地址不是 .glb', { ...good, url: '/models/holo/a.gltf' }],
  ['地址带路径穿越', { ...good, url: '/models/../../etc/a.glb' }],
  ['缺名字', { ...good, name: '  ' }],
  ['缺说明', { ...good, hint: '' }],
  ['place 非法', { ...good, place: 'up' }],
  ['edge 不是 #rrggbb', { ...good, edge: 'red' }],
  ['maxHeight 不是正数', { ...good, maxHeight: 0 }],
  ['maxHeight 不是数', { ...good, maxHeight: '3' }],
  ['clips 不是字符串数组', { ...good, clips: [1] }],
]
check('坏条目全部丢掉', bad.every(([, raw]) => sanitizeGlbEntry(raw) === null))
check('不带可选字段的条目也合规', sanitizeGlbEntry({ id: 'glb:auto-a', name: 'A', hint: 'a', url: '/models/holo/auto/a.glb' })?.id === 'glb:auto-a')

// 重名：和仓库清单撞、和彼此撞，都只留一个。
const dup = setRemoteGlbEntries([
  { id: HOLO_GLB_ENTRIES[0]?.id ?? 'glb:demo-right', name: '顶掉仓库条目', hint: 'x', url: '/models/holo/auto/x.glb' },
  { id: 'glb:auto-b', name: 'B1', hint: 'b', url: '/models/holo/auto/b.glb' },
  { id: 'glb:auto-b', name: 'B2', hint: 'b', url: '/models/holo/auto/b.glb' },
  { id: 'glb:auto-c', name: 'C', hint: 'c', url: '/models/holo/auto/c.glb' },
])
check('重名条目只留一个', dup.length === 2 && dup[0].name === 'B1' && dup[1].id === 'glb:auto-c')
check('登记不顶掉仓库清单', HOLO_GLB_ENTRIES.every((entry) => holoGlbEntry(entry.id) === entry))
check('重新登记会替换上一批', setRemoteGlbEntries([{ id: 'glb:auto-d', name: 'D', hint: 'd', url: '/models/holo/auto/d.glb' }]).length === 1
  && remoteGlbEntries().length === 1 && holoGlbEntry('glb:auto-b') === null)
check('不是数组就等于清空', setRemoteGlbEntries(null).length === 0 && remoteGlbEntries().length === 0 && holoGlbEntries().length === HOLO_GLB_ENTRIES.length)

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
if (fail > 0) process.exitCode = 1
