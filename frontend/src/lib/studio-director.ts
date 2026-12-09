import type { StudioShot } from '@/lib/studio-types'

const MIN_HOLD_MS = 4800
const SHOT_PRIORITY: Record<StudioShot, number> = {
  wide: 0,
  human: 1,
  ai: 2,
  content: 3,
  dialogue: 2,
  telemetry: 4,
  exhibit: 2,
}

export function createStudioDirector(onChange: (shot: StudioShot) => void) {
  let auto = true
  let focus: StudioShot = 'wide'
  let candidate: StudioShot | null = null
  let candidateDue = 0
  let candidatePriority = 0
  let lastChange = 0
  let programPhase = 'prep'

  function request(shot: StudioShot, delay: number) {
    if (!auto) return
    if (shot === focus) {
      candidate = null
      return
    }
    const priority = SHOT_PRIORITY[shot]
    if (candidate && priority < candidatePriority) return
    candidate = shot
    candidatePriority = priority
    candidateDue = performance.now() + delay
  }

  function apply(shot: StudioShot) {
    focus = shot
    candidate = null
    candidatePriority = 0
    lastChange = performance.now()
    onChange(shot)
  }

  return {
    get auto() { return auto },
    get focus() { return focus },
    setAuto(value: boolean) {
      auto = value
      candidate = null
      if (value) lastChange = 0
    },
    manual(shot: StudioShot) {
      auto = false
      candidate = null
      apply(shot)
    },
    human() {
      if (programPhase === 'live') request('human', 900)
    },
    ai() {
      if (programPhase === 'live') request('ai', 250)
    },
    content() {
      if (programPhase === 'live') request('content', 200)
    },
    idle(hasContent: boolean) {
      if (programPhase === 'live') request(hasContent ? 'content' : 'wide', 1200)
    },
    phase(value: string) {
      programPhase = value
      if (value !== 'live') {
        candidate = null
        if (auto && focus !== 'wide') apply('wide')
      }
    },
    update(now: number) {
      if (!auto || !candidate || now < candidateDue || now - lastChange < MIN_HOLD_MS) return
      apply(candidate)
    },
  }
}

export type StudioDirector = ReturnType<typeof createStudioDirector>
