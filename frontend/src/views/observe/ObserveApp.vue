<script setup lang="ts">
// 观测台（只读）。
// 图表用 canvas 自绘（不引入 chart.js 依赖），数据源三个：
//   GET /__health（1s，徽章/帧率/metric 慢信号）
//   GET /__events（SSE，其中 `levels` 100ms 推电平，快信号不走轮询）
//   GET /__tail（2s）
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { connectSse } from '@/api/sse'
import type { DirectorEvent } from '@/api/types'

// x 轴时间窗口（毫秒）：图表只显示最近这么长的时间，按真实时间戳滚动，
// 不随采样点数压缩。采样频率（SSE `levels` 100ms / pollHealth 1s）与窗口解耦。
const WINDOW_MS = 5000

const COLORS = {
  ink: '#E3DACB',
  dim: '#8A857A',
  accent: '#D9FF43',
  cool: '#3FE0FF',
  warm: '#FF7A45',
  live: '#FF4D3D',
  ok: '#4ADE80',
}

// ---------------------------------------------------------------- 徽章
const badges = ref<{ id: string; key: string; val: string; cls: string }[]>([])
function badge(id: string, key: string, val: string, cls: string) {
  const i = badges.value.findIndex((b) => b.id === id)
  // 空内容 = 这个徽章当前无意义（如「电平过低」未触发）：
  // 直接移除，别留空壳占位 —— 否则告警进出会让整排徽章来回跳动。
  if (!val && !key) {
    if (i >= 0) badges.value.splice(i, 1)
    return
  }
  const b = { id, key, val, cls }
  if (i >= 0) badges.value[i] = b
  else badges.value.push(b)
}

// ---------------------------------------------------------------- 时钟
const clock = ref('')
const sseOk = ref(true)
const healthOk = ref(true)
const logsOk = ref(true)
const liveOk = computed(() => sseOk.value && healthOk.value && logsOk.value)
const liveNote = computed(() => {
  if (!sseOk.value && !healthOk.value) return '离线 · 数据已过期'
  if (!sseOk.value) return '事件流断开 · 重连中'
  if (!healthOk.value) return '健康轮询失败 · 数据可能过期'
  if (!logsOk.value) return '日志轮询失败 · 日志可能过期'
  return '实时'
})
function tickClock() {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  clock.value =
    d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' +
    p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds())
}

