// 骨骼适配器 + 身体状态机。
//
// 适配器守的是"读写对称、缺骨不静默"；状态机守的是"独占与不可打断是硬规则"——
// 这两条正是重构前散在四个变量里、靠 if 顺序维持的东西。

const path = require('path')
const {
  createPoseRig, createRigPose, readPose, writePose, missingBones, isBoneLike, rigBoneIndex,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'anim', 'bridge.js'))
const { boneIndex, writeQuat, readQuat } = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'anim', 'pose.js'))
const {
  createBodyMachine, setPose, setWalk, playAction, endAction,
  startDance, endDance, updateMachine, baseClip, holdsOwnership,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'anim', 'state.js'))

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name + (detail ? '  ' + detail : '')) }
}

function fakeBone() {
  return {
    quaternion: {
      x: 0, y: 0, z: 0, w: 1,
      set(x, y, z, w) { this.x = x; this.y = y; this.z = z; this.w = w; return this },
    },
  }
}

function fakeRoot(names) {
  const map = {}
  for (const name of names) map[name] = fakeBone()
  return {
    map,
    getObjectByName(name) { return map[name] || null },
  }
}

const NAMES = ['Hips', 'Spine', 'Head']

console.log('骨骼适配器')
console.log('-'.repeat(46))
{
  const root = fakeRoot(NAMES)
  const rig = createPoseRig(root, NAMES)
  check('按名字找到全部骨骼', missingBones(rig).length === 0)
  check('骨骼顺序与请求一致', rigBoneIndex(rig, 'Spine') === 1)

  const pose = createRigPose(rig)
  writeQuat(pose, boneIndex(pose, 'Spine'), { x: 0, y: 0.3827, z: 0, w: 0.9239 })
  writePose(rig, pose)
  const q = root.map.Spine.quaternion
  check('写姿态会写进骨骼', Math.abs(q.y - 0.3827) < 1e-6 && Math.abs(q.w - 0.9239) < 1e-6)

  const back = createRigPose(rig)
  readPose(rig, back)
  const rq = { x: 0, y: 0, z: 0, w: 1 }
  readQuat(back, boneIndex(back, 'Spine'), rq)
  check('读姿态读得回来（往返一致）', Math.abs(rq.y - 0.3827) < 1e-6 && Math.abs(rq.w - 0.9239) < 1e-6)

  const partial = createPoseRig(fakeRoot(['Hips']), NAMES)
  check('缺骨会被点名', missingBones(partial).join(',') === 'Spine,Head', missingBones(partial).join(','))
  const partialPose = createRigPose(partial)
  writePose(partial, partialPose)
  check('缺骨写入不抛错（跳过该骨）', true)

  try {
    writePose(rig, createRigPose(createPoseRig(fakeRoot(['Hips']), ['Hips'])))
    check('骨骼数不一致被拒绝', false)
  } catch {
    check('骨骼数不一致被拒绝', true)
  }
  check('非骨骼对象不被当成骨骼', isBoneLike({}) === false && isBoneLike(null) === false)
}

console.log('\n状态机：站姿与走路')
console.log('-'.repeat(46))
{
  const m = createBodyMachine()
  check('初始是站立 idle', m.mode === 'stand' && m.pose === 'idle')
  check('切站姿细分', setPose(m, 'think') === true && m.pose === 'think')
  check('同值不重复触发', setPose(m, 'think') === false)

  check('起走', setWalk(m, true) === true && m.mode === 'walk')
  check('走路期间不能偷改站姿', setPose(m, 'listen') === false && m.pose === 'think')
  check('重复起走不触发', setWalk(m, true) === false)
  check('停走回站立', setWalk(m, false) === true && m.mode === 'stand')
  check('停走保留原站姿', m.pose === 'think')
  check('基础层片段跟随 mode', baseClip(m) === 'idle')
  setWalk(m, true)
  check('走路时基础层是 walk', baseClip(m) === 'walk')
  setWalk(m, false)
}

console.log('\n状态机：一次性动作')
console.log('-'.repeat(46))
{
  const m = createBodyMachine('listen')
  check('从站姿播动作', playAction(m, 'bow') === true && m.mode === 'act' && m.action === 'bow')
  check('动作期间拒绝行走', setWalk(m, true) === false)
  check('动作期间拒绝改站姿', setPose(m, 'idle') === false)
  check('动作是强所有权状态', holdsOwnership(m) === true)
  check('动作结束回到发起前的站姿', endAction(m) === true && m.mode === 'stand' && m.pose === 'listen')

  // 从走路发起，结束后回走路
  const w = createBodyMachine('idle')
  setWalk(w, true)
  playAction(w, 'salute')
  check('走路中播动作，基础层仍走', baseClip(w) === 'walk')
  endAction(w)
  check('动作结束回走路', w.mode === 'walk')

  // 不可打断
  const n = createBodyMachine()
  playAction(n, 'bow', false)
  check('不可打断的动作拒绝被替换', playAction(n, 'wave') === false && n.action === 'bow')
  check('不可打断的动作自己可以正常结束', endAction(n) === true)

  // 可打断
  playAction(n, 'wave', true)
  check('可打断的动作能被替换', playAction(n, 'point') === true && n.action === 'point')

  check('没有动作时 endAction 是空操作', endAction(createBodyMachine()) === false)
}

console.log('\n状态机：舞蹈独占')
console.log('-'.repeat(46))
{
  const m = createBodyMachine('speak')
  check('开始跳舞', startDance(m, 'warmup-fast') === true && m.mode === 'dance')
  check('舞蹈期间拒绝动作', playAction(m, 'bow') === false && m.mode === 'dance')
  check('舞蹈期间拒绝行走', setWalk(m, true) === false)
  check('舞蹈期间拒绝改站姿', setPose(m, 'idle') === false)
  check('重复开舞不触发', startDance(m, 'warmup-slow') === false)
  check('舞蹈是强所有权状态', holdsOwnership(m) === true)
  check('结束舞蹈回原站姿', endDance(m) === true && m.mode === 'stand' && m.pose === 'speak')

  const w = createBodyMachine()
  setWalk(w, true)
  startDance(w, 'warmup-slow')
  check('从走路开舞，基础层沿用走路', baseClip(w) === 'walk')
  endDance(w)
  check('舞蹈结束回走路', w.mode === 'walk')
  check('没在跳舞时 endDance 是空操作', endDance(w) === false)
}

console.log('\n状态机：记账')
console.log('-'.repeat(46))
{
  const m = createBodyMachine()
  const before = m.revision
  setPose(m, 'listen')
  check('状态变化累加 revision', m.revision === before + 1)
  updateMachine(m, 0.5)
  check('时间累加', Math.abs(m.elapsed - 0.5) < 1e-9)
  updateMachine(m, -1)
  check('负时间不会倒退', Math.abs(m.elapsed - 0.5) < 1e-9)
  setPose(m, 'think')
  check('站姿细分不重置计时（只有 mode 变化才重置）', Math.abs(m.elapsed - 0.5) < 1e-9)
  setWalk(m, true)
  check('mode 变化重置计时', m.elapsed === 0)
}

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
