/**
 * UAL 片段二进制解析（studio-ual.ts）单测：拿真实烘焙产物 frontend/public/avatars/ual-clips.bin 跑。
 *
 * 跑之前先编译（CI 里由 npm run test:client 代劳）：
 *
 *   cd frontend
 *   npx tsc -p tsconfig.client.json
 *   node ../tests/test_studio_ual.cjs
 *
 * 守四组不变量：
 *   1 头与对齐：片段数 / 骨骼表 / 帧率与烘焙脚本的约定一致
 *   2 数据完整：每个四元数都是单位长度、髋骨位置都是有限数、帧数与时长对得上
 *   3 循环标记：源片段名以 _Loop 结尾的才是循环片段
 *   4 坏输入必须报错：文件头不对、截断、版本不支持都要抛错，不能静默返回半截数据
 */
const fs = require('fs')
const path = require('path')

const JS = path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-ual.js')
const BIN = path.resolve(__dirname, '..', 'frontend', 'public', 'avatars', 'ual-clips.bin')
const BIN2 = path.resolve(__dirname, '..', 'frontend', 'public', 'avatars', 'ual2-clips.bin')
const { UAL_CLIP_PREFIX, parseUalClips, ualBoneTrack, ualClipTimes } = require(JS)

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) {
    pass++
    console.log('  ✓ ' + name + (detail ? '  ' + detail : ''))
  } else {
    fail++
    console.log('  ✗ ' + name + (detail ? '  ' + detail : ''))
  }
}

function toArrayBuffer(buf) {
  return buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength)
}

const raw = fs.readFileSync(BIN)
const set = parseUalClips(toArrayBuffer(raw))

console.log('1 头与对齐')
check('片段数 43', set.clips.length === 43, '实际 ' + set.clips.length)
check('帧率 30', set.fps === 30, '实际 ' + set.fps)
check('骨骼表 22 根且含 Hips', set.bones.length === 22 && set.bones.includes('Hips'), '实际 ' + set.bones.length)
check('髋骨名 Hips', set.hips === 'Hips')
check('来源写明 CC0', /CC0/.test(set.source), set.source)
const byName = new Map(set.clips.map((clip) => [clip.name, clip]))
for (const [name, frames, duration] of [['Idle_Loop', 76, 2.5], ['Walk_Loop', 41, 1.3333], ['A_TPose', 76, 2.5]]) {
  const clip = byName.get(name)
  const ok = !!clip && clip.frames === frames && Math.abs(clip.duration - duration) < 0.01
  check(name + ' 帧数 / 时长', ok, clip ? clip.frames + ' 帧 / ' + clip.duration.toFixed(3) + 's' : '缺失')
}

console.log('2 数据完整')
let unitOk = true
let finiteOk = true
let shapeOk = true
let timeOk = true
let worstUnit = 0
for (const clip of set.clips) {
  if (clip.quaternions.length !== clip.frames * set.bones.length * 4) shapeOk = false
  if (clip.hipsPositions.length !== clip.frames * 3) shapeOk = false
  for (let i = 0; i < clip.quaternions.length; i += 4) {
    const length = Math.hypot(clip.quaternions[i], clip.quaternions[i + 1], clip.quaternions[i + 2], clip.quaternions[i + 3])
    worstUnit = Math.max(worstUnit, Math.abs(length - 1))
    if (!(Math.abs(length - 1) < 1e-4)) unitOk = false
  }
  for (let i = 0; i < clip.hipsPositions.length; i += 1) {
    if (!Number.isFinite(clip.hipsPositions[i])) finiteOk = false
  }
  const times = ualClipTimes(clip, set.fps)
  if (times.length !== clip.frames) timeOk = false
  if (Math.abs(times[times.length - 1] - clip.duration) > 0.01) timeOk = false
}
check('四元数都是单位长度', unitOk, '最大偏差 ' + worstUnit.toExponential(2))
check('髋骨位置都是有限数', finiteOk)
check('数组形状与头一致', shapeOk)
check('时间轴末帧等于片段时长', timeOk)
const hipsTrack = ualBoneTrack(set, byName.get('Idle_Loop'), 'Hips')
check('能取出单根骨骼轨道', !!hipsTrack && hipsTrack.length === 76 * 4)
check('不存在的骨骼返回 null', ualBoneTrack(set, byName.get('Idle_Loop'), 'LeftHandIndex1') === null)

console.log('3 循环标记')
const loopOk = set.clips.every((clip) => clip.loop === clip.name.endsWith('_Loop'))
check('_Loop 结尾才是循环片段', loopOk)
check('A_TPose 不是循环片段', byName.get('A_TPose').loop === false)
check('默认注册名前缀', UAL_CLIP_PREFIX === 'ual:')

console.log('4 第二份产物（UAL2）')
const set2 = parseUalClips(toArrayBuffer(fs.readFileSync(BIN2)))
check('UAL2 片段数 43', set2.clips.length === 43, '实际 ' + set2.clips.length)
check('UAL2 前缀 ual2:', set2.prefix === 'ual2:', '实际 ' + set2.prefix)
check('UAL1 没写前缀时退回 ual:', set.prefix === 'ual:')
check('两套骨骼表一致', JSON.stringify(set.bones) === JSON.stringify(set2.bones))
const names1 = new Set(set.clips.map((clip) => set.prefix + clip.name))
const names2 = new Set(set2.clips.map((clip) => set2.prefix + clip.name))
check('加前缀后没有重名', [...names2].every((name) => !names1.has(name)))
check('A_TPose 两边都在', names1.has('ual:A_TPose') && names2.has('ual2:A_TPose'))
const idle2 = set2.clips.find((clip) => clip.name === 'Idle_FoldArms_Loop')
check('UAL2 有 Idle_FoldArms_Loop', !!idle2 && idle2.loop === true)

console.log('5 坏输入必须报错')
function throws(label, fn) {
  let threw = false
  try {
    fn()
  } catch (error) {
    threw = true
  }
  check(label, threw)
}
throws('文件头不对', () => parseUalClips(toArrayBuffer(Buffer.from('NOPE0000xxxx'))))
throws('截断', () => parseUalClips(toArrayBuffer(raw.subarray(0, 200))))
throws('版本不支持', () => {
  const copy = Buffer.from(raw)
  copy.writeUInt32LE(2, 4)
  parseUalClips(toArrayBuffer(copy))
})
throws('太短', () => parseUalClips(new ArrayBuffer(4)))

console.log('')
console.log('通过 ' + pass + ' 项，失败 ' + fail + ' 项')
process.exit(fail ? 1 : 0)