// ---------------------------------------------------------------- 指标条
const metrics = ref<{ id: string; label: string; val: string; cls: string }[]>([])
function metric(id: string, label: string, val: string, cls: string) {
  const i = metrics.value.findIndex((m) => m.id === id)
  const m = { id, label, val, cls }
  if (i >= 0) metrics.value[i] = m
  else metrics.value.push(m)
}
function fmt(n: number): string {
  return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

// ---------------------------------------------------------------- 轻量折线图
// 波形纵向放大倍数。1.0 = 满幅（0 dBFS）顶满泳道，实测说话只有 ±0.1~0.3，
// 按 1.0 画出来几乎是条直线。放大 3 倍（约 -10 dBFS 顶满）后正常说话能看清，
// 更响的削顶——但真实幅度看电平图，这里只回答「什么时候有声、有没有断」。
const WAVE_GAIN = 3

// 波形点：t=epoch ms（已换算到浏览器时基），lo/hi = 归一化到 [-1, 1] 的峰谷
interface WavePoint {
  t: number
  lo: number
  hi: number
}

interface Series {
  label: string
  color: string
  fill?: string
  data: { t: number; v: number | null }[] // 每个点带真实时间戳（epoch ms）
  right?: boolean
  range?: [number, number] // 显式 [min, max]；省略则按数据自动（支持负值）
  // 面积型：从基线长出来的实心块，不描边。用于「占空比」类信号（门控）——
  // 值为 0 时什么都不画，不会在轴底留一条看着像"没信号"的假线。
  area?: boolean
  // 右轴按百分比标刻度（0% / 50% / 100%），别让 0~1 的占空比读成 dBFS
  pct?: boolean
}

function fmtAxis(v: number): string {
  if (Math.abs(v) >= 100) return String(Math.round(v))
  if (Math.abs(v) >= 10) return v.toFixed(0)
  return v.toFixed(1)
}

class LineChart {
  series: Series[]
  canvas: HTMLCanvasElement
  windowMs: number
  private tNow = 0 // 最近一次 push 的时间戳；draw/resize 共用
  private smoothL: [number, number] | null = null // 左轴平滑范围（防 Y 轴跳动）
  private smoothR: [number, number] | null = null // 右轴平滑范围
  // 波形（可选）：上/下行各一条 20ms 峰包络，画在绘图区下方、时间刻度上方，
  // 和帧率线共用同一根 x 轴 —— 纵向错开是为了不让两条 Y 轴的语义打架。
  // null = 这张图不画波形（电平图就不需要，它自己已经是包络）。
  waves: { up: WavePoint[]; down: WavePoint[] } | null = null
  // 服务端时间 → 浏览器时间的偏移。观测台可能在另一台机器上打开，
  // 两边时钟差几秒的话波形会整体错位；首包到达时对一次表就够。
  private waveSkew = 0
  constructor(canvas: HTMLCanvasElement, series: Series[], windowMs = WINDOW_MS,
              opts: { waves?: boolean } = {}) {
    this.canvas = canvas
    this.series = series
    this.windowMs = windowMs
    if (opts.waves) this.waves = { up: [], down: [] }
  }

  push(now: Date, values: (number | null)[]) {
    const t = now.getTime()
    this.tNow = Math.max(this.tNow, t)
    const cutoff = t - this.windowMs
    for (let i = 0; i < this.series.length; i++) {
      const arr = this.series[i].data
      arr.push({ t, v: values[i] ?? null })
      // 滚出时间窗口的点丢弃 —— 窗口宽度恒定，永不压缩。
      // 但要留「最后一个窗口外的点」当衔接口：只保留 t >= cutoff 的点，
      // 折线就从窗口内的第一个采样点才开始画。1Hz 轮询时左边缘会恒空出
      // windowMs mod 采样周期 ≈ 0.9s 的空白（看上去就是「左边缺一块」）。
      // 保留一个锚点 + 绘图区裁剪，折线才能从 -5s 一路贴到左边缘。
      while (arr.length > 1 && arr[1].t < cutoff) arr.shift()
    }
    this.draw()
  }

  // 波形：SSE `levels` 每 100ms 带 5 对 20ms 峰值过来（[[epoch_ms, min, max]]，
  // int16 原值）。和帧率线共用 tNow，所以「有声的那一段」和「上行 50 帧/秒
  // 的那一段」在图上必须完全重合 —— 对不齐就说明中间有丢帧或时钟不同步。
  pushWave(up: number[][] = [], down: number[][] = []) {
    if (!this.waves || (!up.length && !down.length)) return
    if (!this.waveSkew) {
      const last = up.length ? up[up.length - 1] : down[down.length - 1]
      this.waveSkew = Date.now() - last[0]
    }
    const add = (arr: WavePoint[], pts: number[][]) => {
      for (const p of pts) {
        const clamp = (v: number) => Math.max(-1, Math.min(1, v * WAVE_GAIN))
        arr.push({
          t: p[0] + this.waveSkew,
          lo: clamp(Math.min(p[1], p[2]) / 32768),
          hi: clamp(Math.max(p[1], p[2]) / 32768),
        })
      }
    }
    add(this.waves.up, up)
    add(this.waves.down, down)
    const tNow = Date.now()
    const cutoff = tNow - this.windowMs
    for (const arr of [this.waves.up, this.waves.down]) {
      while (arr.length && arr[0].t < cutoff) arr.shift()
      // 兜底：SSE 抖动时别让数组无限长（5s ≈ 250 点，1200 已经是 24 秒）
      if (arr.length > 1200) arr.splice(0, arr.length - 1200)
    }
    this.tNow = Math.max(this.tNow, tNow)
    this.draw()
  }

  private axisRange(right: boolean): [number, number] {
    // 轴归属：right=true 的系列走右轴，其余（含 right=undefined）走左轴。
    // 必须归一化 —— 用 s.right === right 的话，undefined === false 为 false，
    // 没设 right 的 dBFS 线会被跳过，左轴退化成 [0,1]，数据全被压出绘图区。
    const match = (s: Series) => !!s.right === right
    // 显式范围优先（比例类用 [0, 1]；dBFS 不固定，交给下面自动缩放）
    for (const s of this.series) {
      if (match(s) && s.range) return [s.range[0], s.range[1]]
    }
    // 否则按窗口内数据自动求 min/max（支持负值）。
    let lo = Infinity
    let hi = -Infinity
    for (const s of this.series) {
      if (!match(s)) continue
      for (const p of s.data) {
        if (p.v == null) continue
        lo = Math.min(lo, p.v)
        hi = Math.max(hi, p.v)
      }
    }
    if (!isFinite(lo) || !isFinite(hi)) return [0, 1] // 窗口内还没有数据
    if (hi === lo) hi = lo + 1
    const pad = (hi - lo) * 0.1
    const target: [number, number] = [lo - pad, hi + pad]
    // 平滑：扩张快（说话电平突升立刻能看到）、收缩慢（停顿后缓慢回落），
    // 避免量程来回跳，画面就不会「呼吸」。
    const store = right ? this.smoothR : this.smoothL
    if (!store) {
      if (right) this.smoothR = target
      else this.smoothL = target
      return target
    }
    const out: [number, number] = [
      target[0] < store[0] ? target[0] : store[0] * 0.85 + target[0] * 0.15,
      target[1] > store[1] ? target[1] : store[1] * 0.85 + target[1] * 0.15,
    ]
    if (right) this.smoothR = out
    else this.smoothL = out
    return out
  }

  draw() {
    const cv = this.canvas
    const dpr = window.devicePixelRatio || 1
    const w = cv.clientWidth
    const h = cv.clientHeight
    if (!w || !h) return
    // 宽高都要比：只看宽度的话，卡片高度变化时缓冲不会重建，
    // 下面按新高度画、上面留旧帧残留 —— 表现就是时间刻度画了两遍。
    // dpr 非整数时 w*dpr 是小数，也统一取整再比，免得每帧都重建。
    const bw = Math.round(w * dpr)
    const bh = Math.round(h * dpr)
    if (cv.width !== bw || cv.height !== bh) {
      cv.width = bw
      cv.height = bh
    }
    const g = cv.getContext('2d')
    if (!g) return
    g.setTransform(dpr, 0, 0, dpr, 0, 0)
    // 按缓冲的真实尺寸清，别按 CSS 尺寸：两者不一致时清不干净会留残影
    g.clearRect(0, 0, cv.width / dpr, cv.height / dpr)

    const padL = 30
    const padR = 30
    const padT = 26
    // 波形带（上/下各 23px）占在绘图区和时间刻度之间，代价是绘图区矮 46px；
    // 反过来把波形压在 [0,60] 帧率轴上会毁掉那根轴的语义。
    const waveH = this.waves ? 46 : 0
    const padB = 18 + (waveH ? waveH + 10 : 0)
    const plotW = w - padL - padR
    const plotH = h - padT - padB
    const bandTop = padT + plotH + 6
    const labelY = waveH ? bandTop + waveH + 2 : padT + plotH + 4

    // 图例（顶部一行，横向排列）—— 不画图例，用户根本不知道哪条线是什么
    g.textAlign = 'left'
    g.textBaseline = 'middle'
    let lx = padL
    g.font = '10px ui-monospace,Menlo,monospace'
    for (const s of this.series) {
      // 「有没有数据」看窗口内有没有非 null 点：没有就变灰标「—」。
      // 否则图例里挂着一条根本不存在的线（播放没播时就是这样），
      // 人会去图上找它，然后把别的线当成它。
      const has = s.data.some((p) => p.v != null)
      const label = has ? s.label : s.label + ' —'
      g.fillStyle = has ? s.color : 'rgba(227,218,203,.20)'
      g.fillRect(lx, 8, 8, 8)
      g.fillStyle = has ? COLORS.dim : 'rgba(138,133,122,.5)'
      g.fillText(label, lx + 12, 12)
      lx += 12 + g.measureText(label).width + 18
    }

    // 时间窗口：右边缘 = 现在，左边缘 = 现在 - windowMs
    const tHi = this.tNow || Date.now()
    const tLo = tHi - this.windowMs

    const [loL, hiL] = this.axisRange(false)
    const [loR, hiR] = this.axisRange(true)

    const y = (v: number, lo: number, hi: number) =>
      padT + plotH - ((v - lo) / (hi - lo)) * plotH
    // x 按真实时间戳线性映射到窗口内 —— 时间轴是均匀的
    const x = (t: number) => padL + ((t - tLo) / this.windowMs) * plotW

    // 网格 + 左轴刻度（按 loL..hiL）
    g.strokeStyle = 'rgba(227,218,203,.08)'
    g.fillStyle = COLORS.dim
    g.font = '10px ui-monospace,Menlo,monospace'
    g.textAlign = 'right'
    g.textBaseline = 'middle'
    for (let k = 0; k <= 4; k++) {
      const yy = padT + (plotH * k) / 4
      g.beginPath()
      g.moveTo(padL, yy)
      g.lineTo(padL + plotW, yy)
      g.stroke()
      const lv = hiL - ((hiL - loL) * k) / 4
      g.fillText(fmtAxis(lv), padL - 4, yy)
    }

    // 右轴刻度（仅当存在 right 轴系列，如丢帧/秒、门控比例）
    if (this.series.some((s) => s.right)) {
      g.textAlign = 'left'
      // 右轴只有门控一条占空比信号时按百分比标：0.0/0.5/1.0 读不出含义
      const pct = this.series.some((s) => s.right && s.pct)
      for (let k = 0; k <= 4; k++) {
        const yy = padT + (plotH * k) / 4
        const rv = hiR - ((hiR - loR) * k) / 4
        g.fillText(pct ? Math.round(rv * 100) + '%' : fmtAxis(rv), padL + plotW + 4, yy)
      }
    }

    // x 轴刻度：相对时间（-Ns … 0），最右是「现在」
    g.textAlign = 'center'
    g.textBaseline = 'top'
    const nTicks = 6
    for (let k = 0; k < nTicks; k++) {
      const frac = k / (nTicks - 1)
      const secAgo = Math.round(((1 - frac) * this.windowMs) / 1000)
      const tx = padL + frac * plotW
      g.fillText(secAgo === 0 ? '现在' : '-' + secAgo + 's', tx, labelY)
    }

    if (this.waves) this.drawWaves(g, bandTop, waveH, x, padL, plotW)

    // 折线（裁剪到绘图区：第一个点可能是窗口外的锚点，不能画到轴标上去）
    g.save()
    g.beginPath()
    g.rect(padL, padT, plotW, plotH)
    g.clip()
    for (const s of this.series) {
      const [lo, hi] = s.right ? [loR, hiR] : [loL, hiL]
      const pts: [number, number][] = []
      for (const p of s.data) {
        if (p.v == null) continue
        pts.push([x(p.t), y(p.v, lo, hi)])
      }
      if (pts.length < 2) continue
      // 收口：帧率 1 秒采一次，x 轴却是 10Hz 在滑（波形带的功劳）。
      // 不把最后一个值 hold 到右边缘，线头就永远比「现在」晚 0~1 秒，
      // 看上去像波形跑在前面、帧率线跟不上。只在最近 2 秒内 hold：
      // 掉线/暂停时不画一条凭空的长线。
      const last = s.data[s.data.length - 1]
      if (last && last.v != null && tHi - last.t > 0 && tHi - last.t <= 2000) {
        pts.push([x(tHi), pts[pts.length - 1][1]])
      }
      if (s.fill) {
        g.beginPath()
        g.moveTo(pts[0][0], padT + plotH)
        for (const [px, py] of pts) g.lineTo(px, py)
        g.lineTo(pts[pts.length - 1][0], padT + plotH)
        g.closePath()
        g.fillStyle = s.fill
        g.fill()
      }
      // 面积型到此为止：不描边。占空比 0 时描出一条贴底的线，
      // 看上去就像「信号没了」，正是要避免的误读。
      if (s.area) continue
      g.beginPath()
      g.moveTo(pts[0][0], pts[0][1])
      for (const [px, py] of pts) g.lineTo(px, py)
      g.strokeStyle = s.color
      g.lineWidth = 1.4
      g.stroke()
    }
    g.restore()
  }

  // 波形带：上下两条 20ms 峰包络，围绕各自中线镜像。
  // 只画形状不画刻度 —— 这里要回答的是「什么时候有声、有没有断」，
  // 不是「多少 dB」（那是电平图的事）。
  private drawWaves(
    g: CanvasRenderingContext2D,
    top: number,
    height: number,
    x: (t: number) => number,
    left: number,
    width: number,
  ) {
    const w = this.waves
    if (!w) return
    const lanes = [
      { key: 'up' as const, color: COLORS.cool, label: '上' },
      { key: 'down' as const, color: COLORS.accent, label: '下' },
    ]
    const laneH = height / 2
    for (let i = 0; i < lanes.length; i++) {
      const cy = top + i * laneH + laneH / 2
      const amp = laneH / 2 - 2
      // 中线：没声音时也留一条参照，不是一块空白
      g.strokeStyle = 'rgba(227,218,203,.10)'
      g.lineWidth = 1
      g.beginPath()
      g.moveTo(left, cy + 0.5)
      g.lineTo(left + width, cy + 0.5)
      g.stroke()
      const pts = w[lanes[i].key]
      if (pts.length < 2) continue
      // 断层必须断开：SSE 丢一包、停口、页面切走都会留下时间空洞，
      // 直接连过去就画成「一直在响」—— 那是假象，比没有图更糟。
      const runs: WavePoint[][] = []
      let run: WavePoint[] = []
      for (const p of pts) {
        if (run.length && p.t - run[run.length - 1].t > 60) {
          runs.push(run)
          run = []
        }
        run.push(p)
      }
      if (run.length) runs.push(run)
      g.save()
      g.beginPath()
      g.rect(left, cy - amp - 2, width, amp * 2 + 4)
      g.clip()
      for (const seg of runs) {
        if (seg.length < 2) continue
        g.beginPath()
        for (let k = 0; k < seg.length; k++) {
          const px = x(seg[k].t)
          const py = cy - seg[k].hi * amp
          k ? g.lineTo(px, py) : g.moveTo(px, py)
        }
        for (let k = seg.length - 1; k >= 0; k--) {
          g.lineTo(x(seg[k].t), cy - seg[k].lo * amp)
        }
        g.closePath()
        g.fillStyle = lanes[i].color + '55'
        g.fill()
        g.strokeStyle = lanes[i].color + 'AA'
        g.lineWidth = 1
        g.stroke()
      }
      g.restore()
    }
    // 标签放左侧留白：压在波形里就分不清是哪条流
    g.textAlign = 'right'
    g.textBaseline = 'middle'
    g.font = '9px ui-monospace,Menlo,monospace'
    g.fillStyle = COLORS.dim
    for (let i = 0; i < lanes.length; i++) {
      g.fillText(lanes[i].label, left - 4, top + i * laneH + laneH / 2)
    }
  }

  resize = () => this.draw()
}

const cUplink = ref<HTMLCanvasElement | null>(null)
const cLevel = ref<HTMLCanvasElement | null>(null)
let uplinkChart: LineChart | null = null
let levelChart: LineChart | null = null

// ---------------------------------------------------------------- 自动滚动
const autoScroll = ref(true)
const sigEl = ref<HTMLElement | null>(null)
const logEl = ref<HTMLElement | null>(null)
async function scrollBottom(el: HTMLElement | null) {
  if (!autoScroll.value || !el) return
  await nextTick()
  el.scrollTop = el.scrollHeight
}

// ---------------------------------------------------------------- 信号流
// detail：事件的具体内容（委托问的是什么、查回来什么）。太长时默认折三行，
// 点「展开」看全文 —— 观测台要能读到原文，但 640 字的结论不能把整条流冲掉。
interface SignalRow {
  id: number
  t: string
  tag: string
  cls: string
  text: string
  detail?: string
  long?: boolean
  open?: boolean
}
const signals = ref<SignalRow[]>([])
const dirState = ref<DirectorEvent | null>(null)
const dirSec = ref(0)
let dirT0 = 0
let dirTimer: ReturnType<typeof setInterval> | null = null
const dirLabel = computed(() => {
  const m: Record<string, string> = {
    start: '运行中', ok: '完成', timeout: '超时', cancelled: '已取消',
    empty: '空回答', failed: '失败',
  }
  return m[dirState.value?.state || ''] || '—'
})
let sigSeq = 0
function appendSignal(tag: string, text: string, cls: string, detail?: string) {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  const body = detail && detail.trim() ? detail.trim() : undefined
  signals.value.push({
    id: ++sigSeq,
    t: p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds()),
    tag,
    cls,
    text,
    detail: body,
    // 3 行以内能读完的不给「展开」按钮，点开没变化只会让人以为坏了。
    long: !!body && body.length > 120,
    open: false,
  })
  if (signals.value.length > 200) signals.value.shift()
  scrollBottom(sigEl.value)
}

