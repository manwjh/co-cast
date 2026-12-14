// 内层全息城市的布局：确定性 + 圆内 + 禁建区 + 限高 + 互不重叠。
// 断言都对着参数算，不写死坐标；改城市参数就该在这里重新对一遍。
const path = require('path')
const { cityLayout, DEFAULT_CITY_PARAMS } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-holo-city.js'))
const { segmentDistance } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-holo-layout.js'))

let pass = 0
let fail = 0
function check(name, ok) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name) }
}

// 演播室口径：数字人站位与镜头走廊留空（studio-holo-world 的默认值）。
const HOME = { x: 0.03, z: -3.33 }
const params = {
  ...DEFAULT_CITY_PARAMS,
  radius: 11.4,
  clear: [
    { ax: HOME.x, az: HOME.z, bx: HOME.x, bz: HOME.z, radius: 3.0 },
    { ax: HOME.x, az: HOME.z, bx: 0, bz: 12, radius: 2.0 },
  ],
}
const lots = cityLayout(params)

console.log('确定性')
check('同种子得到同一座城市', JSON.stringify(cityLayout(params)) === JSON.stringify(lots))
check('换种子城市不一样', JSON.stringify(cityLayout({ ...params, seed: params.seed + 1 })) !== JSON.stringify(lots))

console.log('边界')
check('楼体数量在天际线量级（80~1500）', lots.length >= 80 && lots.length <= 1500)
check('每栋楼占地与高度为正', lots.every((lot) => lot.w > 0 && lot.d > 0 && lot.h > 0))
// 量四角而不是「中心距 + 半对角」：后者是上界，楼在圆内也可能超。
const farthestCorner = (lot) => Math.max(
  Math.hypot(lot.x - lot.w / 2, lot.z - lot.d / 2),
  Math.hypot(lot.x + lot.w / 2, lot.z - lot.d / 2),
  Math.hypot(lot.x - lot.w / 2, lot.z + lot.d / 2),
  Math.hypot(lot.x + lot.w / 2, lot.z + lot.d / 2),
)
check('整栋楼都在圆内（四角）', lots.every((lot) => farthestCorner(lot) <= params.radius + 1e-9))
check('楼高在 [min, max] 内', lots.every((lot) => lot.h >= params.minHeight - 1e-9 && lot.h <= params.maxHeight + 1e-9))
check('seed 在 0..1', lots.every((lot) => lot.seed >= 0 && lot.seed < 1))

console.log('禁建区')
check('站位 3 m 内没有楼', lots.every((lot) => Math.hypot(lot.x - HOME.x, lot.z - HOME.z) >= 3.0))
check('镜头走廊内没有楼', lots.every((lot) => segmentDistance(lot.x, lot.z, HOME.x, HOME.z, 0, 12) >= 2.0))

console.log('大屏正前方限高')
const inLowRise = (lot) => lot.z < 0 && Math.abs(Math.atan2(lot.x, -lot.z)) < params.lowRise.halfAngle
check('限高扇形内楼高不超过上限', lots.every((lot) => !inLowRise(lot) || lot.h <= params.lowRise.maxHeight + 1e-9))
check('限高区外确实有高楼（天际线没被压平）', lots.some((lot) => lot.h > params.lowRise.maxHeight + 1.0))

console.log('互不重叠')
let overlap = 0
for (let i = 0; i < lots.length; i += 1) {
  for (let j = i + 1; j < lots.length; j += 1) {
    const a = lots[i]
    const b = lots[j]
    if (Math.abs(a.x - b.x) < (a.w + b.w) / 2 - 1e-9 && Math.abs(a.z - b.z) < (a.d + b.d) / 2 - 1e-9) overlap += 1
  }
}
check('任意两栋楼不重叠', overlap === 0)

console.log('退化参数')
check('半径为 0 → 空城市', cityLayout({ ...params, radius: 0 }).length === 0)
check('街道比间距还宽 → 空城市', cityLayout({ ...params, street: params.pitch }).length === 0)

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
if (fail > 0) process.exitCode = 1
