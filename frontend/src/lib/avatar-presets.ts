// 3D 主播形象的预设清单：导演台的人设卡和舞台页共用同一套 id。
//
// 故意不 import three / studio-avatar：导演台只是为了一个模型下拉框，
// 没必要把 3D 引擎和模型加载器打进控制台的包里。

import { ROCKETBOX_MODELS } from './rocketbox-presets'

/**
 * 形象模型（整份 GLB）。形象只有这一个槽位：换模型 = 换一个数字人，
 * 重新加载骨架、重新绑动画。体型/肤色/服装的差异由模型本身覆盖，不再程序化改。
 *
 * 加模型 = 往 AVATAR_MODELS 里加一项 + 把 GLB 放进 public/avatars，舞台是热换，
 * 不刷新页面。换异骨架的模型要重跑 frontend/scripts/bake_ual_clips.py，否则动画绑不上。
 */
export type AvatarModel =
  | 'default' | 'brunette-t' | 'mpfb' | 'avaturn' | 'avatarsdk'
  | (typeof ROCKETBOX_MODELS)[number]['id']

/**
 * 模型分级：换模型前先按「统一到什么程度」分档，导演台默认只放前两档。
 *   native        —— 骨架/朝向/髋骨/表情都对齐 RPM 约定，动画可直接复用。
 *   adapted       —— 契约（20 骨 + 9 表情）通过，但 rest 朝向或髋骨单位没对齐，靠运行时换算救场。
 *   experimental  —— 契约不全或未验证，默认不展示（契约校验会拒收，不会真上台）。
 */
export type AvatarTier = 'native' | 'adapted' | 'experimental'

export interface AvatarCapabilities {
  /** rest 朝向是否与 RPM/Mixamo 一致（false = 靠片段标定救场，极端动作不自然）。 */
  restAligned: boolean
  /** 髋骨局部位置是否米制非零（false = 位移在父节点上，运行时按父链缩放换算）。 */
  metricHips: boolean
  /** 9 个必选表情通道是否齐全（契约已强制，此字段是展示用）。 */
  faceRigged: boolean
}

export interface AvatarModelOption {
  id: AvatarModel
  name: string
  /** 模型地址（public 下）。 */
  url: string
  /** 骨架系；只有同系才能直接复用现有 UAL / Mixamo 动画。 */
  rig: 'rpm'
  tier: AvatarTier
  capabilities: AvatarCapabilities
  hint: string
}

/** 与 RPM/Mixamo 完全对齐：动画/标定零换算。 */
const NATIVE_CAPS: AvatarCapabilities = { restAligned: true, metricHips: true, faceRigged: true }
/** 契约通过但朝向/髋骨单位没对齐：运行时换算救场，极端动作可能不自然。 */
const ADAPTED_CAPS: AvatarCapabilities = { restAligned: false, metricHips: false, faceRigged: true }

export const AVATAR_MODELS: AvatarModelOption[] = [
  {
    id: 'default',
    name: '半拍（默认）',
    url: '/avatars/brunette.glb',
    rig: 'rpm',
    tier: 'native',
    capabilities: NATIVE_CAPS,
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
    tier: 'native',
    capabilities: NATIVE_CAPS,
    hint: '同一张脸的 T-pose 版 · 2.8 MB，最轻',
  },
  {
    id: 'mpfb',
    name: 'MakeHuman 女',
    url: '/avatars/mpfb.glb',
    rig: 'rpm',
    tier: 'native',
    capabilities: NATIVE_CAPS,
    hint: 'CC0 · 写实，36 MB 首载偏重',
  },
  {
    id: 'avaturn',
    name: '职业装女',
    url: '/avatars/avaturn.glb',
    rig: 'rpm',
    tier: 'native',
    capabilities: NATIVE_CAPS,
    hint: 'Avaturn · 西装写实，13 MB',
  },
  {
    id: 'avatarsdk',
    name: '休闲男',
    url: '/avatars/avatarsdk.glb',
    rig: 'rpm',
    tier: 'native',
    capabilities: NATIVE_CAPS,
    hint: 'MetaPerson · T恤牛仔，12 MB',
  },
  // Rocketbox 110 人（儿童已移除）：MIT，转换后每人 7–10 MB；骨架已改名但 rest 朝向未重定向，
  // 髋骨局部为 0（位移在父节点上），靠运行时换算救场 → adapted。
  ...ROCKETBOX_MODELS.map((m) => ({
    id: m.id,
    name: m.name,
    url: m.url,
    rig: 'rpm' as const,
    tier: 'adapted' as const,
    capabilities: ADAPTED_CAPS,
    hint: 'Rocketbox · MIT',
  })),
]

/** 导演台默认只展示 native + adapted；experimental 需显式打开（传完整 tier 列表）。 */
export function visibleAvatarModels(tiers: AvatarTier[] = ['native', 'adapted']): AvatarModelOption[] {
  return AVATAR_MODELS.filter((m) => tiers.includes(m.tier))
}

/** 按 id 查模型；不认识的 id 返回 null——不静默兜底成默认，让调用方如实反映。 */
export function resolveAvatarModel(id?: string | null): AvatarModelOption | null {
  if (!id) return null
  return AVATAR_MODELS.find((x) => x.id === id) ?? null
}

/** 一张人设卡上的形象：只有一个 model 槽位。model 存原始 id（可能是已下架 / 手改的未知 id）。 */
export interface AvatarLook {
  model: string
}

export const DEFAULT_AVATAR_LOOK: AvatarLook = {
  model: 'default',
}

/** 服务端存的是半张卡（旧版可能带 body/skin/outfit，这里忽略）；model 只做格式清洗，
 *  不认识的 id 保留原样——导演台如实显示，而不是静默回落默认。 */
export function normalizeAvatarLook(
  raw?: Partial<Record<keyof AvatarLook, string>> | null,
): AvatarLook {
  const out: AvatarLook = { ...DEFAULT_AVATAR_LOOK }
  if (!raw) return out
  const model = (raw.model || '').trim()
  if (model && /^[A-Za-z0-9_-]{1,32}$/.test(model)) out.model = model
  return out
}