// 导演/委托（DSH）实时活动 → 事件流。观测台要服务「整个系统」，第二脑
// 不能只在日志里翻：开始/完成/超时/取消一眼看到，慢不慢有 ms 佐证。
// 委托还要能读到原文：task = 问的是什么，text = 查回来什么（ok 事件）。
function appendDirector(d: DirectorEvent) {
  dirState.value = d
  if (d.state === 'start') {
    dirT0 = Date.now()
    dirSec.value = 0
    if (dirTimer) clearInterval(dirTimer)
    dirTimer = setInterval(() => {
      dirSec.value = Math.max(0, Math.round((Date.now() - dirT0) / 1000))
    }, 500)
  } else if (dirTimer) {
    clearInterval(dirTimer)
    dirTimer = null
  }
  const label = DIR_PURPOSE[d.purpose || ''] || d.purpose || '导演'
  const cost = d.ms != null ? (d.ms >= 1000 ? (d.ms / 1000).toFixed(1) + 's' : d.ms + 'ms') : ''
  const ask = (d.task || '').trim()
  const answer = (d.text || '').trim()
  const body = [
    ask ? '问：' + ask : '',
    answer ? '答：' + answer : '',
  ].filter(Boolean).join('\n')
  switch (d.state) {
    case 'start':
      appendSignal('导演', label + ' · 开始', 'sig', body)
      break
    case 'ok':
      appendSignal('导演', label + ' · ' + cost + ' · ' + (d.chars ?? 0) + '字', 'sig', body)
      break
    case 'timeout':
      appendSignal('导演', label + ' · 超时 ' + cost, 'warn', body)
      break
    case 'cancelled':
      appendSignal('导演', label + ' · 已取消', 'sig', body)
      break
    case 'empty':
      appendSignal('导演', label + ' · 空回答 ' + cost, 'warn', body)
      break
    case 'failed':
      appendSignal('导演', label + ' · 失败' + (d.msg ? ' ' + d.msg : ''), 'err', body)
      break
  }
}

