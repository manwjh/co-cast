const path = require('path')
const { createStudioPerformance } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-performance.js'))
const { POSITIONS, DEMO_SEQUENCE } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-capabilities.js'))

let pass = 0
let fail = 0
function check(name, ok) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name) }
}
const events = []
const transforms = []
const scene = {
  setAvatarTransform: (position, yaw) => transforms.push({ position, yaw }),
  setAvatarWalk: () => {},
  setAvatarGesture: () => {},
  setAvatarGaze: () => {},
  setAvatarLookAt: () => {},
  setAvatarMotion: () => {},
  setShot: () => {},
}
const performance = createStudioPerformance(scene, (event) => events.push(event))
performance.execute([{ action: 'walk_to', target: 'exhibit' }, { action: 'gesture', name: 'point', duration: 0.3 }])
for (let i = 0; i < 300; i += 1) performance.update(0.1)
const state = performance.getState()
check('行走到目标站位', Math.abs(state.position.x - POSITIONS.exhibit.x) < 0.001 && Math.abs(state.position.z - POSITIONS.exhibit.z) < 0.001)
check('路径结束后节目完成', state.status === 'done')
check('执行事件包含 started/step/done', ['started', 'step', 'done'].every((status) => events.some((event) => event.status === status)))
check('执行器保留完整节目', DEMO_SEQUENCE.length >= 20)
check('位置变化是连续路径', transforms.length > 20 && transforms[0].position.x !== transforms[transforms.length - 1].position.x)

const invalid = createStudioPerformance(scene, (event) => events.push(event))
const beforeInvalid = transforms.length
invalid.execute([{ action: 'walk_to', target: 'moon' }])
invalid.update(0.1)
check('非法站位返回 failed', events.some((event) => event.status === 'failed'))
check('非法计划不会写人物坐标', transforms.length === beforeInvalid)

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
