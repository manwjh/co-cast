// 墙面氛围贴图的纯几何：贴法判定 + 全景裁切。
// 断言都对着「房间尺寸/眼高」算，不写死 UV；改房间就该在这里重新对一遍。
const path = require('path')
const {
  WALL_EYE_HEIGHT,
  backdropModeFor,
  cylindricalWallUv,
  equirectWallUv,
  tileWallUv,
  wrap01,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-backdrop.js'))

let pass = 0
let fail = 0
function check(name, ok) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name) }
}
const near = (a, b, eps = 1e-6) => Math.abs(a - b) <= eps
const RADIUS = 12
const HEIGHT = 8.6
const BOTTOM = 0
const EYE_V = (WALL_EYE_HEIGHT - BOTTOM) / HEIGHT

console.log('按比例选贴法')
check('2:1 4096×2048 → 等距圆柱', backdropModeFor(4096, 2048) === 'equirect')
check('2.4:1 仍按等距圆柱', backdropModeFor(6000, 2500) === 'equirect')
check('4:1 手机全景 → 圆柱', backdropModeFor(12000, 3000) === 'cylindrical')
check('16:9 普通图 → 平铺', backdropModeFor(1920, 1080) === 'tile')
check('尺寸缺失 → 平铺（不炸）', backdropModeFor(0, 0) === 'tile')

console.log('等距圆柱：裁地平线一带')
{
  const uv = equirectWallUv(RADIUS, HEIGHT, BOTTOM, WALL_EYE_HEIGHT, 0)
  check('横向取负重复（修正圆柱 UV 左右反）', uv.repeatX === -1)
  check('纵向裁成一条，不铺满整图', uv.repeatY > 0.15 && uv.repeatY < 0.3)
  check('采样区间不出图片', uv.offsetY >= 0 && uv.offsetY + uv.repeatY <= 1)
  check('地平线落在眼高那一点', near(uv.offsetY + uv.repeatY * EYE_V, 0.5))
  // 墙顶约 30°、墙脚约 -7.6°，合 37.7°，占 180° 的 21%。
  check('纵向跨度按 atan 算（≈21%）', near(uv.repeatY, 0.2103, 0.001))
  check('yaw 负值归一到 0..1', near(equirectWallUv(RADIUS, HEIGHT, BOTTOM, WALL_EYE_HEIGHT, -0.25).offsetX, 0.75))
}

console.log('宽幅全景：整幅纵向铺开')
{
  const uv = cylindricalWallUv(HEIGHT, BOTTOM, WALL_EYE_HEIGHT, 0)
  check('顶边对齐图片顶', near(uv.offsetY + uv.repeatY, 1))
  check('地平线仍落在眼高', near(uv.offsetY + uv.repeatY * EYE_V, 0.5))
  check('底部被裁掉（墙脚有地板接）', uv.offsetY > 0.3)
  check('横向同样取负重复', uv.repeatX === -1)
}

console.log('普通图平铺')
{
  const circumference = Math.PI * 2 * RADIUS
  const uv = tileWallUv(circumference, HEIGHT, 4 / 3, 0)
  check('整幅图片纵向铺满', uv.repeatY === 1 && uv.offsetY === 0)
  check('横向整数次重复（接缝才会对齐）', Number.isInteger(uv.repeatX) && uv.repeatX >= 1)
  check('4:3 图在 75.4m 周长上重复 7 次', uv.repeatX === 7)
  check('异常比例不会返回 0 次', tileWallUv(circumference, HEIGHT, 0).repeatX >= 1)
}

console.log('yaw 归一')
check('0.25 不变', near(wrap01(0.25), 0.25))
check('-0.25 → 0.75', near(wrap01(-0.25), 0.75))
check('1.25 → 0.25', near(wrap01(1.25), 0.25))

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
if (fail > 0) process.exitCode = 1
