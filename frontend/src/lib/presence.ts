// 半拍的「在场感」：光晕 + 「谁在说」 + 头像状态同步。
//
// 它不画音频显示。音量是 audio-display 的职责，而且必须按来源分开：
// 王哥的窗口画麦克风，半拍的窗口画她自己的播放。这里只做状态语义：
// RTC 决策（think / speak / listen / …）→ 头像，电平只用来驱动光晕
// 和判断「现在是不是王哥在说」。
//
// 命令式 rAF 循环，不进 Vue 响应式；一个页面只挂一个实例。

import type { FaceHandle } from './face'
import type { VoiceClient } from './voice-client'
import { rmsOf, step } from './audio-display'

export type PresenceMode =
  | 'idle'
  | 'listen'
  | 'think'
  | 'speak'
  | 'delegate'
  | 'decide'
  | 'interrupted'
  | 'proactive'

export interface PresenceHandle {
  setMode: (m: PresenceMode) => void
  destroy: () => void
}

export function createPresence(
  halo: HTMLElement | null,
  face: FaceHandle | null,
  getVoice: () => VoiceClient | null,
): PresenceHandle {
  let mode: PresenceMode = 'idle'
  let t0 = performance.now()

  function setMode(m: PresenceMode) {
    if (m !== mode) {
      mode = m
      t0 = performance.now()
    }
  }

  let haloLevel = 0.12
  let dt = 1 / 60
  function updateHalo(v: number) {
    const decay = Math.pow(0.93, dt / 0.033)
    haloLevel = Math.max(haloLevel * decay, Math.min(1, v || 0))
    const p = haloLevel
    if (halo) {
      halo.style.opacity = (0.16 + p * 0.84).toFixed(3)
      halo.style.transform = 'scale(' + (0.72 + p * 0.58).toFixed(3) + ')'
    }
    document.body.style.setProperty('--lvl', p.toFixed(3))
  }

  let hostSpeakUntil = 0
  function hostSpeaking(now: number, lv: number): boolean {
    if (lv > 0.035) hostSpeakUntil = now + 700
    return now < hostSpeakUntil
  }
  function who(w: string) {
    if (document.body.dataset.who !== w) document.body.dataset.who = w
  }

  function levelOf(arr: number[]): number {
    let m = 0
    for (let i = 0; i < arr.length; i++) if (arr[i] > m) m = arr[i]
    return m
  }

  let env = 0
  let lastT = 0
  function frame(now: number) {
    dt = lastT ? Math.min(0.25, (now - lastT) / 1000) : 1 / 60
    lastT = now

    const vc = getVoice()
    const amb = vc ? vc.ambientLevels() : null
    const downs = vc ? vc.downLevels() : null

    const raw = amb ? rmsOf(amb) : 0
    env = step(env, raw, dt)

    if (mode === 'speak' && downs) {
      updateHalo(levelOf(downs) * 1.05)
      who('ai')
      face?.setState('speak')
      face?.setLevel(levelOf(downs))
      return
    }
    if (mode === 'listen' && amb) {
      updateHalo(0.1 + env * 0.45)
      who(hostSpeaking(now, env) ? 'host' : '')
      face?.setState('listen')
      return
    }
    if (mode === 'think') {
      const b = 0.5 + 0.5 * Math.sin((now - t0) / 1100)
      updateHalo(0.3 + 0.2 * b)
      who('')
      face?.setState('think')
      return
    }
    if (mode === 'delegate') {
      const b = 0.5 + 0.5 * Math.sin((now - t0) / 1400)
      updateHalo(0.22 + 0.14 * b)
      who('')
      face?.setState('delegate')
      return
    }
    if (mode === 'decide') {
      updateHalo(0.16)
      who('')
      face?.setState('decide')
      return
    }
    if (mode === 'interrupted') {
      updateHalo(0.5)
      who('')
      face?.setState('interrupted')
      return
    }
    if (mode === 'proactive') {
      const b = 0.5 + 0.5 * Math.sin((now - t0) / 700)
      updateHalo(0.4 + 0.2 * b)
      who('')
      face?.setState('proactive')
      return
    }
    updateHalo(0.1)
    who('')
    face?.setState('idle')
  }

  let raf = 0
  let alive = true
  function loop(now: number) {
    if (!alive) return
    raf = requestAnimationFrame(loop)
    frame(now)
  }
  raf = requestAnimationFrame(loop)

  function destroy() {
    alive = false
    cancelAnimationFrame(raf)
  }

  return { setMode, destroy }
}
