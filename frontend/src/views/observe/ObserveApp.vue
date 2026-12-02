<script setup lang="ts">
// 观测台（只读）：从 observe.html + observe.js 一比一迁移到 Vue 3。
// 图表用 canvas 自绘（不引入 chart.js 依赖），数据源三个：
//   GET /__health（1s）、GET /__events（SSE）、GET /__tail（2s）
import { nextTick, onMounted, onUnmounted, ref } from 'vue'
import { connectSse } from '@/api/sse'

// x 轴时间窗口（毫秒）：图表只显示最近这么长的时间，按真实时间戳滚动，
// 不随采样点数压缩。采样频率（pollHealth 间隔）与窗口解耦。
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
  const b = { id, key, val, cls }
  if (i >= 0) badges.value[i] = b
  else badges.value.push(b)
}

// ---------------------------------------------------------------- 时钟
const clock = ref('')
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
interface Series {
  label: string
  color: string
  fill?: string
  data: { t: number; v: number | null }[] // 每个点带真实时间戳（epoch ms）
  right?: boolean
  range?: [number, number] // 显式 [min, max]；省略则按数据自动（支持负值）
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
  constructor(canvas: HTMLCanvasElement, series: Series[], windowMs = WINDOW_MS) {
    this.canvas = canvas
    this.series = series
    this.windowMs = windowMs
  }

  push(now: Date, values: (number | null)[]) {
    const t = now.getTime()
    this.tNow = t
    const cutoff = t - this.windowMs
    for (let i = 0; i < this.series.length; i++) {
      const arr = this.series[i].data
      arr.push({ t, v: values[i] ?? null })
      // 滚出时间窗口的点直接丢弃 —— 窗口宽度恒定，永不压缩
      while (arr.length && arr[0].t < cutoff) arr.shift()
    }
    this.draw()
  }

  private axisRange(right: boolean): [number, number] {
    // 显式范围优先（如 dBFS 用 [-60, 0]、比例用 [0, 1]）
    for (const s of this.series) {
      if (s.right === right && s.range) return [s.range[0], s.range[1]]
    }
    // 否则按窗口内数据自动求 min/max（支持负值）
    let lo = 0
    let hi = 1
    for (const s of this.series) {
      if (s.right !== right) continue
      for (const p of s.data) {
        if (p.v == null) continue
        lo = Math.min(lo, p.v)
        hi = Math.max(hi, p.v)
      }
    }
    if (hi === lo) hi = lo + 1
    const pad = (hi - lo) * 0.1
    return [lo - pad, hi + pad]
  }

