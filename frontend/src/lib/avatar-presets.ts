// 3D 主播形象的预设清单：导演台的人设卡和舞台页共用同一套 id。
//
// 故意不 import three / studio-avatar：导演台只是为了三个下拉框，
// 没必要把 3D 引擎和模型加载器打进控制台的包里。

import { ROCKETBOX_MODELS } from './rocketbox-presets'

export type AvatarBody = 'standard' | 'tall' | 'petite' | 'athletic'
export type AvatarSkin = 'fair' | 'natural' | 'tan' | 'deep'
export type AvatarOutfit =
  | 'studio' | 'classic' | 'jk' | 'scholar' | 'casual' | 'formal' | 'sport'

/**
 * 形象模型（整份 GLB）。这是「换一个人」的槽位，跟体型/肤色/服装那种「同一个人换装」
 * 是两回事：换模型要重新加载骨架、重新绑动画。
 *
 * 加模型 = 往 AVATAR_MODELS 里加一项 + 把 GLB 放进 public/avatars，舞台是热换，
 * 不刷新页面。换异骨架的模型要重跑 frontend/scripts/bake_ual_clips.py，否则动画绑不上。
 */
export type AvatarModel =
  | 'default' | 'brunette-t' | 'mpfb' | 'avaturn' | 'avatarsdk'
  | (typeof ROCKETBOX_MODELS)[number]['id']

export interface AvatarOption<T extends string> {
  id: T
  name: string
  hint: string
}

export interface AvatarModelOption {
  id: AvatarModel
  name: string
  /** 模型地址（public 下）。 */
  url: string
  /** 骨架系；只有同系才能直接复用现有 UAL / Mixamo 动画。 */
  rig: 'rpm'
  hint: string
}

export const AVATAR_MODELS: AvatarModelOption[] = [
  {
    id: 'default',
    name: '半拍（默认）',
    url: '/avatars/brunette.glb',
    rig: 'rpm',
    hint: 'ReadyPlayerMe 骨架 · 现有动画可直接复用',
  },
  // 以下四个是 TalkingHead 仓库（MIT）带的示例形象，骨架同为 ReadyPlayerMe 系，
  // 契约（20 骨 + 9 表情）逐项验过，拷进来即可热换。授权各不相同，仅作本机研究用：
  //   brunette-t / avaturn / avatarsdk = 出品方非商用授权
  //   mpfb = Blender+MPFB，CC0（唯一可商用的一个）
  // vroid.glb 没有列进来：它要 meshopt 解码，实测在无头环境里会卡住不返回，
  // 换成它会得到一个永不上场的空台。要试就单独把 meshopt 链路修好再加。
  // 对外发布前按各自条款替换（见 docs 里对形象来源的评估）。
  {
    id: 'brunette-t',
    name: '半拍（T-pose）',
    url: '/avatars/brunette-t.glb',
    rig: 'rpm',
    hint: '同一张脸的 T-pose 版 · 2.8 MB，最轻',
  },
  {
    id: 'mpfb',
    name: 'MakeHuman 女',
    url: '/avatars/mpfb.glb',
    rig: 'rpm',
    hint: 'CC0 · 写实，36 MB 首载偏重',
  },
  {
    id: 'avaturn',
    name: '职业装女',
    url: '/avatars/avaturn.glb',
    rig: 'rpm',
    hint: 'Avaturn · 西装写实，13 MB',
  },
  {
    id: 'avatarsdk',
    name: '休闲男',
    url: '/avatars/avatarsdk.glb',
    rig: 'rpm',
    hint: 'MetaPerson · T恤牛仔，12 MB',
  },
  // Rocketbox 114 人：MIT，转换后每人 7–10 MB；骨架已改名但 rest 朝向未重定向，
  // 走位/动作依赖舞台的片段标定，极端动作可能不自然。
  ...ROCKETBOX_MODELS.map((m) => ({
    id: m.id,
    name: m.name,
    url: m.url,
    rig: 'rpm' as const,
    hint: 'Rocketbox · MIT',
  })),
]

const modelIds = new Set<string>(AVATAR_MODELS.map((x) => x.id))

/** 不认识的模型 id 回落默认：舞台宁可换回熟悉的那个人，也不要空场。 */
export function resolveAvatarModel(id?: string | null): AvatarModelOption {
  const found = AVATAR_MODELS.find((x) => x.id === id)
  return found || AVATAR_MODELS[0]
}

/** 一张人设卡上的形象：模型 + 三个外观维度，都是预设 id。 */
export interface AvatarLook {
  model: AvatarModel
  body: AvatarBody
  skin: AvatarSkin
  outfit: AvatarOutfit
}

export const DEFAULT_AVATAR_LOOK: AvatarLook = {
  model: 'default',
  body: 'standard',
  skin: 'natural',
  outfit: 'studio',
}

export const AVATAR_BODIES: AvatarOption<AvatarBody>[] = [
  { id: 'standard', name: '标准', hint: '原本身材' },
  { id: 'tall', name: '高挑', hint: '整体更高' },
  { id: 'petite', name: '娇小', hint: '整体更小' },
  { id: 'athletic', name: '健硕', hint: '肩宽体壮' },
]

export const AVATAR_SKINS: AvatarOption<AvatarSkin>[] = [
  { id: 'fair', name: '白皙', hint: '偏白' },
  { id: 'natural', name: '自然', hint: '原肤色' },
  { id: 'tan', name: '小麦', hint: '偏暖' },
  { id: 'deep', name: '深色', hint: '偏深' },
]

export const AVATAR_OUTFITS: AvatarOption<AvatarOutfit>[] = [
  { id: 'studio', name: '演播室蓝灰', hint: '低饱和主播套装' },
  { id: 'classic', name: '经典', hint: '原版造型' },
  { id: 'jk', name: 'JK 学院', hint: '白衬衫 + 格纹裙' },
  { id: 'scholar', name: '学院风', hint: '藏青 + 紫格' },
  { id: 'casual', name: '休闲', hint: '浅蓝 + 牛仔' },
  { id: 'formal', name: '正装', hint: '深灰西装' },
  { id: 'sport', name: '运动', hint: '亮色条纹' },
]

const bodyIds = new Set<string>(AVATAR_BODIES.map((x) => x.id))
const skinIds = new Set<string>(AVATAR_SKINS.map((x) => x.id))
const outfitIds = new Set<string>(AVATAR_OUTFITS.map((x) => x.id))

/** 服务端存的是半张卡（可能只有 body），这里补成完整形象；不认识的 id 回落默认。 */
export function normalizeAvatarLook(
  raw?: Partial<Record<keyof AvatarLook, string>> | null,
): AvatarLook {
  const out: AvatarLook = { ...DEFAULT_AVATAR_LOOK }
  if (!raw) return out
  if (raw.model && modelIds.has(raw.model)) out.model = raw.model as AvatarModel
  if (raw.body && bodyIds.has(raw.body)) out.body = raw.body as AvatarBody
  if (raw.skin && skinIds.has(raw.skin)) out.skin = raw.skin as AvatarSkin
  if (raw.outfit && outfitIds.has(raw.outfit)) out.outfit = raw.outfit as AvatarOutfit
  return out
}
