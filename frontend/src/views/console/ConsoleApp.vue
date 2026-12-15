<script setup lang="ts">
// 导演台（控制台）：阶段 / 版面 / 声音 / 准备 / 场次历史。
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { connectSse } from '@/api/sse'
import type { StageState } from '@/api/types'
import {
  AVATAR_MODELS,
  DEFAULT_AVATAR_LOOK,
  normalizeAvatarLook,
  visibleAvatarModels,
  type AvatarLook,
} from '@/lib/avatar-presets'
import { WALL_BACKDROPS } from '@/lib/studio-backdrop'
import {
  activePresetOf,
  isLivePhase,
  sanitizeSnapshot,
  MAX_PRESETS,
  type StudioPresetSnapshot,
} from '@/lib/studio-presets'

const S = reactive<Partial<StageState>>({
  scene: '',
  media: { kind: 'none', url: '', title: '', sound: false, mute_ai: true },
  phase: 'prep',
  muted: false,
  studio: 'talk',
  floor: 'auto',
  translate: true,
  subtitle_ext: false,
  voice: '',
  rate: 1,
  agc: true,
  hold: false,
  live_at: 0,
  rundown: [],
  rundownIndex: -1,
  ai: {},
  version: '',
})

const prepLines = ref<{ who: string; text: string }[]>([])
const prepCnt = ref('0')
const prepPending = ref(false)
const prepLogEl = ref<HTMLElement | null>(null)
let prepStick = true          // 贴着底部：新消息到了才自动滚；用户上翻时不打扰
let prepAutoAt = 0            // 上次程序滚动的时间：别把它当成「用户往上翻」
const histList = ref<any[]>([])
const histCur = ref('')
const histTotalCount = ref(0)
const histError = ref(false)
const histTotal = computed(() => {
  const n = histTotalCount.value || histList.value.length
  if (!n) return ''
  return n > histList.value.length ? `最近 ${histList.value.length} / ${n} 场` : `${n} 场`
})

function histTitle(m: any): string {
  return String((m && m.title) || '').trim() || '未命名场次'
}
function histWhen(m: any): string {
  return String((m && m.started_at) || '').replace('T', ' ').slice(5, 16)
}
function histTurns(m: any): number {
  return Number((m && m.turns) || 0)
}
function histProblems(m: any): string[] {
  return Array.isArray(m && m.problems) ? m.problems : []
}
/** 这场用的哪位主播：老的场次没有 persona 字段，就空着。 */
function histPersona(m: any): string {
  const id = String((m && m.persona) || '').trim()
  if (!id) return ''
  const p = personaById(id)
  return p ? p.name : id
}
const statusText = ref('')
const sseOk = ref(true)
// 收播过程卡：和舞台页同一份 SSE busy 事件，导演台也得看得见「到哪一步了」。
const busy = ref(false)
const phaseBusy = ref(false)
const busyText = ref('')
const busyMode = ref('')
const busySteps = ref<string[]>([])
const busyStep = ref(0)
const busyNote = ref('')
const busySec = ref(0)
let busyTimer: ReturnType<typeof setInterval> | null = null
let busyT0 = 0
const busyPct = computed(() => {
  const n = busySteps.value.length
  if (!n) return 0
  const i = Math.min(busyStep.value, n - 1)
  const within = Math.min(0.9, busySec.value / 12)
  return Math.min(96, Math.round(((i + within) / n) * 100))
})
function endBusy() {
  busy.value = false
  busyNote.value = ''
  if (busyTimer) { clearInterval(busyTimer); busyTimer = null }
  busySec.value = 0
}
const newTitle = ref('')
const newSub = ref('')
const personaList = ref<any[]>([])
const personaCur = ref('')
const personaSel = ref('')
const personaEditId = ref('')
const personaEditText = ref('')
const personaNewId = ref('')
const personaSaving = ref(false)
// 人设卡的声音/形象草稿：只在「保存」时落到预设文件。
// 注意和 S.voice / S.rate / S.avatar（本场正在用的）分开 —— 编辑一张卡不等于
// 立刻改台子，只有这张卡正是本场在用的那张时才顺带推给舞台。
const personaDraft = reactive({
  voice: '',
  rate: 1,
  avatar: { ...DEFAULT_AVATAR_LOOK } as AvatarLook,
})
// 导演台模型下拉只放 native + adapted（experimental 未验证，不放出来误导选型）。
const directorModels = visibleAvatarModels()
// 音色下拉目前只有这几套（供应商给的 6 个基础声线）。输入框仍允许手填：
// 换供应商时新 id 不用改前端也能试。
const VOICE_IDS = ['alloy', 'echo', 'fable', 'onyx', 'nova', 'shimmer']
// 音源：当前用的是哪个输入 + 本机能选哪些。文件名/标签都在服务端 /__health 里，
// 这里只负责显示和「换」。
const micDevs = ref<string[]>([])
const micDevNow = ref('')
const micRefreshBusy = ref(false)

// 音频健康：慢信号走 /__health（2 秒），快信号走 SSE levels（100ms）。
// 两边分开记：电平回答「设备有没有出声」，识别龄回答「引擎听没听见」——
// 前者坏了后者必然也坏，反过来却未必（静音门吞帧、虚拟声卡只送零）。
const audioHealth = reactive({
  want: '',
  device: '',
  virtual: false,
  lowLevel: false,
  hint: '',
  zeroRatio: 0,
  gaps: 0,
  frames: 0,
  dbfsNow: null as number | null,
  dbfsMedian: null as number | null,
  vadRequested: '',
  vadActual: '',
  vadHop: null as number | null,
  enhance: null as any,
  noiseGate: null as any,
  caps: null as any,
  language: '',
  lastAsrAge: null as number | null,
  listenReady: false,
  clients: 0,
  healthAt: 0,
})
const micLevel = reactive({
  recv: null as number | null,
  raw: null as number | null,
  out: null as number | null,
  peak: null as number | null,
  gate: null as number | null,
  ngate: null as number | null,
  at: 0,
})
let micPeakAt = 0
let micWaitUntil = 0            // 刚换设备：给两秒再判「没信号」，别一换就报红
const lastAsr = reactive({ text: '', final: false, at: 0 })
const clockAt = ref(Date.now())

// 每台设备上一次听到的电平：只有它被打开时才采得到，所以是「上次」不是「实时」。
// 下拉里带上这个，才能避免反复选到同一台没声音的设备。
const DEVICE_LEVEL_KEY = 'console.micLevels.v1'
const deviceLevels = reactive<Record<string, number>>(readDeviceLevels())
let deviceLevelsDirty = false
let deviceLevelsSavedAt = 0

function readDeviceLevels(): Record<string, number> {
  try {
    const d = JSON.parse(localStorage.getItem(DEVICE_LEVEL_KEY) || '{}')
    if (!d || typeof d !== 'object' || Array.isArray(d)) return {}
    const out: Record<string, number> = {}
    for (const [k, v] of Object.entries(d)) {
      if (typeof v === 'number' && Number.isFinite(v)) out[k] = v
    }
    return out
  } catch {
    return {}
  }
}

function flushDeviceLevels() {
  if (!deviceLevelsDirty) return
  const now = Date.now()
  if (now - deviceLevelsSavedAt < 10000) return
  // 只留最近见过的 20 台，别让换过的耳机把 localStorage 撑成垃圾桶。
  const keys = Object.keys(deviceLevels)
  for (const k of keys.slice(0, Math.max(0, keys.length - 20))) delete deviceLevels[k]
  try {
    localStorage.setItem(DEVICE_LEVEL_KEY, JSON.stringify(deviceLevels))
  } catch {
    /* 隐私模式下 localStorage 会抛；记不住不影响本次操作 */
  }
  deviceLevelsDirty = false
  deviceLevelsSavedAt = now
}

let prepLast = 0
let toastTimer: ReturnType<typeof setTimeout> | null = null
let prepTimer: ReturnType<typeof setInterval> | null = null
let histTimer: ReturnType<typeof setInterval> | null = null
let rtcTimer: ReturnType<typeof setInterval> | null = null
let offSse: (() => void) | null = null

// 导演台整体等比缩放：以 1180 设计宽为基准，窗口越宽界面越大（最多 1.6 倍）；
// 窄窗保持 1 倍，交给列模式断点（760 / 1024）回流，避免字被压小。
const ZOOM_BASE = 1180
const ZOOM_MAX = 1.6

function applyUiZoom() {
  const z = Math.min(ZOOM_MAX, Math.max(1, window.innerWidth / ZOOM_BASE))
  document.documentElement.style.setProperty('--ui-zoom', z.toFixed(3))
}

// 缩放只写一个 CSS 变量，直接跟随 resize 即可（无需 rAF；后台窗口也能算对）。
const onWinResize = () => applyUiZoom()

// 挂载前先算一次，避免首帧按 1 倍画出来再跳一下。
applyUiZoom()

function toast(msg: string) {
  statusText.value = msg
  if (toastTimer) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => (statusText.value = ''), 1400)
}

async function post(path: string, body: unknown): Promise<any> {
  try {
    const r = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    })
    const d = await r.json().catch(() => ({}))
    return r.ok ? d : Object.assign({ ok: false }, d)
  } catch (e) {
    return { ok: false, why: '服务没应' + (e instanceof Error ? '：' + e.message : '') }
  }
}

// ---------------------------------------------------------------- 状态加载
function applyState(s: Partial<StageState>) {
  if (!s) return
  Object.assign(S, s)
}

async function loadStage() {
  try {
    const r = await fetch('/__state', { cache: 'no-store' })
    const env = await r.json()
    if (env && env.state) applyState(env.state)
  } catch {
    /* ignore */
  }
}

async function setStage(patch: Record<string, unknown>, msg: string) {
  const r = await post('/__stage', patch)
  if (r && r.ok) {
    toast(msg)
    loadStage()
  } else {
    toast('没切成：' + ((r && r.why) || '服务没应'))
  }
}

// ---------------------------------------------------------------- 准备 · 导演
// SSE prep 事件和 3 秒轮询会同时触发；用重入锁避免同一批行被 push 两次。
let prepBusy = false
let prepSid = ''
let prepGen = 0
let prepReload = false

/** 换场时清掉上一场的场次级界面态：准备面板 + 最近识别。 */
function resetSessionUi() {
  prepGen++
  prepSid = ''
  prepLines.value = []
  prepLast = 0
  prepPending.value = false
  prepCnt.value = '0'
  lastAsr.text = ''
  lastAsr.final = false
  lastAsr.at = 0
  prepReload = true
}

async function loadPrep() {
  if (prepBusy) return
  prepBusy = true
  prepReload = false
  const gen = prepGen
  try {
    const r = await fetch('/__prep?since=' + prepLast, { cache: 'no-store' })
    const d = await r.json()
    if (gen !== prepGen) return
    const sid = String(d.sid || '')
    // 页面还在旧场上轮询时后台已经换场：旧游标作废，整块从头拉。
    if (sid && prepSid && sid !== prepSid) {
      resetSessionUi()
      return
    }
    if (sid) prepSid = sid
    const rows = d.rows || d.prep || []
    for (const x of rows) {
      prepLines.value.push({ who: x.who, text: x.text })
      if (x.who === '导演') prepPending.value = false
      if (x.t) prepLast = Math.max(prepLast, x.t)
    }
    if (prepLines.value.length > 200) prepLines.value.splice(0, prepLines.value.length - 200)
    prepCnt.value = String(typeof d.total === 'number' ? d.total : rows.length)
  } catch {
    /* ignore */
  } finally {
    prepBusy = false
    if (prepReload) {
      prepReload = false
      void loadPrep()
    }
  }
}

async function submitPrep() {
  const inp = document.getElementById('prepText') as HTMLInputElement | null
  const t = (inp?.value || '').trim()
  if (!t) return
  // 不做本地预插：等 /__prep 落盘后由 SSE/轮询拉回来，免得同一句出现两遍；
  // 这段空窗用一个「正在看…」占位盖住。
  prepPending.value = true
  try {
    const r = await post('/__prep', { who: '王哥', text: t, kind: 'text' })
    if (!r || r.ok === false || !r.count) {
      prepPending.value = false
      toast('没发出去：' + ((r && r.why) || '还没有场次，先新开一场'))
      return
    }
    if (inp) inp.value = ''
    await loadPrep()
  } catch (e) {
    prepPending.value = false
    toast('没发出去：' + (e instanceof Error ? e.message : String(e)))
  }
}

// 准备记录：新消息到了跟到底；长回复对齐开头（滚到底只会看见尾巴）；
// 用户自己往上翻时不硬拽，回到底部附近再恢复跟随。
async function prepToBottom(force = false) {
  await nextTick()
  const el = prepLogEl.value
  if (!el) return
  if (!force && !prepStick) return
  const last = el.lastElementChild as HTMLElement | null
  if (!force && last && last.offsetHeight > el.clientHeight * 0.6) {
    const top = last.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop
    el.scrollTop = Math.max(0, top - 8)
  } else {
    el.scrollTop = el.scrollHeight
  }
  prepAutoAt = Date.now()
}
function onPrepScroll() {
  const el = prepLogEl.value
  if (!el) return
  // 程序滚动（跟到最新）也会触发 scroll：120ms 内不当成用户上翻。
  if (Date.now() - prepAutoAt < 120) return
  prepStick = el.scrollHeight - el.scrollTop - el.clientHeight < 48
}
watch(() => prepLines.value.length, () => prepToBottom())
watch(prepPending, () => prepToBottom())

