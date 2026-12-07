// 拾音活度点：王哥名签旁的一颗点，跟着麦克风电平亮灭。
//
// 它只说一件事：这一刻有没有声音进来。这是**拾音状态**，不是直播状态 ——
// 所以它长在人身上，不进右上角的系统提示；关麦时也不是贴一句「麦已关」，
// 而是连人带画面一起暗下去，观众读到的只是「他那边没声了」。
//
// 和 face / audio-display 一个脾气：命令式 rAF，高频帧不进 Vue 响应式，
// 一个页面挂一个实例，只读自己的电平源。

import { rmsOf, step } from './audio-display'

export interface MicDotOptions {
  /** 麦克风电平快照（ambientLevels），最新的采样在末尾。 */
  levels: () => number[] | null
  /** 麦是不是开着。关着就彻底熄掉，不留一颗假亮的点。 */
  on: () => boolean
  /** 电平过低（服务端的 low_level 判定）。只换颜色，不加字。 */
  low: () => boolean
}

export interface MicDotHandle {
  destroy: () => void
}

const FPS = 30

export function mountMicDot(el: HTMLElement | null, opts: MicDotOptions): MicDotHandle | null {
  if (!el) return null
  const dot = el

  let env = 0
  let low: boolean | null = null
  let onState: boolean | null = null
  let last = 0
  let drawn = 0
  let raf = 0
  let alive = true

  function draw(now: number) {
    // 只在真的看得见的时候画（准备阶段 / 别的版面里它是隐藏的）
    if (!dot.offsetParent) return

    const dt = last ? Math.min(0.25, (now - last) / 1000) : 1 / 60
    last = now
    const on = opts.on()
    const arr = on ? opts.levels() : null
    const raw = arr && arr.length ? rmsOf(arr) : 0
    env = on ? step(env, raw, dt) : 0
    dot.style.setProperty('--k', env.toFixed(3))

    // 只在状态翻转时写 DOM：每帧改 dataset 会让观察器白跑。
    if (on !== onState) {
      onState = on
      dot.dataset.on = on ? '1' : '0'
    }
    const lo = on && opts.low()
    if (lo !== low) {
      low = lo
      dot.dataset.low = lo ? '1' : '0'
    }
  }

  function loop(now: number) {
    if (!alive) return
    raf = requestAnimationFrame(loop)
    if (now - drawn < 1000 / FPS) return
    drawn = now
    draw(now)
  }
  raf = requestAnimationFrame(loop)

  return {
    destroy: () => {
      alive = false
      cancelAnimationFrame(raf)
    },
  }
}