// 流式转写/回答：非 final 只更新「当前这行」，final 才落进历史，避免刷屏。
const liveAsr = ref('')
const liveAnswer = ref('')
const liveTranslation = ref('')
let answerBuf = ''

// ---------------------------------------------------------------- 日志流
// 日志按「子系统」归类（cat），观测台据此过滤，可只看某一类。
//   voice     语音引擎（听/话/流）
//   director  导演/委托（导/委）
//   session   会话/引擎生命周期（会）
//   alert     告警（警 或无 kind 的 ERROR/WARNING）
//   plain     其它（无 kind 的普通 INFO）
type LogCat = 'voice' | 'director' | 'session' | 'alert' | 'plain'
interface LogRow { t: string; tag: string; cls: string; text: string; dim?: boolean; cat: LogCat }
const logs = ref<LogRow[]>([])
const LOG_RE = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3})\s+(\w+)\s+(\S+)\s+(\S+)\s+(.*)$/
// kind 明确的优先按 kind 归子系统（导演超时 kind=导 归 director，不是 alert），
// 无 kind 的 ERROR/WARNING 才兜底进 alert。
function logCat(kind: string, lvl: string): LogCat {
  if (kind === '警') return 'alert'
  if (kind === '听' || kind === '话' || kind === '流') return 'voice'
  if (kind === '导' || kind === '委') return 'director'
  if (kind === '会') return 'session'
  if (lvl === 'ERROR' || lvl === 'WARNING') return 'alert'
  return 'plain'
}
// 子系统过滤：null = 全部。tab 就是这几个 cat + 全部。
const LOG_TABS: { id: LogCat | 'all'; label: string }[] = [
  { id: 'all', label: '全部' },
  { id: 'voice', label: '语音' },
  { id: 'director', label: '导演' },
  { id: 'session', label: '会话' },
  { id: 'alert', label: '告警' },
]
const logFilter = ref<LogCat | 'all'>('all')
const filteredLogs = computed(() =>
  logFilter.value === 'all'
    ? logs.value
    : logs.value.filter((l) => l.cat === logFilter.value),
)
// kind → 标签/配色。kind 由后端 log(kind=...) 结构化给出，前端按映射表取标签，不解析文本。
const KIND_META: Record<string, { label: string; cls: string }> = {
  '听': { label: '听到', cls: 'heard' },
  '导': { label: '导演', cls: 'sig' },
  '话': { label: '递话', cls: 'state' },
  '会': { label: '会话', cls: 'state' },
  '委': { label: '委托', cls: 'state' },
  '流': { label: '流', cls: '' },
  '警': { label: '告警', cls: 'warn' },
}

// 导演/委托（DSH 第二脑）purpose → 中文标签。purpose 由 dsh.ask() 的调用方给出。
const DIR_PURPOSE: Record<string, string> = {
  prep: '准备',
  vision: '视觉',
  delegate: '委托',
  ask: '查询',
  motion: '动作',
  test: '测试',
}
let logAnchor: string | null = null
function appendLog(line: string) {
  const m = LOG_RE.exec(line)
  if (m) {
    const t = m[1].slice(11)
    const lvl = m[2]
    const kind = m[4] === '-' ? '' : m[4]
    const msg = m[5]
    const meta = KIND_META[kind]
    let tag = 'log'
    let cls = ''
    if (lvl === 'ERROR') {
      tag = '错误'
      cls = 'err'
    } else if (lvl === 'WARNING') {
      tag = (meta && meta.label) || '告警'
      cls = 'warn'
    } else if (meta) {
      tag = meta.label
      cls = meta.cls
    }
    logs.value.push({ t, tag, cls, text: msg, cat: logCat(kind, lvl) })
  } else {
    logs.value.push({ t: '', tag: '', cls: '', text: line, dim: true, cat: 'plain' })
  }
  if (logs.value.length > 500) logs.value.shift()
  scrollBottom(logEl.value)
}

