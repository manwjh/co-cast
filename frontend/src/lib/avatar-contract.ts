// 数字人模型的接入契约：换一个 GLB 进来时，缺什么直接报名字。
//
// 这里只有字符串，不引 three —— 加载器、导演台、单测读的是同一份清单。
//
// 为什么需要这道门禁：程序化姿态、IK、语义动作全按骨骼名找节点，表情按 morph 名
// 找通道。名字对不上时 three 不会报错，只是「骨骼不动」或「嘴不动」——线上看起来
// 像动画坏了，其实是模型不合格。宁可加载时列一份清单出来。
//
// 骨架约定：ReadyPlayerMe 同系（Hips / Spine / Spine1 / Spine2 / Neck / Head /
// Left|Right + Arm|ForeArm|Hand|Shoulder|UpLeg|Leg|Foot|ToeBase）。
// 换异骨架的模型要重跑 frontend/scripts/bake_ual_clips.py，否则 UAL 片段绑不上。

/** 必有的骨骼：站姿、走路、转身、IK 落脚、语义动作都靠它们。 */
export const REQUIRED_BONES = [
  'Hips', 'Spine', 'Spine1', 'Spine2', 'Neck', 'Head',
  'LeftShoulder', 'LeftArm', 'LeftForeArm', 'LeftHand',
  'RightShoulder', 'RightArm', 'RightForeArm', 'RightHand',
  'LeftUpLeg', 'LeftLeg', 'LeftFoot',
  'RightUpLeg', 'RightLeg', 'RightFoot',
] as const

/** 必有的表情通道：眨眼、口型、微笑、眉。缺一组就是一帧不会动的脸。 */
export const REQUIRED_MORPHS = [
  'eyeBlinkLeft', 'eyeBlinkRight',
  'viseme_aa', 'viseme_E', 'viseme_O', 'viseme_U',
  'mouthSmileLeft', 'mouthSmileRight',
  'browInnerUp',
] as const

/** 可选通道：缺了只影响细节（眼球转动、脸颊、挑眉外侧），不报错。 */
export const OPTIONAL_MORPHS = [
  'eyeLookUpLeft', 'eyeLookUpRight', 'eyeLookDownLeft', 'eyeLookDownRight',
  'eyeLookInLeft', 'eyeLookInRight', 'eyeLookOutLeft', 'eyeLookOutRight',
  'eyeSquintLeft', 'eyeSquintRight', 'eyeWideLeft', 'eyeWideRight',
  'cheekSquintLeft', 'cheekSquintRight', 'browOuterUpLeft', 'browOuterUpRight',
  'mouthSmile',
] as const

export interface AvatarContractReport {
  ok: boolean
  missingBones: string[]
  missingMorphs: string[]
}

/**
 * 对照契约检查一遍模型。
 *
 * 参数是「模型里有什么」而不是「模型对象」：加载器传 `Object.keys(morphTargetDictionary)`
 * 和遍历出来的骨骼名，单测直接传数组，两边跑同一个函数。
 */
export function checkAvatarParts(
  bones: Iterable<string>,
  morphs: Iterable<string>,
): AvatarContractReport {
  const hasBone = new Set(bones)
  const hasMorph = new Set(morphs)
  const missingBones = REQUIRED_BONES.filter((name) => !hasBone.has(name))
  const missingMorphs = REQUIRED_MORPHS.filter((name) => !hasMorph.has(name))
  return {
    ok: missingBones.length === 0 && missingMorphs.length === 0,
    missingBones: [...missingBones],
    missingMorphs: [...missingMorphs],
  }
}

/** 一行可读的问题描述，给 console.warn / 设置面板用；合格时返回空串。 */
export function describeContractIssues(report: AvatarContractReport): string {
  if (report.ok) return ''
  const parts: string[] = []
  if (report.missingBones.length) parts.push('缺骨骼：' + report.missingBones.join('、'))
  if (report.missingMorphs.length) parts.push('缺表情：' + report.missingMorphs.join('、'))
  return parts.join('；')
}
