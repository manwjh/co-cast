import type { MotionEvent } from '@/api/types'

const MAX_MOTION_AGE_S = 120

export function createMotionGate() {
  let sessionId = ''
  let currentTurn = 0
  let accepted = false

  return {
    reset() {
      sessionId = ''
      currentTurn = 0
      accepted = false
    },
    setSession(id: string) {
      const next = id.trim()
      if (!next || next === sessionId) return
      sessionId = next
      currentTurn = 0
      accepted = false
    },
    start(turnId?: number) {
      if (!turnId || turnId <= 0) return
      currentTurn = turnId
      accepted = false
    },
    accept(event: MotionEvent, now = Date.now() / 1000) {
      if (!sessionId || event.session_id !== sessionId) return false
      if (!currentTurn || event.turn_id !== currentTurn || accepted) return false
      if (!Number.isFinite(event.issued_at) || event.issued_at > now + 5) return false
      if (now - event.issued_at > MAX_MOTION_AGE_S) return false
      accepted = true
      return true
    },
  }
}

export type MotionGate = ReturnType<typeof createMotionGate>
