// 波形 + 光晕 + 「谁在说」 + 人脸状态同步。
// 从 app.js 的 Wave 一比一迁移（命令式，rAF 循环，不进 Vue 响应式）。
//
// 高频视觉（波形条 / 光晕 / 人脸动画）必须自己跑帧，若塞进 Vue 响应式
// 会每帧触发重渲染。它只读 voice 的电平表，把结果写进 DOM 和 face 实例。

import type { FaceHandle } from './face'
import type { VoiceClient } from './voice-client'

export type WaveMode =
  | 'idle'
  | 'listen'
  | 'think'
  | 'speak'
  | 'delegate'
  | 'decide'
  | 'interrupted'
  | 'proactive'

export interface WaveHandle {
  setMode: (m: WaveMode) => void
  pulse: (v?: number) => void
  resize: () => void
}

const WIN_MS = 80 // 显示窗：4 × 20ms
const TAU_ATTACK = 0.02 // 20ms
const TAU_RELEASE = 0.18 // 180ms

export function createWave(
  el: HTMLElement,
  halo: HTMLElement | null,
  face: FaceHandle | null,
  getVoice: () => VoiceClient | null,
): WaveHandle {
  let bars: HTMLDivElement[] = []
  let seeds: number[] = []
  let N = 0
  let mode: WaveMode = 'idle'
  let t0 = performance.now()

  let barW = 8
  let gap = 5
  let maxH = 60

  function build() {
    const w = el.clientWidth || 900
    barW = Math.max(3, Math.round(w * 0.0082))
    gap = Math.max(3, Math.round(w * 0.0056))
    maxH = Math.max(20, Math.round(w * 0.062))
    const n = Math.max(16, Math.floor((w + gap) / (barW + gap)))
    el.style.gap = gap + 'px'
    el.style.height = maxH + 'px'
    if (n === N && bars.length) return
    N = n
    el.innerHTML = ''
    bars = []
    seeds = []
    for (let i = 0; i < N; i++) {
      const b = document.createElement('div')
      b.className = 'bar'
      b.style.width = barW + 'px'
      seeds.push(Math.random())
      el.appendChild(b)
      bars.push(b)
    }
  }

  function setMode(m: WaveMode) {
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

  function pulse(v?: number) {
    updateHalo(v == null ? 0.7 : v)
  }

  function levelOf(arr: number[]): number {
    let m = 0
    for (let i = 0; i < arr.length; i++) if (arr[i] > m) m = arr[i]
    return m
  }

  function profile(i: number, n: number): number {
    const t = n === 1 ? 0 : i / (n - 1)
    const edge = Math.min(1, t / 0.12, (1 - t) / 0.12)
    const s = seeds[i] || 0.5
    const w = 0.5 + 0.5 * Math.sin(t * Math.PI * 2.4 + s * 8.0)
    return edge * (0.22 + 0.78 * w)
  }

  let env = 0
  function windowRms(arr: number[]): number {
    const n = Math.max(1, Math.round(WIN_MS / 20))
    let s = 0
    let c = 0
    for (let i = Math.max(0, arr.length - n); i < arr.length; i++) {
      s += arr[i] * arr[i]
      c++
    }
    return c ? Math.sqrt(s / c) : 0
  }

  function step(env0: number, raw: number, dtSec: number): number {
    const a = 1 - Math.exp(-dtSec / (raw > env0 ? TAU_ATTACK : TAU_RELEASE))
    return env0 + (raw - env0) * a
  }

  function renderLevel(lvl: number) {
    const v = Math.min(1, Math.max(0, lvl || 0))
    const shaped = Math.min(1, Math.pow(v, 0.7) * 1.25)
    for (let i = 0; i < bars.length; i++) {
      const b = bars[i]
      const h = Math.max(2, Math.round(shaped * profile(i, bars.length) * maxH * 2) / 2)
      b.style.height = h + 'px'
      b.style.opacity = v > 0.004 ? String(0.35 + Math.min(0.65, v * 3)) : '0.12'
    }
  }

  let lastT = 0
  function frame(now: number) {
    if (!bars.length) build()

    dt = lastT ? Math.min(0.25, (now - lastT) / 1000) : 1 / 60
    lastT = now

    const vc = getVoice()
    const amb = vc ? vc.ambientLevels() : null
    const downs = vc ? vc.downLevels() : null

    const raw = amb ? windowRms(amb) : 0
    env = step(env, raw, dt)
    renderLevel(env)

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

  function loop(now: number) {
    frame(now)
    requestAnimationFrame(loop)
  }
  requestAnimationFrame(loop)
  window.addEventListener('resize', build)

  if (new URLSearchParams(location.search).has('debug')) {
    ;(window as unknown as Record<string, unknown>).__wave = {
      env: () => env,
      rms: () => windowRms(getVoice() ? getVoice()!.ambientLevels() : []),
      halo: () => haloLevel,
      rmsOf: windowRms,
      step,
      tau: () => ({ attack: TAU_ATTACK, release: TAU_RELEASE, winMs: WIN_MS }),
    }
  }

  return { setMode, pulse, resize: build }
}
