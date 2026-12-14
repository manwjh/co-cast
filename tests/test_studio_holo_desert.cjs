// 内层全息沙漠的地形：确定性 + 边界 + 压平区 + 限高 + 连续性。
// 断言都对着参数算，不写死坐标；改沙漠参数就该在这里重新对一遍。
const path = require('path')
const { duneSample, DEFAULT_DESERT_PARAMS } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-holo-desert.js'))
const { segmentDistance } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-holo-layout.js'))

let pass = 0
let fail = 0
function check(name, ok) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name) }
}

// 演播室口径：数字人站位与镜头走廊压平（studio-holo-world 的默认值）。
const HOME = { x: 0.03, z: -3.33 }
const params = {
  ...DEFAULT_DESERT_PARAMS,
  radius: 11.4,
  clear: [
    { ax: HOME.x, az: HOME.z, bx: HOME.x, bz: HOME.z, radius: 3.0 },
    { ax: HOME.x, az: HOME.z, bx: 0, bz: 12, radius: 2.0 },
  ],
}
const top = Math.max(params.maxHeight, ...params.mesas.map((mesa) => mesa.height))

// 圆内每 0.2 m 采一个点。
const samples = []
for (let x = -params.radius; x <= params.radius; x += 0.2) {
  for (let z = -params.radius; z <= params.radius; z += 0.2) {
    if (Math.hypot(x, z) < params.radius) samples.push({ x, z, ...duneSample(x, z, params) })
  }
}

console.log('确定性')
check('同种子同一片地形', JSON.stringify(duneSample(3.3, -6.1, params)) === JSON.stringify(duneSample(3.3, -6.1, params)))
check('换种子地形不一样', JSON.stringify(duneSample(3.3, -6.1, { ...params, seed: params.seed + 1 })) !== JSON.stringify(duneSample(3.3, -6.1, params)))

console.log('边界')
check('采样点足够密（> 9000）', samples.length > 9000)
check('高度在 [0, 最高点] 内', samples.every((s) => s.h >= 0 && s.h <= top + 1e-9))
check('crest 在 0..1', samples.every((s) => s.crest >= 0 && s.crest <= 1 + 1e-9))
check('圆圈外为 0', duneSample(11.5, 0, params).h === 0 && duneSample(0, -12, params).h === 0)
check('确实有沙丘（最高点超过沙丘上限的一半）', Math.max(...samples.map((s) => s.h)) > params.maxHeight * 0.5)

console.log('压平区')
check('站位 3 m 内是平的', samples.every((s) => Math.hypot(s.x - HOME.x, s.z - HOME.z) >= 3.0 || s.h <= 1e-9))
check('镜头走廊内是平的', samples.every((s) => segmentDistance(s.x, s.z, HOME.x, HOME.z, 0, 12) >= 2.0 || s.h <= 1e-9))
check('压平区外过渡到有高度', samples.some((s) => Math.hypot(s.x - HOME.x, s.z - HOME.z) > 5.2 && s.h > 0.3))

console.log('大屏正前方限高')
const inLowRise = (s) => s.z < 0 && Math.abs(Math.atan2(s.x, -s.z)) < params.lowRise.halfAngle
check('限高扇形内不超过上限', samples.every((s) => !inLowRise(s) || s.h <= params.lowRise.maxHeight + 1e-9))
check('限高区外有超过上限的地形', samples.some((s) => !inLowRise(s) && s.h > params.lowRise.maxHeight + 0.5))

console.log('平顶山')
for (const mesa of params.mesas) {
  const center = duneSample(mesa.x, mesa.z, params)
  check(`山顶 (${mesa.x}, ${mesa.z}) 达到设计高度`, center.h >= mesa.height - 1e-9)
  // 山脚外 0.6 m 处不该还有山体：那里可能正好有沙丘，所以比较的是「带山体」与「纯沙丘」的高度差。
  const px = mesa.x + mesa.radius * 1.2 + 0.6
  const pz = mesa.z
  const outside = duneSample(px, pz, params)
  const outsideDunes = duneSample(px, pz, { ...params, mesas: [] })
  check(`山脚外 (${mesa.x}, ${mesa.z}) 没有山体贡献`, Math.abs(outside.h - outsideDunes.h) < 1e-9)
  // 反过来：山心处山体必须真的把地形抬起来，否则上面那条是空过。
  const centerDunes = duneSample(mesa.x, mesa.z, { ...params, mesas: [] })
  check(`山顶 (${mesa.x}, ${mesa.z}) 确实比纯沙丘高`, center.h - centerDunes.h > 0.2)
}

console.log('连续性（只看沙丘，平顶山本来就是峭壁）')
const dunesOnly = { ...params, mesas: [] }
let maxStep = 0
for (const s of samples) {
  const dx = Math.abs(duneSample(s.x + 0.05, s.z, dunesOnly).h - duneSample(s.x, s.z, dunesOnly).h)
  const dz = Math.abs(duneSample(s.x, s.z + 0.05, dunesOnly).h - duneSample(s.x, s.z, dunesOnly).h)
  maxStep = Math.max(maxStep, dx, dz)
}
check('相邻 5 cm 落差 < 0.2 m（没有断崖）', maxStep < 0.2)

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
if (fail > 0) process.exitCode = 1