// ---------------------------------------------------------------- 健康轮询
let prevPushed: number | null = null
let prevGated: number | null = null
let prevDrops: number | null = null
let prevBytes: number | null = null
let prevHealthAt = 0
async function pollHealth() {
  try {
    const r = await fetch('/__health', { cache: 'no-store' })
    const h = await r.json()
    healthOk.value = true
    const ph = h.phase || '?'
    badge('phase', 'phase', ph, ph === 'live' ? 'live' : ph === 'end' ? 'err' : 'on')
    badge('stream', 'stream', h.stream ? 'on' : 'OFF', h.stream ? 'on' : 'err')
    badge('leader', 'leader', h.leader ? '主' : '从', h.leader ? 'on' : '')
    badge('conns', '连接', h.clients || 0, (h.clients || 0) > 1 ? 'err' : '')
    badge('engine', '', h.engine || '?', 'on')
    badge('reconn', '重连', h.reconnects || 0, (h.reconnects || 0) > 0 ? 'err' : '')
    badge('ver', '', 'v' + (h.version || '?'), '')

    const now = new Date()
    const up = h.uplink || {}
    // 帧率/丢帧率/闭麦丢弃率都按「实际时间差」归一化到每秒
    const nowMs = now.getTime()
    const dt = prevHealthAt ? (nowMs - prevHealthAt) / 1000 : 0
    // 首次只记基线不画点：prev 全 null 时算出来的 0 点会污染填充区，
    // 让图加载瞬间 fill 从 0 暴涨到 50 闪一下。
    const hasBase = prevPushed != null && prevGated != null && prevDrops != null && prevBytes != null
    const fps = hasBase && dt ? Math.max(0, (up.pushed || 0) - prevPushed!) / dt : 0
    const gps = hasBase && dt ? Math.max(0, (up.gated || 0) - prevGated!) / dt : 0
    const dps = hasBase && dt ? Math.max(0, (up.drops || 0) - prevDrops!) / dt : 0
    // 下行帧/秒：服务端 audio_bytes_sent 每帧累加（48kHz/16bit，20ms 帧 = 1920 字节）。
    // 用字节差 ÷ 1920 ÷ dt 换算成帧/秒，和上行帧/秒同轴对照（正常都 ~50）。
    const DOWN_FRAME_BYTES = 48000 * 2 / 50
    const downFps = hasBase && dt
      ? Math.max(0, ((h.audio_bytes_sent || 0) - prevBytes!) / DOWN_FRAME_BYTES / dt)
      : 0
    prevPushed = up.pushed || 0
    prevGated = up.gated || 0
    prevDrops = up.drops || 0
    prevBytes = h.audio_bytes_sent || 0
    prevHealthAt = nowMs

    if (hasBase) uplinkChart?.push(now, [fps, downFps, gps, dps])
    const mic = h.mic || {}
    const enh = h.enhance || {}
    const cl = h.client_levels || {}
    const dl = h.downlink || {}
    // 实时电平（100ms 窗口）优先；缺失时回退到 5 秒窗口的中位数。
    // 电平曲线已改走 SSE `levels`（100ms），这里只保留 metric 需要的当前值。
    const dbfs = mic.dbfs_now != null ? mic.dbfs_now : mic.dbfs_median != null ? mic.dbfs_median : null

    // 关键诊断「龄」—— 说话没反应时按顺序看：
    //   上行龄 = 多久没推帧（麦克风/客户端在不在送）
    //   引擎龄 = 引擎最后事件多久前
    //   ASR 龄  = 多久没听到转写
    const upAge = up.last_push_age != null ? up.last_push_age + 's' : '—'
    const evtAge = up.last_event_age != null ? up.last_event_age + 's' : '—'
    const asrAge = h.last_asr_age != null ? h.last_asr_age + 's' : '—'
    badge('upage', '上行', upAge, up.last_push_age != null && up.last_push_age > 2 ? 'err' : '')
    badge('asr', 'ASR', asrAge, h.last_asr_age != null && h.last_asr_age > 10 ? 'err' : '')
    badge('evt', '', (up.last_event || '—') + (evtAge !== '—' ? '·' + evtAge : ''), up.last_event ? 'on' : '')

    // AI 在不在出声：player.playing 是唯一真源
    const player = h.player || {}
    badge('playing', '', player.playing ? 'AI 出声中' : 'AI 静默', player.playing ? 'live' : '')

    // 电平体检：低电平/虚拟声卡/增益，直接上徽章，别让用户去读 hint。
    // 但「低电平」是个预测（ASR 可能判不出人声），预测错了就别硬喊：
    // 最近还在出转写，就降成中性提示，红标只留给真的没声、没转写的时候。
    const asrOk = h.last_asr_age != null && h.last_asr_age < 120
    const levelBad = !!mic.low_level && !asrOk   // 需要标红的程度
    if (mic.low_level) {
      if (asrOk) badge('lowlvl', '', '电平偏低·识别正常', '')
      else badge('lowlvl', '', '电平过低', 'err')
    } else badge('lowlvl', '', '', '')
    if (mic.virtual) badge('vmic', '', '虚拟声卡', 'err')
    else badge('vmic', '', '', '')

    // 音源：这一排里最容易被忽略、又最能毁掉人声的一项。
    // 无线/接力类设备包间隔不匀，Chrome 会补零帧。名字里带这些词就标红，
    // 别让人对着「VAD 有问题」猜半天。
    const dev = String(mic.device || cl.device || '')
    const devShort = dev.replace(/[“”"]/g, '').replace(/的麦克风$/, '') || '—'
    const devWireless = /iPhone|iPad|AirPods|Continuity|Handoff|蓝牙|Bluetooth|耳机|Headset/i.test(dev)
    metric('src', '音源', devShort, devWireless ? 'drop' : '')
    if (devWireless) badge('src', '音源', '无线麦', 'err')
    else badge('src', '', '', '')

    metric('fps', '帧率/秒', String(Math.round(fps)), 'up')
    metric('drops', '队列丢帧', fmt(up.drops || 0), (up.drops || 0) > 0 ? 'drop' : '')
    metric('raw', '采集', cl.raw_dbfs != null ? cl.raw_dbfs + 'dB' : '—', '')
    metric('dbfs', '收包', dbfs != null ? dbfs + 'dB' : '—', levelBad ? 'drop' : '')
    metric('out', '前处理后', enh.out_dbfs_now != null ? enh.out_dbfs_now + 'dB' : '—', '')
    metric('spk', '播放', dl.spk_dbfs != null ? dl.spk_dbfs + 'dB' : '—', '')
    // AGC 增益在 enhance.stats.agc_db（服务端做）；mic.gain_db 只在客户端
    // 还会上报 mic_gain 时存在。两者都没有时显示 —。
    const agcDb = enh.agc_db != null ? enh.agc_db : mic.gain_db
    metric('gain', 'AGC 增益', agcDb != null ? (agcDb > 0 ? '+' : '') + agcDb + 'dB' : '—', '')
    metric('floor', '噪声底', enh.floor != null ? (20 * Math.log10(enh.floor)).toFixed(0) + 'dB' : '—', '')
    metric('bytes', '下行 MB', ((h.audio_bytes_sent || 0) / 1048576).toFixed(1), '')
    // 下行缓冲 = 客户端「收到」-「已播」的积压字节。正常边收边播≈0；
    // 积压超过 0.5 秒音频（48000Hz×2B×0.5s=48000B）说明播放时钟拖后（卡顿前兆）。
    const dbuf = (player.got || 0) - (player.played || 0)
    metric('dbuf', '下行缓冲', dbuf > 0 ? (dbuf / 1024).toFixed(0) + 'KB' : '—', dbuf > 48000 ? 'drop' : '')
  } catch {
    healthOk.value = false
  }
}

// ---------------------------------------------------------------- 日志轮询
async function pollLogs() {
  try {
    const r = await fetch('/__tail?n=200', { cache: 'no-store' })
    const d = await r.json()
    logsOk.value = true
    const lines: string[] = d.lines || []
    if (!lines.length) return
    let start = 0
    if (logAnchor != null) {
      const i = lines.lastIndexOf(logAnchor)
      if (i >= 0) start = i + 1
      else start = 0
    }
    for (let k = start; k < lines.length; k++) appendLog(lines[k])
    logAnchor = lines[lines.length - 1]
  } catch {
    logsOk.value = false
  }
}

// ---------------------------------------------------------------- 生命周期
let offSse: (() => void) | null = null
let healthTimer: ReturnType<typeof setInterval> | null = null
let logTimer: ReturnType<typeof setInterval> | null = null
let clockTimer: ReturnType<typeof setInterval> | null = null

function onResize() {
  uplinkChart?.resize()
  levelChart?.resize()
}

onMounted(() => {
  tickClock()
  clockTimer = setInterval(tickClock, 1000)

  if (cUplink.value)
    uplinkChart = new LineChart(cUplink.value, [
      // 帧率是 0↔50 的方波（半双工：说话上行 50/下行 0，AI 回答反之），
      // 左轴固定 [0,60] 不自适应 —— 否则轴追着方波缩放，画面整块「呼吸」闪动。
      { label: '上行帧/秒', color: COLORS.cool, fill: 'rgba(63,224,255,.12)', data: [], range: [0, 60] },
      { label: '下行帧/秒', color: COLORS.accent, fill: 'rgba(217,255,67,.08)', data: [], range: [0, 60] },
      { label: '闭麦丢弃/秒(右)', color: COLORS.warm, data: [], right: true, range: [0, 60] },
      { label: '队列丢帧/秒(右)', color: COLORS.live, data: [], right: true, range: [0, 60] },
    ], 5000, { waves: true }) // 上下行 5s 窗口：和电平图窗口对齐，竖屏纵向堆叠时时间轴可垂直对照
  if (cLevel.value)
    levelChart = new LineChart(cLevel.value, [
      { label: '采集(AEC/NS后)', color: COLORS.cool, data: [] },
      { label: '收包', color: COLORS.accent, fill: 'rgba(217,255,67,.10)', data: [] },
      { label: '前处理后', color: COLORS.ok, data: [] },
      { label: '播放', color: COLORS.live, data: [] },
      // 门控是「这一帧被门控压掉的占空比」：0 才是健康值。画成面积，
      // 0 时什么都不出现；一旦压帧就从底部升起一块橙色，和播放彻底分开。
      { label: '前处理门控%(右)', color: COLORS.warm, data: [], right: true,
        range: [0, 1], area: true, fill: 'rgba(255,122,69,.28)', pct: true },
    ], 5000) // 电平 5s 窗口：快信号，看起伏；左轴自适应撑满，波动可见

  window.addEventListener('resize', onResize)

  offSse = connectSse({
    // ---- 语音引擎事件：观测台最该看到的东西 ----
    asr: (e) => {
      if (e.final) {
        liveAsr.value = ''
        if (e.text && e.text.trim()) appendSignal('听到', e.text.trim(), 'heard')
      } else {
        liveAsr.value = e.text || ''
      }
    },
    aiText: (e) => {
      answerBuf += e.text || ''
      liveAnswer.value = answerBuf
    },
    aiDone: (e) => {
      if (answerBuf) {
        appendSignal('回答', answerBuf, 'answer')
        answerBuf = ''
        liveAnswer.value = ''
      }
      if (e && e.timeout) appendSignal('告警', '回答超时（重新开流）', 'warn')
      else if (e && e.canceled) appendSignal('回答', '（被取消）', 'sig')
    },
    turn: (e) => {
      if (e && e.state === 'start') {
        answerBuf = '' // 新一轮开始，清掉上一轮可能没收尾的流式缓冲
        liveAnswer.value = ''
        appendSignal('轮次', '开始', 'sig')
      }
    },
    translation: (e) => {
      if (e && e.final) {
        liveTranslation.value = ''
        if (e.text) appendSignal('翻译', e.text, 'sig')
      } else {
        liveTranslation.value = (e && e.text) || ''
      }
    },
    say: (e) => {
      const t = (e && e.text) || ''
      if (t) appendSignal('说', t.slice(0, 80), 'sig')
    },
    log: (e) => {
      const lvl = (e && e.level) || ''
      const msg = (e && e.msg) || ''
      if (lvl === 'err') appendSignal('错误', msg, 'err')
    },
    role: (e) => {
      appendSignal('角色', e && e.leader ? '接管 leader' : '让出 leader', 'sig')
    },
    // 导演/委托（DSH 第二脑）实时活动：开始/完成/超时/取消一眼看到
    director: (e) => {
      appendDirector(e)
    },
    // ---- 导演台 / 控制信号 ----
    state: (d) => {
      const text = ['phase', 'scene', 'studio', 'muted']
        .filter((k) => (d as any)[k] != null)
        .map((k) => k + '=' + (d as any)[k])
        .join(' ')
      appendSignal('state', text, 'state')
    },
    prep: (p) => appendSignal('prep', 'count=' + (p.count != null ? p.count : '?'), 'sig'),
    busy: (b) => appendSignal('busy', b.on ? (b.text || '忙') : '空闲', 'sig'),
    directive: (d) => appendSignal('directive', (d.name || '') + (d.label != null ? ' ' + d.label : ''), 'sig'),
    mic: (m) => appendSignal('mic', m.on ? '麦克风开' : '麦克风关', 'sig'),
    // 电平链路快照：服务端 100ms 推一帧，走 SSE 而不是轮询 /__health，
    // 音节级包络和门控/AGC 瞬态才看得见。
    levels: (l) => {
      // 波形和电平同一个事件到达：同一时刻采样，图上的「有声」和「有电平」
      // 才不会互相打脸。
      if (l && l.wave) uplinkChart?.pushWave(l.wave.up || [], l.wave.down || [])
      levelChart?.push(new Date(), [
        l.raw != null ? l.raw : null,   // 客户端采集（浏览器 AEC/NS 之后）
        l.recv != null ? l.recv : null, // 服务端收包
        l.out != null ? l.out : null,   // 前处理后
        l.spk != null ? l.spk : null,   // 下行播放
        l.gate != null ? l.gate : null, // 前处理门控（最近 100ms 占空比）
      ])
    },
    stopPlay: () => appendSignal('stop', '停止播放', 'sig'),
    onopen: () => {
      if (!sseOk.value) appendSignal('SSE', '事件流已重新连接', 'sig')
      else appendSignal('SSE', '事件流已连接', 'sig')
      sseOk.value = true
    },
    onerror: () => {
      if (sseOk.value) appendSignal('SSE', '事件流断开，重连中', 'warn')
      sseOk.value = false
    },
  })

  pollHealth()
  pollLogs()
  // 电平走 SSE `levels`（100ms）后，pollHealth 只剩慢信号（徽章/帧率/metric），
  // 1s 一次足够；帧率仍按时间差归一化，不受间隔影响。
  healthTimer = setInterval(pollHealth, 1000)
  logTimer = setInterval(pollLogs, 2000)
})

onUnmounted(() => {
  offSse?.()
  window.removeEventListener('resize', onResize)
  if (healthTimer) clearInterval(healthTimer)
  if (logTimer) clearInterval(logTimer)
  if (clockTimer) clearInterval(clockTimer)
  if (dirTimer) clearInterval(dirTimer)
})
</script>

<template>
  <header>
    <div class="logo"><em>◉</em>观测台</div>
    <div class="badges">
      <span v-for="b in badges" :key="b.id" class="badge" :class="b.cls"><span class="k">{{ b.key }}</span> {{ b.val }}</span>
    </div>
    <label class="autoscroll"><input type="checkbox" v-model="autoScroll" /> 自动滚动</label>
    <div class="hint">
      <span class="conn-live" :class="{ bad: !liveOk }" role="status">{{ liveNote }}</span>
      <span class="hint-txt">只读 · 不碰主系统</span> <span id="clock">{{ clock }}</span>
    </div>
  </header>

  <main>
    <div class="card">
      <h2>数据流 · 上下行对照（帧/秒）</h2>
      <div class="body"><div class="chart-wrap"><canvas ref="cUplink"></canvas></div></div>
    </div>
    <div class="card">
      <h2>电平链路对照 · 采集 → 收包 → 前处理 → 播放</h2>
      <div class="body"><div class="chart-wrap"><canvas ref="cLevel"></canvas></div></div>
    </div>
    <div class="card">
      <h2>系统事件流</h2>
      <!-- 固定一行：听到 / 回答 / 翻译三路实时信号同排常驻，标签永远在、只有活跃的那路撑开，
           避免每路各自 v-if 时高度在 0/1/2/3 行之间切换、下面的列表整体上下跳。 -->
      <div class="live">
        <span class="live-seg asr" :class="{ on: !!liveAsr }">
          <em>▸ 听到</em><b>{{ liveAsr }}</b>
        </span>
        <span class="live-seg answer" :class="{ on: !!liveAnswer }">
          <em>◂ 回答</em><b>{{ liveAnswer }}</b>
        </span>
        <span class="live-seg tr" :class="{ on: !!liveTranslation }">
          <em>⇄ 翻译</em><b>{{ liveTranslation }}</b>
        </span>
      </div>
      <div class="body"><div ref="sigEl" class="stream">
        <div v-for="s in signals" :key="s.id" class="row" :class="{ 'has-detail': s.long }">
          <span class="t">{{ s.t }}</span><span class="tag" :class="s.cls">{{ s.tag }}</span><span class="msg">{{ s.text }}</span>
          <span v-if="s.long" class="more" :title="s.open ? '收起全文' : '展开全文'" @click="s.open = !s.open">{{ s.open ? '收起' : '展开' }}</span>
          <div v-if="s.detail" class="detail" :class="{ open: s.open }" :title="s.long && !s.open ? '点「展开」看全文' : ''">{{ s.detail }}</div>
        </div>
      </div></div>
    </div>
    <div class="card" v-if="dirState">
      <h2>DSH · 导演 <span class="dsh-state" :class="dirState.state">{{ dirLabel }}</span></h2>
      <div class="body dsh-body">
        <div class="dsh-row"><span class="k">任务</span><span class="v">{{ dirState.task || '—' }}</span></div>
        <div class="dsh-row"><span class="k">用途</span><span class="v">{{ dirState.purpose || '—' }}</span></div>
        <div class="dsh-row"><span class="k">耗时</span><span class="v">{{ dirState.state === 'start' ? dirSec + 's' : (dirState.ms != null ? (dirState.ms / 1000).toFixed(1) + 's' : '—') }}</span></div>
        <div class="dsh-row" v-if="dirState.chars"><span class="k">字数</span><span class="v">{{ dirState.chars }}</span></div>
        <div class="dsh-row" v-if="dirState.text"><span class="k">结论</span><span class="v dsh-text">{{ dirState.text }}</span></div>
        <div class="dsh-row" v-if="dirState.msg"><span class="k">错误</span><span class="v">{{ dirState.msg }}</span></div>
      </div>
    </div>
    <div class="card">
      <h2>实时日志（agentic-rtc.log）
        <span class="log-tabs">
          <button
            v-for="tb in LOG_TABS"
            :key="tb.id"
            class="log-tab"
            :class="{ on: logFilter === tb.id }"
            @click="logFilter = tb.id"
          >{{ tb.label }}</button>
        </span>
      </h2>
      <div class="body"><div ref="logEl" class="stream">
        <div v-for="(l, i) in filteredLogs" :key="i" class="row">
          <template v-if="!l.dim">
            <span class="t">{{ l.t }}</span><span class="tag" :class="l.cls">{{ l.tag }}</span><span class="msg">{{ l.text }}</span>
          </template>
          <span v-else class="msg dim">{{ l.text }}</span>
        </div>
      </div></div>
    </div>
  </main>

  <div class="metrics">
    <div v-for="m in metrics" :key="m.id" class="metric">
      <div class="v" :class="m.cls">{{ m.val }}</div>
      <div class="l">{{ m.label }}</div>
    </div>
  </div>
</template>

<style>
:root {
  --bg: #0b0b0c;
  --panel: #121213;
  --ink: #e3dacb;
  --dim: #8a857a;
  --line: rgba(227, 218, 203, 0.14);
  --accent: #d9ff43;
  --live: #ff4d3d;
  --cool: #3fe0ff;
  --warm: #ff7a45;
  --ok: #4ade80;
}
*,
*::before,
*::after {
  box-sizing: border-box;
}
html,
body {
  margin: 0;
  height: 100%;
  overflow: hidden;
  background: var(--bg);
  color: var(--ink);
  font-family: -apple-system, 'PingFang SC', 'Hiragino Sans GB', 'Noto Sans CJK SC', 'Microsoft YaHei', system-ui, sans-serif;
  -webkit-font-smoothing: antialiased;
}
#app {
  height: 100%;
  display: flex;
  flex-direction: column;
}
header {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 10px 16px;
  border-bottom: 1px solid var(--line);
  background: var(--panel);
  /* 固定高度：徽章内容再怎么变都不许换行撑高，下面的图表就不会被挤压抖动 */
  height: 44px;
  min-height: 44px;
  overflow: hidden;
}
header .logo {
  font-weight: 700;
  font-size: 15px;
  letter-spacing: 0.5px;
  flex: 0 0 auto;
  white-space: nowrap;
}
header .logo em {
  color: var(--accent);
  font-style: normal;
  margin-right: 6px;
}
.badges {
  display: flex;
  gap: 8px;
  flex-wrap: nowrap; /* 不换行：换行会让 header 变高、图表被挤压 */
  margin-left: 8px;
  overflow-x: auto; /* 窄屏放不下可横向滚动，宽屏则全部显示 */
  overflow-y: hidden;
  min-width: 0;
  flex: 1 1 auto;
  align-items: center;
  scrollbar-width: none; /* 隐藏滚动条，保持干净 */
}
.badges::-webkit-scrollbar {
  display: none;
}
.badge {
  flex: 0 0 auto;
  font-size: 12px;
  padding: 3px 10px;
  border-radius: 12px;
  border: 1px solid var(--line);
  color: var(--dim);
  background: transparent;
  white-space: nowrap;
  /* 等宽数字：龄/连接数这些数字变化时，宽度不再跟着跳 */
  font-variant-numeric: tabular-nums;
}
.badge .k {
  opacity: 0.6;
}
.badge.on {
  color: var(--ink);
  border-color: var(--accent);
}
.badge.live {
  color: #fff;
  border-color: var(--live);
  background: rgba(255, 77, 61, 0.15);
}
.badge.err {
  color: #fff;
  border-color: var(--live);
  background: var(--live);
}
header .spacer {
  flex: 1;
}
header .hint {
  font-size: 11px;
  color: var(--dim);
  flex: 0 0 auto;
  white-space: nowrap;
}
header .hint .conn-live {
  display: inline-block;
  margin-right: 8px;
  padding: 1px 8px;
  border: 1px solid var(--line);
  border-radius: 999px;
  color: var(--dim);
}
header .hint .conn-live.bad {
  color: #fff;
  border-color: var(--live);
  background: rgba(255, 77, 61, 0.2);
}
.autoscroll {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  color: var(--dim);
  cursor: pointer;
  user-select: none;
  flex: 0 0 auto;
  white-space: nowrap;
}
.autoscroll input {
  accent-color: var(--accent);
  cursor: pointer;
  margin: 0;
}
.dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  margin-right: 6px;
  vertical-align: 1px;
}
main {
  flex: 1;
  display: grid;
  grid-template-columns: 1fr 1fr;
  grid-template-rows: 1fr 1fr;
  /* DSH 导演卡片是第 5 项（竖屏第 5 行）：隐式行也要均分剩余高度，
     否则它会按内容撑高、把日志卡挤成 0 高的标题条。 */
  grid-auto-rows: minmax(0, 1fr);
  gap: 10px;
  padding: 10px;
  min-height: 0;
}
.dsh-state {
  display: inline-block;
  margin-left: 8px;
  padding: 1px 8px;
  border: 1px solid var(--line-hi);
  border-radius: 999px;
  font-size: 11px;
  color: var(--dim);
  letter-spacing: 0.08em;
}
.dsh-state.start { color: var(--accent); border-color: rgba(217, 255, 67, 0.4); }
.dsh-state.ok { color: var(--cool); }
.dsh-state.failed, .dsh-state.timeout { color: var(--warm); }
.dsh-body { display: flex; flex-direction: column; gap: 6px; padding: 10px 12px; }
.dsh-row { display: flex; gap: 10px; font-size: 12.5px; line-height: 1.5; }
.dsh-row .k { flex: 0 0 2.6em; color: var(--dim); }
.dsh-row .v { color: var(--ink); word-break: break-word; min-width: 0; }
.dsh-text { white-space: pre-wrap; max-height: 180px; overflow: auto; }
.card {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 8px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}
.card h2 {
  margin: 0;
  padding: 8px 12px;
  font-size: 12px;
  font-weight: 600;
  color: var(--dim);
  letter-spacing: 0.8px;
  border-bottom: 1px solid var(--line);
  flex: 0 0 auto;
}
/* 实时日志卡片的子系统过滤 tab：标题右侧一排小按钮，按 cat 只看某一类 */
.card h2 .log-tabs {
  float: right;
  display: flex;
  gap: 4px;
}
.card h2 .log-tab {
  font-size: 11px;
  padding: 1px 9px;
  border-radius: 9px;
  border: 1px solid var(--line);
  background: transparent;
  color: var(--dim);
  cursor: pointer;
  font-family: inherit;
  letter-spacing: 0;
  line-height: 1.6;
}
.card h2 .log-tab:hover {
  color: var(--ink);
}
.card h2 .log-tab.on {
  color: var(--ink);
  border-color: var(--accent);
  background: rgba(217, 255, 67, 0.1);
}
.card .body {
  flex: 1;
  min-height: 0;
  position: relative;
}
.live {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 12px;
  /* 固定一行：三路信号有无内容都只占这一条，绝不撑高/换行，事件流列表不上下跳 */
  height: 30px;
  min-height: 30px;
  padding: 0 12px;
  border-bottom: 1px dashed var(--line);
  font-family: ui-monospace, 'SF Mono', Menlo, Consolas, monospace;
  font-size: 12px;
  line-height: 1;
  overflow: hidden;
}
.live-seg {
  /* 通道色挂在 --c 上：活跃时是该通道的颜色，空闲时退成 dim */
  --c: var(--dim);
  display: flex;
  align-items: center;
  gap: 4px;
  /* 空闲：只占标签的宽；活跃：撑开剩余宽度显示文字 */
  flex: 0 1 auto;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
}
.live-seg.on {
  flex: 1 1 0;
}
/* 三路同时活跃时按重要性分宽度：听到最宽（要看清转写），回答次之，翻译最窄 */
.live-seg.asr.on {
  --c: var(--accent);
  flex: 2 1 0;
}
.live-seg.answer.on {
  --c: var(--cool);
  flex: 1.5 1 0;
}
.live-seg.tr.on {
  --c: var(--warm);
}
.live-seg em {
  flex: 0 0 auto;
  font-style: normal;
  color: var(--c);
  opacity: 0.7;
}
.live-seg.on em {
  opacity: 1;
}
.live-seg b {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 400;
  color: var(--c);
}
.chart-wrap {
  position: absolute;
  inset: 0;
  padding: 4px;
}
canvas {
  width: 100% !important;
  height: 100% !important;
}
.stream {
  position: absolute;
  inset: 0;
  overflow-y: auto;
  padding: 6px 12px;
  font-family: ui-monospace, 'SF Mono', Menlo, Consolas, monospace;
  font-size: 12px;
  line-height: 1.55;
}
.stream .row {
  padding: 2px 0;
  border-bottom: 1px dashed rgba(227, 218, 203, 0.06);
}
.stream .t {
  color: var(--dim);
  margin-right: 6px;
}
.stream .tag {
  display: inline-block;
  font-size: 10px;
  padding: 0 6px;
  border-radius: 8px;
  margin-right: 6px;
  border: 1px solid var(--line);
  color: var(--dim);
  vertical-align: 1px;
}
.stream .tag.sig {
  border-color: var(--cool);
  color: var(--cool);
}
.stream .tag.state {
  border-color: var(--accent);
  color: var(--accent);
}
.stream .tag.warn {
  color: var(--warm);
  border-color: var(--warm);
}
.stream .tag.err {
  color: var(--live);
  border-color: var(--live);
}
.stream .tag.heard {
  color: var(--accent);
  border-color: var(--accent);
}
.stream .tag.answer {
  color: var(--cool);
  border-color: var(--cool);
}
.stream .msg {
  color: var(--ink);
}
.stream .msg.dim {
  color: var(--dim);
}
/* 事件的具体内容（委托问的是什么 / 查回来什么）：默认折三行，
   点「展开」看全文。沿用等宽字体和左侧细线，和摘要行分得开又不抢眼。 */