// ---------------------------------------------------------------- 场次历史
function plain(t: string): string {
  return String(t)
    .replace(/^#{1,6}\s*/gm, '')
    .replace(/\*\*/g, '')
    .replace(/^\s*[-*]\s+/gm, '· ')
    .replace(/`/g, '')
}

const openedSummary = ref<Record<string, string>>({})

async function toggleSummary(m: any) {
  if (openedSummary.value[m.id]) {
    delete openedSummary.value[m.id]
    return
  }
  openedSummary.value[m.id] = '读取中…'
  try {
    const r = await fetch('/__summary?sid=' + m.id, { cache: 'no-store' })
    const d = await r.json()
    let txt = plain((d && d.summary) || '这一场没有总结。')
    const miss = m.problems || []
    if (miss.length) txt = '缺：' + miss.join('；') + '\n\n' + txt
    openedSummary.value[m.id] = txt
  } catch {
    openedSummary.value[m.id] = '读不到这场记录。'
  }
}

async function loadHist() {
  try {
    const r = await fetch('/__sessions', { cache: 'no-store' })
    if (!r.ok) throw new Error(String(r.status))
    const d = await r.json()
    histList.value = (d && d.sessions) || []
    histCur.value = (d && d.current) || ''
    histTotalCount.value = Number((d && d.total) || histList.value.length)
    histError.value = false
  } catch {
    histError.value = true          // 下次轮询自动重试，不覆盖已有列表
  }
}

const restartArm = ref('')
let restartArmTimer: ReturnType<typeof setTimeout> | null = null

// 重开直播：复用一场的准备，直接开一场新的。
// 弹层里点 = 弹层本身就是确认；场次历史里那一列小按钮 = 要点两次（防误触，
// 也绕开 WKWebView 里 window.confirm 直接返回 false 的坑）。
async function restartSession(from?: string) {
  if (newBusy.value) return
  if (from && restartArm.value !== from) {
    restartArm.value = from
    toast('再按一次确认：复用「' + from + '」的准备，立刻开新场')
    if (restartArmTimer) clearTimeout(restartArmTimer)
    restartArmTimer = setTimeout(() => { restartArm.value = '' }, 5000)
    return
  }
  if (restartArmTimer) { clearTimeout(restartArmTimer); restartArmTimer = null }
  restartArm.value = ''
  newBusy.value = true
  newErr.value = ''
  try {
    const r = await post('/__restart', from ? { from } : {})
    if (!r || !r.ok) {
      const msg = (r && r.why) || '重开失败'
      if (newOpen.value) newErr.value = msg
      else toast(msg)
      return
    }
    newOpen.value = false
    toast('已重开，进入直播')
    setTimeout(() => location.reload(), 500)
  } catch (e) {
    const msg = '重开失败：' + (e instanceof Error ? e.message : String(e))
    if (newOpen.value) newErr.value = msg
    else toast(msg)
  } finally {
    newBusy.value = false
    endBusy()
  }
}

// 删除一场历史：两下确认（和「重开」同一套防误触）。当前场前端先拦，
// 服务端再拦一次 —— 目录连内容一起删，删了找不回来。
const delArm = ref('')
let delArmTimer: ReturnType<typeof setTimeout> | null = null

async function dropSession(m: any) {
  if (m.id === histCur.value) {
    toast('当前场不能删：先开新一场再删')
    return
  }
  if (delArm.value !== m.id) {
    delArm.value = m.id
    toast('再按一次确认：删掉「' + histTitle(m) + '」，删了找不回来')
    if (delArmTimer) clearTimeout(delArmTimer)
    delArmTimer = setTimeout(() => { delArm.value = '' }, 5000)
    return
  }
  if (delArmTimer) { clearTimeout(delArmTimer); delArmTimer = null }
  delArm.value = ''
  const r = await post('/__sessions/delete', { sid: m.id })
  if (!r || !r.ok) {
    toast('没删掉：' + ((r && r.why) || '服务没应'))
    return
  }
  delete openedSummary.value[m.id]
  toast('已删除「' + histTitle(m) + '」')
  loadHist()
}

// ---------------------------------------------------------------- 阶段
async function doPhase(ph: string) {
  if (phaseBusy.value) return
  phaseBusy.value = true
  try {
    const r = await post('/__phase', { phase: ph })
    if (r && r.ok) {
      setTimeout(loadHist, 800)
      toast('已切到「' + ({ prep: '准备', live: '直播中', pause: '暂停', end: '结束' } as Record<string, string>)[ph] + '」')
      loadStage()
    } else {
      toast('没切成：' + ((r && r.why) || '服务没应'))
    }
  } catch (e) {
    toast('没切成：' + (e instanceof Error ? e.message : '服务没应'))
  } finally {
    phaseBusy.value = false
    endBusy()
  }
}

// ---------------------------------------------------------------- 新开一场
// 一个入口：阶段栏那颗按钮。弹层里决定「先对词」还是「直接开播」。
const newOpen = ref(false)
const newPrepFirst = ref(true)
const newErr = ref('')
const newBusy = ref(false)

const suggestTitle = computed(() => {
  const d = new Date()
  const n = (histTotalCount.value || histList.value?.length || 0) + 1
  return `${d.getMonth() + 1}-${String(d.getDate()).padStart(2, '0')} · 第 ${n} 场`
})
const canNew = computed(() => !!newTitle.value.trim() && !!newSub.value.trim())

function openNew() {
  if (S.phase === 'live' || S.phase === 'pause') return
  newErr.value = ''
  newOpen.value = true
  if (!newTitle.value.trim()) newTitle.value = suggestTitle.value
  nextTick(() => document.querySelector<HTMLInputElement>('.ns input')?.focus())
}

async function newShow() {
  const title = newTitle.value.trim() || suggestTitle.value
  const subtitle = newSub.value.trim()
  if (!title || !subtitle) {
    newErr.value = '标题和副标题都要填'
    return
  }
  newBusy.value = true
  newErr.value = ''
  try {
    const r = await post('/__newshow', { title, subtitle, persona: personaSel.value })
    if (!r || !r.ok) {
      newErr.value = (r && r.why) || '服务没应'
      return
    }
    newOpen.value = false
    resetSessionUi()
    newTitle.value = ''
    newSub.value = ''
    loadStage()
    loadHist()
    loadPersonas()
    loadPrep()
    if (newPrepFirst.value) {
      toast('新的一场已建好 · 进准备')
    } else {
      toast('新的一场已建好 · 开播')
      await doPhase('live')
    }
  } finally {
    newBusy.value = false
  }
}

// ---------------------------------------------------------------- 人设 · AI 主播
function personaById(id: string) {
  return personaList.value.find((p) => p.id === id)
}

/** 场次里空的 persona 就是默认「半拍」。比较「这张卡是不是本场在用的」时得算上。 */
const currentPersonaId = computed(() => personaCur.value || 'banpai')
function isCurrentPersona(id: string) {
  return !!id && id === currentPersonaId.value
}

/** 把人设正文 + 声音/形象一起灌进编辑器。 */
function syncPersonaDraft(id: string) {
  const p = personaById(id)
  if (!p) return
  personaEditId.value = id
  personaEditText.value = p.content || ''
  personaDraft.voice = p.voice || ''
  personaDraft.rate = Number(p.rate || 1) || 1
  Object.assign(personaDraft.avatar, normalizeAvatarLook(p.avatar))
}

async function loadPersonas() {
  try {
    const r = await fetch('/__personas', { cache: 'no-store' })
    const d = await r.json()
    personaList.value = d.personas || []
    personaCur.value = d.current || ''
    if (!personaSel.value) personaSel.value = d.current || ''
    // 没在编辑时，让编辑器跟着「当前场次」的人设走；
    // 正在编辑且没脏时也刷新（别的页面可能改了同一张卡），脏了/新建未落盘就留着人的输入。
    const keep = !!personaEditId.value
      && (!!personaById(personaEditId.value) || personaDirty.value)
    if (!keep) {
      syncPersonaDraft(currentPersonaId.value || (personaList.value[0] || {}).id || '')
    } else if (!personaDirty.value) {
      syncPersonaDraft(personaEditId.value)
    }
  } catch {
    /* ignore */
  }
}

function editPersona(id: string) {
  if (!id || id === personaEditId.value) return
  disarmPersonaDelete()
  if (personaDirty.value) toast('上一张卡有没保存的改动，已放下（先保存才留得住）')
  syncPersonaDraft(id)
}

function newPersona() {
  const id = personaNewId.value.trim()
  if (!id) {
    toast('先给新人设起个 id（英文/数字/下划线）')
    return
  }
  if (id === 'banpai' || personaById(id)) {
    toast('人设「' + id + '」已存在：先选中它再改，新建请换个 id')
    return
  }
  personaNewId.value = ''
  disarmPersonaDelete()
  personaEditId.value = id
  personaEditText.value = '# ' + id + ' · 新人设\n\n> 第二人称、命令式；既是人物设定，也是 system prompt。\n\n---\n\n你叫**' + id + '**。\n\n你是这场直播里王哥的搭档。你和王哥共用同一个房间、同一支麦克风、同一个声场。\n\n## 你是什么\n\n你是 AI。你不装。\n\n## 性格\n\n（写 3-5 条）\n\n## 怎么说话\n\n（语言风格，具体到句式）\n\n## 你不做什么\n\n## 声音\n\n（音色 / 语速）\n\n## 一句话自我介绍\n\n> 我是' + id + '。\n\n## 和主持人的关系\n\n## 语气红线\n\n- 不许质问、埋怨、阴阳怪气。\n- 不许用「嗯」「哦」「啊」「行」「好」作为整句回答。\n'
  personaDraft.voice = ''
  personaDraft.rate = 1
  Object.assign(personaDraft.avatar, DEFAULT_AVATAR_LOOK)
}

function personaCardBody(id: string) {
  return {
    id,
    content: personaEditText.value,
    voice: personaDraft.voice.trim(),
    rate: Number(personaDraft.rate) || 1,
    avatar: { ...personaDraft.avatar },
  }
}

async function savePersona() {
  if (personaSaving.value) return
  const id = personaEditId.value.trim()
  if (!id) {
    toast('人设 id 不能为空')
    return
  }
  if (!personaEditText.value.trim()) {
    toast('内容不能为空')
    return
  }
  const body = personaCardBody(id)
  const snapshot = JSON.stringify(body)
  personaSaving.value = true
  try {
    const r = await post('/__personas', body)
    if (!r || !r.ok) {
      toast('没存上：' + ((r && r.why) || '服务没应'))
      return
    }
    // 这张卡就是本场在用的：语速/形象立即生效，音色等下一次建会话（下一场）。
    // 别的卡只存文件，不碰正在播的台子。
    if (isCurrentPersona(id)) {
      const live = await post('/__stage', {
        voice: body.voice,
        rate: body.rate,
        avatar: body.avatar,
      })
      if (live && live.ok) loadStage()
      else toast('人设已存，但本场参数没推上：' + ((live && live.why) || '服务没应'))
    }
    toast('人设已存：' + r.id + (isCurrentPersona(id) ? ' · 语速/形象已用于本场，音色下一场' : ' · 下次用这张卡时生效'))
    await loadPersonas()
    // 以落盘版为准：正文尾部的空行被服务端 strip 过，不重新灌一次会一直显示「未保存」。
    // 只有编辑器仍停在这张卡、内容还是本次提交的快照时才回灌；保存期间继续改的输入不能覆盖。
    if (personaEditId.value === id && JSON.stringify(personaCardBody(id)) === snapshot) {
      syncPersonaDraft(id)
    }
  } finally {
    personaSaving.value = false
  }
}

/** 复制一张卡：先落盘一份（否则下拉里看不见），再把人切过去，改完记得再保存。 */
async function duplicatePersona() {
  const src = editingPersona.value
  if (!src) {
    toast('先选一张要复制的人设')
    return
  }
  const used = new Set(personaList.value.map((p) => p.id))
  let n = 2
  let id = src.id + '-copy'
  while (used.has(id)) id = src.id + '-copy-' + n++
  const r = await post('/__personas', {
    id,
    content: src.content || '',
    voice: src.voice || '',
    rate: Number(src.rate || 1),
    avatar: normalizeAvatarLook(src.avatar),
  })
  if (!r || !r.ok) {
    toast('复制失败：' + ((r && r.why) || '服务没应'))
    return
  }
  await loadPersonas()
  syncPersonaDraft(id)
  toast('已复制为 ' + id + ' · 改完内容再点保存')
}

const personaDelArm = ref('')
let personaDelArmTimer: ReturnType<typeof setTimeout> | null = null

function disarmPersonaDelete() {
  personaDelArm.value = ''
  if (personaDelArmTimer) {
    clearTimeout(personaDelArmTimer)
    personaDelArmTimer = null
  }
}

async function removePersona() {
  const id = personaEditId.value.trim()
  if (!id) return
  const p = personaById(id)
  if (p && p.builtin) {
    toast('「' + p.name + '」是默认人设，不能删')
    return
  }
  if (isCurrentPersona(id)) {
    toast('「' + (p ? p.name : id) + '」是本场正在用的人设：先换人设/开新场再删')
    return
  }
  if (personaDelArm.value !== id) {
    personaDelArm.value = id
    toast('再按一次确认：删掉「' + (p ? p.name : id) + '」，删了找不回来')
    if (personaDelArmTimer) clearTimeout(personaDelArmTimer)
    personaDelArmTimer = setTimeout(disarmPersonaDelete, 5000)
    return
  }
  disarmPersonaDelete()
  const r = await post('/__personas/delete', { id })
  if (r && r.ok) {
    toast('已删：' + id)
    personaEditId.value = ''
    personaEditText.value = ''
    await loadPersonas()
  } else {
    toast('没删成：' + ((r && r.why) || '服务没应'))
  }
}

// ---------------------------------------------------------------- hold / yield
async function toggleHold() {
  const on = !S.hold
  const r = await post('/__hold', { on })
  if (r && r.ok) {
    S.hold = on
    toast(on ? '这一轮不接话' : '已取消')
  } else {
    toast('没设成：' + ((r && r.why) || '服务没应'))
  }
}

async function doYield() {
  const r = await post('/__yield', {})
  toast(r && r.ok ? '说完了 · 让她接' : '没接上：' + ((r && r.why) || '服务没应'))
}

// 全局静音：她只听不说。不是麦克风开关，也不影响 ASR/记录。
// 后端只在 /__mute 里写它；state.json 里的旧值会跨重启保留，所以必须给一个可见入口。
async function toggleMute() {
  const on = !S.muted
  const r = await post('/__mute', { on })
  if (r && r.ok) {
    S.muted = typeof r.muted === 'boolean' ? r.muted : on
    toast(on ? '静音 · 半拍只听不说' : '放开 · 半拍会回答')
    loadStage()
  } else {
    toast('没切成：' + ((r && r.why) || '服务没应'))
  }
}

async function workMode(w: string) {
  if (phaseBusy.value) return
  phaseBusy.value = true
  try {
    if (w === 'pause') {
      const r = await post('/__phase', { phase: 'pause' })
      if (r && r.ok) {
        toast('暂停')
        loadStage()
      } else toast('没暂停成：' + ((r && r.why) || '服务没应'))
      return
    }
    const r = await post('/__stage', { studio: w })
    if (!r || !r.ok) {
      toast('没切成：' + ((r && r.why) || '服务没应'))
      return
    }
    if (S.phase !== 'live') {
      const p = await post('/__phase', { phase: 'live' })
      if (!p || !p.ok) {
        toast('没切成：' + ((p && p.why) || '服务没应'))
        return
      }
    }
    toast(w === 'listen' ? '聆听' : '对话')
    loadStage()
  } catch (e) {
    toast('没切成：' + (e instanceof Error ? e.message : '服务没应'))
  } finally {
    phaseBusy.value = false
    endBusy()
  }
}

// 字幕开关已下线：subtitle_ext 只被写进 state/session，全仓库没有消费者；
// 舞台字幕一直由 ASR 事件驱动。等「字幕到底控制什么」定义清楚再放回来。

// ---------------------------------------------------------------- 音色（人设卡）
// 试听用「卡里的」音色/语速，不碰本场：听完再决定存不存。
// 默认念这张卡自己的自我介绍，否则选谁都听着像同一个人。
async function voiceTry() {
  const voice = personaDraft.voice.trim()
  const rate = Number(personaDraft.rate) || 1
  const text = String(editingPersona.value?.intro || '').trim()
  let actx: AudioContext | null = null
  try {
    const r = await fetch('/__voice/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ voice, rate, text }),
    })
    if (!r.ok) {
      const d = await r.json().catch(() => ({}))
      toast('试听失败：' + (d.why || r.status))
      return
    }
    const bytes = await r.arrayBuffer()
    const Ctx = window.AudioContext || (window as any).webkitAudioContext
    actx = new Ctx()
    const buf = await actx.decodeAudioData(bytes)
    const src = actx.createBufferSource()
    src.buffer = buf
    src.playbackRate.value = rate
    src.connect(actx.destination)
    src.onended = () => {
      try {
        actx?.close()
      } catch {
        /* ignore */
      }
    }
    src.start()
    toast('试听：' + (voice || '服务默认') + ' · ' + rate.toFixed(2) + 'x')
  } catch (e) {
    // 解码/播放失败时也要回收 AudioContext（正常路径由 onended 关）
    try {
      actx?.close()
    } catch {
      /* ignore */
    }
    toast('试听失败：' + ((e && (e as Error).message) || e))
  }
}

// ---------------------------------------------------------------- 派生显示
const phaseLabel = computed(() => ({ prep: '准备', live: '直播', pause: '暂停', end: '结束' } as Record<string, string>)[S.phase || ''] || S.phase || '')
const studioLabel = computed(() => ({ listen: '聆听', talk: '对话' } as Record<string, string>)[S.studio || ''] || '')
const floorLabel = computed(() => ({ auto: '自动', human: '人' } as Record<string, string>)[S.floor || ''] || '')

const rtcCfg = ref<any>(null)
const rtcCfgError = ref('')
const rtcUri = ref('')
const rtcToken = ref('')
const rtcHasToken = ref(false)
const rtcStream = ref(false)
const rtcSaveBusy = ref(false)
const rtcSaveError = ref('')
const dshStats = ref<any>(null)
const healthConfig = ref<any>({})
const healthLoaded = ref(false)
const healthError = ref('')
const rtcStreamAge = ref<number | null>(null)
const rtcReconnects = ref(0)
const rtcRows = computed(() => {
  const c = rtcCfg.value
  if (!c) return [] as [string, string][]
  const src = Object.assign({}, c.configure || {}, c.applied || {})
  return Object.entries(src)
    .filter(([k]) => !['prompt', 'prompt_head', 'prompt_chars'].includes(k))
    .map(([k, v]) => [k, v == null ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v)] as [string, string])
})
const rtcPrompt = computed(() => String((rtcCfg.value && (rtcCfg.value.configure || {}).prompt_head) || ''))
const rtcPromptChars = computed(() => Number((rtcCfg.value && (rtcCfg.value.configure || {}).prompt_chars) || 0))
const rtcTitle = computed(() => {
  if (rtcSaveBusy.value) return '保存并重启中…'
  const c = rtcCfg.value
  if (!c) return rtcHealth.value.label
  return rtcHealth.value.label + ' · v' + (c.version || '?') + (c.configured ? ' · ready' : c.configure_required ? ' · 待 configure' : '')
})
const rtcLimits = computed(() => {
  const l = (rtcCfg.value && rtcCfg.value.limits) || {}
  return Object.entries(l).map(([k, v]) => k + '=' + v).join(' · ')
})
const rtcUnsupported = computed(() => ((rtcCfg.value && rtcCfg.value.unsupported) || []).join(', '))

const dshHealth = computed(() => {
  const d = dshStats.value
  if (healthError.value) return { label: '状态未知', tone: 'bad' }
  if (!healthLoaded.value || !d) return { label: '检测中', tone: 'idle' }
  if (Number(d.active) > 0 || d.last_state === 'running') return { label: '执行中', tone: 'work' }
  if (d.ready === false) return { label: '配置缺失', tone: 'bad' }
  if (['failed', 'timeout'].includes(d.last_state)) return { label: '最近调用失败', tone: 'bad' }
  if (['empty', 'cancelled'].includes(d.last_state)) return { label: d.last_state === 'empty' ? '最近回答为空' : '最近调用取消', tone: 'warn' }
  if (Number(d.calls) > 0) return { label: '正常', tone: 'good' }
  return { label: d.ready === false ? '配置缺失' : '就绪', tone: d.ready === false ? 'bad' : 'good' }
})
const dshConfig = computed(() => {
  const d = dshStats.value || {}
  const profile = String(d.profile || 'headless')
  const model = String(d.model || 'deepseek-flash')
  return profile.charAt(0).toUpperCase() + profile.slice(1) + ' · ' + model
})
const dshEnvironment = computed(() => {
  const d = dshStats.value
  if (!d || d.installed == null) return '本地 CLI · 配置检测中'
  const cli = d.installed ? 'CLI 就绪' : 'CLI 未就绪'
  const key = d.has_credentials ? '凭据已配置' : '凭据缺失'
  return cli + ' · ' + key
})
const dshActivity = computed(() => {
  const n = Number((dshStats.value || {}).active) || 0
  return n ? n + ' 个任务执行中' : '空闲 · 等待导演任务'
})
const dshLast = computed(() => {
  const d = dshStats.value
  if (!d || !Number(d.calls)) return '本次服务还没有调用'
  const purposes: Record<string, string> = { prep: '准备', vision: '视觉', delegate: '委托', ask: '查询', motion: '动作', test: '测试' }
  const states: Record<string, string> = { running: '执行中', ok: '成功', failed: '失败', timeout: '超时', cancelled: '已取消', empty: '空回答' }
  const purpose = purposes[d.last_purpose] || d.last_purpose || '调用'
  const state = states[d.last_state] || '已完成'
  const ms = Number(d.last_ms) || 0
  const duration = d.last_state === 'running' || !ms ? '' : ' · ' + (ms >= 1000 ? (ms / 1000).toFixed(1) + 's' : Math.round(ms) + 'ms')
  return '最近：' + purpose + ' · ' + state + duration
})
const dshTotals = computed(() => {
  const d = dshStats.value || {}
  const problems = Number(d.failed || 0) + Number(d.timeouts || 0) + Number(d.empty || 0)
  return '调用 ' + Number(d.calls || 0) + ' · 成功 ' + Number(d.ok || 0) + ' · 异常 ' + problems
})
const rtcHealth = computed(() => {
  if (rtcSaveBusy.value) return { label: '重启中', tone: 'work' }
  if (healthError.value) return { label: '状态未知', tone: 'bad' }
  if (!healthLoaded.value) return { label: '检测中', tone: 'idle' }
  if (rtcCfg.value && rtcCfg.value.configure_required && !rtcCfg.value.configured) return { label: '待完成配置', tone: 'warn' }
  if (rtcStream.value) return { label: '连接正常', tone: 'good' }
  if (rtcUri.value && rtcHasToken.value) return { label: '待命', tone: 'idle' }
  return { label: '配置不全', tone: 'bad' }
})
const rtcEndpoint = computed(() => {
  const raw = rtcUri.value || String(healthConfig.value.engine || '')
  if (!raw) return '未配置'
  try {
    const u = new URL(raw)
    return u.host + (u.pathname || '')
  } catch {
    return raw
  }
})
const rtcConnection = computed(() => {
  if (rtcStream.value) {
    const age = rtcStreamAge.value == null ? '' : ' · ' + Math.floor(rtcStreamAge.value) + 's'
    return '音频流已连接' + age
  }
  return rtcHasToken.value ? '按需连接 · 开播时建立' : 'Token 未配置'
})
const rtcCodec = computed(() => {
  const c = rtcCfg.value || {}
  const up = c.codec || healthConfig.value.codec || '—'
  const down = c.output_codec || healthConfig.value.output_codec || '—'
  return '上行 ' + up + ' · 下行 ' + down
})
const rtcProtocol = computed(() => rtcCfg.value && rtcCfg.value.version
  ? '协议 v' + rtcCfg.value.version
  : '协议待握手')

const personaCurLabel = computed(() => {
  const p = personaList.value.find((x) => x.id === currentPersonaId.value)
  return p ? `${p.name} · ${p.tag}` : '默认'
})
const editingPersona = computed(() => personaList.value.find((x) => x.id === personaEditId.value))
const personaDirty = computed(() => {
  if (!personaEditId.value) return false
  const p = editingPersona.value
  // 新建还没落盘：编辑器里有一张列表里没有的卡，一定算未保存。
  if (!p) return true
  return personaEditText.value !== (p.content || '')
    || personaDraft.voice !== (p.voice || '')
    || Math.abs(Number(personaDraft.rate) - Number(p.rate || 1)) > 1e-6
    || JSON.stringify(personaDraft.avatar) !== JSON.stringify(normalizeAvatarLook(p.avatar))
})
const draftRateLabel = computed(() => Number(personaDraft.rate || 1).toFixed(2) + 'x')
/** 本场正在用的声音；和卡里的草稿分开显示，避免「改了卡以为台上也变了」。 */
const liveVoiceLabel = computed(() => (S.voice || '服务默认') + ' · ' + Number(S.rate || 1).toFixed(2) + 'x')
/** 正文里写了「建议 voice_id」而且能对上已知音色时，给一键套用。 */
const voiceHintSuggest = computed(() => {
  const hint = String(editingPersona.value?.voice_hint || '').trim()
  if (!hint) return ''
  const first = hint.split(/[\s或/、,，]+/).filter(Boolean)[0] || ''
  const id = VOICE_IDS.find((v) => v === first.toLowerCase())
  return id && id !== personaDraft.voice ? id : ''
})
function useVoiceHint() {
  if (voiceHintSuggest.value) personaDraft.voice = voiceHintSuggest.value
}
const pickedPersona = computed(() => {
  const id = personaSel.value || 'banpai'
  return personaList.value.find((x) => x.id === id)
})
const pickedPersonaHint = computed(() => {
  const p = pickedPersona.value
  if (!p) return ''
  const look = normalizeAvatarLook(p.avatar)
  const found = AVATAR_MODELS.find((o) => o.id === look.model)
  const model = found ? found.name : ('未知模型:' + look.model)
  return '音色 ' + (p.voice || '服务默认') + ' · 形象 ' + model
})

/** 人设卡里的 model 不在清单里：如实提示，而不是静默当默认。 */
const unknownModelHint = computed(() => {
  const m = personaDraft.avatar.model
  if (!m || AVATAR_MODELS.some((o) => o.id === m)) return ''
  return '模型「' + m + '」不在清单里（可能已下架或手改文件），换一个再保存。'
})

/** 用当前编辑的这张卡开新场：脏就先存，保证「用的就是看到的」。 */
async function openNewWithPersona() {
  const id = personaEditId.value
  if (!id) {
    toast('先在卡里选一个人设')
    return
  }
  if (S.phase === 'live' || S.phase === 'pause') {
    toast('正在直播/暂停：先结束这一场再开新场')
    return
  }
  if (personaSaving.value) {
    toast('人设正在保存，稍等再开新场')
    return
  }
  if (personaDirty.value) {
    await savePersona()
    if (personaDirty.value) return      // 没存上就别往下走
  }
  personaSel.value = id === 'banpai' ? '' : id
  openNew()
}

async function loadRtcConnection() {
  try {
    const r = await fetch('/__rtc/config', { cache: 'no-store' })
    const d = await r.json()
    if (!r.ok || !d.ok) throw new Error(d.why || String(r.status))
    rtcUri.value = d.uri || 'wss://llmworld.net/v1/tools/rtc'
    rtcHasToken.value = !!d.has_token
  } catch {
    rtcSaveError.value = '读不到 RTC 配置'
  }
}

async function loadRtcCfg() {
  try {
    const r = await fetch('/__health', { cache: 'no-store' })
    const h = await r.json()
    rtcCfg.value = h.engine_protocol || null
    rtcStream.value = !!h.stream
    rtcStreamAge.value = h.stream_age == null ? null : Number(h.stream_age)
    rtcReconnects.value = Number(h.reconnects || 0)
    dshStats.value = h.director || null
    healthConfig.value = h.config || {}
    rtcHasToken.value = !!(h.config && h.config.has_token) || rtcHasToken.value
    healthLoaded.value = true
    healthError.value = ''
    rtcCfgError.value = rtcCfg.value ? '' : '引擎未连接'
    const m = h.mic || {}
    micDevs.value = Array.isArray(m.devices) ? m.devices : []
    // 以导演台点的那台为准（want 落 state.json）；device 只是舞台页当前
    // 实际开着的，刷新中/还没重开时会短暂落后于 want。
    micDevNow.value = m.want || m.device || ''
    // 采集/前处理/识别的慢信号。电平本身另有 SSE，不用等这 2 秒。
    audioHealth.want = m.want || ''
    audioHealth.device = m.device || ''
    audioHealth.virtual = !!m.virtual
    audioHealth.lowLevel = !!m.low_level
    audioHealth.hint = m.hint || ''
    audioHealth.zeroRatio = Number(m.zero_ratio || 0)
    audioHealth.gaps = Number(m.gaps || 0)
    audioHealth.frames = Number(m.frames || 0)
    audioHealth.dbfsNow = typeof m.dbfs_now === 'number' ? m.dbfs_now : null
    audioHealth.dbfsMedian = typeof m.dbfs_median === 'number' ? m.dbfs_median : null
    const vad = h.vad || {}
    audioHealth.vadRequested = vad.requested || ''
    audioHealth.vadActual = vad.actual || ''
    audioHealth.vadHop = typeof vad.hop_ms === 'number' ? vad.hop_ms : null
    audioHealth.enhance = h.enhance || null
    audioHealth.noiseGate = h.noise_gate || null
    audioHealth.caps = h.client_caps || null
    audioHealth.language = (h.config && h.config.language) || ''
    audioHealth.lastAsrAge = typeof h.last_asr_age === 'number' ? h.last_asr_age : null
    audioHealth.listenReady = !!(h.lanes && h.lanes.listen && h.lanes.listen.ready)
    audioHealth.clients = Number(h.clients || 0)
    audioHealth.healthAt = Date.now()
    clockAt.value = Date.now()
    flushDeviceLevels()
  } catch (e) {
    rtcCfg.value = null
    rtcStream.value = false
    rtcStreamAge.value = null
    healthLoaded.value = false
    audioHealth.clients = 0
    audioHealth.listenReady = false
    audioHealth.healthAt = 0
    healthError.value = '读不到 /__health'
    rtcCfgError.value = '读不到 /__health'
  }
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

async function saveRtcConfig() {
  if (rtcSaveBusy.value) return
  rtcSaveBusy.value = true
  rtcSaveError.value = ''
  try {
    const d = await post('/__rtc/config', { uri: rtcUri.value.trim(), token: rtcToken.value })
    if (!d.ok) {
      rtcSaveError.value = d.why || '保存失败'
      rtcSaveBusy.value = false
      return
    }
    const oldBoot = d.boot_id
    await sleep(1200)
    for (let i = 0; i < 40; i++) {
      try {
        const r = await fetch('/__rtc/config', { cache: 'no-store' })
        const next = await r.json()
        if (r.ok && next.ok && next.boot_id !== oldBoot) {
          rtcToken.value = ''
          rtcHasToken.value = !!next.has_token
          rtcSaveBusy.value = false
          window.location.reload()
          return
        }
      } catch {
        /* 服务重启期间连接会短暂中断 */
      }
      await sleep(750)
    }
    rtcSaveError.value = '配置已保存，但服务没有自动恢复；请手动刷新页面'
    rtcSaveBusy.value = false
  } catch {
    rtcSaveError.value = '保存请求失败，请检查服务是否还在运行'
    rtcSaveBusy.value = false
  }
}

async function onPickMic(e: Event) {
  const el = e.target as HTMLSelectElement
  const label = el.value
  if (!label || label === micDevNow.value) return
  try {
    const r = await fetch('/__mic_device', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label }),
    })
    const d = await r.json().catch(() => ({}))
    if (r.ok && d.ok) {
      micDevNow.value = label
      // 新设备要等它重开麦才有帧：这两秒内别急着报「没信号」。
      micWaitUntil = Date.now() + 2500
      micLevel.recv = null
      micLevel.peak = null
      micPeakAt = 0
      flushDeviceLevels()
      toast('换音源：' + label)
    } else {
      toast('没换成：' + (d.why || '服务没应'))
      el.value = micDevNow.value
    }
  } catch {
    toast('没换成：服务没应')
    el.value = micDevNow.value
  }
}

async function onRefreshMic() {
  if (micRefreshBusy.value) return
  micRefreshBusy.value = true
  try {
    const r = await fetch('/__mic_refresh', { method: 'POST' })
    const d = await r.json().catch(() => ({}))
    if (r.ok && d.ok) {
      toast('正在重扫输入设备…')
      // 舞台页重扫 + 报回要一小会儿；等它把 mic_devices 推回来再刷下拉。
      await sleep(600)
      await loadRtcCfg()
      toast('设备列表已刷新')
    } else {
      toast('没刷新：' + (d.why || '服务没应'))
    }
  } catch {
    toast('没刷新：服务没应')
  } finally {
    micRefreshBusy.value = false
  }
}

const nowStrip = computed(() => {
  const parts: string[] = []
  if (S.phase === 'live') {
    parts.push('直播中')
    if (S.studio) parts.push(studioLabel.value)
  } else if (S.phase === 'pause') parts.push('暂停')
  else if (S.phase === 'end') parts.push('已结束')
  else parts.push('准备中')
  if (S.phase === 'live' && S.live_at) {
    const sec = Math.max(0, Math.floor(Date.now() / 1000 - S.live_at))
    parts.push('已播 ' + String(Math.floor(sec / 60)).padStart(2, '0') + ':' + String(sec % 60).padStart(2, '0'))
  }
  if (S.muted) parts.push('静音中')
  const lst = S.rundown || []
  if (lst.length) {
    const ri = Number(S.rundownIndex)
    parts.push(ri >= 0 ? '素材 ' + (ri + 1) + '/' + lst.length : '素材 ' + lst.length + ' 个待用')
  }
  const her = (((S.ai as any) || {}).text || '').replace(/\s+/g, ' ').slice(0, 16)
  if (her) parts.push('她：' + her)
  return parts.join(' · ')
})

// 按钮可用性
const phaseLive = computed(() => S.phase === 'live')
const talkOn = computed(() => S.phase === 'live' && S.studio === 'talk')
const listenOn = computed(() => S.phase === 'live' && S.studio === 'listen')

// ---------------------------------------------------------------- 音频 · 采集与识别
// 这一块只放「现场能动的」和「现场必须看见的」：
// 音源、电平、AGC 是能动的；前处理/VAD/识别语言是 env 级，只显示状态，不给假开关。

function shortDev(label: string): string {
  return String(label || '').replace(/[“”"]/g, '').replace(/的麦克风$/, '')
}

function micOptionLabel(label: string): string {
  const name = shortDev(label)
  if (label === micDevNow.value) return '✓ ' + name
  const last = deviceLevels[label]
  if (last == null) return name
  return name + (last <= -70 ? ' · 上次静音' : ' · 上次 ' + Math.round(last) + 'dB')
}

const micSampling = computed(() => clockAt.value < micWaitUntil)
const micDb = computed(() => {
  // 实时电平优先，但不认过期值：SSE 断了以后 recv 会停在最后一帧。
  if (micLevel.recv != null && clockAt.value - micLevel.at < 3000) return micLevel.recv
  return audioHealth.dbfsNow ?? audioHealth.dbfsMedian
})
const micPct = computed(() => {
  if (micSampling.value || micDb.value == null || S.phase !== 'live') return 0
  return Math.max(0, Math.min(100, ((micDb.value + 60) / 60) * 100))
})
const micPeakPct = computed(() => {
  const p = micLevel.peak
  if (micSampling.value || p == null || p <= -60) return null
  return Math.max(0, Math.min(100, ((p + 60) / 60) * 100))
})
const micDbLabel = computed(() => {
  if (micSampling.value) return '采样中…'
  const db = micDb.value
  if (db == null) return '— dBFS'
  if (db <= -70) return '静音'
  return Math.round(db) + ' dBFS'
})
const micHasSignal = computed(() => {
  if (S.phase !== 'live' || micSampling.value) return false
  const db = micDb.value
  return db != null && db > -55
})
const micLowNow = computed(() => micHasSignal.value && !!audioHealth.lowLevel)
const micStateLabel = computed(() => {
  if (S.phase === 'prep') return '未开播'
  if (S.phase === 'pause') return '已暂停'
  if (S.phase === 'end') return '已结束'
  if (!audioHealth.clients) return '舞台页未连'
  if (micSampling.value) return '采样中…'
  if (!micHasSignal.value) return '无信号'
  return micLowNow.value ? '电平偏低' : '有信号'
})
const micSignalLabel = computed(() => {
  if (S.phase !== 'live') return '不收音频'
  if (micSampling.value) return '等电平…'
  if (!micHasSignal.value) return audioHealth.frames ? '设备在送帧，但没有人声' : '没有收到帧'
  if (micLowNow.value) return '偏低于 ASR 阈值'
  return '正常'
})
const agcStateLabel = computed(() => {
  const want = S.agc !== false
  const e = audioHealth.enhance
  if (!want) return 'AGC 关'
  // 还没流（准备/暂停/舞台页没连）：只能显示「打算开」，没有实际增益可读。
  if (S.phase !== 'live' || !audioHealth.clients) return 'AGC 开'
  // 前处理链没接（AUDIO_ENHANCE=off 或建链失败）：AGC 根本没在跑，别谎报开。
  if (!e) return 'AGC 未接入（前处理关）'
  if (e.agc_on === false) return 'AGC 待同步'
  const db = e.agc_db
  return db == null ? 'AGC 开' : 'AGC 开 · ' + (db > 0 ? '+' : '') + db + 'dB'
})
const audioModeLabel = computed(() => {
  if (S.phase === 'prep') return '准备中 · 麦未开'
  if (S.phase === 'pause') return '已暂停 · 不收音频'
  if (S.phase === 'end') return '已结束'
  if (!audioHealth.clients) return '舞台页未连'
  if (S.studio === 'listen') {
    return S.translate
      ? '聆听中 · 翻译 ' + (S.translateDir === 'zh2en' ? '中→英' : '英→中')
      : '聆听中 · 只记'
  }
  return '对话中 · 转写给半拍听'
})
// 识别龄优先用本页收到的 ASR 事件算：聆听模式下 last_asr 只有重启后的后端
// 才记账（老进程只在 talk lane 记）。SSE 一到，这里就是准的。
const asrAge = computed(() => {
  if (lastAsr.at) {
    const s = Math.max(0, (clockAt.value - lastAsr.at) / 1000)
    if (s < 6 * 3600) return s
  }
  return audioHealth.lastAsrAge
})
const asrAgeLabel = computed(() => {
  const s = asrAge.value
  if (s == null) return '还没识别'
  if (s < 1) return '刚识别'
  if (s < 60) return Math.round(s) + ' 秒前'
  return Math.floor(s / 60) + ' 分钟前'
})
const lastAsrLine = computed(() => {
  const text = lastAsr.text.replace(/\s+/g, ' ').trim()
  if (!text) return '等待下一句…'
  const cut = text.length > 30 ? text.slice(0, 30) + '…' : text
  return (lastAsr.final ? '' : '识别中… ') + '「' + cut + '」'
})
const asrTimeLine = computed(() => (
  asrAge.value == null ? '还没有识别记录' : '最近识别 ' + asrAgeLabel.value
))
const frontLine = computed(() => {
  const e = audioHealth.enhance
  const ng = audioHealth.noiseGate
  const caps = audioHealth.caps || {}
  const bits: string[] = []
  if (e || ng) bits.push(e ? '谱减 开' : '谱减 关')
  if (ng && ng.threshold_db != null) bits.push('静音门 ' + ng.threshold_db + 'dB')
  if (audioHealth.vadActual) {
    bits.push('VAD ' + audioHealth.vadActual + (audioHealth.vadHop ? ' ' + audioHealth.vadHop + 'ms' : ''))
  }
  if (caps.ns != null) bits.push('NS ' + (caps.ns ? '开' : '关'))
  if (caps.aec != null) bits.push('AEC ' + (caps.aec ? '开' : '关'))
  return bits.length ? bits.join(' · ') : '前处理状态未接入（舞台页没连上）'
})
const audioWarnings = computed(() => {
  const out: { tone: 'warn' | 'bad'; text: string }[] = []
  if (micSampling.value) return out
  if (audioHealth.want && audioHealth.device && audioHealth.want !== audioHealth.device) {
    out.push({ tone: 'warn', text: '已选 ' + shortDev(audioHealth.want) + '，舞台页实际开着 ' + shortDev(audioHealth.device) })
  }
  if (audioHealth.virtual) {
    out.push({ tone: 'warn', text: '虚拟声卡：没被喂数据时会整段静音' })
  }
  if (S.phase === 'live' && audioHealth.clients && audioHealth.frames === 0) {
    out.push({ tone: 'bad', text: '没收到音频帧：舞台页的麦克风可能没开' })
  }
  if (audioHealth.zeroRatio >= 0.35) {
    out.push({ tone: 'bad', text: Math.round(audioHealth.zeroRatio * 100) + '% 是数字静音：换一台麦' })
  }
  if (audioHealth.lowLevel) {
    const asrOk = asrAge.value != null && asrAge.value < 120
    out.push({ tone: asrOk ? 'warn' : 'bad', text: audioHealth.hint || '电平偏低，ASR 可能判不出人声' })
  }
  if (audioHealth.vadRequested && audioHealth.vadActual && audioHealth.vadRequested !== audioHealth.vadActual) {
    out.push({ tone: 'warn', text: 'VAD 从 ' + audioHealth.vadRequested + ' 降级为 ' + audioHealth.vadActual })
  }
  if (S.phase === 'live' && asrAge.value != null && asrAge.value > 60) {
    out.push({ tone: 'warn', text: Math.round(asrAge.value) + ' 秒没有识别到：检查音源/静音门' })
  }
  return out.slice(0, 3)
})


// ---------------------------------------------------------------- 布局拖动
const LAYOUT_KEY = 'console.layout.v1'
let dragEl: HTMLElement | null = null
let dragAllowed = false

function renumberLayout() {
  let n = 0
  document.querySelectorAll('.board > .col').forEach((col) => {
    Array.from((col as HTMLElement).children).forEach((el) => {
      if (el instanceof HTMLElement && el.dataset.blockId) el.style.order = String(n++)
    })
  })
}

function saveLayout() {
  const cols = Array.from(document.querySelectorAll('.board > .col')).map((col) =>
    Array.from((col as HTMLElement).children)
      .filter((el): el is HTMLElement => el instanceof HTMLElement && !!el.dataset.blockId)
      .map((el) => el.dataset.blockId as string),
  )
  try {
    localStorage.setItem(LAYOUT_KEY, JSON.stringify(cols))
  } catch {
    /* ignore */
  }
}

function restoreLayout() {
  let saved: string[][] = []
  try {
    saved = JSON.parse(localStorage.getItem(LAYOUT_KEY) || '[]')
  } catch {
    return
  }
  if (!Array.isArray(saved) || !saved.length) return
  const cols = Array.from(document.querySelectorAll('.board > .col'))
  saved.forEach((ids, ci) => {
    const col = cols[ci] as HTMLElement | undefined
    if (!col || !Array.isArray(ids)) return
    ids.forEach((id) => {
      const el = document.querySelector(`[data-block-id="${id}"]`)
      if (el instanceof HTMLElement && el.parentElement !== col) col.appendChild(el)
    })
  })
  renumberLayout()
}

function clearDropMarks() {
  document.querySelectorAll('.drop-before,.drop-after').forEach((el) => {
    el.classList.remove('drop-before', 'drop-after')
  })
}

function onDragMouseDown(e: MouseEvent) {
  const t = e.target as HTMLElement
  dragAllowed = !!t.closest('.sec-h, summary')
}

function onDragStart(e: DragEvent) {
  const el = (e.target as HTMLElement).closest('[data-block-id]') as HTMLElement | null
  if (!el || !dragAllowed) {
    e.preventDefault()
    return
  }
  dragEl = el
  e.dataTransfer?.setData('text/plain', el.dataset.blockId || '')
  if (e.dataTransfer) e.dataTransfer.effectAllowed = 'move'
  requestAnimationFrame(() => el.classList.add('dragging'))
}

function onDragOver(e: DragEvent) {
  if (!dragEl) return
  e.preventDefault()
  clearDropMarks()
  const target = (e.target as HTMLElement).closest('[data-block-id]') as HTMLElement | null
  if (!target || target === dragEl || target.contains(dragEl)) return
  const rect = target.getBoundingClientRect()
  target.classList.add(e.clientY < rect.top + rect.height / 2 ? 'drop-before' : 'drop-after')
}

function onDrop(e: DragEvent) {
  if (!dragEl) return
  e.preventDefault()
  const target = (e.target as HTMLElement).closest('[data-block-id]') as HTMLElement | null
  const col = (e.target as HTMLElement).closest('.col') as HTMLElement | null
  if (target && target !== dragEl && !target.contains(dragEl)) {
    const rect = target.getBoundingClientRect()
    const before = e.clientY < rect.top + rect.height / 2
    target.parentElement?.insertBefore(dragEl, before ? target : target.nextSibling)
  } else if (col) {
    col.appendChild(dragEl)
  }
  clearDropMarks()
  renumberLayout()
  saveLayout()
}

function onDragEnd() {
  if (dragEl) dragEl.classList.remove('dragging')
  dragEl = null
  dragAllowed = false
  clearDropMarks()
}

// ---------------------------------------------------------------- 演播室与元素（L1）
// 演播室的长效设置都从这里进：预设库（全局）+ 场次选用、素材导入、内层世界工程转换。
// 画面上的具体调法（灯光 / 墙面 / 机位 / 画框）留在演播室页；这里只管「有哪几套、这一场用哪套」。
const studioSnap = ref<StudioPresetSnapshot | null>(null)
const studioPresets = computed(() => studioSnap.value?.presets ?? [])
const studioActive = computed(() => activePresetOf(studioSnap.value))
const studioLocked = computed(() => isLivePhase(S.phase))
const studioBusy = ref(false)
const studioNewName = ref('')
const studioRenameId = ref('')
const studioRenameText = ref('')
const studioDeleteArmed = ref('')
let studioDeleteTimer: ReturnType<typeof setTimeout> | null = null
// 灯光名只用于显示（studio-scene 带 three，这里不引）：未知 id 直接显示 id。
const STUDIO_LIGHT_NAMES: Record<string, string> = {
  neutral: '标准白',
  warm: '暖金',
  cool: '冷蓝',
  violet: '紫罗兰',
  cyan: '青蓝',
}

const studioElements = computed(() => {
  const preset = studioActive.value
  if (!preset) return []
  const wall = preset.wall.id === 'custom'
    ? '自定义上传'
    : preset.wall.id === 'default'
      ? '默认灰墙'
      : (WALL_BACKDROPS.find((item) => item.id === preset.wall.id)?.name ?? preset.wall.id)
  const holo = preset.holo
    ? (holoJobs.value.find((job) => job.id === preset.holo)?.name ?? preset.holo)
    : '关闭'
  const artCount = Object.keys(preset.art).length
  return [
    { key: 'light', label: '灯光', value: STUDIO_LIGHT_NAMES[preset.light] ?? preset.light },
    { key: 'wall', label: '墙面氛围', value: preset.wall.id === 'default' ? wall : `${wall} · ${Math.round(preset.wall.yaw * 360)}°` },
    { key: 'holo', label: '内层世界', value: holo },
    { key: 'shots', label: '机位表', value: preset.shots.length ? `${preset.shots.length} 个自定义机位` : '只有内置三机位' },
    { key: 'art', label: '画框', value: artCount ? `${artCount} 幅已换图` : '默认画心' },
  ]
})

function adoptStudioSnap(raw: unknown) {
  const snap = sanitizeSnapshot(raw)
  if (snap) studioSnap.value = snap
}

async function loadStudio() {
  try {
    const r = await fetch('/__studio', { cache: 'no-store' })
    if (r.ok) adoptStudioSnap(await r.json())
  } catch {
    /* ignore */
  }
}

async function studioPost(path: string, body: unknown, okMsg: string) {
  if (studioBusy.value) return
  studioBusy.value = true
  try {
    const r = await post(path, body)
    if (r && r.ok) {
      adoptStudioSnap(r)
      toast(okMsg)
    } else {
      toast('没成：' + ((r && r.why) || '服务没应'))
    }
  } finally {
    studioBusy.value = false
  }
}

function studioSelect(id: string) {
  if (studioLocked.value) {
    toast('直播中不能换预设')
    return
  }
  void studioPost('/__studio/select', { id }, '本场已换预设')
}

function studioCreate() {
  const name = studioNewName.value.trim()
  if (!name) {
    toast('先给新预设起个名字')
    return
  }
  studioNewName.value = ''
  void studioPost('/__studio/preset', { action: 'create', name, from: studioActive.value?.id }, '新预设已建好（复制当前这套）')
}

function studioStartRename(id: string, name: string) {
  studioRenameId.value = id
  studioRenameText.value = name
}

function studioRename() {
  const id = studioRenameId.value
  const name = studioRenameText.value.trim()
  if (!id || !name) return
  studioRenameId.value = ''
  void studioPost('/__studio/preset', { action: 'rename', id, name }, '已改名')
}

function studioRequestDelete(id: string) {
  if (studioDeleteArmed.value === id) {
    studioDeleteArmed.value = ''
    if (studioDeleteTimer) {
      clearTimeout(studioDeleteTimer)
      studioDeleteTimer = null
    }
    void studioPost('/__studio/preset', { action: 'delete', id }, '已删除')
    return
  }
  studioDeleteArmed.value = id
  if (studioDeleteTimer) clearTimeout(studioDeleteTimer)
  studioDeleteTimer = setTimeout(() => {
    studioDeleteArmed.value = ''
    studioDeleteTimer = null
  }, 3000)
}

// 素材导入：文件 → /__media → 站内地址；再由人决定要不要放上主画面。
const studioMedia = ref<{ url: string; name: string; kind: string }[]>([])
const studioUploadBusy = ref(false)
const studioUploadEl = ref<HTMLInputElement | null>(null)

function studioPickFile() {
  studioUploadEl.value?.click()
}

async function studioOnUpload(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (file.size > 60 * 1024 * 1024) {
    toast('文件太大（上限 80MB）')
    return
  }
  studioUploadBusy.value = true
  try {
    const base64 = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result || '').split(',')[1] || '')
      reader.onerror = () => reject(new Error('读文件失败'))
      reader.readAsDataURL(file)
    })
    const r = await post('/__media', { name: file.name, type: file.type, data: base64 })
    if (!r || !r.ok || !r.url) {
      toast('没导入：' + ((r && r.why) || '服务没应'))
      return
    }
    studioMedia.value = [{ url: r.url, name: file.name, kind: r.kind || 'image' }, ...studioMedia.value].slice(0, 12)
    toast('已导入：' + file.name)
  } catch (e) {
    toast('没导入：' + (e instanceof Error ? e.message : '读文件失败'))
  } finally {
    studioUploadBusy.value = false
  }
}

function studioShowMedia(item: { url: string; name: string; kind: string }) {
  void setStage({ media: { kind: item.kind, url: item.url, title: item.name, sound: false, mute_ai: true } }, '主画面已换')
}

function studioClearMedia() {
  void setStage({ media: { kind: 'none', url: '', title: '', sound: false, mute_ai: true } }, '主画面已撤')
}

// 内层世界工程：holo-src/ 里的 .blend 由后端自动导成 GLB，这里只负责看状态与重导。
const holoJobs = ref<{ id: string; stem: string; name: string; state: string; error: string }[]>([])
let holoTimer: ReturnType<typeof setTimeout> | null = null

async function loadHoloJobs() {
  if (holoTimer) {
    clearTimeout(holoTimer)
    holoTimer = null
  }
  try {
    const r = await fetch('/__holo/glb', { cache: 'no-store' })
    if (!r.ok) return
    const d = await r.json()
    holoJobs.value = Array.isArray(d.jobs) ? d.jobs : []
    if (holoJobs.value.some((job) => job.state === 'pending' || job.state === 'running')) {
      holoTimer = setTimeout(() => { void loadHoloJobs() }, 3000)
    }
  } catch {
    /* ignore */
  }
}

async function studioReexport(stem: string) {
  const r = await post('/__holo/export', { stem })
  toast(r && r.ok ? '已排队重导' : '没排上：' + ((r && r.why) || '服务没应'))
  void loadHoloJobs()
}

// 预设快照跟着场次状态走：演播室页或别的窗口改了库，这里立刻跟上。
watch(() => S.studioPresets, (raw) => {
  if (raw) adoptStudioSnap(raw)
})

// ---------------------------------------------------------------- 生命周期
onMounted(() => {
  window.addEventListener('resize', onWinResize)
  loadStage()
  loadPrep()
  loadHist()
  loadPersonas()
  loadStudio()
  loadHoloJobs()
  loadRtcConnection()
  loadRtcCfg()

  nextTick(() => {
    document.querySelectorAll('[data-block-id]').forEach((el) => {
      if (el instanceof HTMLElement) el.draggable = true
    })
    restoreLayout()
  })

  offSse = connectSse({
    state: (s) => {
      applyState(s)
    },
    directive: (d) => {
      // 「这一轮别接」被后端消费（挡掉一轮）后，复位按钮高亮。
      if (d && d.name === 'hold' && d.state === 'off') S.hold = false
    },
    prep: (p) => {
      const count = Number(p && p.count)
      if (Number.isFinite(count) && (count === 0 || count < prepLines.value.length)) {
        resetSessionUi()
      }
      loadPrep()
    },
    // 电平：100ms 一帧，只取几个数字。wave 峰值增量不往 Vue 里塞，
    // 导演台只要一根电平条，波形留给观测台。
    levels: (l) => {
      const now = Date.now()
      micLevel.recv = typeof l.recv === 'number' ? l.recv : null
      micLevel.raw = typeof l.raw === 'number' ? l.raw : null
      micLevel.out = typeof l.out === 'number' ? l.out : null
      micLevel.gate = typeof l.gate === 'number' ? l.gate : null
      micLevel.ngate = typeof l.ngate === 'number' ? l.ngate : null
      micLevel.at = now
      clockAt.value = now
      if (micLevel.recv != null) {
        if (micLevel.peak == null || micLevel.recv >= micLevel.peak || now - micPeakAt > 2000) {
          micLevel.peak = micLevel.recv
          micPeakAt = now
        }
        const dev = audioHealth.device || micDevNow.value
        if (dev) {
          deviceLevels[dev] = micLevel.recv
          deviceLevelsDirty = true
        }
      }
    },
    // 舞台页换了设备：下拉得跟着走，否则会显示成「导演台选的和实际不一致」。
    micDevice: (m) => {
      if (m && m.label) micDevNow.value = m.label
    },
    // 最近一句识别：partial 和 final 都收，final 覆盖 partial。
    asr: (e) => {
      const text = String(e.text || '').trim()
      if (!text) return
      lastAsr.text = text
      lastAsr.final = !!e.final
      lastAsr.at = Date.now()
      clockAt.value = lastAsr.at
    },
    busy: (b) => {
      busy.value = !!b.on
      if (b.on && b.text) busyText.value = b.text
      if (!b.on) {
        endBusy()
        return
      }
      busyMode.value = b.mode || ''
      busySteps.value = b.steps || []
      busyStep.value = Math.max(0, Number(b.step) || 0)
      busyNote.value = b.note || ''
      if (busySteps.value.length && !busyTimer) {
        busyT0 = Date.now()
        busySec.value = 0
        busyTimer = setInterval(() => {
          busySec.value = Math.max(0, Math.round((Date.now() - busyT0) / 1000))
        }, 200)
      }
    },
    director: () => loadRtcCfg(),
    onopen: () => {
      sseOk.value = true
      if (!phaseBusy.value) endBusy()
    },
    onerror: () => { sseOk.value = false },
  })

  // 准备中点 ⌘↵ = 开播（和舞台页那颗按钮是同一个动作，这里只是快捷键）
  window.addEventListener('keydown', onKey)
  prepTimer = setInterval(loadPrep, 3000)
  histTimer = setInterval(loadHist, 10000)
  rtcTimer = setInterval(loadRtcCfg, 2000)
})

function onKey(e: KeyboardEvent) {
  if (!(e.metaKey || e.ctrlKey) || e.key !== 'Enter') return
  if (S.phase !== 'prep') return
  e.preventDefault()
  void doPhase('live')
}

onUnmounted(() => {
  window.removeEventListener('keydown', onKey)
  window.removeEventListener('resize', onWinResize)
  offSse?.()
  if (busyTimer) clearInterval(busyTimer)
  if (prepTimer) clearInterval(prepTimer)
  if (histTimer) clearInterval(histTimer)
  if (rtcTimer) clearInterval(rtcTimer)
  if (toastTimer) clearTimeout(toastTimer)
  if (restartArmTimer) clearTimeout(restartArmTimer)
  if (studioDeleteTimer) clearTimeout(studioDeleteTimer)
  if (personaDelArmTimer) clearTimeout(personaDelArmTimer)
  if (holoTimer) clearTimeout(holoTimer)
})
</script>

<template>
  <div v-if="busy" class="rx-veil">
    <div class="rx">
      <div class="rx-head">
        <span class="rx-kicker">{{ busyMode === 'open' ? '开播' : '收播' }}</span>
        <span class="rx-clock" v-if="busySteps.length">{{ busySec }}s</span>
      </div>
      <h2 class="rx-title">{{ busyText || (busyMode === 'open' ? '即将开始' : '正在收播') }}</h2>
      <ol class="rx-steps" v-if="busySteps.length">
        <li v-for="(st, i) in busySteps" :key="st"
            :class="{ 'is-done': i < busyStep, 'is-now': i === busyStep }">
          <span class="rx-dot"></span>
          <span class="rx-label">{{ st }}</span>
          <span class="rx-tick">{{ i < busyStep ? '✓' : (i === busyStep ? busySec + 's' : '') }}</span>
        </li>
      </ol>
      <p class="rx-note">{{ busyNote }}</p>
      <div class="rx-bar" v-if="busySteps.length"><i :style="{ width: busyPct + '%' }"></i></div>
      <div v-else class="rx-spin"></div>
    </div>
  </div>

  <div v-if="newOpen" class="ns-veil" @click.self="newOpen = false">
    <div class="ns">
      <div class="ns-head">
        <span class="ns-kicker">新开一场</span>
        <button class="ns-x" aria-label="关闭" @click="newOpen = false">✕</button>
      </div>
      <label class="ns-field">
        <span>标题</span>
        <input v-model="newTitle" :placeholder="suggestTitle" aria-label="标题" enterkeyhint="next" />
      </label>
      <label class="ns-field">
        <span>副标题</span>
        <input v-model="newSub" placeholder="一句话说明这期聊什么" aria-label="副标题" enterkeyhint="go" />
      </label>
      <label class="ns-field">
        <span>AI 主播</span>
        <select v-model="personaSel" aria-label="AI 主播">
          <option value="">默认「半拍」</option>
          <option v-for="p in personaList" :key="p.id" :value="p.id">{{ p.name }} · {{ p.tag }}</option>
        </select>
      </label>
      <div v-if="pickedPersonaHint" class="ns-hint">{{ pickedPersonaHint }}</div>
      <label class="ns-check">
        <input type="checkbox" v-model="newPrepFirst" />
        先进准备，跟导演对完词再开播
      </label>
      <div class="ns-err" v-if="newErr">{{ newErr }}</div>
      <button class="ns-go" :disabled="!canNew || newBusy" @click="newShow">
        {{ newBusy ? '建场中…' : (newPrepFirst ? '开新场 · 进准备' : '开新场 · 直接开播') }}
      </button>
      <button class="ns-reuse" :disabled="newBusy" @click="restartSession()">复用上一场的准备，直接开播</button>
    </div>
  </div>

  <h1>导演台 <a class="obs" href="/observe" target="_blank" rel="noopener">观测台 ↗</a>
    <span class="sse-state" :class="{ off: !sseOk }" role="status" :title="sseOk ? 'SSE 实时连接正常' : 'SSE 断开，正在自动重连；页面状态可能已过期'">
      {{ sseOk ? '实时连接' : '实时断开 · 重连中' }}
    </span>
  </h1>

  <div class="now" id="nowStrip">{{ nowStrip }}</div>

  <section class="systems" aria-label="核心系统配置与健康">
    <article class="system-card system-dsh" :class="'is-' + dshHealth.tone">
      <div class="sys-head">
        <div class="sys-ident">
          <span class="sys-mark">DS</span>
          <div><h2>DSH</h2><p>本地 · 导演与调研</p></div>
        </div>
        <span class="sys-status"><i></i>{{ dshHealth.label }}</span>
      </div>
      <div class="sys-facts">
        <div><span>运行配置</span><b>{{ dshConfig }}</b></div>
        <div><span>本地环境</span><b>{{ dshEnvironment }}</b></div>
        <div><span>当前任务</span><b>{{ dshActivity }}</b></div>
        <div><span>职责</span><b>准备 · 视觉 · 委托</b></div>
      </div>
      <div class="sys-foot"><span>{{ dshLast }}</span><b>{{ dshTotals }}</b></div>
    </article>

    <article class="system-card system-rtc" :class="'is-' + rtcHealth.tone">
      <div class="sys-head">
        <div class="sys-ident">
          <span class="sys-mark">/R</span>
          <div><h2>/rtc</h2><p>云端 · 实时语音引擎</p></div>
        </div>
        <span class="sys-status"><i></i>{{ rtcHealth.label }}</span>
      </div>
      <div class="sys-facts">
        <div class="sys-wide"><span>云端地址</span><b :title="rtcUri">{{ rtcEndpoint }}</b></div>
        <div><span>连接配置</span><b>{{ rtcHasToken ? 'Token 已配置' : 'Token 未配置' }} · {{ rtcProtocol }}</b></div>
        <div><span>音频流</span><b>{{ rtcConnection }}</b></div>
        <div><span>音频编码</span><b>{{ rtcCodec }}</b></div>
        <div><span>连接恢复</span><b>重连 {{ rtcReconnects }} 次</b></div>
      </div>
      <div class="sys-foot"><span>ASR · LLM · TTS 实时链路</span><span class="rtc-foot-hint">设置见下方</span></div>
    </article>

    <details class="rtc-settings">
      <summary>
        <span class="rtc-settings-title">连接设置</span>
        <span class="rtc-settings-status" :class="'rtc-' + rtcHealth.tone">{{ rtcTitle }}</span>
        <span class="rtc-settings-arrow" aria-hidden="true">▾</span>
      </summary>
      <div class="rtc-settings-body">
        <form class="rtc-form" autocomplete="off" @submit.prevent="saveRtcConfig">
          <label for="rtcUri">WebSocket 地址</label>
          <input id="rtcUri" v-model="rtcUri" type="text" inputmode="url" spellcheck="false"
                 placeholder="wss://llmworld.net/v1/tools/rtc" :disabled="rtcSaveBusy" required />
          <label for="rtcToken">Token</label>
          <input id="rtcToken" v-model="rtcToken" type="password" spellcheck="false"
                 autocomplete="new-password" :placeholder="rtcHasToken ? '已配置 · 留空保持不变' : '填写 /rtc Token'"
                 :disabled="rtcSaveBusy" />
          <button class="ph rtc-save" type="submit" :disabled="rtcSaveBusy || !rtcUri.trim()">
            {{ rtcSaveBusy ? '保存并重启中…' : '保存并重启生效' }}
          </button>
        </form>
        <div v-if="rtcSaveError" class="rtc-error" role="alert">{{ rtcSaveError }}</div>
        <div class="media-hint">只能用 ws:// 或 wss://，不能填 http/https。Token 不会回显；保存后服务自动重启，舞台页会重连。</div>
        <details class="cfg-protocol">
          <summary>协议现场</summary>
          <div class="cfg-list">
            <div v-for="row in rtcRows" :key="row[0]" class="cfg-row">
              <span>{{ row[0] }}</span><b>{{ row[1] }}</b>
            </div>
            <div v-if="!rtcRows.length" class="cfg-row"><span>—</span><b>{{ rtcCfgError || '未 configure' }}</b></div>
          </div>
          <div v-if="rtcLimits" class="media-hint">{{ rtcLimits }}</div>
          <div v-if="rtcUnsupported" class="media-hint">unsupported: {{ rtcUnsupported }}</div>
          <details v-if="rtcPrompt" class="cfg-prompt">
            <summary>prompt · {{ rtcPromptChars }} 字</summary>
            <pre>{{ rtcPrompt }}</pre>
          </details>
        </details>
      </div>
    </details>
  </section>

  <!-- 宽屏三栏：左＝流程（阶段/工作），中＝实时操控（对话/聆听/声音），右＝配置（准备/场次/人设）；窄屏靠 data-order 回到单列顺序 -->
  <div class="board" @mousedown="onDragMouseDown" @dragstart="onDragStart" @dragover="onDragOver" @drop="onDrop" @dragend="onDragEnd">
  <div class="col col-a">
  <!-- 左列：流程（阶段 / 工作） -->
  <div class="block" data-block-id="phase" data-order="1">
    <div class="sec-h"><span>阶段</span><span id="phaseNow">{{ phaseLabel }}</span></div>
    <button class="ph newshow-go" :disabled="S.phase === 'live' || S.phase === 'pause' || phaseBusy" @click="openNew">
      新开一场
    </button>
    <div class="phase-sub" v-if="S.title">{{ histCur }} · {{ S.title }}</div>
    <div class="phase-hint" v-if="S.phase === 'prep'">到舞台页点「开始直播」，或按 ⌘↵</div>
    <div class="phase-hint" v-else-if="S.phase === 'live' || S.phase === 'pause'">收播在「工作」栏的红色按钮</div>
  </div>

  <div class="block" data-block-id="work" data-order="2">
    <div class="sec-h"><span>工作</span><span id="studioNow">{{ studioLabel }}</span></div>
    <div class="grid" id="workRow">
      <button class="ph" :class="{ on: phaseLive && S.studio === 'listen' }" :disabled="S.phase === 'prep' || S.phase === 'end' || phaseBusy" @click="workMode('listen')">聆听</button>
      <button class="ph" :class="{ on: phaseLive && S.studio === 'talk' }" :disabled="S.phase === 'prep' || S.phase === 'end' || phaseBusy" @click="workMode('talk')">对话</button>
      <button class="ph" :class="{ on: S.phase === 'pause' }" :disabled="S.phase === 'prep' || S.phase === 'end' || phaseBusy" @click="workMode('pause')">暂停</button>
      <button id="end" class="ph stop" :disabled="(S.phase !== 'live' && S.phase !== 'pause') || phaseBusy" @click="doPhase('end')">结束</button>
    </div>
    <div class="media-hint">聆听：她只记；对话：她参与；暂停：都离开；结束：收这场（会生成总结）。</div>
  </div>

  </div>

  <div class="col col-b">
  <!-- 中列：对话 / 聆听 / 声音 -->
  <div class="block" id="talkBlock" data-block-id="talk" data-order="3">
    <div class="sec-h"><span>对话</span><span id="floorNow">{{ floorLabel }}</span></div>
    <div class="grid2" id="floorRow">
      <button class="ph" :class="{ on: S.floor === 'auto' }" :disabled="!talkOn" @click="setStage({ floor: 'auto' }, '话语权：自动')">自动</button>
      <button class="ph" :class="{ on: S.floor === 'human' }" :disabled="!talkOn" @click="setStage({ floor: 'human' }, '话语权：人')">人</button>
    </div>
    <button id="yield" class="ph" :disabled="!talkOn || S.floor !== 'human'" @click="doYield">说完了 <small>让 AI 接</small></button>
    <button id="hold" class="ph" :class="{ on: S.hold }" :disabled="!talkOn || S.floor !== 'auto'" @click="toggleHold">这一轮别接 <small>下次停顿不接话</small></button>
    <button id="muteAi" class="ph" :class="{ on: S.muted }" :aria-pressed="S.muted ? 'true' : 'false'" :disabled="!talkOn" @click="toggleMute">
      {{ S.muted ? '放开半拍' : '静音半拍' }} <small>{{ S.muted ? '她只听不说' : '她会正常回答' }}</small>
    </button>
    <button id="aiWatch" class="ph" :class="{ on: (S.media as any)?.mute_ai !== false }" :disabled="!(S.media && S.media.url && S.media.kind !== 'none')" @click="setStage({ media: Object.assign({}, S.media, { mute_ai: (S.media as any)?.mute_ai === false }) }, (S.media as any)?.mute_ai === false ? 'AI 只看不说' : 'AI 可接话')">AI 只看不说 <small>放主画面素材时</small></button>
    <div class="media-hint">静音只关她的回答，不关你的麦克风；ASR 和记录照常。</div>
  </div>

  <!-- 音频：采集 + 识别。聆听/收音两块合到这里；能动的只有音源、AGC、翻译。 -->
  <div class="block" id="audioBlock" data-block-id="audio" data-order="4">
    <div class="sec-h"><span>音频 · 采集与识别</span><span>{{ audioModeLabel }}</span></div>

    <div class="audio-h"><span>采集</span><span>{{ micStateLabel }}</span></div>
    <div class="mic-sel-row">
      <select class="voice-id mic-sel" :value="micDevNow" aria-label="输入音源" @change="onPickMic">
        <option v-if="!micDevs.length" :value="micDevNow">{{ micDevNow ? shortDev(micDevNow) : '舞台页还没报设备' }}</option>
        <option v-else-if="micDevNow && !micDevs.includes(micDevNow)" :value="micDevNow">{{ shortDev(micDevNow) }}（当前）</option>
        <option v-for="d in micDevs" :key="d" :value="d">{{ micOptionLabel(d) }}</option>
      </select>
      <button class="mic-refresh" type="button" :disabled="micRefreshBusy" :aria-pressed="micRefreshBusy"
              title="重扫输入设备：新插的 USB/蓝牙麦要重扫才会出现在列表里"
              @click="onRefreshMic">{{ micRefreshBusy ? '…' : '⟳' }}</button>
    </div>

    <div class="mic-meter" :class="{ quiet: !micHasSignal, low: micLowNow }" role="img" :aria-label="'麦克风电平 ' + micDbLabel">
      <i :style="{ width: micPct + '%' }"></i>
      <b v-if="micPeakPct != null" :style="{ left: micPeakPct + '%' }"></b>
    </div>
    <div class="mic-read">
      <span class="mic-db">{{ micDbLabel }}</span>
      <span class="mic-signal">{{ micSignalLabel }}</span>
    </div>

    <div v-if="audioWarnings.length" class="audio-warn">
      <p v-for="w in audioWarnings" :key="w.text" :class="w.tone">{{ w.text }}</p>
    </div>
    <div class="media-hint">16k · 丢帧 {{ audioHealth.gaps }} · 数字静音 {{ Math.round(audioHealth.zeroRatio * 100) }}%</div>

    <button id="agc" class="ph tog" :class="{ on: S.agc !== false }" :aria-pressed="S.agc !== false ? 'true' : 'false'"
            title="服务端 AGC：只在人声段抬增益，目标 -20 dBFS，最多 +30 dB；浏览器自带 AGC 固定关闭。开关落 state.json，半秒内生效。"
            @click="setStage({ agc: S.agc === false }, S.agc === false ? '自动增益开' : '自动增益关')">
      自动增益 <small>{{ agcStateLabel }}</small>
    </button>
    <div class="audio-note">{{ frontLine }}</div>

    <div class="audio-h"><span>识别</span><span>{{ listenOn ? (audioHealth.listenReady ? '通道在线' : '通道未连') : '对话只转写' }}</span></div>
    <button id="translate" class="ph tog" :class="{ on: S.translate }" :disabled="!listenOn" @click="setStage({ translate: !S.translate }, S.translate ? '翻译关' : '翻译开')">
      翻译 <small>仅聆听模式</small>
    </button>
    <div class="grid2" id="dirRow">
      <button class="ph" :class="{ on: S.translateDir === 'en2zh' }" :disabled="S.studio !== 'listen' || !S.translate" @click="setStage({ translateDir: 'en2zh' }, '翻译：英 → 中')">英 → 中</button>
      <button class="ph" :class="{ on: S.translateDir === 'zh2en' }" :disabled="S.studio !== 'listen' || !S.translate" @click="setStage({ translateDir: 'zh2en' }, '翻译：中 → 英')">中 → 英</button>
    </div>
    <div class="asr-now" :class="{ partial: !!lastAsr.text && !lastAsr.final }">{{ lastAsrLine }}</div>
    <div class="audio-note">{{ asrTimeLine }} · 语言 {{ audioHealth.language || '—' }}（服务端配置，重启生效）</div>
  </div>

  </div>

  <div class="col col-c">
  <!-- 右列：配置（演播室与元素 / 准备 / 场次 / 人设） -->
  <div class="block" data-block-id="studio" data-order="5">
    <div class="sec-h"><span>演播室与元素</span><span>{{ studioActive ? studioActive.name : '—' }}</span></div>

    <div class="studio-preset" v-for="item in studioPresets" :key="item.id">
      <button class="ph studio-pick" :class="{ on: studioActive?.id === item.id }" :disabled="studioBusy || studioLocked" @click="studioSelect(item.id)">
        {{ item.name }} <small>{{ studioActive?.id === item.id ? '本场在用' : '选用' }}</small>
      </button>
      <button class="studio-mini" type="button" :disabled="studioBusy" @click="studioStartRename(item.id, item.name)">改名</button>
      <button
        class="studio-mini"
        type="button"
        :disabled="studioBusy || studioPresets.length <= 1 || (studioLocked && studioActive?.id === item.id)"
        @click="studioRequestDelete(item.id)"
      >{{ studioDeleteArmed === item.id ? '确认删除' : '删除' }}</button>
    </div>
    <div class="studio-new">
      <input v-model="studioNewName" maxlength="24" placeholder="新预设名字（复制当前这套）" aria-label="新预设名字" />
      <button class="studio-mini" type="button" :disabled="studioBusy || studioPresets.length >= MAX_PRESETS" @click="studioCreate">新建</button>
    </div>
    <div v-if="studioRenameId" class="studio-new">
      <input v-model="studioRenameText" maxlength="24" aria-label="改名为" />
      <button class="studio-mini" type="button" @click="studioRename">确定</button>
      <button class="studio-mini" type="button" @click="studioRenameId = ''">取消</button>
    </div>
    <div v-if="studioLocked" class="media-hint">直播中：不能换预设、不能删在用的这套；改内容去演播室页（只放行内层世界）。</div>

    <div class="studio-elements">
      <div v-for="el in studioElements" :key="el.key" class="studio-el"><span>{{ el.label }}</span><b>{{ el.value }}</b></div>
    </div>

    <button class="ph" type="button" :disabled="studioUploadBusy" @click="studioPickFile">{{ studioUploadBusy ? '导入中…' : '导入素材（图片 / 视频）' }}</button>
    <input ref="studioUploadEl" class="studio-file" type="file" accept="image/*,video/*" @change="studioOnUpload" />
    <div v-for="item in studioMedia" :key="item.url" class="studio-media">
      <span>{{ item.name }}</span>
      <button class="studio-mini" type="button" @click="studioShowMedia(item)">放主画面</button>
    </div>
    <div v-if="S.media && S.media.url" class="studio-media">
      <span>主画面：{{ S.media.title || '当前素材' }}</span>
      <button class="studio-mini" type="button" @click="studioClearMedia">撤下</button>
    </div>

    <template v-if="holoJobs.length">
      <div v-for="job in holoJobs" :key="job.id" class="studio-media">
        <span>{{ job.name }} · {{ job.state === 'ready' ? '已就绪' : job.state === 'failed' ? '导出失败' : '排队 / 导出中' }}</span>
        <button class="studio-mini" type="button" @click="studioReexport(job.stem)">重导</button>
      </div>
      <div v-if="holoJobs.some((j) => j.state === 'failed')" class="media-hint">失败的工程看 .private/holo-export/ 里的日志；改完工程点「重导」。</div>
    </template>
    <div v-else class="media-hint">内层世界工程：把 .blend 放进 holo-src/，后端自动导成 GLB。</div>

    <a class="studio-jump" href="/studio" target="_blank" rel="noopener">去舞台看 ↗</a>
  </div>

  <div class="sec" data-block-id="prep" data-order="6">
    <div class="sec-h"><span>准备 · 导演</span><span id="prepCnt">{{ prepCnt }}</span></div>
    <div id="prepLog" class="prep-log" ref="prepLogEl" @scroll.passive="onPrepScroll">
      <div v-for="(l, i) in prepLines" :key="i" class="prep-msg" :class="{ dir: l.who === '导演' }">
        <span class="who">{{ l.who }}</span>
        <span class="say">{{ l.text }}</span>
      </div>
      <div v-if="prepPending" class="prep-msg pending">
        <span class="who">导演</span><span class="say">⟳ 正在看…</span>
      </div>
    </div>
    <form id="prepForm" class="prep-form" autocomplete="off" @submit.prevent="submitPrep">
      <input id="prepText" placeholder="发想法、材料；导演会回" aria-label="给导演发想法或材料" />
      <button type="submit">发</button>
    </form>
  </div>

  <div class="sec" data-block-id="hist" data-order="7">
    <div class="sec-h"><span>场次历史</span><span id="cnt">{{ histTotal }}</span></div>
    <div id="hist" :class="{ err: histError }">
      <div v-if="histError && !histList.length" class="hist-empty">
        <b>读不到场次历史</b><span>服务端没响应，稍后自动重试</span>
      </div>
      <div v-else-if="!histList.length" class="hist-empty">
        <b>还没有场次</b><span>点「新开一场」开始</span>
      </div>
      <article v-for="m in histList" :key="m.id" class="h" :class="{ now: m.id === histCur }" @click="toggleSummary(m)">
        <div class="h-head">
          <span class="h-no">第 {{ m.no || m.id }} 场</span>
          <span class="h-ti" :title="histTitle(m)">{{ histTitle(m) }}</span>
          <span v-if="m.id === histCur" class="h-cur">当前场</span>
          <button class="h-re" :class="{ armed: restartArm === m.id }" type="button" :disabled="newBusy" @click.stop="restartSession(m.id)">{{ restartArm === m.id ? '再按确认' : '重开' }}</button>
          <button class="h-del" :class="{ armed: delArm === m.id }" type="button" :disabled="m.id === histCur" :title="m.id === histCur ? '当前场不能删：先开新一场' : '删掉这一场，不可恢复'" aria-label="删除这一场" @click.stop="dropSession(m)">{{ delArm === m.id ? '再按确认' : '删除' }}</button>
        </div>
        <div class="h-meta">
          <span v-if="histPersona(m)" class="h-persona">{{ histPersona(m) }}</span>
          <span v-if="histWhen(m)">{{ histWhen(m) }}</span>
          <span>{{ histTurns(m) ? histTurns(m) + ' 轮' : '还没有对白' }}</span>
          <span v-if="histProblems(m).length" class="h-warn" :title="histProblems(m).join('；')">缺 {{ histProblems(m).length }} 项</span>
        </div>
        <div v-if="openedSummary[m.id]" class="body">{{ openedSummary[m.id] }}</div>
      </article>
    </div>
  </div>

  <div class="block" id="personaBlock" data-block-id="persona" data-order="8">
    <div class="sec-h"><span>人设 · AI 主播</span><span>{{ personaCurLabel }}</span></div>
    <select :value="personaEditId" class="persona-sel" aria-label="编辑哪个人设" @change="editPersona(($event.target as HTMLSelectElement).value)">
      <option value="" disabled>选择要编辑的人设</option>
      <option v-if="personaEditId && !editingPersona" :value="personaEditId">（新建）{{ personaEditId }} · 未保存</option>
      <option v-for="p in personaList" :key="p.id" :value="p.id">{{ p.name }} · {{ p.tag }}</option>
    </select>
    <div v-if="personaEditId" class="persona-meta">
      <span>id：{{ personaEditId }} · {{ personaEditText.length }} 字</span>
      <b v-if="isCurrentPersona(personaEditId)" class="persona-tag">本场</b>
      <b v-if="personaDirty" class="persona-tag warn">未保存</b>
    </div>

    <!-- ① 人物：正文就是 system prompt，保存进 prompts/personas/<id>.md -->
    <div class="persona-sec">
      <div class="persona-sec-h"><span>① 人物</span><span class="persona-sub">提示词 / 新建 / 复制</span></div>
      <textarea v-model="personaEditText" class="persona-ta" spellcheck="false" aria-label="人设内容"></textarea>
      <div class="grid2">
        <button class="ph" @click="savePersona" :disabled="personaSaving">保存</button>
        <button class="ph" @click="newPersona">新建</button>
      </div>
      <div class="persona-new-row">
        <input v-model="personaNewId" placeholder="新人设 id（英文/数字/下划线）" aria-label="新人设 id" />
        <button class="ph" @click="duplicatePersona" :disabled="!personaEditId">复制</button>
        <button class="ph" :class="{ armed: personaDelArm === personaEditId }" @click="removePersona"
                :disabled="!!(editingPersona && editingPersona.builtin) || isCurrentPersona(personaEditId)"
                :title="editingPersona && editingPersona.builtin ? '默认人设不能删' : (isCurrentPersona(personaEditId) ? '本场正在用的人设不能删：先换人设/开新场' : '删掉这张人设卡，不可恢复；要点两次确认')">{{ personaDelArm === personaEditId ? '再按确认' : '删除' }}</button>
      </div>
    </div>

    <!-- ② 音色：随人设走 -->
    <div class="persona-sec">
      <div class="persona-sec-h"><span>② 音色</span><span class="persona-sub">本场 {{ liveVoiceLabel }}</span></div>
      <input v-model="personaDraft.voice" class="voice-id" list="voiceList" autocomplete="off" aria-label="音色 ID" placeholder="音色 ID（留空 = 服务默认）" />
      <datalist id="voiceList">
        <option v-for="v in VOICE_IDS" :key="v" :value="v"></option>
      </datalist>
      <div v-if="voiceHintSuggest" class="persona-hint">
        正文建议 <b>{{ voiceHintSuggest }}</b>
        <button class="ph mini" @click="useVoiceHint">套用</button>
      </div>
      <div class="voice-row"><span>语速</span><span>{{ draftRateLabel }}</span></div>
      <input v-model.number="personaDraft.rate" id="rate" type="range" min="0.75" max="1.4" step="0.05" aria-label="语速" />
      <div class="grid2">
        <button class="ph" @click="voiceTry">试听这句</button>
        <button class="ph" @click="savePersona" :disabled="personaSaving">存到这张卡</button>
      </div>
      <div class="media-hint">试听念这张卡自己的自我介绍；保存后音色下一场生效，语速立即。本场在用：{{ liveVoiceLabel }}。</div>
    </div>

    <!-- ③ 形象：模型（换一个数字人） -->
    <div class="persona-sec">
      <div class="persona-sec-h"><span>③ 形象</span><a class="persona-link" href="/studio" target="_blank" rel="noopener">去舞台看 ↗</a></div>
      <div class="look-grid">
        <label>模型
          <select v-model="personaDraft.avatar.model" aria-label="形象模型">
            <option v-for="o in directorModels" :key="o.id" :value="o.id">{{ o.name }}</option>
          </select>
        </label>
      </div>
      <div v-if="unknownModelHint" class="media-hint look-warn">{{ unknownModelHint }}</div>
      <div class="media-hint">和 3D 数字人共用同一份参数；保存后本场立即生效（舞台页得连着）。换模型要刷新舞台页才会重载骨架。</div>
    </div>

    <button class="ph persona-open" @click="openNewWithPersona">用这套开新场</button>
    <div class="media-hint">人设在「新的一场」里选、下一场生效；本场中途换人需重开。保存只改预设，不重写正在播的那轮对话。</div>
  </div>

  </div>
  </div>

  <div id="ver">{{ S.version ? 'v' + S.version : '' }}</div>
  <div id="status" :class="{ on: !!statusText }">{{ statusText }}</div>
</template>

<style>
:root {
  --bg: #0b0b0c;
  --bg-2: #111113;
  --panel: #151518;
  --panel-2: #1b1b1f;
  --panel-3: #232328;
  --line: rgba(232, 220, 200, 0.1);
  --line-hi: rgba(232, 220, 200, 0.22);
  --ink: #e8dfd0;
  --dim: #8e887b;
  --warm: #ff7a45;
  --warm-soft: rgba(255, 122, 69, 0.14);
  --cool: #3fe0ff;
  --cool-soft: rgba(63, 224, 255, 0.1);
  --stop: #ff4d3d;
  --live: #ff3b30;
}
* {
  box-sizing: border-box;
  -webkit-tap-highlight-color: transparent;
}
button {
  cursor: pointer;
}
button:focus-visible,
summary:focus-visible,
input:focus-visible {
  outline: 2px solid var(--cool);
  outline-offset: 2px;
  border-radius: 8px;
}
html,
body {
  margin: 0;
  height: 100%;
}
body {
  background: radial-gradient(120% 55% at 50% -8%, rgba(255, 122, 69, 0.1), transparent 62%),
    radial-gradient(110% 50% at 50% 112%, rgba(63, 224, 255, 0.05), transparent 60%), var(--bg);
  color: var(--ink);
  font: 16px/1.4 -apple-system, 'PingFang SC', 'Hiragino Sans GB', system-ui, sans-serif;
}
#app {
  /* 整体等比缩放：JS 按窗口宽度写 --ui-zoom（1 ~ 1.6 倍）。
     百分比宽高在 zoom 后的局部坐标系里解析，缩放后正好铺满窗口；
     固定定位的浮层（收播卡 / 状态条）也在同一坐标系里跟着放大。 */
  zoom: var(--ui-zoom, 1);
  width: 100%;
  height: 100%;
  padding: calc(16px + env(safe-area-inset-top)) 16px calc(16px + env(safe-area-inset-bottom));
  display: flex;
  flex-direction: column;
  gap: 12px;
}
h1 {
  margin: 0 0 2px;
  font-size: 15px;
  font-weight: 600;
  letter-spacing: 0.22em;
  color: var(--dim);
  display: flex;
  align-items: center;
  gap: 10px;
}
h1::after {
  content: '';
  flex: 1;
  height: 1px;
  background: linear-gradient(90deg, var(--line-hi), transparent);
}
h1 .obs {
  font-size: 10.5px;
  letter-spacing: 0.12em;
  color: var(--dim);
  text-decoration: none;
  border: 1px solid var(--line-hi);
  border-radius: 999px;
  padding: 1px 8px;
  font-weight: 400;
}
h1 .obs:hover { color: var(--ink); border-color: var(--dim); }
h1 .sse-state {
  margin-left: 10px;
  padding: 1px 8px;
  border: 1px solid var(--line-hi);
  border-radius: 999px;
  color: var(--dim);
  font-size: 10.5px;
  font-weight: 400;
  letter-spacing: 0.08em;
  vertical-align: middle;
  white-space: nowrap;
}
h1 .sse-state.off {
  color: var(--stop);
  border-color: rgba(255, 77, 61, 0.5);
  background: rgba(255, 77, 61, 0.1);
}
/* 控制台按钮统一走 .ph（紧凑档）：新增面板直接复用，别再单独把字号/内边距写大。
   宽屏在 760px 断点再收紧一档，给后续新增内容留高度。 */
.ph {
  background: linear-gradient(180deg, var(--panel-3), var(--panel-2));
  border: 1px solid var(--line-hi);
  color: var(--ink);
  font: inherit;
  font-size: clamp(13px, 3.4vw, 15px);
  padding: 9px 8px;
  border-radius: 10px;
  letter-spacing: 0.04em;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.05), 0 2px 0 rgba(0, 0, 0, 0.45);
  transition: transform 0.15s ease, border-color 0.2s, color 0.2s, background 0.2s, box-shadow 0.2s;
}
.ph:active {
  transform: translateY(1px);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.05), 0 1px 0 rgba(0, 0, 0, 0.45);
}
.ph.on {
  border-color: var(--warm);
  color: var(--warm);
  background: linear-gradient(180deg, var(--warm-soft), rgba(255, 122, 69, 0.05));
  box-shadow: inset 0 0 0 1px rgba(255, 122, 69, 0.3), 0 0 14px rgba(255, 122, 69, 0.18);
}
.ph[disabled] {
  opacity: 0.35;
}
.ph small {
  font-size: 0.74em;
  font-weight: 400;
  opacity: 0.62;
  letter-spacing: 0.04em;
}
.grid {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 8px;
}
/* 工作栏四颗：聆听 / 对话 / 暂停 / 结束 */
#workRow {
  grid-template-columns: repeat(4, 1fr);
}
/* 阶段：只有一颗「新开一场」，它就是主按钮 */
.newshow-go {
  width: 100%;
  font-weight: 700;
  font-size: clamp(14px, 3.6vw, 16px);
  padding: 12px 10px;
  letter-spacing: 0.08em;
  background: linear-gradient(180deg, rgba(255, 122, 69, 0.2), rgba(255, 122, 69, 0.09));
  border-color: rgba(255, 122, 69, 0.55);
  color: #ffd9c7;
}
.newshow-go:hover:not(:disabled) {
  border-color: var(--warm);
}
.phase-sub {
  margin-top: 10px;
  font-size: 12px;
  color: var(--dim);
  letter-spacing: 0.04em;
  word-break: break-all;
}
.phase-hint {
  margin-top: 6px;
  font-size: 11px;
  color: var(--dim);
  opacity: 0.72;
  line-height: 1.5;
}
/* 结束是警示：红色，走收播过程卡 */
.ph.stop {
  background: rgba(255, 77, 61, 0.14);
  border-color: rgba(255, 77, 61, 0.55);
  color: #ff6b5a;
}
.ph.stop:hover:not(:disabled) {
  background: rgba(255, 77, 61, 0.26);
  border-color: var(--stop);
  color: #ff8579;
}
.ph.stop:disabled {
  opacity: 0.4;
}
/* 全局静音是“她不出声”，不是普通功能开启：用警示色，别和 .ph.on 的暖色混在一起。 */
#muteAi.on {
  border-color: rgba(255, 77, 61, 0.55);
  color: #ff8579;
  background: rgba(255, 77, 61, 0.14);
  box-shadow: inset 0 0 0 1px rgba(255, 77, 61, 0.22);
}
.grid2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
.tog.on {
  border-color: var(--warm);
  color: var(--warm);
  background: linear-gradient(180deg, var(--warm-soft), rgba(255, 122, 69, 0.05));
}
.block,
.sec {
  background: linear-gradient(180deg, var(--panel-2), var(--panel));
  border: 1px solid var(--line);
  border-radius: 14px;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.04), 0 10px 26px rgba(0, 0, 0, 0.35);
}
.block {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
}
.sec-h {
  display: flex;
  align-items: center;
  justify-content: flex-start;
  color: var(--dim);
  font-size: 12px;
  letter-spacing: 0.18em;
}
.sec-h::before {
  content: '';
  flex: 0 0 auto;
  width: 3px;
  height: 12px;
  border-radius: 2px;
  background: var(--warm);
  margin-right: 8px;
  box-shadow: 0 0 6px rgba(255, 122, 69, 0.6);
}
/* 实时操控块（对话/聆听）用冷色竖条，与顶部 /rtc 卡呼应；流程与配置保持暖色默认 */
[data-block-id='talk'] .sec-h::before,
[data-block-id='audio'] .sec-h::before {
  background: var(--cool);
  box-shadow: 0 0 6px rgba(63, 224, 255, 0.5);
}
.sec-h > span + span {
  margin-left: auto;
}
.media-hint {
  font-size: 12px;
  color: var(--dim);
  line-height: 1.5;
  letter-spacing: 0.02em;
}
.look-warn {
  color: var(--warn, #d97706);
}
.persona-sel {
  width: 100%;
  box-sizing: border-box;
  font: inherit;
  font-size: 12.5px;
  background: var(--panel);
  color: var(--ink);
  border: 1px solid var(--line-hi);
  border-radius: 9px;
  padding: 7px 9px;
  margin: 6px 0;
}
.persona-ta {
  width: 100%;
  box-sizing: border-box;
  min-height: 160px;
  resize: vertical;
  font: 12.5px/1.55 var(--mono, ui-monospace, SFMono-Regular, Menlo, monospace);
  background: var(--panel);
  color: var(--ink);
  border: 1px solid var(--line-hi);
  border-radius: 9px;
  padding: 8px 10px;
  margin: 6px 0;
}
.persona-ta:focus {
  border-color: var(--cool);
  box-shadow: 0 0 0 1px rgba(63, 224, 255, 0.25);
}
.persona-new-row {
  display: flex;
  gap: 6px;
  margin: 6px 0;
}
.persona-new-row input {
  flex: 1;
  min-width: 0;
  box-sizing: border-box;
  font: inherit;
  font-size: 12.5px;
  background: var(--panel);
  color: var(--ink);
  border: 1px solid var(--line-hi);
  border-radius: 9px;
  padding: 7px 9px;
}
.persona-new-row .ph {
  flex: 0 0 auto;
  padding: 6px 10px;
  font-size: 12.5px;
}
.persona-new-row .ph.armed {
  color: #fff;
  background: var(--stop);
  border-color: var(--stop);
}
/* 一张人设卡拆三段：人物 / 音色 / 形象，段间用细线分开。 */
.persona-sec {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 2px;
  padding-top: 8px;
  border-top: 1px solid var(--line);
}
.persona-sec-h {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  color: var(--ink);
  font-size: 12px;
  letter-spacing: 0.06em;
}
.persona-sub {
  color: var(--dim);
  font-size: 11px;
  letter-spacing: 0;
  text-align: right;
}
.persona-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: -2px 0 2px;
  color: var(--dim);
  font-size: 11.5px;
}
.persona-tag {
  font-size: 10px;
  font-weight: 500;
  letter-spacing: 0.08em;
  color: var(--cool);
  border: 1px solid rgba(63, 224, 255, 0.35);
  border-radius: 6px;
  padding: 1px 5px;
}
.persona-tag.warn {
  color: #f0b34a;
  border-color: rgba(240, 179, 74, 0.4);
}
.persona-hint {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--dim);
  font-size: 11.5px;
}
.persona-hint b {
  color: var(--ink);
  font-weight: 500;
}
.persona-hint .ph.mini {
  flex: 0 0 auto;
  padding: 2px 7px;
  font-size: 11px;
}
.look-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
}
.look-grid label {
  display: flex;
  flex-direction: column;
  gap: 3px;
  color: var(--dim);
  font-size: 11px;
}
.look-grid select {
  width: 100%;
  box-sizing: border-box;
  font: inherit;
  font-size: 12px;
  background: var(--panel);
  color: var(--ink);
  border: 1px solid var(--line-hi);
  border-radius: 8px;
  padding: 5px 6px;
}
.persona-link {
  color: var(--cool);
  font-size: 11px;
  text-decoration: none;
}
.persona-open {
  margin-top: 4px;
}
.ns-hint {
  margin: -4px 0 4px;
  color: var(--dim);
  font-size: 11.5px;
}
.rtc-form {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 8px;
}
.rtc-form label {
  color: var(--dim);
  font-size: 11.5px;
}
.rtc-form input {
  width: 100%;
  box-sizing: border-box;
  font: 12.5px/1.4 var(--mono, ui-monospace, SFMono-Regular, Menlo, monospace);
  background: var(--panel);
  color: var(--ink);
  border: 1px solid var(--line-hi);
  border-radius: 9px;
  padding: 8px 10px;
}
.rtc-form input:focus {
  border-color: var(--cool);
}
.rtc-save {
  margin-top: 4px;
}
.rtc-bad { color: var(--stop); }
.rtc-good { color: #4ade80; }
.rtc-warn { color: #f0b34a; }
.rtc-work { color: var(--cool); }
.rtc-error {
  margin-bottom: 6px;
  color: #ff8579;
  font-size: 12px;
  line-height: 1.5;
}
.cfg-protocol {
  margin-top: 10px;
  color: var(--dim);
  font-size: 12px;
}
.cfg-protocol > summary {
  cursor: pointer;
  margin-bottom: 8px;
}
.cfg-list {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 11.5px;
}
.cfg-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  color: var(--dim);
}
.cfg-row b {
  color: var(--ink);
  font-weight: 500;
  text-align: right;
  overflow-wrap: anywhere;
}
.cfg-prompt {
  font-size: 12px;
  color: var(--dim);
}
.cfg-prompt pre {
  max-height: 180px;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  margin: 6px 0 0;
  color: var(--text);
}
.voice-id {
  width: 100%;
  box-sizing: border-box;
  font: inherit;
  font-size: 13px;
  background: var(--panel);
  color: var(--ink);
  border: 1px solid var(--line-hi);
  border-radius: 9px;
  padding: 8px 10px;
  margin-bottom: 6px;
  transition: border-color 0.2s, box-shadow 0.2s;
}
.voice-id:focus {
  border-color: var(--cool);
  box-shadow: 0 0 0 1px rgba(63, 224, 255, 0.25);
}
.voice-row {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  color: var(--dim);
  font-size: 12px;
  margin: 0 0 2px;
}
.mic-now {
  color: var(--ink);
  max-width: 62%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mic-sel-row {
  display: flex;
  gap: 6px;
  align-items: stretch;
}
.mic-sel {
  margin: 0 0 8px;
  flex: 1 1 auto;
  min-width: 0;
}
.mic-refresh {
  flex: 0 0 auto;
  width: 34px;
  margin: 0 0 8px;
  padding: 0;
  font: inherit;
  font-size: 15px;
  line-height: 1;
  color: var(--ink);
  background: var(--panel);
  border: 1px solid var(--line-hi);
  border-radius: 9px;
  cursor: pointer;
  transition: border-color 0.2s, box-shadow 0.2s, color 0.2s;
}
.mic-refresh:hover:not(:disabled) {
  border-color: var(--cool);
  box-shadow: 0 0 0 1px rgba(63, 224, 255, 0.25);
}
.mic-refresh:active:not(:disabled) {
  transform: translateY(1px);
}
.mic-refresh:disabled {
  opacity: 0.55;
  cursor: default;
}
/* 音频块：采集段标题 + 一根电平条。电平条是 100ms 刷新的纯展示，不承载交互。 */
.audio-h {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin: 4px 0 2px;
  padding-top: 6px;
  border-top: 1px solid var(--line);
  color: var(--ink);
  font-size: 12px;
  letter-spacing: 0.06em;
}
.audio-h + .voice-id {
  margin-top: 4px;
}
.audio-h > span + span {
  color: var(--dim);
  font-size: 11px;
  letter-spacing: 0;
  text-align: right;
}
.mic-meter {
  position: relative;
  height: 9px;
  margin: 2px 0 4px;
  border: 1px solid var(--line);
  border-radius: 5px;
  background: var(--panel-3);
  overflow: hidden;
}
.mic-meter i {
  display: block;
  height: 100%;
  width: 0;
  border-radius: 4px;
  background: linear-gradient(90deg, #2fbf71, #4ade80);
  transition: width 0.08s linear;
}
.mic-meter.quiet i {
  background: var(--dim);
  opacity: 0.3;
}
.mic-meter.low i {
  background: linear-gradient(90deg, #d99a3a, #f0b34a);
}
.mic-meter b {
  position: absolute;
  top: 0;
  width: 2px;
  height: 100%;
  margin-left: -1px;
  background: rgba(232, 223, 208, 0.75);
}
.mic-read {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
  font-variant-numeric: tabular-nums;
}
.mic-db {
  color: var(--ink);
  font-size: 12.5px;
}
.mic-signal {
  color: var(--dim);
  font-size: 11.5px;
}
.audio-warn {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin: 2px 0 6px;
  font-size: 11.5px;
  line-height: 1.45;
}
.audio-warn p {
  margin: 0;
}
.audio-warn .warn {
  color: #f0b34a;
}
.audio-warn .bad {
  color: #ff8579;
}
.audio-note {
  color: var(--dim);
  font-size: 11px;
  line-height: 1.5;
  letter-spacing: 0.01em;
}
.asr-now {
  min-height: 17px;
  margin: 2px 0 0;
  color: var(--text, var(--ink));
  font-size: 12px;
  line-height: 1.45;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.asr-now.partial {
  color: var(--dim);
  font-style: italic;
}
#rate {
  width: 100%;
  accent-color: var(--warm);
  margin: 0 0 8px;
}
.now {
  flex: 0 0 auto;
  position: relative;
  font-size: 12px;
  line-height: 1.4;
  color: var(--dim);
  letter-spacing: 0.02em;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  font-variant-numeric: tabular-nums;
  background: linear-gradient(180deg, var(--panel-2), var(--panel));
  border: 1px solid var(--line);
  border-radius: 9px;
  padding: 7px 10px 7px 20px;
}
.now::before {
  content: '';
  position: absolute;
  left: 9px;
  top: 50%;
  transform: translateY(-50%);
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--live);
  box-shadow: 0 0 6px rgba(255, 59, 48, 0.7);
}
.systems {
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: 1fr;
  gap: 10px;
}
.system-card {
  position: relative;
  min-width: 0;
  overflow: hidden;
  padding: 13px 14px 11px;
  border: 1px solid var(--line-hi);
  border-radius: 14px;
  background: linear-gradient(145deg, var(--panel-2), var(--panel));
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.04), 0 10px 26px rgba(0, 0, 0, 0.28);
}
.system-card::before {
  content: '';
  position: absolute;
  inset: 0 auto 0 0;
  width: 3px;
  background: var(--dim);
  opacity: 0.75;
}
.system-dsh::before { background: var(--warm); }
.system-rtc::before { background: var(--cool); }
.system-card.is-bad { border-color: rgba(255, 77, 61, 0.48); }
.system-card.is-warn { border-color: rgba(240, 179, 74, 0.42); }
.sys-head,
.sys-ident,
.sys-foot {
  display: flex;
  align-items: center;
}
.sys-head { justify-content: space-between; gap: 12px; }
.sys-ident { gap: 10px; min-width: 0; }
.sys-mark {
  display: grid;
  place-items: center;
  flex: 0 0 auto;
  width: 34px;
  height: 34px;
  border: 1px solid var(--line-hi);
  border-radius: 10px;
  color: var(--warm);
  background: var(--warm-soft);
  font: 700 12px/1 ui-monospace, SFMono-Regular, Menlo, monospace;
  letter-spacing: 0.03em;
}
.system-rtc .sys-mark { color: var(--cool); background: var(--cool-soft); }
.sys-ident h2 {
  margin: 0;
  color: var(--ink);
  font-size: 16px;
  line-height: 1.15;
  letter-spacing: 0.08em;
}
.sys-ident p {
  margin: 3px 0 0;
  color: var(--dim);
  font-size: 11px;
  letter-spacing: 0.06em;
}
.sys-status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
  padding: 3px 9px;
  border: 1px solid var(--line-hi);
  border-radius: 999px;
  color: var(--dim);
  background: rgba(0, 0, 0, 0.14);
  font-size: 11px;
  letter-spacing: 0.05em;
}
.sys-status i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  box-shadow: 0 0 7px currentColor;
}
.is-good .sys-status { color: #4ade80; border-color: rgba(74, 222, 128, 0.34); }
.is-work .sys-status { color: var(--cool); border-color: rgba(63, 224, 255, 0.34); }
.is-warn .sys-status { color: #f0b34a; border-color: rgba(240, 179, 74, 0.34); }
.is-bad .sys-status { color: #ff8579; border-color: rgba(255, 77, 61, 0.42); }
.sys-facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
  margin-top: 11px;
}
.sys-facts > div {
  min-width: 0;
  padding: 7px 9px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: rgba(0, 0, 0, 0.12);
}
.sys-facts .sys-wide { grid-column: 1 / -1; }
.sys-facts span,
.sys-facts b { display: block; }
.sys-facts span {
  margin-bottom: 2px;
  color: var(--dim);
  font-size: 10px;
  letter-spacing: 0.08em;
}
.sys-facts b {
  overflow: hidden;
  color: var(--ink);
  font-size: 11.5px;
  font-weight: 500;
  line-height: 1.45;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sys-foot {
  justify-content: space-between;
  gap: 10px;
  margin-top: 9px;
  color: var(--dim);
  font-size: 10.5px;
  line-height: 1.4;
}
.sys-foot > span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sys-foot b { flex: 0 0 auto; color: var(--ink); font-weight: 500; }
.sys-foot a { flex: 0 0 auto; color: var(--cool); text-decoration: none; }
.sys-foot a:hover { text-decoration: underline; }

.rtc-foot-hint {
  flex: 0 0 auto;
  color: var(--cool);
  font-size: 10.5px;
  letter-spacing: 0.06em;
}

/* 连接设置：并进 systems 区块的一条可展开「设置栏」，横贯两卡片下方。 */
.rtc-settings {
  grid-column: 1 / -1;
  border: 1px solid var(--line-hi);
  border-radius: 14px;
  background: linear-gradient(145deg, var(--panel-2), var(--panel));
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.04), 0 10px 26px rgba(0, 0, 0, 0.28);
}
.rtc-settings > summary {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 14px;
  cursor: pointer;
  list-style: none;
  color: var(--dim);
  font-size: 12px;
  letter-spacing: 0.16em;
}
.rtc-settings > summary::-webkit-details-marker { display: none; }
.rtc-settings-title {
  color: var(--cool);
  letter-spacing: 0.2em;
}
.rtc-settings-status {
  font-size: 11px;
  letter-spacing: 0.04em;
}
.rtc-settings-arrow {
  margin-left: auto;
  color: var(--dim);
  font-size: 11px;
  transition: transform 0.2s ease;
}
.rtc-settings[open] .rtc-settings-arrow {
  transform: rotate(180deg);
}
.rtc-settings-body {
  padding: 0 14px 14px;
}
.sec {
  flex: 0 0 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
}
#hist {
  flex: 1;
  min-height: 0;
  max-height: 46vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 2px 2px 8px;
}
.h {
  display: flex;
  flex-direction: column;
  gap: 4px;
  background: var(--panel-2);
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 8px 10px;
  cursor: pointer;
  transition: border-color 0.18s, background 0.18s, transform 0.12s;
}
.h:hover {
  border-color: var(--line-hi);
}
.h:active {
  transform: translateY(1px);
}
.h.now {
  border-color: rgba(255, 122, 69, 0.5);
  background: linear-gradient(180deg, rgba(255, 122, 69, 0.07), var(--panel-2));
}
.h-head {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.h-no {
  flex: 0 0 auto;
  color: var(--dim);
  font-size: 11.5px;
  letter-spacing: 0.04em;
  font-variant-numeric: tabular-nums;
}
.h.now .h-no {
  color: var(--warm);
}
.h-ti {
  flex: 1 1 auto;
  min-width: 0;
  color: var(--ink);
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.h-cur {
  flex: 0 0 auto;
  font-size: 10px;
  color: var(--warm);
  border: 1px solid rgba(255, 122, 69, 0.45);
  border-radius: 999px;
  padding: 1px 6px;
}
.h-re,
.h-del {
  flex: 0 0 auto;
  background: transparent;
  border: 1px solid var(--line-hi);
  border-radius: 7px;
  color: var(--dim);
  font: inherit;
  font-size: 11.5px;
  padding: 3px 8px;
  cursor: pointer;
  transition: color 0.18s, border-color 0.18s, background 0.18s;
}
.h-re:hover {
  color: var(--warm);
  border-color: rgba(255, 122, 69, 0.5);
}
.h-re.armed {
  color: var(--warm);
  border-color: var(--warm);
}
.h-re:disabled {
  opacity: 0.35;
  cursor: wait;
}
.h-del:hover:not(:disabled) {
  color: var(--stop);
  border-color: rgba(255, 77, 61, 0.55);
}
.h-del.armed {
  color: #fff;
  background: var(--stop);
  border-color: var(--stop);
}
.h-del:disabled {
  opacity: 0.3;
  cursor: not-allowed;
}
.h-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px 8px;
  color: var(--dim);
  font-size: 11.5px;
}
.h-meta > span + span::before {
  content: '·';
  margin-right: 6px;
  opacity: 0.45;
}
.h-warn {
  color: #f0b34a;
}
.h-persona {
  color: var(--cool);
}
.h .body {
  margin-top: 2px;
  padding-top: 6px;
  border-top: 1px solid var(--line);
  color: var(--dim);
  font-size: 12.5px;
  line-height: 1.5;
  white-space: pre-wrap;
  max-height: 40vh;
  overflow-y: auto;
}
.hist-empty {
  display: flex;
  flex-direction: column;
  gap: 4px;
  align-items: center;
  justify-content: center;
  padding: 22px 12px;
  border: 1px dashed var(--line);
  border-radius: 10px;
  color: var(--dim);
  font-size: 12.5px;
  text-align: center;
}
.hist-empty b {
  color: var(--ink);
  font-weight: 500;
  font-size: 13px;
}
#ver {
  position: fixed;
  right: 14px;
  top: calc(10px + env(safe-area-inset-top));
  color: var(--dim);
  font-size: 11px;
  letter-spacing: 0.12em;
  opacity: 0.5;
}
#status {
  position: fixed;
  left: 50%;
  bottom: calc(18px + env(safe-area-inset-bottom));
  transform: translateX(-50%);
  background: linear-gradient(180deg, var(--panel-3), var(--panel-2));
  color: var(--ink);
  border: 1px solid var(--line-hi);
  padding: 7px 16px;
  border-radius: 999px;
  font-size: 13px;
  letter-spacing: 0.06em;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45), inset 0 1px 0 rgba(255, 255, 255, 0.05);
  opacity: 0;
  transition: opacity 0.2s;
  pointer-events: none;
}
#status.on {
  opacity: 1;
}
.prep-log {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 34vh;
  overflow: auto;
  padding: 2px 2px 4px;
}
.prep-msg {
  display: flex;
  gap: 6px;
  align-items: flex-start;
  line-height: 1.42;
  font-size: 13px;
}
.prep-msg .who {
  flex: 0 0 auto;
  color: var(--dim);
  font-size: 11.5px;
  padding-top: 2px;
  min-width: 30px;
  font-variant-numeric: tabular-nums;
}
.prep-msg .say {
  white-space: pre-wrap;
  word-break: break-word;
  color: var(--ink);
  max-height: 30vh;
  overflow: auto;
}
.prep-msg.pending .say {
  color: var(--dim);
}
.prep-msg.dir .who {
  color: var(--warm);
}
.prep-form {
  display: flex;
  gap: 6px;
  margin-top: 6px;
}
.prep-form input {
  flex: 1;
  background: var(--bg);
  border: 1px solid var(--line-hi);
  border-radius: 8px;
  padding: 8px 10px;
  color: var(--ink);
  font: inherit;
  font-size: 13px;
  transition: border-color 0.2s, box-shadow 0.2s;
}
.prep-form input:focus {
  border-color: var(--cool);
  box-shadow: 0 0 0 1px rgba(63, 224, 255, 0.25);
}
.prep-form button {
  background: linear-gradient(180deg, var(--panel-3), var(--panel-2));
  border: 1px solid var(--line-hi);
  border-radius: 8px;
  color: var(--ink);
  font: inherit;
  font-size: 13px;
  padding: 0 12px;
  transition: border-color 0.2s, color 0.2s;
}
.prep-form button:active {
  border-color: var(--cool);
  color: var(--cool);
}

@media (max-width: 420px) {
  .sys-facts { grid-template-columns: 1fr; }
  .sys-facts .sys-wide { grid-column: auto; }
  .sys-foot { align-items: flex-start; flex-direction: column; gap: 4px; }
}

/* 桌面：三栏导演台；窄屏（手机/侧栏）保持单列和原顺序 */
.board,
.col {
  display: contents;
}
[data-order="1"] { order: 1; }
[data-order="2"] { order: 2; }
[data-order="3"] { order: 3; }
[data-order="4"] { order: 4; }
[data-order="5"] { order: 5; }
[data-order="6"] { order: 6; }
[data-order="7"] { order: 7; }
[data-order="8"] { order: 8; }
[data-block-id] .sec-h,
[data-block-id] summary {
  cursor: grab;
}
[data-block-id] .sec-h::after,
[data-block-id] summary::after {
  content: '⠿';
  margin-left: 8px;
  opacity: 0.35;
  font-size: 13px;
  letter-spacing: 0;
}
[data-block-id].dragging {
  opacity: 0.45;
}
[data-block-id].drop-before {
  box-shadow: 0 -2px 0 var(--warm);
}
[data-block-id].drop-after {
  box-shadow: 0 2px 0 var(--warm);
}

/* 三档列模式：窄窗 1 列 → 中窗 2 列（左＝流程+实时，右＝配置）→ 宽窗 3 列。
   都按窗口宽度自动切换；2 列时 col-a/col-b 叠在左列，col-c 跨两行放右列。 */
@media (min-width: 760px) {
  #app {
    gap: 12px;
    padding: 16px 18px 22px;
    overflow-y: auto;
    overscroll-behavior: contain;
  }
  .systems { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
  .system-card { padding: 12px; }
  .block,
  .sec {
    flex: 0 0 auto;
  }
  #hist {
    height: 280px;
    flex: 0 0 280px;
  }
  .col-c .sec:last-child {
    flex: 1 1 auto;
  }
  .col-c #hist {
    height: auto;
    flex: 1 1 auto;
    min-height: 140px;
  }
  .prep-log {
    max-height: 230px;
  }
  .block {
    gap: 6px;
    padding: 10px;
  }
  .sec {
    gap: 6px;
    padding: 10px;
  }
  .ph {
    padding: 8px 9px;
    font-size: 13.5px;
  }
  .newshow-go {
    padding: 10px;
    font-size: 15.5px;
  }
  .media-hint {
    font-size: 11px;
  }
  #ver {
    display: none;
  }
}

/* 2 列（760–1023） */
@media (min-width: 760px) and (max-width: 1023px) {
  .board {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px;
    align-items: stretch;
    flex: 0 0 auto;
  }
  .col {
    display: flex;
    flex-direction: column;
    gap: 12px;
    min-width: 0;
  }
  .col-a { grid-column: 1; grid-row: 1; }
  .col-b { grid-column: 1; grid-row: 2; }
  .col-c { grid-column: 2; grid-row: 1 / span 2; }
}

/* 3 列（≥1024）；再宽的窗口交给 --ui-zoom 整体等比放大 */
@media (min-width: 1024px) {
  .board {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 12px;
    align-items: stretch;
    flex: 0 0 auto;
  }
  .col {
    display: flex;
    flex-direction: column;
    gap: 12px;
    min-width: 0;
  }
}

@media (prefers-reduced-motion: reduce) {
  * {
    animation: none !important;
    transition: none !important;
  }
}

/* 收播过程卡（导演台）：点击「结束」后显示步骤、走秒、进度 */
.rx-veil {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(6, 6, 7, 0.86);
  backdrop-filter: blur(8px);
}
.rx {
  width: min(460px, 92vw);
  padding: 26px 26px 22px;
  background: var(--panel, #151518);
  border: 1px solid var(--line-hi, rgba(232, 220, 200, 0.22));
  border-radius: 16px;
  box-shadow: 0 28px 90px rgba(0, 0, 0, 0.6);
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.rx-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
}
.rx-kicker {
  font-size: 11px;
  letter-spacing: 0.34em;
  color: var(--warm, #ff7a45);
}
.rx-clock {
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  color: var(--dim, #8e887b);
}
.rx-title {
  margin: 0;
  font-size: 22px;
  letter-spacing: 0.08em;
}
.rx-steps {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.rx-steps li {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 14px;
  color: var(--dim, #8e887b);
  transition: color 0.2s;
}
.rx-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: rgba(232, 220, 200, 0.22);
  flex: none;
}
.rx-steps li.is-done .rx-dot {
  background: var(--cool, #3fe0ff);
}
.rx-steps li.is-done {
  color: rgba(232, 220, 200, 0.55);
}
.rx-steps li.is-now {
  color: var(--ink, #e8dfd0);
}
.rx-steps li.is-now .rx-dot {
  background: var(--warm, #ff7a45);
  box-shadow: 0 0 0 4px rgba(255, 122, 69, 0.16);
  animation: rx-pulse 1.15s ease-in-out infinite;
}
.rx-label {
  flex: 1;
}
.rx-tick {
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  min-width: 34px;
  text-align: right;
  color: var(--cool, #3fe0ff);
}
.rx-note {
  margin: 0;
  min-height: 1.1em;
  font-size: 12px;
  color: var(--dim, #8e887b);
}
.rx-bar {
  height: 2px;
  border-radius: 2px;
  overflow: hidden;
  background: rgba(232, 220, 200, 0.12);
}
.rx-bar i {
  display: block;
  height: 100%;
  width: 0;
  background: linear-gradient(90deg, var(--warm, #ff7a45), var(--cool, #3fe0ff));
  transition: width 0.35s ease;
}
.rx-spin {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  border: 2px solid rgba(232, 220, 200, 0.14);
  border-top-color: var(--cool, #3fe0ff);
  animation: rx-spin 0.9s linear infinite;
  align-self: center;
}
@keyframes rx-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}
@keyframes rx-spin {
  to { transform: rotate(360deg); }
}

/* ---------- 新开一场：一个弹层，一次填完 ---------- */
.ns-veil {
  position: fixed;
  inset: 0;
  z-index: 62;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(6, 6, 7, 0.82);
  backdrop-filter: blur(8px);
}
.ns {
  width: min(460px, 94vw);
  padding: 20px;
  background: var(--panel, #151518);
  border: 1px solid var(--line-hi, rgba(232, 220, 200, 0.22));
  border-radius: 14px;
  box-shadow: 0 28px 90px rgba(0, 0, 0, 0.6);
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.ns-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.ns-kicker {
  font-size: 12px;
  letter-spacing: 0.28em;
  color: var(--warm, #ff7a45);
}
.ns-x {
  background: transparent;
  border: 1px solid var(--line, rgba(232, 220, 200, 0.1));
  border-radius: 7px;
  color: var(--dim, #8e887b);
  font-size: 11px;
  padding: 3px 7px;
}
.ns-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.ns-field > span {
  font-size: 11px;
  letter-spacing: 0.16em;
  color: var(--dim, #8e887b);
}
.ns-field input,
.ns-field select {
  width: 100%;
  font: inherit;
  font-size: 14px;
  padding: 9px 10px;
  border-radius: 9px;
  border: 1px solid var(--line-hi, rgba(232, 220, 200, 0.22));
  background: var(--panel-2, #1b1b1f);
  color: var(--ink, #e8dfd0);
  outline: 0;
}
.ns-field input:focus,
.ns-field select:focus {
  border-color: var(--cool, #3fe0ff);
}
.ns-check {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--dim, #8e887b);
  cursor: pointer;
}
.ns-check input {
  width: 14px;
  height: 14px;
  accent-color: var(--warm, #ff7a45);
}
.ns-err {
  font-size: 12px;
  color: #ff6b5a;
}
.ns-go {
  font: inherit;
  font-weight: 700;
  font-size: 14.5px;
  letter-spacing: 0.06em;
  padding: 11px 12px;
  border-radius: 10px;
  border: 1px solid rgba(255, 122, 69, 0.6);
  color: #0b0b0c;
  background: linear-gradient(135deg, #ffb08a, #ff7a45);
}
.ns-go:disabled {
  opacity: 0.45;
  cursor: default;
}
.ns-reuse {
  font: inherit;
  font-size: 11.5px;
  padding: 6px;
  background: transparent;
  border: 0;
  color: var(--dim, #8e887b);
  text-decoration: underline;
  text-underline-offset: 3px;
}
.ns-reuse:hover {
  color: var(--ink, #e8dfd0);
}

/* ---------------------------------------------------------------- 演播室与元素 */
.studio-preset {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
}
.studio-pick {
  flex: 1;
  text-align: left;
}
.studio-mini {
  font: inherit;
  font-size: 11.5px;
  padding: 5px 8px;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: transparent;
  color: var(--dim, #8e887b);
  cursor: pointer;
  white-space: nowrap;
}
.studio-mini:hover:not(:disabled) {
  color: var(--ink, #e8dfd0);
  border-color: rgba(255, 255, 255, 0.3);
}
.studio-mini:disabled {
  opacity: 0.45;
  cursor: default;
}
.studio-new {
  display: flex;
  gap: 6px;
  margin: 6px 0;
}
.studio-new input {
  flex: 1;
  min-width: 0;
  font: inherit;
  font-size: 12px;
  padding: 6px 8px;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.04);
  color: var(--ink, #e8dfd0);
}
.studio-elements {
  margin: 10px 0;
  display: grid;
  gap: 4px;
}
.studio-el {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  font-size: 12px;
}
.studio-el span {
  color: var(--dim, #8e887b);
}
.studio-el b {
  font-weight: 500;
  text-align: right;
}
.studio-media {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  margin-top: 6px;
}
.studio-media span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.studio-file {
  display: none;
}
.studio-jump {
  display: inline-block;
  margin-top: 10px;
  font-size: 12px;
  color: var(--warm, #ff7a45);
  text-decoration: none;
}
.studio-jump:hover {
  text-decoration: underline;
}
</style>