  draw() {
    const cv = this.canvas
    const dpr = window.devicePixelRatio || 1
    const w = cv.clientWidth
    const h = cv.clientHeight
    if (!w || !h) return
    if (cv.width !== w * dpr) {
      cv.width = w * dpr
      cv.height = h * dpr
    }
    const g = cv.getContext('2d')
    if (!g) return
    g.setTransform(dpr, 0, 0, dpr, 0, 0)
    g.clearRect(0, 0, w, h)

    const padL = 30
    const padR = 30
    const padT = 26
    const padB = 18
    const plotW = w - padL - padR
    const plotH = h - padT - padB

    // 图例（顶部一行，横向排列）—— 不画图例，用户根本不知道哪条线是什么
    g.textAlign = 'left'
    g.textBaseline = 'middle'
    let lx = padL
    for (const s of this.series) {
      g.fillStyle = s.color
      g.fillRect(lx, 8, 8, 8)
      g.fillStyle = COLORS.dim
      g.font = '10px ui-monospace,Menlo,monospace'
      g.fillText(s.label, lx + 12, 12)
      lx += 12 + g.measureText(s.label).width + 18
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
      for (let k = 0; k <= 4; k++) {
        const yy = padT + (plotH * k) / 4
        const rv = hiR - ((hiR - loR) * k) / 4
        g.fillText(fmtAxis(rv), padL + plotW + 4, yy)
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
      g.fillText(secAgo === 0 ? '现在' : '-' + secAgo + 's', tx, padT + plotH + 4)
    }

    // 折线
    for (const s of this.series) {
      const [lo, hi] = s.right ? [loR, hiR] : [loL, hiL]
      const pts: [number, number][] = []
      for (const p of s.data) {
        if (p.v == null) continue
        pts.push([x(p.t), y(p.v, lo, hi)])
      }
      if (pts.length < 2) continue
      if (s.fill) {
        g.beginPath()
        g.moveTo(pts[0][0], padT + plotH)
        for (const [px, py] of pts) g.lineTo(px, py)
        g.lineTo(pts[pts.length - 1][0], padT + plotH)
        g.closePath()
        g.fillStyle = s.fill
        g.fill()
      }
      g.beginPath()
      g.moveTo(pts[0][0], pts[0][1])
      for (const [px, py] of pts) g.lineTo(px, py)
      g.strokeStyle = s.color
      g.lineWidth = 1.4
      g.stroke()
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
interface SignalRow { t: string; tag: string; cls: string; text: string }
const signals = ref<SignalRow[]>([])
function appendSignal(tag: string, text: string, cls: string) {
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  signals.value.push({
    t: p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds()),
    tag,
    cls,
    text,
  })
  if (signals.value.length > 200) signals.value.shift()
  scrollBottom(sigEl.value)
}

// ---------------------------------------------------------------- 日志流
interface LogRow { t: string; tag: string; cls: string; text: string; dim?: boolean }
const logs = ref<LogRow[]>([])
const LOG_RE = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3})\s+(\w+)\s+\w+\s+(.*)$/
let logAnchor: string | null = null
function appendLog(line: string) {
  const m = LOG_RE.exec(line)
  if (m) {
    const t = m[1].slice(11)
    const lvl = m[2]
    const msg = m[3]
    let tag = 'log'
    let cls = ''
    if (msg.startsWith('听到')) {
      tag = '听到'
      cls = 'heard'
    } else if (msg.startsWith('vision')) {
      tag = 'vision'
      cls = 'sig'
    } else if (msg.startsWith('!!') || msg.startsWith('委托')) {
      tag = '告警'
      cls = 'warn'
    } else if (msg.startsWith('上行电平过低')) {
      tag = '告警'
      cls = 'err'
    } else if (lvl === 'WARN' || lvl === 'ERROR') {
      tag = lvl
      cls = 'err'
    }
    logs.value.push({ t, tag, cls, text: msg })
  } else {
    logs.value.push({ t: '', tag: '', cls: '', text: line, dim: true })
  }
  if (logs.value.length > 500) logs.value.shift()
  scrollBottom(logEl.value)
}

// ---------------------------------------------------------------- 健康轮询
let prevPushed: number | null = null
let prevGated: number | null = null
let prevDrops: number | null = null
let prevHealthAt = 0
async function pollHealth() {
  try {
    const r = await fetch('/__health', { cache: 'no-store' })
    const h = await r.json()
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
    // 帧率/丢帧率/门控率都按「实际时间差」归一化到每秒
    const nowMs = now.getTime()
    const dt = prevHealthAt ? (nowMs - prevHealthAt) / 1000 : 0
    const fps = prevPushed == null || !dt ? 0 : Math.max(0, (up.pushed || 0) - prevPushed) / dt
    const gps = prevGated == null || !dt ? 0 : Math.max(0, (up.gated || 0) - prevGated) / dt
    const dps = prevDrops == null || !dt ? 0 : Math.max(0, (up.drops || 0) - prevDrops) / dt
    prevPushed = up.pushed || 0
    prevGated = up.gated || 0
    prevDrops = up.drops || 0
    prevHealthAt = nowMs

    uplinkChart?.push(now, [fps, gps, dps])
    const mic = h.mic || {}
    const enh = h.enhance || {}
    // 实时电平（200ms 窗口）优先；老服务端没这个字段时回退到 5 秒窗口的中位数
    const dbfs = mic.dbfs_now != null ? mic.dbfs_now : mic.dbfs_median != null ? mic.dbfs_median : null
    levelChart?.push(now, [dbfs, enh.gated_ratio != null ? enh.gated_ratio : null])

    // 关键诊断信号 —— 说话没反应时，先看这三个「龄」：
    //   上行龄 = 多久没推帧了（判断麦克风/客户端在不在送）
    //   引擎龄 = 引擎最后事件多久前（finish = 刚答完一轮）
    //   ASR 龄 = 多久没听到转写（判断引擎在不在听）
    const upAge = up.last_push_age != null ? up.last_push_age + 's' : '—'
    const evtAge = up.last_event_age != null ? up.last_event_age + 's' : '—'
    const asrAge = h.last_asr_age != null ? h.last_asr_age + 's' : '—'
    badge('upage', '上行', upAge, up.last_push_age != null && up.last_push_age > 2 ? 'err' : '')
    badge('asr', 'ASR', asrAge, h.last_asr_age != null && h.last_asr_age > 10 ? 'err' : '')
    badge('evt', '', up.last_event || '—', up.last_event ? 'on' : '')

    metric('fps', '帧率/秒', String(Math.round(fps)), 'up')
    metric('drops', '丢帧累计', fmt(up.drops || 0), (up.drops || 0) > 0 ? 'drop' : '')
    metric('dbfs', '电平 dBFS', dbfs != null ? dbfs : '—', '')
    metric('evt', '引擎龄', evtAge, 'acc')
    metric('upage', '上行龄', upAge, '')
    metric('bytes', '下行 MB', ((h.audio_bytes_sent || 0) / 1048576).toFixed(1), '')
  } catch {
    /* 服务重启瞬间会失败，忽略，下一轮重试 */
  }
}

// ---------------------------------------------------------------- 日志轮询
async function pollLogs() {
  try {
    const r = await fetch('/__tail?n=200', { cache: 'no-store' })
    const d = await r.json()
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
    /* ignore */
  }
}

// ---------------------------------------------------------------- 生命周期
let offSse: (() => void) | null = null
let healthTimer: ReturnType<typeof setInterval> | null = null
let logTimer: ReturnType<typeof setInterval> | null = null
let clockTimer: ReturnType<typeof setInterval> | null = null

onMounted(() => {
  tickClock()
  clockTimer = setInterval(tickClock, 1000)

  if (cUplink.value)
    uplinkChart = new LineChart(cUplink.value, [
      { label: '上行帧/秒', color: COLORS.cool, fill: 'rgba(63,224,255,.12)', data: [] },
      { label: '门控/秒', color: COLORS.warm, data: [] },
      { label: '丢帧/秒(右)', color: COLORS.live, data: [], right: true },
    ], 30000) // 上行流 30s 窗口：帧率是慢信号，看趋势
  if (cLevel.value)
    levelChart = new LineChart(cLevel.value, [
      { label: '电平 dBFS', color: COLORS.accent, fill: 'rgba(217,255,67,.10)', data: [], range: [-60, 0] },
      { label: '门控比例(右)', color: COLORS.warm, data: [], right: true, range: [0, 1] },
    ], 5000) // 电平 5s 窗口：快信号，看起伏

  window.addEventListener('resize', () => {
    uplinkChart?.resize()
    levelChart?.resize()
  })

  offSse = connectSse({
    state: (d) => {
      const text = ['phase', 'scene', 'studio', 'muted', 'director']
        .filter((k) => (d as any)[k] != null)
        .map((k) => k + '=' + (d as any)[k])
        .join(' ')
      appendSignal('state', text, 'state')
    },
    prep: (p) => appendSignal('prep', 'count=' + (p.count != null ? p.count : '?'), 'sig'),
    busy: (b) => appendSignal('busy', JSON.stringify(b), 'sig'),
    directive: (d) => appendSignal('directive', (d.name || '') + (d.label != null ? ' ' + d.label : ''), 'sig'),
    mic: (m) => appendSignal('mic', JSON.stringify(m), 'sig'),
    subtitle: (s) => appendSignal('subtitle', s.text || '', 'sig'),
    stopPlay: () => appendSignal('stop', '停止播放', 'sig'),
    onopen: () => appendSignal('SSE', '事件流已连接', 'sig'),
  })

  pollHealth()
  pollLogs()
  // 采样 500ms：5 秒窗口内约 10 个点，曲线够平滑；帧率已按时间差归一化
  healthTimer = setInterval(pollHealth, 500)
  logTimer = setInterval(pollLogs, 2000)
})

onUnmounted(() => {
  offSse?.()
  if (healthTimer) clearInterval(healthTimer)
  if (logTimer) clearInterval(logTimer)
  if (clockTimer) clearInterval(clockTimer)
})
</script>

<template>
  <header>
    <div class="logo"><em>◉</em>观测台</div>
    <div class="badges">
      <span v-for="b in badges" :key="b.id" class="badge" :class="b.cls"><span class="k">{{ b.key }}</span> {{ b.val }}</span>
    </div>
    <div class="spacer"></div>
    <label class="autoscroll"><input type="checkbox" v-model="autoScroll" /> 自动滚动</label>
    <div class="hint">只读 · 不碰主系统 · <span id="clock">{{ clock }}</span></div>
  </header>

