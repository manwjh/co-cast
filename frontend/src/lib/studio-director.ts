import type { StudioShot } from '@/lib/studio-types'

const MIN_HOLD_MS = 4800
const SHOT_PRIORITY: Record<StudioShot, number> = {
  wide: 0,
  human: 1,
  ai: 2,
  content: 3,
  // 环视只由导播手动切换，语义导播不会请求它；占位只为补全机位表。
  orbit: 0,
}

export function createStudioDirector(onChange: (shot: StudioShot) => void) {
  let auto = true
  let held = false
  let focus: StudioShot = 'wide'
  let candidate: StudioShot | null = null
  let candidateDue = 0
  let candidatePriority = 0
  let lastChange = 0
  let programPhase = 'prep'

  function request(shot: StudioShot, delay: number) {
    if (!auto || held) return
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
    get held() { return held },
    setAuto(value: boolean) {
      auto = value
      candidate = null
      if (value) lastChange = 0
    },
    manual(shot: StudioShot) {
      auto = false
      held = false
      candidate = null
      apply(shot)
    },
    // 动作导演接管机位：只记账、不回调 onChange（调用方自己已经切过镜头，
    // 再回调一次会让相机抖两下），并且在 release() 之前语义导播不得抢机位。
    hold(shot: StudioShot) {
      held = true
      focus = shot
      candidate = null
      candidatePriority = 0
      lastChange = performance.now()
    },
    release() {
      if (!held) return
      held = false
      candidate = null
      candidatePriority = 0
      lastChange = performance.now()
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
        if (held) return
        if (auto && focus !== 'wide') apply('wide')
      }
    },
    update(now: number) {
      if (!auto || held || !candidate || now < candidateDue || now - lastChange < MIN_HOLD_MS) return
      apply(candidate)
    },
  }
}

export type StudioDirector = ReturnType<typeof createStudioDirector>
