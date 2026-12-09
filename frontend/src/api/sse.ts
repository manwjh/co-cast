// SSE 客户端：订阅 /__events，按事件名分发。
// EventSource 自带重连；首帧快照之外的状态可用 HTTP /__state 兜底。

import type {
  AsrEvent,
  AiTextEvent,
  AiCutEvent,
  AiDoneEvent,
  TurnEvent,
  PhaseEvent,
  DecideEvent,
  TranslationEvent,
  SseBusyPayload,
  SseDirectivePayload,
  SseLevelsPayload,
  SseMicPayload,
  StageState,
  DirectorEvent,
  MotionEvent,
} from './types'

export interface SseHandlers {
  state?: (s: StageState) => void
  prep?: (p: { count: number }) => void
  busy?: (b: SseBusyPayload) => void
  directive?: (d: SseDirectivePayload) => void
  mic?: (m: SseMicPayload) => void
  micDevice?: (e: { label?: string }) => void
  levels?: (l: SseLevelsPayload) => void
  stopPlay?: () => void
  // 语音引擎事件（经 ws.py emit 同时 publish 进 SSE）
  asr?: (e: AsrEvent) => void
  aiText?: (e: AiTextEvent) => void
  aiCut?: (e: AiCutEvent) => void
  aiDone?: (e: AiDoneEvent) => void
  turn?: (e: TurnEvent) => void
  phase?: (e: PhaseEvent) => void
  decide?: (e: DecideEvent) => void
  interrupted?: () => void
  translation?: (e: TranslationEvent) => void
  say?: (e: { text?: string; [k: string]: unknown }) => void
  log?: (e: { level?: string; msg?: string }) => void
  role?: (e: { leader?: boolean }) => void
  director?: (e: DirectorEvent) => void
  motion?: (e: MotionEvent) => void
  onopen?: () => void
  onerror?: () => void
}

/** 订阅 SSE。返回一个取消函数。 */
export function connectSse(h: SseHandlers): () => void {
  if (typeof window === 'undefined' || !('EventSource' in window)) {
    return () => {}
  }
  const es = new EventSource('/__events')

  const on = (name: string, fn: (d: unknown) => void) => {
    es.addEventListener(name, (e: Event) => {
      const me = e as MessageEvent
      let data: unknown = null
      try {
        data = JSON.parse(me.data)
      } catch {
        data = me.data
      }
      fn(data)
    })
  }

  if (h.state) on('state', (d) => h.state?.(d as StageState))
  if (h.prep) on('prep', (d) => h.prep?.(d as { count: number }))
  if (h.busy) on('busy', (d) => h.busy?.(d as SseBusyPayload))
  if (h.directive) on('directive', (d) => h.directive?.(d as SseDirectivePayload))
  if (h.mic) on('mic', (d) => h.mic?.(d as SseMicPayload))
  if (h.micDevice) on('mic_device', (d) => h.micDevice?.(d as { label?: string }))
  if (h.levels) on('levels', (d) => h.levels?.(d as SseLevelsPayload))
  on('stop_play', () => h.stopPlay?.())
  if (h.asr) on('asr', (d) => h.asr?.(d as AsrEvent))
  if (h.aiText) on('ai_text', (d) => h.aiText?.(d as AiTextEvent))
  if (h.aiCut) on('ai_cut', (d) => h.aiCut?.(d as AiCutEvent))
  if (h.aiDone) on('ai_done', (d) => h.aiDone?.(d as AiDoneEvent))
  if (h.turn) on('turn', (d) => h.turn?.(d as TurnEvent))
  if (h.phase) on('phase', (d) => h.phase?.(d as PhaseEvent))
  if (h.decide) on('decide', (d) => h.decide?.(d as DecideEvent))
  if (h.interrupted) on('interrupted', () => h.interrupted?.())
  if (h.translation) on('translation', (d) => h.translation?.(d as TranslationEvent))
  if (h.say) on('say', (d) => h.say?.(d as { text?: string; [k: string]: unknown }))
  if (h.log) on('log', (d) => h.log?.(d as { level?: string; msg?: string }))
  if (h.role) on('role', (d) => h.role?.(d as { leader?: boolean }))
  if (h.director) on('director', (d) => h.director?.(d as DirectorEvent))
  if (h.motion) on('motion', (d) => h.motion?.(d as MotionEvent))
  if (h.onopen) es.onopen = () => h.onopen?.()
  if (h.onerror) es.onerror = () => h.onerror?.()

  return () => es.close()
}
