// HTTP 客户端：统一 fetch 封装，cache: 'no-store'。
// 本地工具刷新就该是新状态，不允许浏览器缓存。

import type {
  Card,
  PrepSnapshot,
  StageWriteResp,
  StateEnvelope,
  StateWriteResp,
} from './types'

async function jsonFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { cache: 'no-store', ...init })
  if (!res.ok) {
    throw new Error(`${path} → HTTP ${res.status}`)
  }
  // /__state?since= 命中时回 204：没有正文，不是错误
  if (res.status === 204) return null as T
  return (await res.json()) as T
}

function postJson<T>(path: string, body: unknown): Promise<T> {
  return jsonFetch<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

/** 后端 HTTP 端点集合。返回类型按需泛型化，页面侧各自收窄。 */
export const api = {
  // 场次状态：GET 外面有一层信封，state 字段才是舞台状态
  getState: () => jsonFetch<StateEnvelope>('/__state'),
  // since 命中时后端回 204（无 body），调用方需自己处理空响应
  getStateSince: (rev: number) => jsonFetch<StateEnvelope | null>(`/__state?since=${rev}`),
  postState: (body: unknown) => postJson<StateWriteResp>('/__state', body),
  postStage: (body: unknown) => postJson<StageWriteResp>('/__stage', body),
  postNewshow: (body: unknown) => postJson<unknown>('/__newshow', body),
  postRestart: (body: unknown) => postJson<unknown>('/__restart', body),
  postRundown: (body: unknown) => postJson<unknown>('/__rundown', body),
  postYield: (body: unknown) => postJson<unknown>('/__yield', body),

  // 工作 / 准备
  getWork: () => jsonFetch<unknown>('/__work'),
  postWork: (body: unknown) => postJson<unknown>('/__work', body),
  getPrep: (since?: number) =>
    jsonFetch<PrepSnapshot>(since != null ? `/__prep?since=${since}` : '/__prep'),
  postPrep: (body: unknown) => postJson<{ ok: boolean; count: number }>('/__prep', body),
  postReply: (body: unknown) => postJson<unknown>('/__reply', body),

  // 只读
  getSummary: () => jsonFetch<unknown>('/__summary'),
  getCards: () => jsonFetch<{ cards: Card[] }>('/__cards'),
  getMeta: () => jsonFetch<unknown>('/__meta'),
  getSessions: () => jsonFetch<unknown>('/__sessions'),

  // 素材 / 上传
  postUpload: (body: unknown) => postJson<unknown>('/__upload', body),
  postMedia: (body: unknown) => postJson<unknown>('/__media', body),
  postLink: (body: unknown) => postJson<unknown>('/__link', body),
  postTouch: (body: unknown) => postJson<unknown>('/__touch', body),
}
