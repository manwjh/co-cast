import type { PerformanceAction } from '@/lib/studio-capabilities'

// 与后端契约对齐的 TS 类型。
//
// 字段以 app/http/stage.py `_snapshot()` / `get_state()`、
// app/turn/ws.py `emit()` 和 app/turn/core.py `_broadcast()` 的实际 JSON 为准 ——
// 这里只做「翻译」，不发明新接口。

// ---------------------------------------------------------------- 场次状态
// 对齐 `_snapshot()` 返回的 body（SSE `state` 事件）；GET /__state 外面还包一层
// StateEnvelope，见下。

export type Studio = 'talk' | 'listen'
export type TranslateDir = 'en2zh' | 'zh2en'
export type Floor = 'auto' | 'human'

export interface MediaState {
  kind: string // none / image / video / embed（app/state.py 的 MEDIA_KINDS）
  url: string
  title: string
  sound: boolean
  mute_ai: boolean // 主画面是主角时 AI 只看不说
}

/** 3D 主播形象。id 与 lib/avatar-presets.ts、舞台页的预设一一对应。 */
export interface AvatarState {
  body: string
  skin: string
  outfit: string
}

export interface StageState {
  rev: number
  phase: string // app/state.py 的 PHASES：prep / live / pause / end
  muted: boolean
  work: unknown
  title: string
  subtitle: string
  scene: string // app/state.py 的 SCENES：intro / solo / dual / ai / card / blank / media / outro
  studio: Studio
  translate: boolean
  translateDir: TranslateDir
  subtitle_ext: boolean
  floor: Floor
  voice: string
  rate: number
  agc: boolean
  /** 3D 主播形象（人设卡上的体型/肤色/服装）。旧快照可能没有。 */
  avatar?: AvatarState
  /** 导演台点名的音源（设备 label，空 = 没点名，由舞台页自动挑）。 */
  micDevice?: string
  media: MediaState
  rundown: unknown[]
  rundownIndex: number
  /** 舞台卡片当前序号（0 起，页面视觉态，live.py card <n|next|prev> 翻）。 */
  cardIndex?: number
  live_at: number
  prep_count: number
  hold: boolean
  version: string
  ai?: { text?: string; status?: string; since?: number } // 舞台上 AI 最后一句（跨页同步）
}

/**
 * GET /__state 的外层信封：`state` 是 `_snapshot()` 同款字段的子集，
 * rev 只在信封上（`state.rev` 不存在）。
 */
export interface StateEnvelope {
  rev: number
  cid: string
  state: Partial<StageState>
  ts: number
}

/** POST /__state 只回 rev（合并写入，不回整份快照）。 */
export interface StateWriteResp {
  rev: number
}

/** POST /__stage 回整份舞台态，前端据此就地更新。 */
export interface StageWriteResp {
  ok: boolean
  state: Partial<StageState>
  rev: number
}

// ---------------------------------------------------------------- SSE 事件（/__events）
// 事件名由 bus.publish(ev, payload) 的 ev 决定。
// 引擎事件（asr/ai_text/ai_done/turn/translation/say/log）经
// ws.py `emit()` 同时 publish 进 SSE，观测台/控制台才能看到语音链路本身。

export type SseEventName =
  | 'state' | 'prep' | 'busy' | 'stop_play' | 'directive' | 'mic' | 'levels'
  | 'asr' | 'ai_text' | 'ai_done' | 'turn' | 'translation'
  | 'say' | 'log' | 'role' | 'director' | 'motion'

export interface SseBusyPayload {
  on: boolean
  text?: string
  mode?: 'open' | 'end'
  steps?: string[]
  step?: number
  note?: string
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
  ngate?: number | null // 静音门的瞬时占空比（app/http/voice.py 的 levels 推送）
  // 上下行 20ms 峰值增量：[[epoch_ms, min, max], ...]，int16 原值。
  // 和电平同事件采样，观测台据此画出「什么时候有声」。
  wave?: { up?: number[][]; down?: number[][] }
}

// ---------------------------------------------------------------- WS 下行事件（/ws）
// 对齐 app/turn/ws.py `emit(...)` 与 app/turn/core.py `_broadcast(...)` 的 type 字段。

export interface AsrEvent {
  type: 'asr'
  text: string
  final: boolean
  filler?: boolean
  who?: string | null // OPEN 归属（聆听）没有具体人名
  known?: boolean
  label?: string
  basis?: string // 归属依据，show/attribution.py 的 as_event()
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
  turn_id?: number
  canceled?: boolean
  timeout?: boolean
  empty?: boolean
}

export interface TurnEvent {
  type: 'turn'
  state: string
  turn_id?: number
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
  /** 过程卡：步骤名 + 当前步（0 起）。收播这种长动作靠它让人看见进度。 */
  mode?: 'open' | 'end'
  steps?: string[]
  step?: number
  /** 当前步的脚注，比如「写完了，正在归档」。 */
  note?: string
}

export interface SubtitleEvent {
  type: 'subtitle'
  text: string
}

export interface MicEvent {
  type: 'mic'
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
  purpose: string // prep / vision / delegate / ask / motion / ...
  state: 'start' | 'ok' | 'timeout' | 'cancelled' | 'empty' | 'failed'
  ms?: number
  chars?: number
  /** 这次问的是什么（委托内容 / 准备分节名）。调用方没给就不带。 */
  task?: string
  /** 结论原文（ok 事件带；超长时服务端截断，chars 仍是全文字数）。 */
  text?: string
  msg?: string
}

/** 动作导演（DSH 子 agent）动作指令（SSE `motion` 事件 payload）。驱动数字人半拍的神情/姿态。 */
export type AvatarMood = 'warm' | 'neutral' | 'serious' | 'excited' | 'curious' | 'empathetic'
export type AvatarHead = 'nod' | 'shake' | 'tilt' | 'neutral'

/** 与 SseLevelsPayload 同理：SSE 事件名 `motion` 即类型，payload 不带 type 字段。 */
export interface MotionEvent {
  session_id: string
  turn_id: number
  issued_at: number
  sequence?: PerformanceAction[]
  /** 指令来源：'mcp' = 外部工具调用（不要求对上当前回合）；缺省 = DSH 动作导演。 */
  source?: string
  /** 直接下发一个语义动作（stand / walk / turn / bow / salute）。 */
  semantic?: string
  /** 停掉正在跑的表演并交还控制权。 */
  stop?: boolean
  mood: AvatarMood
  head: AvatarHead
  /** 手臂手势幅度 0~1 */
  arms: number
  /** 微笑幅度 0~1 */
  smile: number
  /** 眉部动作 0~1（挑眉/思考） */
  brows: number
  /** 一句话原因，供后台观测 */
  reason?: string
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
  | LogEvent
  | DirectorEvent
  | { type: 'say'; text: string; [k: string]: unknown }
  | { type: 'config_ack'; mic: number; [k: string]: unknown }
  | { type: 'stop_play' }

// ---------------------------------------------------------------- 准备材料（/__prep）

export interface PrepRow {
  who?: string
  text?: string
  kind?: string
  name?: string
  note?: string
  done?: boolean
  t?: number
  [k: string]: unknown
}

/** GET /__prep 的返回：带场次抬头 + 增量行 + 最新游标。 */
export interface PrepSnapshot {
  sid: string
  title: string
  subtitle: string
  topics: string[]
  category: string
  rows: PrepRow[]
  total: number
  last: number
}

// ---------------------------------------------------------------- 通用 HTTP 包装

export interface JsonResp<T = unknown> {
  ok: boolean
  data?: T
  error?: string
}
