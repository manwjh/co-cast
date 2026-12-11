// 应用窗口 → 窗口槽位（主屏右区 + 右侧屏左/中/右）：只测纯几何/文案逻辑。
// 真实采集（系统选择器、窗口流）无法在 headless 里跑，留手动 gate。
const path = require('path')
const {
  containRect,
  normalizeCaptureLabel,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-window-source.js'))

let pass = 0
let fail = 0
function check(name, ok) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name) }
}
function same(rect, expected) {
  return ['x', 'y', 'width', 'height'].every((key) => rect[key] === expected[key])
}

console.log('4:3 合成画布（1280×960）')
check('16:9 窗口：上下留边', same(containRect(1920, 1080, 1280, 960), { x: 0, y: 120, width: 1280, height: 720 }))
check('4:3 窗口：铺满', same(containRect(1024, 768, 1280, 960), { x: 0, y: 0, width: 1280, height: 960 }))
check('9:16 竖窗：左右留边', same(containRect(1080, 1920, 1280, 960), { x: 370, y: 0, width: 540, height: 960 }))
check('正方形：左右留边', same(containRect(1000, 1000, 1280, 960), { x: 160, y: 0, width: 960, height: 960 }))
check('超宽窗口：上下留边且不溢出', same(containRect(3440, 1440, 1280, 960), { x: 0, y: 212, width: 1280, height: 536 }))
check('内容不会超出画布', containRect(1920, 1080, 1280, 960).height <= 960)

console.log('异常输入')
check('尺寸缺失时退回整块画布', same(containRect(0, 0, 1280, 960), { x: 0, y: 0, width: 1280, height: 960 }))
check('画布尺寸缺失时不产生负值', containRect(1920, 1080, 0, 0).width === 0)

console.log('窗口标题归一')
check('去掉 Window: 前缀', normalizeCaptureLabel('Window: Figma – Design') === 'Figma – Design')
check('纯编号退回通用名', normalizeCaptureLabel('Window 1') === '应用窗口')
check('随机 token 退回通用名', normalizeCaptureLabel('qhWM3DeXwy0nyGFrvm29w9pE') === '应用窗口')
check('空标题退回通用名', normalizeCaptureLabel('') === '应用窗口')
check('标题截到 24 字', Array.from(normalizeCaptureLabel('Window: ' + '长'.repeat(40))).length === 24)

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
if (fail > 0) process.exitCode = 1
