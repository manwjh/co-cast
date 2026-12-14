// 临时验证：加载 brunette / rb 原版 / rb 重烘后，测静止与站姿下的蒙皮包围盒 + 关键骨位。
// 用法：node scripts/tmp_verify_rebake.mjs （在 frontend 目录下）
globalThis.self = globalThis
globalThis.window = globalThis
import * as THREE from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import fs from 'node:fs'

const RIG_STAND_POSE = {
  LeftShoulder: [0.05, 0, 0.04],
  RightShoulder: [0.05, 0, -0.04],
  LeftArm: [0.236, 0.256, 0.034],
  RightArm: [0.351, -0.065, 0.009],
  LeftForeArm: [0.146, -0.052, -0.275],
  RightForeArm: [-0.038, 0.023, 0.245],
  LeftHand: [0.091, -0.164, 0.016],
  RightHand: [0.173, -0.066, 0.077],
  LeftUpLeg: [0, 0, -0.07],
  RightUpLeg: [0.07, 0, 0.07],
  Spine: [0.01, 0, 0],
  Spine2: [-0.02, 0, 0],
  Neck: [0, 0, -0.035],
  Head: [0, 0, -0.06],
}

function qfromEuler(x, y, z) {
  const c1 = Math.cos(x / 2), c2 = Math.cos(y / 2), c3 = Math.cos(z / 2)
  const s1 = Math.sin(x / 2), s2 = Math.sin(y / 2), s3 = Math.sin(z / 2)
  return new THREE.Quaternion(
    s1 * c2 * c3 + c1 * s2 * s3,
    c1 * s2 * c3 - s1 * c2 * s3,
    c1 * c2 * s3 + s1 * s2 * c3,
    c1 * c2 * c3 - s1 * s2 * s3,
  )
}

function loadGlb(p) {
  return new Promise((resolve, reject) => {
    const buf = fs.readFileSync(p)
    const ab = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength)
    new GLTFLoader().parse(ab, '', resolve, reject)
  })
}

function skinnedBounds(model) {
  let mesh = null
  model.traverse((o) => { if (o.isSkinnedMesh && !mesh) mesh = o })
  if (!mesh) return null
  const geom = mesh.geometry
  const pos = geom.attributes.position
  const skinIndex = geom.attributes.skinIndex
  const skinWeight = geom.attributes.skinWeight
  const bones = mesh.skeleton.bones
  const boneMatrices = mesh.skeleton.boneMatrices // 已 update
  const m = new THREE.Matrix4()
  const v = new THREE.Vector3()
  const acc = new THREE.Vector3()
  let min = new THREE.Vector3(Infinity, Infinity, Infinity)
  let max = new THREE.Vector3(-Infinity, -Infinity, -Infinity)
  for (let i = 0; i < pos.count; i++) {
    v.fromBufferAttribute(pos, i)
    acc.set(0, 0, 0)
    for (let k = 0; k < 4; k++) {
      const j = k === 0 ? skinIndex.getX(i) : k === 1 ? skinIndex.getY(i) : k === 2 ? skinIndex.getZ(i) : skinIndex.getW(i)
      const w = k === 0 ? skinWeight.getX(i) : k === 1 ? skinWeight.getY(i) : k === 2 ? skinWeight.getZ(i) : skinWeight.getW(i)
      if (w === 0) continue
      m.fromArray(boneMatrices, j * 16)
      const tmp = v.clone().applyMatrix4(m)
      acc.x += w * tmp.x; acc.y += w * tmp.y; acc.z += w * tmp.z
    }
    if (acc.x < min.x) min.x = acc.x
    if (acc.y < min.y) min.y = acc.y
    if (acc.z < min.z) min.z = acc.z
    if (acc.x > max.x) max.x = acc.x
    if (acc.y > max.y) max.y = acc.y
    if (acc.z > max.z) max.z = acc.z
  }
  const size = new THREE.Vector3().subVectors(max, min)
  return { min, max, size }
}

async function measure(path, applyStand) {
  const gltf = await loadGlb(path)
  const model = gltf.scene
  const binds = {}
  for (const name of Object.keys(RIG_STAND_POSE)) {
    const b = model.getObjectByName(name)
    if (b) binds[name] = b.quaternion.clone()
  }
  if (applyStand) {
    for (const [name, e] of Object.entries(RIG_STAND_POSE)) {
      const b = model.getObjectByName(name)
      if (b && binds[name]) b.quaternion.copy(binds[name].clone().multiply(qfromEuler(...e)))
    }
  }
  model.updateMatrixWorld(true)
  model.traverse((o) => { if (o.isSkinnedMesh) o.skeleton.update() })
  const pos = (n) => { const o = model.getObjectByName(n); return o ? o.getWorldPosition(new THREE.Vector3()) : null }
  const f3 = (v) => v ? [v.x.toFixed(3), v.y.toFixed(3), v.z.toFixed(3)] : null
  const bb = skinnedBounds(model)
  return {
    hands: { left: f3(pos('LeftHand')), right: f3(pos('RightHand')) },
    shoulders: { left: f3(pos('LeftShoulder')), right: f3(pos('RightShoulder')) },
    head: f3(pos('Head')), hips: f3(pos('Hips')),
    toe: { left: f3(pos('LeftToeBase')), right: f3(pos('RightToeBase')) },
    bbox: bb ? { size: f3(bb.size), min: f3(bb.min), max: f3(bb.max) } : null,
  }
}

const paths = [
  ['brunette        ', 'public/avatars/brunette.glb'],
  ['rb 原版         ', 'public/avatars/rocketbox/rb-male-adult-09.glb'],
  ['rb 重烘后       ', '/tmp/rebaked.glb'],
]
for (const [name, p] of paths) {
  const rest = await measure(p, false)
  const stand = await measure(p, true)
  console.log('=== ' + name + ' ===')
  console.log('  REST  hands   L' + JSON.stringify(rest.hands.left) + '  R' + JSON.stringify(rest.hands.right))
  console.log('  REST  shoulder L' + JSON.stringify(rest.shoulders.left) + '  R' + JSON.stringify(rest.shoulders.right))
  console.log('  REST  bbox size ' + JSON.stringify(rest.bbox && rest.bbox.size) + ' min ' + JSON.stringify(rest.bbox && rest.bbox.min) + ' max ' + JSON.stringify(rest.bbox && rest.bbox.max))
  console.log('  STAND hands   L' + JSON.stringify(stand.hands.left) + '  R' + JSON.stringify(stand.hands.right))
  console.log('  STAND head ' + JSON.stringify(stand.head) + ' hips ' + JSON.stringify(stand.hips) + ' toe ' + JSON.stringify(stand.toe.left) + '/' + JSON.stringify(stand.toe.right))
  console.log('  STAND bbox size ' + JSON.stringify(stand.bbox && stand.bbox.size))
}
