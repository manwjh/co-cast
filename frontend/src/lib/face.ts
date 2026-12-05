// AI 脸：一个独立组件（一个圆、一圈刻度、一段绕圈的亮弧）。
// 不读全局状态、不碰别人的 DOM，自己跑自己的帧。
// 颜色、光晕、呼吸全在 CSS 里按 .face[data-state] 走。
//
// 状态语义：头像讲的是「半拍的心思」（RTC 话轮决策），不是音量。
// 电平（音量）交给 audio-display 的声带，按窗口分开取源，别在头像上重复表达。
// 状态由服务端 app/turn/rtc.py 的引擎事件透传 → useVoice.waveMode →
// presence.setMode → face.setState 逐层驱动。持续态 / 瞬态：
//
//   idle        待机（无活动，默认）
//   listen      聆听王哥（ai_done 后 / session.state.phase=listening）
//   think       思考（turn.start，应答王哥）
//   speak       说话（ai_text，有下行音频）
//   delegate    求助导演查资料（session.state.phase=awaiting，持续态）
//   decide      听了、想了、决定不接话（判 none 超时，瞬态 ~1.4s）
//   interrupted 被打断（response.canceled，瞬态 ~0.8s）
//   proactive   主动递话/自述（turn.reason=proactive，瞬态 ~0.9s）

export type FaceState =
  | 'idle'
  | 'listen'
  | 'think'
  | 'speak'
  | 'delegate'
  | 'decide'
  | 'interrupted'
  | 'proactive'

export interface FaceOptions {
  name?: string
  state?: FaceState
}

export interface FaceHandle {
  setState: (s: FaceState) => void
  setLevel: (v: number) => void
  setScale: (k: number) => number
  setName: (t: string) => void
  destroy: () => void
  el: HTMLElement
  _draw: (now: number) => void
}

const N = 64 // 刻度条数
const R = 102 // 刻度起点半径（viewBox 300）
const VIEW = 300
const NS = 'http://www.w3.org/2000/svg'
const FPS = 30

export function mount(host: HTMLElement | null, opts: FaceOptions = {}): FaceHandle | null {
  if (!host) return null
  const el = host

  el.classList.add('face')
  el.innerHTML = ''

  const svg = document.createElementNS(NS, 'svg')
  svg.setAttribute('viewBox', '0 0 ' + VIEW + ' ' + VIEW)
  svg.setAttribute('class', 'face-ring')
  svg.setAttribute('aria-hidden', 'true')
  el.appendChild(svg)

  const bars: SVGLineElement[] = []
  for (let i = 0; i < N; i++) {
    const ln = document.createElementNS(NS, 'line')
    ln.setAttribute('opacity', '0.28')
    svg.appendChild(ln)
    bars.push(ln)
  }

  const sweep = document.createElement('span')
  sweep.className = 'face-sweep'
  el.appendChild(sweep)

  const name = document.createElement('span')
  name.className = 'face-name'
  name.textContent = opts.name || ''
  el.appendChild(name)

  let state: FaceState = 'idle'
  let level = 0
  let shown = 0 // 电平平滑后
  let t0 = performance.now()

  function setState(s: FaceState) {
    if (s === state) return
    state = s
    t0 = performance.now()
    el.dataset.state = s
  }

  function setLevel(v: number) {
    level = Math.max(0, Math.min(1, Number(v) || 0))
  }

  function setScale(k: number): number {
    const s = Math.max(0.4, Math.min(2.5, Number(k) || 1))
    el.style.setProperty('--face-scale', String(s))
    return s
  }

  function setName(t: string) {
    name.textContent = t || ''
  }

  function draw(now: number) {
    const t = (now - t0) / 1000

    // 只在真的看得见的时候画（别的版面里它是 display:none）
    if (!el.offsetParent) return

    // 说：起得快、落得慢，跟人说话的包络一个脾气
    shown = Math.max(shown * 0.9, level)
    el.style.setProperty('--face-level', shown.toFixed(3))

    for (let i = 0; i < N; i++) {
      const a = (i / N) * Math.PI * 2 - Math.PI / 2
      const cx = Math.cos(a)
      const cy = Math.sin(a)
      const x = VIEW / 2 + cx * R
      const y = VIEW / 2 + cy * R
      let h = 4
      let op = 0.28

      if (state === 'speak') {
        h = 4 + Math.pow(shown, 0.72) * 30
        op = 0.3 + Math.min(0.62, shown * 1.0)
      } else if (state === 'think') {
        const w = 0.5 + 0.5 * Math.sin(a * 3 - t * 2.0)
        h = 4 + w * 16
        op = 0.28 + w * 0.42
      } else if (state === 'listen') {
        const b = 0.5 + 0.5 * Math.sin(t * 1.9)
        h = 4 + b * 9
        op = 0.28 + b * 0.22
      } else if (state === 'delegate') {
        // 求助导演查资料：慢而稳的「等待」脉动，不像 think 那样急着转。
        const w = 0.5 + 0.5 * Math.sin(t * 0.7 + a * 0.5)
        h = 4 + w * 11
        op = 0.28 + w * 0.3
      } else if (state === 'decide') {
        // 决定不接话：一瞬，轻轻一颤就回到聆听。留给 CSS 上色，这里只给一点起伏。
        const b = 0.5 + 0.5 * Math.sin(t * 3.2)
        h = 4 + b * 6
        op = 0.28 + b * 0.2
      } else if (state === 'interrupted') {
        // 被打断：刻度向外炸一下再收回来，一记短促的「呛了一下」。
        const b = Math.max(0, 1 - t * 3.2)
        h = 4 + b * 22
        op = 0.28 + b * 0.6
      } else if (state === 'proactive') {
        // 主动递话/自述：跃跃欲试，亮而快，像马上要开口。
        const w = 0.5 + 0.5 * Math.sin(t * 2.6)
        h = 4 + w * 14
        op = 0.3 + w * 0.5
      } else {
        h = 4 + 1.2 * Math.sin(t * 0.9 + i * 0.35)
        op = 0.28
      }

      const ln = bars[i]
      ln.setAttribute('x1', x.toFixed(1))
      ln.setAttribute('y1', y.toFixed(1))
      ln.setAttribute('x2', (x + cx * h).toFixed(1))
      ln.setAttribute('y2', (y + cy * h).toFixed(1))
      ln.setAttribute('opacity', op.toFixed(2))
    }
  }

  setState(opts.state || 'idle')

  let last = 0
  let raf = 0
  let alive = true
  function loop(now: number) {
    if (!alive) return
    raf = requestAnimationFrame(loop)
    if (now - last < 1000 / FPS) return
    last = now
    try {
      draw(now)
    } catch {
      /* 画不出来也不能把舞台带停 */
    }
  }
  raf = requestAnimationFrame(loop)

  function destroy() {
    alive = false
    cancelAnimationFrame(raf)
  }

  return { setState, setLevel, setScale, setName, destroy, el, _draw: draw }
}

export const Face = { mount }
