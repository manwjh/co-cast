// 与后端契约对齐的 TS 类型。
//
// 字段以 server.py `_snapshot()`、audio_server.py `emit()`/`_broadcast()`、
// app.js / voice-client.js 的既有用法为准——这里只做「翻译」，不发明新接口。

// ---------------------------------------------------------------- 场次状态
// 对齐 server.py `_snapshot()` 返回的 body 字段。

export type Studio = 'talk' | 'listen'
export type TranslateDir = 'en2zh' | 'zh2en'
export type Floor = 'auto' | 'human'

export interface MediaState {
  kind: string // none / image / video / audio / link
  url: string
  title: string
  sound: boolean
  mute_ai: boolean // 主画面是主角时 AI 只看不说
}

export interface StageState {
  rev: number
  phase: string // prep / live / pause / outro ...
  muted: boolean
  work: unknown
  title: string
  subtitle: string
  scene: string
  studio: Studio
  translate: boolean
  translateDir: TranslateDir
  subtitle_ext: boolean
  floor: Floor
  voice: string
  rate: number
  agc: unknown
  media: MediaState
  rundown: unknown[]
  rundownIndex: number
  live_at: number
  prep_count: number
  hold: boolean
  version: string
  ai?: { text?: string; status?: string; since?: number } // 舞台上 AI 最后一句（跨页同步）
}

// ---------------------------------------------------------------- SSE 事件（/__events）
// 事件名由 bus.publish(ev, payload) 的 ev 决定。
// 引擎事件（asr/ai_text/ai_done/turn/translation/say/log）经
// ws.py `emit()` 同时 publish 进 SSE，观测台/控制台才能看到语音链路本身。

export type SseEventName =
  | 'state' | 'prep' | 'busy' | 'stop_play' | 'directive' | 'mic'
  | 'asr' | 'ai_text' | 'ai_done' | 'turn' | 'translation'
  | 'say' | 'log' | 'role' | 'director'

export interface SseBusyPayload {
  on: boolean
  text?: string
}

export interface SseDirectivePayload {
  name: string
  label?: string
  state?: string
}

export interface SseMicPayload {
  on: boolean
}

/** 观测台电平链路快照（SSE `levels` 事件，100ms 一帧）。 */
export interface SseLevelsPayload {
  raw?: number | null
  up?: number | null
  recv?: number | null
  out?: number | null
  spk?: number | null
  gate?: number | null
  // 上下行 20ms 峰值增量：[[epoch_ms, min, max], ...]，int16 原值。
  // 和电平同事件采样，观测台据此画出「什么时候有声」。
  wave?: { up?: number[][]; down?: number[][] }
}

// ---------------------------------------------------------------- WS 下行事件（/ws）
// 对齐 audio_server.py `emit(...)` / `_broadcast(...)` 的 type 字段。

export interface AsrEvent {
  type: 'asr'
  text: string
  final: boolean
  filler?: boolean
  who?: string
  known?: boolean
  label?: string
}

export interface AiTextEvent {
  type: 'ai_text'
  text: string
}

// protocol v2 response.canceled.truncated_text：只保留已播前缀，替换
// 页面上“生成了但没播出去”的 AI 文本。
export interface AiCutEvent {
  type: 'ai_cut'
  text: string
}

export interface AiDoneEvent {
  type: 'ai_done'
  canceled?: boolean
  timeout?: boolean
  empty?: boolean
}

export interface TurnEvent {
  type: 'turn'
  state: string
  /** 'proactive' = 主动递话/自述（不是应答王哥）。 */
  reason?: string
}

/** 引擎语义相位（session.state.phase）：listening / responding / awaiting。 */
export interface PhaseEvent {
  type: 'phase'
  phase: string
}

/** RTC 决策层的一瞬：她听了、想了、决定不接话（none）。 */
export interface DecideEvent {
  type: 'decide'
  state: string
}

/** 王哥打断了她的话（response.canceled）。 */
export interface InterruptedEvent {
  type: 'interrupted'
}

export interface TranslationEvent {
  type: 'translation'
  text?: string
  final?: boolean
}

export interface RoleEvent {
  type: 'role'
  leader: boolean
}

export interface DirectiveEvent {
  type: 'directive'
  name: string
  label?: string
  state?: string
}

export interface BusyEvent {
  type: 'busy'
  on: boolean
  text?: string
}

export interface SubtitleEvent {
  type: 'subtitle'
  text: string
}

export interface MicEvent {
  type: 'mic'
  on: boolean
}

export interface MutedEvent {
  type: 'muted'
  on: boolean
}

export interface LogEvent {
  type: 'log'
  level: string
  msg: string
}

/** 导演/委托（DSH 第二脑）活动事件（SSE `director`）。 */
export interface DirectorEvent {
  type: 'director'
  purpose: string // prep / vision / delegate / ask / ...
  state: 'start' | 'ok' | 'timeout' | 'cancelled' | 'empty' | 'failed'
  ms?: number
  chars?: number
  msg?: string
}

export type StageEvent =
  | AsrEvent
  | AiTextEvent
  | AiCutEvent
  | AiDoneEvent
  | TurnEvent
  | PhaseEvent
  | DecideEvent
  | InterruptedEvent
  | TranslationEvent
  | RoleEvent
  | DirectiveEvent
  | BusyEvent
  | SubtitleEvent
  | MicEvent
  | MutedEvent
  | LogEvent
  | DirectorEvent
  | { type: 'say'; text: string; [k: string]: unknown }
  | { type: 'config_ack'; mic: number; [k: string]: unknown }
  | { type: 'stop_play' }

// ---------------------------------------------------------------- 准备材料（/__prep）

export interface PrepRow {
  [k: string]: unknown
}

// ---------------------------------------------------------------- 通用 HTTP 包装

export interface JsonResp<T = unknown> {
  ok: boolean
  data?: T
  error?: string
}