.stream .row .more {
  display: inline-block;
  font-size: 10px;
  line-height: 1.4;
  padding: 0 5px;
  margin-left: 6px;
  border: 1px solid var(--line);
  border-radius: 7px;
  color: var(--dim);
  cursor: pointer;
  user-select: none;
  vertical-align: 1px;
}
.stream .row .more:hover {
  color: var(--cool);
  border-color: var(--cool);
}
.stream .row .detail {
  margin: 2px 0 3px;
  padding: 2px 0 2px 8px;
  border-left: 2px solid var(--line);
  color: var(--ink);
  opacity: 0.9;
  white-space: pre-wrap;
  word-break: break-word;
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
}
.stream .row .detail.open {
  display: block;
}
.metrics {
  flex: 0 0 auto;
  display: flex;
  gap: 10px;
  padding: 0 10px 10px;
}
.metric {
  flex: 1;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 8px 12px;
  text-align: center;
  min-width: 0;
}
.metric .v {
  font-size: 18px;
  font-weight: 700;
  font-family: ui-monospace, Menlo, monospace;
}
.metric .l {
  font-size: 11px;
  color: var(--dim);
  margin-top: 2px;
  letter-spacing: 0.5px;
}
.metric .v.up {
  color: var(--cool);
}
.metric .v.drop {
  color: var(--live);
}
.metric .v.gate {
  color: var(--warm);
}
.metric .v.acc {
  color: var(--accent);
}

