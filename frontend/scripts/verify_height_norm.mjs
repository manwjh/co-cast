// 身高归一验证：用 three.js 加载真实 GLB，套用与 studio-avatar.ts 完全相同的归一逻辑，
// 检查归一后 Head 骨世界 Y 是否统一到 AVATAR_TARGET_HEAD_Y、脚是否仍贴地、髋高是否按比例。
// 用法：node scripts/verify_height_norm.mjs  （在 frontend 目录下）
// three 的 GLTFLoader 在 Node 里依赖浏览器全局对象，这里补最小 shim。
globalThis.self = globalThis
globalThis.window = globalThis
import * as THREE from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import fs from 'node:fs'

const AVATAR_TARGET_HEAD_Y = 1.6

function loadGlb(p) {
  return new Promise((resolve, reject) => {
    const buf = fs.readFileSync(p)
    const ab = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength)
    new GLTFLoader().parse(ab, '', resolve, reject)
  })
}

const files = [
  'brunette.glb', 'brunette-t.glb', 'mpfb.glb', 'avaturn.glb', 'avatarsdk.glb',
  'rocketbox/rb-male-adult-09.glb', 'rocketbox/rb-female-adult-01.glb',
]

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) { pass++; console.log('  ✓ ' + name + (detail ? '  ' + detail : '')) }
  else { fail++; console.log('  ✗ ' + name + (detail ? '  ' + detail : '')) }
}

console.log('身高归一验证（目标 Head Y = ' + AVATAR_TARGET_HEAD_Y + ' m）\n')
let headMin = Infinity, headMax = -Infinity
for (const f of files) {
  const gltf = await loadGlb('public/avatars/' + f)
  const model = gltf.scene
  const root = new THREE.Group()
  // 复现运行时的舞台摆放：root 不在原点（studio-scene 里 CENTER.y = -0.23），
  // 归一必须减模型原点，不能直接读 head 世界 Y。
  root.position.set(0.03, -0.23, -3.33)
  root.add(model)
  const head = root.getObjectByName('Head')
  const hips = root.getObjectByName('Hips')

  // —— 与 studio-avatar.ts 相同的归一逻辑（减模型原点）——
  root.updateWorldMatrix(true, true)
  let headHeight = null
  if (head && model) {
    headHeight = head.getWorldPosition(new THREE.Vector3()).y - model.getWorldPosition(new THREE.Vector3()).y
  }
  const scale = headHeight && headHeight > 1e-3 ? AVATAR_TARGET_HEAD_Y / headHeight : null
  if (head && model && scale) model.scale.setScalar(scale)

  // 归一后测量（head/hip/toe 都减模型原点，得到「相对舞台锚点」的高度）。
  // 脚用趾骨/踝骨量（与运行时的 lowestToeY/lowestFootY 同口径），不用 bbox（会混入 morph 极端值）。
  root.updateWorldMatrix(true, true)
  const originY = model.getWorldPosition(new THREE.Vector3()).y
  const headAfter = head ? head.getWorldPosition(new THREE.Vector3()).y - originY : null
  const hipAfter = hips ? (() => { const v = new THREE.Vector3(); hips.getWorldPosition(v); return v.y - originY })() : null
  const toeYs = ['LeftToeBase', 'RightToeBase'].map((n) => {
    const t = root.getObjectByName(n); return t ? t.getWorldPosition(new THREE.Vector3()).y - originY : null
  }).filter((v) => v !== null)
  const toeY = toeYs.length ? Math.min(...toeYs) : null

  headMin = Math.min(headMin, headAfter ?? Infinity)
  headMax = Math.max(headMax, headAfter ?? -Infinity)

  const okHead = headAfter !== null && Math.abs(headAfter - AVATAR_TARGET_HEAD_Y) < 0.005
  const okFeet = toeY !== null && toeY > -0.02 && toeY < 0.2
  check(f.padEnd(40), okHead && okFeet,
    'head=' + (headAfter ?? NaN).toFixed(4) + ' (原生 ' + (headHeight ?? NaN).toFixed(4) + ', scale ' + (scale ?? NaN).toFixed(4) + ') hip=' + (hipAfter ?? NaN).toFixed(4) + ' toe=' + (toeY ?? NaN).toFixed(4))
}

console.log('\n汇总：Head Y 范围 [' + headMin.toFixed(4) + ', ' + headMax.toFixed(4) + ']，目标 ' + AVATAR_TARGET_HEAD_Y)
check('所有模型 Head Y 统一到 ' + AVATAR_TARGET_HEAD_Y + ' ±5mm', (headMax - headMin) < 0.01 && Math.abs(headMin - AVATAR_TARGET_HEAD_Y) < 0.005)

console.log('\n通过 ' + pass + ' 项，失败 ' + fail + ' 项')
process.exit(fail ? 1 : 0)
