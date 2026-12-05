// 统一音频显示：一条横向「声带」。
//
// 它只做一件事：从一个电平源读最近 64 个采样，画成一排从中线向上下
// 对称伸出的竖条。**不关心这个电平来自谁** —— 麦克风还是半拍的播放，
// 由调用方通过 `levels` 决定；谁在响、画在哪个窗口，是接线的事，不是
// 这个模块的事。
//
// 尺寸：宽度默认吃满容器，可用 `width` 覆盖；高度用 `height` 或 CSS
// 变量 --ad-h 指定。条数 / 条粗 / 间距都从实际像素推导，所以同一份
// 模块可以放进王哥的视频窗、半拍的面板、角落小窗，不用改代码。
//
// 高频视觉（60fps 写 DOM）不进 Vue 响应式；一个页面可以挂多个实例，
// 每个实例只读自己的电平源，互不干扰。

export type AudioLevelSource = () => number[] | null

export interface AudioDisplayOptions {
  /** 电平快照，最新的采样在数组末尾。返回 null 视作静音。 */
  levels: AudioLevelSource
  /** 调试用名字；?debug 下可通过 window.__audio.meters 找到它。 */
  name?: string
  /** 读屏标签。 */
  label?: string
  /** 电平增益：把不同来源拉到同一视觉尺度（麦克风 / 播放的原始幅度不同）。 */
  gain?: number
  /** 宽度；数字按 px。缺省吃满容器。 */
  width?: number | string
  /** 高度；数字按 px。缺省取 CSS 的 --ad-h / 28px。 */
  height?: number | string
  /** 靠哪边对齐。 */
  align?: 'left' | 'center' | 'right'
  /** 条粗范围（px）。 */
  minBar?: number
  maxBar?: number
  /** 电平曲线指数；0.7 让小音量也看得见。 */
  gamma?: number
}

export interface AudioDisplayHandle {
  el: HTMLElement
  name: string
  setSource: (fn: AudioLevelSource) => void
  setGain: (g: number) => void
  setSize: (size: { width?: number | string; height?: number | string }) => void
  /** 测试 / 预览用：钉住一个电平，不读真实来源。传 null 恢复。 */
  setDebugLevel: (v: number | null) => void
  /** 当前平滑后的电平（0..1）。 */
  level: () => number
  resize: () => void
  destroy: () => void
  _draw: (now: number) => void
}

const TAU_ATTACK = 0.02 // 20ms
const TAU_RELEASE = 0.18 // 180ms
const WIN_SAMPLES = 4 // 显示窗：最近 4 个采样
const IDLE_EPS = 0.004

/** 最近 WIN_SAMPLES 个采样的 RMS（不是峰值保持）。 */
export function rmsOf(arr: ArrayLike<number>): number {
  const n = Math.max(1, Math.min(WIN_SAMPLES, arr.length))
  let s = 0
  for (let i = arr.length - n; i < arr.length; i++) s += arr[i] * arr[i]
  return Math.sqrt(s / n)
}

/** 电平包络：升得快、落得慢，跟人说话一个脾气。 */
export function step(env0: number, raw: number, dtSec: number): number {
  const a = 1 - Math.exp(-dtSec / (raw > env0 ? TAU_ATTACK : TAU_RELEASE))
  return env0 + (raw - env0) * a
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v))
}

function cssSize(v: number | string | undefined): string {
  if (v == null) return ''
  return typeof v === 'number' ? v + 'px' : v
}

interface AudioDebug {
  rmsOf: typeof rmsOf
  step: typeof step
  tau: () => { attack: number; release: number; winSamples: number }
  meters: AudioDisplayHandle[]
}

let debugRegistry: AudioDebug | null = null

function registerDebug(h: AudioDisplayHandle) {
  if (!new URLSearchParams(location.search).has('debug')) return
  if (!debugRegistry) {
    debugRegistry = {
      rmsOf,
      step,
      tau: () => ({ attack: TAU_ATTACK, release: TAU_RELEASE, winSamples: WIN_SAMPLES }),
      meters: [],
    }
    ;(window as unknown as Record<string, unknown>).__audio = debugRegistry
  }
  debugRegistry.meters.push(h)
}