  <main>
    <div class="card">
      <h2>上行数据流（帧率 / 丢帧 / 门控）</h2>
      <div class="body"><div class="chart-wrap"><canvas ref="cUplink"></canvas></div></div>
    </div>
    <div class="card">
      <h2>麦克风电平 与 前处理门控</h2>
      <div class="body"><div class="chart-wrap"><canvas ref="cLevel"></canvas></div></div>
    </div>
    <div class="card">
      <h2>控制信号（SSE 实时）</h2>
      <div class="body"><div ref="sigEl" class="stream">
        <div v-for="(s, i) in signals" :key="i" class="row">
          <span class="t">{{ s.t }}</span><span class="tag" :class="s.cls">{{ s.tag }}</span><span class="msg">{{ s.text }}</span>
        </div>
      </div></div>
    </div>
    <div class="card">
      <h2>实时日志（audio.log）</h2>
      <div class="body"><div ref="logEl" class="stream">
        <div v-for="(l, i) in logs" :key="i" class="row">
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
}
header .logo {
  font-weight: 700;
  font-size: 15px;
  letter-spacing: 0.5px;
}
header .logo em {
  color: var(--accent);
  font-style: normal;
  margin-right: 6px;
}
.badges {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-left: 8px;
}
.badge {
  font-size: 12px;
  padding: 3px 10px;
  border-radius: 12px;
  border: 1px solid var(--line);
  color: var(--dim);
  background: transparent;
  white-space: nowrap;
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
}
.autoscroll {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  color: var(--dim);
  cursor: pointer;
  user-select: none;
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
  gap: 10px;
  padding: 10px;
  min-height: 0;
}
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
.card .body {
  flex: 1;
  min-height: 0;
  position: relative;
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
  color: var(--ink);
  border-color: var(--ink);
}
.stream .msg {
  color: var(--ink);
}
.stream .msg.dim {
  color: var(--dim);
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
</style>
