// 3D 主播形象的预设清单：导演台的人设卡和舞台页共用同一套 id。
//
// 故意不 import three / studio-avatar：导演台只是为了三个下拉框，
// 没必要把 3D 引擎和模型加载器打进控制台的包里。

export type AvatarBody = 'standard' | 'tall' | 'petite' | 'athletic'
export type AvatarSkin = 'fair' | 'natural' | 'tan' | 'deep'
export type AvatarOutfit =
  | 'studio' | 'classic' | 'jk' | 'scholar' | 'casual' | 'formal' | 'sport'

export interface AvatarOption<T extends string> {
  id: T
  name: string
  hint: string
}

/** 一张人设卡上的形象：三个维度都是预设 id。 */
export interface AvatarLook {
  body: AvatarBody
  skin: AvatarSkin
  outfit: AvatarOutfit
}

export const DEFAULT_AVATAR_LOOK: AvatarLook = {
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
  if (raw.body && bodyIds.has(raw.body)) out.body = raw.body as AvatarBody
  if (raw.skin && skinIds.has(raw.skin)) out.skin = raw.skin as AvatarSkin
  if (raw.outfit && outfitIds.has(raw.outfit)) out.outfit = raw.outfit as AvatarOutfit
  return out
}