export function mountAudioDisplay(
  host: HTMLElement | null,
  opts: AudioDisplayOptions,
): AudioDisplayHandle | null {
  if (!host) return null
  const el = host
  el.classList.add('audio-display')
  el.dataset.align = opts.align || 'left'
  el.setAttribute('role', 'img')
  el.setAttribute('aria-label', opts.label || '音频电平')
  el.innerHTML = ''

  let source = opts.levels
  let gain = opts.gain == null ? 1 : opts.gain
  const gamma = opts.gamma == null ? 0.7 : opts.gamma
  const minBar = opts.minBar == null ? 2 : opts.minBar
  const maxBar = opts.maxBar == null ? 7 : opts.maxBar

  let bars: HTMLDivElement[] = []
  let seeds: number[] = []
  let N = 0
  let barW = 4
  let gap = 3
  let usableH = 22

  function applySize() {
    if (opts.width !== undefined) el.style.width = cssSize(opts.width)
    if (opts.height !== undefined) {
      const h = cssSize(opts.height)
      el.style.height = h
      el.style.setProperty('--ad-h', h)
    }
  }

  function build() {
    const w = el.clientWidth
    if (!w) return
    const h = el.clientHeight || 28
    usableH = Math.max(6, h - 2)
    barW = Math.round(clamp(minBar, usableH * 0.18, maxBar))
    gap = Math.max(2, Math.round(barW * 0.8))
    const n = Math.round(clamp(6, (w + gap) / (barW + gap), 240))
    el.style.gap = gap + 'px'
    if (n === N && bars.length) return
    N = n
    el.innerHTML = ''
    bars = []
    seeds = []
    for (let i = 0; i < N; i++) {
      const b = document.createElement('div')
      b.className = 'ad-bar'
      b.style.width = barW + 'px'
      seeds.push(Math.random())
      el.appendChild(b)
      bars.push(b)
    }
  }

  // 两端的条短一点，中间高：一条有形状的声带，不是一堵墙。
  function profile(i: number, n: number): number {
    const t = n === 1 ? 0 : i / (n - 1)
    const edge = Math.min(1, t / 0.12, (1 - t) / 0.12)
    const s = seeds[i] || 0.5
    const w = 0.5 + 0.5 * Math.sin(t * Math.PI * 2.4 + s * 8.0)
    return edge * (0.22 + 0.78 * w)
  }

  function render(env: number) {
    const v = clamp(env, 0, 1)
    const shaped = Math.min(1, Math.pow(v, gamma) * 1.25)
    const idle = v <= IDLE_EPS
    for (let i = 0; i < bars.length; i++) {
      const b = bars[i]
      const hgt = idle ? 2 : Math.max(2, Math.round(shaped * profile(i, bars.length) * usableH))
      b.style.height = hgt + 'px'
      b.style.opacity = idle ? '0.14' : String(0.35 + Math.min(0.65, v * 3))
    }
  }

  let env = 0
  let debugLevel: number | null = null
  let lastT = 0
  let raf = 0
  let alive = true

  function frame(now: number) {
    if (!bars.length) build()
    const dt = lastT ? Math.min(0.25, (now - lastT) / 1000) : 1 / 60
    lastT = now
    // 看不见就不画（prep 阶段、别的版面里它是 display:none）
    if (!bars.length || !el.offsetParent) return

    let raw = 0
    if (debugLevel != null) {
      raw = debugLevel
    } else {
      const arr = source()
      if (arr && arr.length) raw = clamp(rmsOf(arr) * gain, 0, 1)
    }
    env = step(env, raw, dt)
    render(env)
  }

  function loop(now: number) {
    if (!alive) return
    raf = requestAnimationFrame(loop)
    frame(now)
  }

  applySize()
  build()
  raf = requestAnimationFrame(loop)

  const ro =
    typeof ResizeObserver !== 'undefined'
      ? new ResizeObserver(() => build())
      : null
  ro?.observe(el)

  const handle: AudioDisplayHandle = {
    el,
    name: opts.name || '',
    setSource: (fn) => {
      source = fn
    },
    setGain: (g) => {
      gain = g
    },
    setSize: (size) => {
      if (size.width !== undefined) {
        opts.width = size.width
        el.style.width = cssSize(size.width)
      }
      if (size.height !== undefined) {
        opts.height = size.height
        const h = cssSize(size.height)
        el.style.height = h
        el.style.setProperty('--ad-h', h)
      }
      build()
    },
    setDebugLevel: (v) => {
      debugLevel = v == null ? null : clamp(v, 0, 1)
    },
    level: () => env,
    resize: build,
    destroy: () => {
      alive = false
      cancelAnimationFrame(raf)
      ro?.disconnect()
      el.innerHTML = ''
    },
    _draw: frame,
  }

  registerDebug(handle)
  return handle
}
