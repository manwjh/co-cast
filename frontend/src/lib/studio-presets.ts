// 演播室预设：三层控制里 L1 的真源在服务端（app/studio_presets.py）。
//
// 预设库存演播室（全局）：灯光 / 墙面氛围 / 内层世界 / 机位表 / 画框；
// 场次只记「选了哪一套」。这里只放类型与纯计算（不碰 three、不碰 DOM），
// 页面负责取送与落地；单测编译后直接跑。

export interface StudioShotView {
  position: [number, number, number]
  target: [number, number, number]
  fov: number
}

export interface StudioShot {
  id: string
  name: string
  view: StudioShotView
}

export interface StudioWall {
  /** 预设贴图 id；自定义上传的图用 custom，地址在 url。 */
  id: string
  /** 水平旋转，0..1 一圈。 */
  yaw: number
  url?: string
}

export interface StudioPreset {
  id: string
  name: string
  light: string
  wall: StudioWall
  /** 内层世界 id；null = 关闭。 */
  holo: string | null
  shots: StudioShot[]
  /** 画框 id → 站内 /media/ 或 http(s) 图片地址。 */
  art: Record<string, string>
}

export type StudioPresetPatch = Partial<Pick<StudioPreset, 'light' | 'wall' | 'holo' | 'shots' | 'art'>>

export interface StudioPresetSnapshot {
  rev: number
  presets: StudioPreset[]
  selected: string
  live: boolean
  /** 作者世界（AI 即兴写的参数世界）；空数组 = 只有内置的 city / desert 与 GLB。 */
  holoWorlds: HoloWorldDef[]
}

/** 内层世界的「作者世界」：同一个程序化引擎，换参数就是另一个地方。 */
export interface HoloWorldDef {
  id: string
  name: string
  hint: string
  kind: 'city' | 'desert' | 'glb'
  params: Record<string, unknown>
  palette?: Record<string, string>
}

export const MAX_PRESETS = 24
export const MAX_SHOTS = 32
export const MAX_ART = 16
export const MAX_NAME = 24

/** 直播中（含暂停）仍然可改的分区：内层世界、主播形象。其余一律锁住。 */
export const LIVE_SAFE_SECTIONS = ['holo', 'avatar'] as const

/** id 长度放到 64：页面生成的机位 id 是 custom-<uuid>（43 字符），不能被上限卡掉。 */
const TOKEN = /^[A-Za-z0-9_-]{1,64}$/
/** 画框 id 来自场景布局（art.portrait 这种带点号的），单独放宽。 */
const ART_KEY = /^[A-Za-z0-9_.-]{1,64}$/
const HOLO = /^(?:[a-z]{1,16}|glb:[A-Za-z0-9._:-]{1,64}|world:[A-Za-z0-9_-]{1,48})$/
const WORLD_ID = /^world:[A-Za-z0-9_-]{1,48}$/
const HEX = /^#[0-9a-fA-F]{6}$/

export function isLivePhase(phase: string | null | undefined): boolean {
  return phase === 'live' || phase === 'pause'
}

/** 直播中这个分区能不能改。服务端也强制同一口径，页面只是先别让人点。 */
export function isLiveLocked(phase: string | null | undefined, section: string): boolean {
  return isLivePhase(phase) && !(LIVE_SAFE_SECTIONS as readonly string[]).includes(section)
}

export function isArtUrl(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0 && value.length <= 2048
    && (value.startsWith('/media/') || value.startsWith('http://') || value.startsWith('https://'))
}

function isVec3(value: unknown): value is [number, number, number] {
  return Array.isArray(value) && value.length === 3
    && value.every((n) => typeof n === 'number' && Number.isFinite(n))
}

/** 视角校验：坏数据不能把相机带到 NaN 或离谱的焦段。 */
export function sanitizeShotView(raw: unknown): StudioShotView | null {
  if (!raw || typeof raw !== 'object') return null
  const view = raw as Record<string, unknown>
  if (!isVec3(view.position) || !isVec3(view.target)) return null
  const fov = view.fov
  if (typeof fov !== 'number' || !Number.isFinite(fov) || fov < 5 || fov > 150) return null
  return { position: [...view.position] as [number, number, number], target: [...view.target] as [number, number, number], fov }
}

export function sanitizeShot(raw: unknown): StudioShot | null {
  if (!raw || typeof raw !== 'object') return null
  const shot = raw as Record<string, unknown>
  const id = typeof shot.id === 'string' ? shot.id : ''
  const name = typeof shot.name === 'string' ? shot.name.trim() : ''
  const view = sanitizeShotView(shot.view)
  if (!TOKEN.test(id) || !name || !view) return null
  return { id, name: name.slice(0, MAX_NAME), view }
}

