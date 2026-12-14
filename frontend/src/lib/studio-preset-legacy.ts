// 一次性迁移：把重构前存在浏览器里的演播室设置导进服务端预设库。
//
// 重构前灯光之外的演播室设置都落在 localStorage（机位表 / 墙面氛围 / 内层世界 / 画框），
// 只在这台机器的这个浏览器里有效。重构后真源是预设库，所以第一次进页面时把旧值导入一次，
// 导入完删掉这些键，之后不再读。
//
// 这里只做「读 + 校验 + 归一」，不碰网络：画框里的 DataURL 要先上传换成站内地址，
// 那一步由页面做（需要 fetch）。

import {
  isArtUrl,
  sanitizeShot,
  MAX_ART,
  MAX_SHOTS,
  type StudioShot,
  type StudioWall,
} from './studio-presets'

export const LEGACY_KEYS = {
  shots: 'studio.customShots',
  wall: 'studio.wallBackdrop',
  holo: 'studio.holoWorld',
  art: 'studio.wallArt',
} as const

/** 迁移完成标记：有了它就不再读旧键（哪怕旧键还在）。 */
export const LEGACY_DONE_KEY = 'studio.presetsMigrated'

export interface LegacyStorage {
  getItem(key: string): string | null
  removeItem(key: string): void
  setItem?(key: string, value: string): void
}

export interface LegacyState {
  shots: StudioShot[]
  /** 自定义上传的墙面图（id = custom）地址不可恢复，导入时丢掉。 */
  wall: StudioWall | null
  holo: string | null
  /** 画框 id → 图片；值可能是 DataURL，页面要先上传换成站内地址。 */
  art: Record<string, string>
}

const TOKEN = /^[A-Za-z0-9_-]{1,32}$/
const ART_KEY = /^[A-Za-z0-9_.-]{1,32}$/
// 旧的内置世界 id 已经不存在了：只有世界库里的 world:* 能迁移过来。
const HOLO = /^world:[A-Za-z0-9_-]{1,48}$/
/** 单张 DataURL 上限：超过就不导入（多半是坏数据）。 */
const MAX_DATA_URL = 6 * 1024 * 1024

/** 只当普通布尔用：不把参数收窄成 never，后面的 DataURL 分支才写得下去。 */
function looksLikeArtUrl(value: string): boolean {
  return isArtUrl(value)
}

function parseJson(raw: string | null): unknown {
  if (!raw) return null
  try {
    return JSON.parse(raw) as unknown
  } catch {
    return null
  }
}

export function readLegacyState(storage: LegacyStorage | null | undefined): LegacyState {
  const empty: LegacyState = { shots: [], wall: null, holo: null, art: {} }
  if (!storage) return empty

  const shots: StudioShot[] = []
  const seen = new Set<string>()
  const rawShots = parseJson(storage.getItem(LEGACY_KEYS.shots))
  if (Array.isArray(rawShots)) {
    for (const item of rawShots) {
      const shot = sanitizeShot(item)
      if (!shot || seen.has(shot.id)) continue
      seen.add(shot.id)
      shots.push(shot)
      if (shots.length >= MAX_SHOTS) break
    }
  }

  let wall: StudioWall | null = null
  const rawWall = parseJson(storage.getItem(LEGACY_KEYS.wall))
  if (rawWall && typeof rawWall === 'object' && !Array.isArray(rawWall)) {
    const item = rawWall as Record<string, unknown>
    const id = typeof item.id === 'string' ? item.id : ''
    const yaw = typeof item.yaw === 'number' && Number.isFinite(item.yaw) ? ((item.yaw % 1) + 1) % 1 : 0
    // custom 的图当时只留了 object URL，刷新即失效：这里没有地址可导，按默认墙算。
    if (TOKEN.test(id) && id !== 'custom') wall = { id, yaw }
  }

  let holo: string | null = null
  const rawHolo = storage.getItem(LEGACY_KEYS.holo)
  if (typeof rawHolo === 'string' && HOLO.test(rawHolo)) holo = rawHolo

  const art: Record<string, string> = {}
  const rawArt = parseJson(storage.getItem(LEGACY_KEYS.art))
  if (rawArt && typeof rawArt === 'object' && !Array.isArray(rawArt)) {
    for (const [key, value] of Object.entries(rawArt as Record<string, unknown>)) {
      if (Object.keys(art).length >= MAX_ART) break
      if (!ART_KEY.test(key) || typeof value !== 'string' || !value) continue
      if (looksLikeArtUrl(value)) art[key] = value
      else if (value.startsWith('data:image/') && value.length <= MAX_DATA_URL) art[key] = value
    }
  }

  return { shots, wall, holo, art }
}

export function legacyIsEmpty(state: LegacyState): boolean {
  return !state.shots.length && !state.wall && state.holo === null && !Object.keys(state.art).length
}

export function legacyDone(storage: LegacyStorage | null | undefined): boolean {
  return !!storage && storage.getItem(LEGACY_DONE_KEY) === '1'
}

/** 导入完成后调用：旧键删掉，并留下「已迁移」标记（之后不再读旧键）。 */
export function markLegacyDone(storage: LegacyStorage | null | undefined): void {
  if (!storage) return
  // 隐私模式下 storage 会抛：删不掉就留着，标记也写不上，下次再试一次导入（幂等）。
  try {
    storage.removeItem(LEGACY_KEYS.shots)
    storage.removeItem(LEGACY_KEYS.wall)
    storage.removeItem(LEGACY_KEYS.holo)
    storage.removeItem(LEGACY_KEYS.art)
    storage.setItem?.(LEGACY_DONE_KEY, '1')
  } catch {
    /* 同上 */
  }
}