/* ---------------------------------------------------------------- 横竖屏适配
 * 观测台要同时投到横屏桌面和竖屏手机/竖屏投屏上。
 * 方向用 CSS orientation 判断：横屏 2×2 网格（现状），竖屏纵向堆叠。
 */
@media (orientation: portrait) {
  main {
    grid-template-columns: 1fr;
    /* 上面两张图（数据流 / 电平链路）比下面两条文字流更吃高度，多分一点 */
    grid-template-rows: 1.25fr 1.25fr 1fr 1fr;
  }
  /* 指标条：竖屏窄，5 列 × 2 行，格子收紧 —— 数字照样一眼能读，
     省下的高度全给上面的图表。 */
  .metrics {
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 6px;
    padding: 0 8px 8px;
  }
  .metric {
    padding: 4px 6px;
  }
  .metric .v {
    font-size: clamp(13px, 4.2vw, 17px);
  }
  .metric .l {
    font-size: 10px;
    margin-top: 0;
  }
  /* header 精简：说明文字在竖屏太占地方，只留时钟 */
  .hint .hint-txt {
    display: none;
  }
}

/* 手机宽度（<520px）用 4 列 × 3 行：5 列时 "-53.4dB" 这种值会顶出格子。 */
@media (orientation: portrait) and (max-width: 520px) {
  .metrics {
    grid-template-columns: repeat(4, 1fr);
  }
}
</style>
