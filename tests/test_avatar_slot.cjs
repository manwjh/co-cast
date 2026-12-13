// 形象槽位：模型清单 + 接入契约。换模型时靠这两份数据判「这个人能不能用」。
//
// 守的是：清单里每一项都指向一个真实地址、不认识的 id 如实返回 null / 保留原值
// （不静默回落默认）、契约能逐名报出缺哪根骨/哪个表情。

const path = require('path')
const {
  AVATAR_MODELS,
  DEFAULT_AVATAR_LOOK,
  normalizeAvatarLook,
  resolveAvatarModel,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'avatar-presets.js'))
const {
  REQUIRED_BONES,
  REQUIRED_MORPHS,
  checkAvatarParts,
  describeContractIssues,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'avatar-contract.js'))

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name + (detail ? '  ' + detail : '')) }
}

console.log('形象模型清单')
console.log('-'.repeat(46))
check('至少有一个模型', AVATAR_MODELS.length >= 1)
check('每项都有 id / 名称 / 地址', AVATAR_MODELS.every((m) => m.id && m.name && m.url.startsWith('/') && m.url.endsWith('.glb')))
check('默认模型存在', AVATAR_MODELS.some((m) => m.id === 'default'))
check('模型 id 不重复', new Set(AVATAR_MODELS.map((m) => m.id)).size === AVATAR_MODELS.length)
check('不认识的 id 返回 null', resolveAvatarModel('nope') === null)
check('空 id 返回 null', resolveAvatarModel(undefined) === null && resolveAvatarModel(null) === null)
check('认识的 id 原样返回', resolveAvatarModel('default')?.id === 'default')

console.log('\n形象单槽位')
console.log('-'.repeat(46))
check('默认形象含 model', DEFAULT_AVATAR_LOOK.model === 'default')
check('空输入补成默认形象', JSON.stringify(normalizeAvatarLook(null)) === JSON.stringify(DEFAULT_AVATAR_LOOK))
check('已知 model 保留', normalizeAvatarLook({ model: 'default' }).model === 'default')
check('未知 model 保留原样（不回落默认）', normalizeAvatarLook({ model: 'ghost' }).model === 'ghost')
check('旧三维字段被忽略，只认 model', (() => {
  const look = normalizeAvatarLook({ model: 'mpfb', body: 'tall', skin: 'tan', outfit: 'formal' })
  return look.model === 'mpfb' && !('body' in look) && !('skin' in look) && !('outfit' in look)
})())

console.log('\n接入契约')
console.log('-'.repeat(46))
const full = checkAvatarParts([...REQUIRED_BONES], [...REQUIRED_MORPHS])
check('齐全时通过', full.ok && full.missingBones.length === 0 && full.missingMorphs.length === 0,
      describeContractIssues(full))

const noHead = checkAvatarParts(REQUIRED_BONES.filter((b) => b !== 'Head'), REQUIRED_MORPHS)
check('缺骨骼会被点名', !noHead.ok && noHead.missingBones.includes('Head'), JSON.stringify(noHead))

const noBlink = checkAvatarParts(REQUIRED_BONES, REQUIRED_MORPHS.filter((m) => m !== 'eyeBlinkLeft'))
check('缺表情会被点名', !noBlink.ok && noBlink.missingMorphs.includes('eyeBlinkLeft'), JSON.stringify(noBlink))

check('问题描述分骨骼/表情两段', (() => {
  const text = describeContractIssues(checkAvatarParts(['Hips'], []))
  return text.includes('缺骨骼') && text.includes('缺表情')
})(), describeContractIssues(checkAvatarParts(['Hips'], [])))
check('合格时描述为空串', describeContractIssues(full) === '')

check('契约清单本身不重复', new Set(REQUIRED_BONES).size === REQUIRED_BONES.length
  && new Set(REQUIRED_MORPHS).size === REQUIRED_MORPHS.length)

console.log('----------------------------------------------')
console.log(pass + '/' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