export function sanitizePreset(raw: unknown): StudioPreset | null {
  if (!raw || typeof raw !== 'object') return null
  const item = raw as Record<string, unknown>
  const id = typeof item.id === 'string' ? item.id : ''
  const name = typeof item.name === 'string' ? item.name.trim() : ''
  const light = typeof item.light === 'string' ? item.light : ''
  if (!TOKEN.test(id) || !name || !TOKEN.test(light)) return null

  const wallRaw = (item.wall ?? {}) as Record<string, unknown>
  const wallId = typeof wallRaw.id === 'string' ? wallRaw.id : ''
  const yaw = typeof wallRaw.yaw === 'number' && Number.isFinite(wallRaw.yaw) ? wallRaw.yaw : 0
  if (!TOKEN.test(wallId) || yaw < -1 || yaw > 1) return null
  const wall: StudioWall = { id: wallId, yaw }
  if (wallRaw.url !== undefined) {
    if (!isArtUrl(wallRaw.url)) return null
    wall.url = wallRaw.url
  }

  let holo: string | null = null
  if (item.holo !== null && item.holo !== undefined && item.holo !== '') {
    if (typeof item.holo !== 'string' || !HOLO.test(item.holo)) return null
    holo = item.holo
  }

  const shots: StudioShot[] = []
  if (item.shots === undefined) {
    // 旧快照可能没有这一项：按空的算。
  } else if (!Array.isArray(item.shots) || item.shots.length > MAX_SHOTS) {
    return null
  } else {
    const seen = new Set<string>()
    for (const rawShot of item.shots) {
      const shot = sanitizeShot(rawShot)
      if (!shot || seen.has(shot.id)) return null
      seen.add(shot.id)
      shots.push(shot)
    }
  }

  const art: Record<string, string> = {}
  if (item.art === undefined) {
    // 同上。
  } else if (!item.art || typeof item.art !== 'object' || Array.isArray(item.art)) {
    return null
  } else {
    const entries = Object.entries(item.art as Record<string, unknown>)
    if (entries.length > MAX_ART) return null
    for (const [key, value] of entries) {
      if (!ART_KEY.test(key) || !isArtUrl(value)) return null
      art[key] = value
    }
  }

  return { id, name: name.slice(0, MAX_NAME), light, wall, holo, shots, art }
}

/** 整份快照校验；有一条不合规就整份不认（宁可退回默认，也不半新半旧）。 */
/** 作者世界：只认 world:<slug> + 两种引擎；认不出的整条丢掉，不让页面崩在参数上。 */
export function sanitizeHoloWorld(raw: unknown): HoloWorldDef | null {
  if (!raw || typeof raw !== 'object') return null
  const item = raw as Record<string, unknown>
  const id = typeof item.id === 'string' ? item.id : ''
  if (!WORLD_ID.test(id)) return null
  const kind = item.kind === 'city' ? 'city' : item.kind === 'desert' ? 'desert' : item.kind === 'glb' ? 'glb' : null
  if (!kind) return null
  const name = typeof item.name === 'string' ? item.name.slice(0, MAX_NAME) : ''
  if (!name) return null
  const hint = typeof item.hint === 'string' ? item.hint.slice(0, 40) : ''
  const params = item.params && typeof item.params === 'object'
    ? { ...(item.params as Record<string, unknown>) }
    : {}
  const palette: Record<string, string> = {}
  if (item.palette && typeof item.palette === 'object') {
    for (const key of ['base', 'edge', 'window', 'sun']) {
      const value = (item.palette as Record<string, unknown>)[key]
      if (typeof value === 'string' && HEX.test(value)) palette[key] = value
    }
  }
  return { id, name, hint, kind, params, ...(Object.keys(palette).length ? { palette } : {}) }
}

export function sanitizeSnapshot(raw: unknown): StudioPresetSnapshot | null {
  if (!raw || typeof raw !== 'object') return null
  const snap = raw as Record<string, unknown>
  if (!Array.isArray(snap.presets) || !snap.presets.length) return null
  const presets: StudioPreset[] = []
  for (const item of snap.presets) {
    const preset = sanitizePreset(item)
    if (!preset) return null
    presets.push(preset)
  }
  const wanted = typeof snap.selected === 'string' ? snap.selected : ''
  const selected = presets.some((preset) => preset.id === wanted) ? wanted : presets[0].id
  return {
    rev: typeof snap.rev === 'number' && Number.isFinite(snap.rev) ? snap.rev : 0,
    presets,
    selected,
    live: snap.live === true,
    holoWorlds: Array.isArray(snap.holoWorlds)
      ? snap.holoWorlds.map(sanitizeHoloWorld).filter((w): w is HoloWorldDef => w !== null)
      : [],
  }
}

export function findPreset(list: readonly StudioPreset[], id: string | null | undefined): StudioPreset | null {
  if (!id) return null
  return list.find((preset) => preset.id === id) ?? null
}

/** 场次选中的那套；选中项不在了就回第一套（只读，不写回服务端）。 */
export function activePresetOf(snapshot: StudioPresetSnapshot | null): StudioPreset | null {
  if (!snapshot) return null
  return findPreset(snapshot.presets, snapshot.selected) ?? snapshot.presets[0] ?? null
}

/** 还是出厂状态：一次性导入本机旧设置时用它判断「服务端这边还没人动过」。 */
export function isPresetUntouched(preset: StudioPreset): boolean {
  return preset.light === 'neutral'
    && preset.wall.id === 'default' && !preset.wall.url && preset.wall.yaw === 0
    && preset.holo === null
    && preset.shots.length === 0
    && Object.keys(preset.art).length === 0
}

export function samePreset(a: StudioPreset | null, b: StudioPreset | null): boolean {
  if (a === b) return true
  if (!a || !b) return false
  return JSON.stringify(a) === JSON.stringify(b)
}
