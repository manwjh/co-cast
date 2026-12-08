<script setup lang="ts">
// 舞台页（直播前台）根组件。
// 摄像头 + 准备/对词 + 主画面 + 卡片 + 快捷键 + 控制台。
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useStageStore } from '@/stores/stage'
import { useVoice } from '@/composables/useVoice'
import { mount as mountFace, type FaceHandle } from '@/lib/face'
import { createPresence, type PresenceHandle } from '@/lib/presence'
import { mountAudioDisplay, type AudioDisplayHandle } from '@/lib/audio-display'
import { mountMicDot, type MicDotHandle } from '@/lib/mic-dot'
import { connectSse } from '@/api/sse'
import { embedUrl, mediaKindOf } from '@/lib/media'

interface Card { kicker: string; title: string; body: string; media?: string; src?: string }
interface WorkState { label: string; started: number; steps: string[] }
interface PrepLine { who: string; text: string; kind: string; name?: string; done?: boolean; note?: string }
interface Hotword { canonical: string; variants?: string[]; kind?: string; weight?: number }

const store = useStageStore()

// URL 参数：live.py open 和 bookmark 靠它们开窗口，语义保持。
const P = new URLSearchParams(location.search)
const isControl = P.get('control') === '1'
const forcedOrient =
  P.get('ratio') === 'portrait' ? 'portrait' : P.get('ratio') === 'landscape' ? 'landscape' : null
const camDisabled = P.get('cam') === 'none'
const camHold = P.get('cam') === 'off'
const transparent = P.get('bg') === 'transparent'

const voice = useVoice(isControl)

// 调试页（?debug）把语音客户端暴露给 tests/test_ui.py 对拍电平/上行状态。
if (P.has('debug')) {
  ;(window as unknown as Record<string, unknown>).__voice = voice.client
}

// ---------------------------------------------------------------- 状态
// 场次态（scene/phase/media/rundown…）从 store（/__state + SSE）来，
// 页面自持的（mirror/guides/ai…）在这里合并。
const S = reactive<Record<string, any>>({
  scene: 'blank',
  phase: 'prep',
  media: { kind: 'none', url: '', title: '', sound: false, mute_ai: true },
  rundown: [] as unknown[],
  rundownIndex: -1,
  camVisible: true,
  aiVisible: true,
  mirror: true,
  guides: false,
  cardIndex: 0,
  studio: 'talk',
  translate: true,
  translateDir: 'en2zh',
  floor: 'auto',
  orient: 'auto',
  ai: { text: '', status: 'idle', since: 0 },
  muted: false,
  title: '',
  subtitle: '',
  live_at: 0,
})

watch(
  () => store.state,
  (s) => {
    if (s) Object.assign(S, s)
  },
  { immediate: true, deep: true },
)

// 闭环：控制台「语速」写进 state.json 并经 SSE 推到这边，显式落到语音链路。
// 「自动增益」已移到服务端（app/audio/enhance.py 的 Agc），服务端直接读 state.agc，
// 舞台页不再碰 AGC —— 这里只落地语速。
watch(
  () => S.rate,
  (v) => voice.client.setRate(Number(v) || 1),
)

// ---------------- 收播过程卡：走秒 + 不骗人的进度条
// 收播是一次 9–14s 的模型调用，页面不能只是黑着转圈：把步骤摆出来，
// 当前步走秒，进度条按「典型耗时」往前爬，到该步 90% 就停住等下一步。
const busySec = ref(0)
let busyTimer: ReturnType<typeof setInterval> | null = null
watch(
  () => voice.busy.value,
  (on) => {
    if (busyTimer) { clearInterval(busyTimer); busyTimer = null }
    busySec.value = 0
    if (!on) return
    busyTimer = setInterval(() => {
      const t0 = voice.busySince.value
      busySec.value = t0 ? Math.max(0, Math.round((Date.now() - t0) / 1000)) : busySec.value + 1
    }, 200)
  },
)
onUnmounted(() => { if (busyTimer) clearInterval(busyTimer) })

const busyPct = computed(() => {
  const n = voice.busySteps.value.length
  if (!n) return 0
  const i = Math.min(voice.busyStep.value, n - 1)
  const within = Math.min(0.9, busySec.value / 12)
  return Math.min(96, Math.round(((i + within) / n) * 100))
})

const cards = ref<Card[]>([])
const work = reactive<WorkState>({ label: '', started: 0, steps: [] })
const summary = ref<{ title: string; minutes: number; lines: { who: string; text: string; head?: boolean }[]; cards: Card[] } | null>(null)

const studio = computed(() => S.studio || 'talk')
const phase = computed(() => S.phase || 'prep')
// 关麦：只在直播/暂停时把画面压暗（准备阶段整块不出现）。
// 这是「拾音状态」——观众看到的应当是「他那边没声了」，不是一句设备提示。
const micOff = computed(() => (phase.value === 'live' || phase.value === 'pause') && !voice.micOn.value)
const scene = computed(() => S.scene || 'blank')
const listening = computed(() => studio.value === 'listen')

// 头像名：跟着本场「AI 主播」人设走（默认半拍）。舞台页只读，不写回。
const personaName = ref('半拍')
async function loadPersonaName() {
  try {
    const r = await fetch('/__personas', { cache: 'no-store' })
    const d = await r.json()
    const list = Array.isArray(d.personas) ? d.personas : []
    const cur = list.find((x: { id?: string }) => x.id === (d.current || ''))
    personaName.value = (cur && cur.name) || '半拍'
    face?.setName(personaName.value)
  } catch {
    /* 读不到就用默认名，别影响画面 */
  }
}

// 头像出现的版面：她在台上就在。同台/看人/看她/观看是她的面板，
// 卡片/黑场没有面板，只借一块透明的「在场层」放头像。
const AVATAR_SCENES = ['dual', 'solo', 'ai', 'media', 'card', 'blank']
const avatarOn = computed(() => !!S.aiVisible && AVATAR_SCENES.includes(scene.value))

// 头像名签：把语义状态说成一句人话，方便一眼看出「她现在在干嘛」。
const faceLabel = computed(() => {
  const who = personaName.value || '半拍'
  if (listening.value) return who + ' · 聆听'
  const m = voice.waveMode.value
  if (m === 'delegate') return who + ' · 查资料'
  if (m === 'decide') return who + ' · 不接话'
  if (m === 'interrupted') return who + ' · 被打断'
  if (m === 'proactive') return who + ' · 主动'
  return who
})

// prep 状态
const prepMeta = reactive({ sid: '', title: '', subtitle: '', category: '', topics: [] as string[], total: 0, last: 0 })
const prepLines = ref<PrepLine[]>([])
const prepPending = ref(false)
const prepDoing = ref('')
const prepSec = ref(0)
let prepT0 = 0
let prepWorkTimer: ReturnType<typeof setInterval> | null = null
const prepSeen = new Set<string>()
const prepLogEl = ref<HTMLElement | null>(null)
const hwTerms = ref<Hotword[]>([])
const hwInput = ref('')
const hwBusy = ref(false)
const hwErr = ref('')
// 热词条固定两行、横向滑：词会一直攒，不能让它把准备页越顶越高。
const hwScrollEl = ref<HTMLElement | null>(null)
const hwEdge = reactive({ left: false, right: false })
let hwRO: ResizeObserver | null = null

function measureHw() {
  const el = hwScrollEl.value
  if (!el) return
  const max = el.scrollWidth - el.clientWidth
  hwEdge.left = el.scrollLeft > 2
  hwEdge.right = max > 2 && el.scrollLeft < max - 2
}

watch([hwTerms, phase], () => nextTick(measureHw))
let prepStick = true          // 贴着底部：新消息到了才自动滚；用户上翻时不打扰
let prepAutoAt = 0            // 上次程序滚动的时间：别把它当成「用户往上翻」

// 准备阶段：前台就地改标题 / 副标题 / 人设（不重开一场）。
const editOpen = ref(false)
const editTitle = ref('')
const editSub = ref('')
const editPersona = ref('')
const editPersonas = ref<{ id: string; name: string; tag: string }[]>([])
const editErr = ref('')
const editBusy = ref(false)

async function openIdentityEdit() {
  editTitle.value = S.title || prepMeta.title || ''
  editSub.value = prepMeta.subtitle || S.subtitle || ''
  editErr.value = ''
  editOpen.value = true
  try {
    const r = await fetch('/__personas', { cache: 'no-store' })
    const d = await r.json()
    editPersonas.value = Array.isArray(d.personas) ? d.personas : []
    editPersona.value = d.current || ''
  } catch {
    editPersonas.value = []
    editPersona.value = ''
  }
}

async function saveIdentity() {
  if (editBusy.value) return
  const title = editTitle.value.trim()
  const subtitle = editSub.value.trim()
  if (!title || !subtitle) return
  editBusy.value = true
  editErr.value = ''
  try {
    const r = await fetch('/__identity', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title, subtitle, persona: editPersona.value }),
    })
    const d = await r.json().catch(() => ({}))
    if (!r.ok || !d.ok) {
      editErr.value = d.why || '没改成：服务没应'
      return
    }
    S.title = d.title || title
    S.subtitle = d.subtitle || subtitle
    prepMeta.title = S.title
    prepMeta.subtitle = S.subtitle
    editOpen.value = false
  } catch (e) {
    editErr.value = '没改成：' + (e as Error).message
  } finally {
    editBusy.value = false
  }
}

// 摄像头 / 元素
const camEl = ref<HTMLVideoElement | null>(null)
const faceEl = ref<HTMLElement | null>(null)
const aiMeterEl = ref<HTMLElement | null>(null)
const hostMeterEl = ref<HTMLElement | null>(null)
const hostDotEl = ref<HTMLElement | null>(null)
const haloEl = ref<HTMLElement | null>(null)
const aiBodyEl = ref<HTMLElement | null>(null)
const camInputEl = ref<HTMLInputElement | null>(null)
const typingOpen = ref(false)
const prepFileEl = ref<HTMLInputElement | null>(null)
const feedText = ref('')
let face: FaceHandle | null = null
let presence: PresenceHandle | null = null
let hostMeter: AudioDisplayHandle | null = null
let aiMeter: AudioDisplayHandle | null = null
let hostDot: MicDotHandle | null = null
let offChipSse: (() => void) | null = null
let stream: MediaStream | null = null
let faceScale = Number(P.get('face')) || 1

// 两个窗口各画各的：王哥 = 麦克风采集，半拍 = 她自己的下行播放。
// 电平必须分来源，否则她说话时波形画的是王哥的麦克风（或反过来）。
function hostLevels(): number[] | null {
  return voice.client ? voice.client.ambientLevels() : null
}
function aiLevels(): number[] | null {
  const vc = voice.client
  // 队列里预排、还没响的块不算「播放」：只画真的进了喇叭的声音。
  return vc && vc.playing ? vc.downLevels() : null
}
// ambientLevels 在客户端已乘 8 做过显示补偿；downLevels 是原始幅度。
// 用 8 把两边拉到同一视觉尺度，两个窗口的条高才可比。
const HOST_METER_GAIN = 1
const AI_METER_GAIN = 8
const camPhText = ref(camHold ? '你的画面' : '摄像头待开启')
const camPhHint = ref(camHold ? '' : '按 C')
let lastHeard = ''
let workTimer: ReturnType<typeof setInterval> | null = null
let prepTimer: ReturnType<typeof setInterval> | null = null
let micTimer: ReturnType<typeof setTimeout> | null = null
let offSse: (() => void) | null = null
let outroLoaded = false
const workTick = ref(0)

// 记下最新一句识别结果，供 ↑ 调出
watch(voice.hostCaption, (t) => {
  if (voice.hostCaptionOn.value && t) lastHeard = t
})

// ---------------------------------------------------------------- body 属性
const bodyOrient = ref('')
function applyBodyAttrs() {
  document.body.dataset.scene = scene.value
  document.body.dataset.phase = phase.value
  let o: string
  // 画幅锁优先级：URL ?ratio= > state.orient（控制台切画幅）> 跟随窗口比例。
  const locked =
    forcedOrient ||
    (S.orient === 'portrait' || S.orient === 'landscape' ? S.orient : null)
  if (locked) {
    document.body.dataset.fit = locked
    o = locked
  } else {
    delete document.body.dataset.fit
    o = window.innerHeight >= window.innerWidth ? 'portrait' : 'landscape'
  }
  document.body.dataset.orient = o
  bodyOrient.value = o
  document.body.classList.toggle('control', isControl)
  document.body.classList.toggle('transparent', transparent)
  document.body.classList.toggle('cam-hold', camHold)
  document.body.classList.toggle('guides', !!S.guides)
}
watch([scene, phase, () => S.orient], applyBodyAttrs)

// 高频视觉：presence 的 mode 由 voice 事件驱动，同步到 Presence（命令式）。
watch(voice.waveMode, (m) => presence?.setMode(m))

// 竖屏同台：文字区按浏览器高度撑满，内容多了自动滚到最新一句。
async function scrollAiBody() {
  await nextTick()
  const el = aiBodyEl.value
  if (el) el.scrollTop = el.scrollHeight
}
watch(() => voice.aiText.value, scrollAiBody)
watch(() => voice.transcriptLive.value, scrollAiBody)
watch(() => voice.transcript.value, scrollAiBody, { deep: true })

// 准备记录同理：新消息到了跟到底；导演的长回复对齐开头（滚到底只会看见尾巴）；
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
watch(
  () => store.director,
  (d) => {
    if (!d || d.purpose !== 'prep') return
    if (d.state === 'start') {
      prepDoing.value = (d.task || '').trim()
      prepT0 = Date.now()
      prepSec.value = 0
      prepPending.value = true
      if (prepWorkTimer) clearInterval(prepWorkTimer)
      prepWorkTimer = setInterval(() => {
        prepSec.value = Math.max(0, Math.round((Date.now() - prepT0) / 1000))
      }, 500)
      return
    }
    if (['ok', 'empty', 'failed', 'timeout', 'cancelled'].includes(d.state)) {
      prepDoing.value = ''
      prepPending.value = false
      if (prepWorkTimer) {
        clearInterval(prepWorkTimer)
        prepWorkTimer = null
      }
    }
  },
)
watch(() => voice.prepStream.value, () => prepToBottom())
watch(phase, (p) => { if (p === 'prep') prepToBottom(true) })

// 头像的显隐由 .ai-panel 的 avatarOn 统一决定（所有版面共用一套），
// 不再按版面单独 hidden —— 否则「观看」里脸会被白名单藏掉。

// ---------------------------------------------------------------- 摄像头
async function camOn() {
  const ph = S.phase || 'prep'
  if (ph === 'prep' || ph === 'end') return
  if (stream || camDisabled || !navigator.mediaDevices) return
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 1920 }, height: { ideal: 1080 }, facingMode: 'user' },
      audio: false,
    })
    if (camEl.value) camEl.value.srcObject = stream
    camEl.value?.classList.add('ready')
    camPhText.value = ''
  } catch {
    camPhText.value = '摄像头未授权'
    camPhHint.value = '按 C 重试'
  }
}

function camOff() {
  if (!stream) return
  stream.getTracks().forEach((t) => t.stop())
  stream = null
  if (camEl.value) camEl.value.srcObject = null
  camEl.value?.classList.remove('ready')
  camPhText.value = '摄像头已关闭'
  camPhHint.value = '按 C'
}

function toggleCam() {
  if (stream) camOff()
  else camOn()
}

// ---------------------------------------------------------------- 准备 / 对词
function plain(t: string): string {
  return String(t || '')
    .replace(/\*\*/g, '')
    .replace(/__/g, '')
    .replace(/`/g, '')
    .replace(/^\s*#{1,6}\s*/gm, '')
    .replace(/^\s*[-*·]\s+/gm, '')
    .replace(/\n{3,}/g, '\n\n')
}

function prepAdd(who: string, text: string, kind: string, extra?: Record<string, any>) {
  prepLines.value.push({ who, text, kind, name: extra?.name, done: extra?.done, note: extra?.note })
  if (prepLines.value.length > 200) prepLines.value.shift()
  prepSeen.add((who || '') + '|' + (text || '').slice(0, 80))
  updatePending()
}

function updatePending() {
  let p = false
  for (const l of prepLines.value) {
    if (l.who === '王哥') p = true
    if (l.who === '导演') p = false
  }
  prepPending.value = p
}

async function prepPoll() {
  try {
    const r = await fetch('/__prep?since=' + prepMeta.last, { cache: 'no-store' })
    if (!r.ok) return
    const d = await r.json()
    if (!d || !d.sid) return
    if (d.sid !== prepMeta.sid) {
      prepLines.value = []
      prepSeen.clear()
      prepMeta.sid = d.sid
      prepMeta.last = 0
      return prepPoll()
    }
    if (d.title) prepMeta.title = d.title
    if (d.subtitle) prepMeta.subtitle = d.subtitle
    prepMeta.category = d.category || ''
    prepMeta.topics = d.topics || []
    prepMeta.total = d.total || 0
    for (const row of d.rows || []) {
      const key = (row.who || '') + '|' + (row.text || '').slice(0, 80)
      if (prepSeen.has(key)) continue
      prepAdd(row.who, row.text, row.kind, row)
    }
    if (d.last) prepMeta.last = d.last
    // 场次标题同步到台上
    if (d.title && S.title !== d.title) S.title = d.title
    if (d.subtitle && S.subtitle !== d.subtitle) S.subtitle = d.subtitle
    void loadHotwords(true)
  } catch {
    /* ignore */
  }
}

async function prepSend(text: string) {
  text = (text || '').trim()
  if (!text) return
  const isUrl = /^https?:\/\//.test(text)
  prepAdd('王哥', text, isUrl ? 'link' : '')
  if (isUrl) {
    try {
      const r = await fetch('/__link', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: text }),
      })
      const d = await r.json()
      if (!d.ok) prepAdd('系统', '这个链接打不开：' + (d.why || ''), '')
      else prepAdd('系统', '导演看了一遍。' + (d.summary || '').slice(0, 120) + '…', '')
    } catch {
      /* ignore */
    }
    return
  }
  // 交给导演（user_text 走 WS，服务端起导演）
  voice.client.sayText(text)
}

// ---------------------------------------------------------------- 热词
async function loadHotwords(refresh = false) {
  try {
    const r = await fetch('/__hotwords' + (refresh ? '?refresh=1' : ''), { cache: 'no-store' })
    if (!r.ok) return
    const d = await r.json()
    hwTerms.value = Array.isArray(d.terms) ? d.terms : []
  } catch {
    /* 网络抖一下不打断对词 */
  }
}

async function addHotword() {
  const c = hwInput.value.trim()
  if (!c || hwBusy.value) return
  hwBusy.value = true
  hwErr.value = ''
  try {
    const r = await fetch('/__hotwords', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'add', canonical: c }),
    })
    const d = await r.json().catch(() => ({}))
    if (!r.ok || !d.ok) hwErr.value = d.why || '没加上'
    else {
      hwTerms.value = d.terms || []
      hwInput.value = ''
    }
  } catch {
    hwErr.value = '没加上：服务没应'
  } finally {
    hwBusy.value = false
  }
}

async function removeHotword(canonical: string) {
  hwErr.value = ''
  try {
    const r = await fetch('/__hotwords', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'remove', canonical }),
    })
    const d = await r.json().catch(() => ({}))
    if (!r.ok || !d.ok) hwErr.value = d.why || '没删掉'
    else hwTerms.value = d.terms || []
  } catch {
    hwErr.value = '没删掉：服务没应'
  }
}

// 导演回复里会带「## 热词」一节；热词已经单独成表，正文里不再重复。
function stripHotwords(text: string): string {
  return String(text || '')
    .replace(/\n?##\s*热词[\s\S]*?(?=\n##\s|$)/g, '')
    .replace(/^热词\s*(?=##\s)/, '')
    .trim()
}

async function prepUpload(file: File) {
  const reader = new FileReader()
  reader.onload = async () => {
    const b64 = String(reader.result).split(',')[1] || ''
    const kind = /^image\//.test(file.type) ? 'image' : 'file'
    prepAdd('王哥', '（上传中）' + file.name, kind, { name: file.name })
    try {
      const r = await fetch('/__upload', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: file.name, kind, data: b64 }),
      })
      const d = await r.json()
      if (!d.ok) prepAdd('系统', '这个文件没处理成：' + (d.why || ''), '')
      else prepAdd('系统', d.summary || '收下了。', '')
    } catch {
      /* ignore */
    }
  }
  reader.readAsDataURL(file)
}

function triggerPrepFile() {
  prepFileEl.value?.click()
}

function onPrepFileChange(e: Event) {
  const files = (e.target as HTMLInputElement).files
  if (files) Array.from(files).forEach(prepUpload)
  ;(e.target as HTMLInputElement).value = ''
}

// ---------------------------------------------------------------- 主画面 / 素材
function postStage(patch: Record<string, unknown>) {
  fetch('/__stage', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch) }).catch(() => {})
}

function postRundown(patch: Record<string, unknown>) {
  fetch('/__rundown', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch) })
    .then((r) => r.json())
    .then((d) => {
      if (!d || !d.ok) return
      if (Array.isArray(d.rundown)) S.rundown = d.rundown
      if (typeof d.index === 'number') S.rundownIndex = d.index
      if (d.media) S.media = d.media
      if (d.scene) S.scene = d.scene
    })
    .catch(() => {})
}

function setScene(s: string) {
  S.scene = s
  postStage({ scene: s })
}

function applyMedia(kind: string, url: string, show: boolean) {
  if (!url) return
  postRundown({ action: 'add', show: show !== false, media: { kind, url, title: '', sound: false, mute_ai: true } })
}

function uploadMediaFile(file: File, show: boolean) {
  const ok = /^image\//.test(file.type || '') || /^video\//.test(file.type || '') || /\.(png|jpe?g|gif|webp|avif|mp4|webm|mov|m4v)$/i.test(file.name || '')
  if (!ok) return
  const reader = new FileReader()
  reader.onload = async () => {
    const b64 = String(reader.result).split(',')[1] || ''
    try {
      const r = await fetch('/__media', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: file.name || 'media', type: file.type || '', data: b64 }),
      })
      const d = await r.json()
      if (d && d.ok && d.url) applyMedia(d.kind, d.url, show)
    } catch {
      /* ignore */
    }
  }
  reader.readAsDataURL(file)
}

const mediaEmbed = computed(() => (S.media?.kind === 'embed' && S.media?.url ? embedUrl(S.media.url, !!S.media.sound) : ''))

// ---------------------------------------------------------------- 卡片
const currentCard = computed<Card>(() => cards.value[S.cardIndex] || ({} as Card))

function nextCard(d: number) {
  if (!cards.value.length) return
  S.cardIndex = (S.cardIndex + d + cards.value.length) % cards.value.length
  setScene('card')
}

// ---------------------------------------------------------------- 后台工作条
async function pollWork() {
  try {
    const r = await fetch('/__work', { cache: 'no-store' })
    if (!r.ok) return
    const d = await r.json()
    if (!d || !d.label) {
      work.label = ''
      if (workTimer) {
        clearInterval(workTimer)
        workTimer = null
      }
      return
    }
    if (d.label !== work.label) {
      work.label = d.label
      work.started = d.started || Date.now() / 1000
    }
    work.steps = d.steps || []
    if (!workTimer) {
      workTimer = setInterval(() => {
        workTick.value++
      }, 1000)
    }
  } catch {
    /* ignore */
  }
}

function fmtWork() {
  void workTick.value
  if (!work.label) return ''
  const sec = Math.max(0, Math.round(Date.now() / 1000 - work.started))
  return work.label + ' · ' + String(Math.floor(sec / 60)).padStart(2, '0') + ':' + String(sec % 60).padStart(2, '0')
}

// ---------------------------------------------------------------- 结束页
async function loadOutro() {
  try {
    const r = await fetch('/__summary', { cache: 'no-store' })
    if (!r.ok) return
    summary.value = await r.json()
  } catch {
    /* ignore */
  }
}

// ---------------------------------------------------------------- 打字代替说话
// 不再固定在页面上：点「半拍」的 face 才弹出，发送/再点 face/点空白处收起。
function openTyping() {
  typingOpen.value = true
  nextTick(() => camInputEl.value?.focus())
}

function closeTyping() {
  typingOpen.value = false
}

function onFaceClick() {
  if (typingOpen.value) closeTyping()
  else openTyping()
}

function onStageClick(e: MouseEvent) {
  if (!typingOpen.value) return
  const t = e.target as HTMLElement
  if (t.closest('.typing-bar') || t.closest('.face')) return
  closeTyping()
}

function submitCamInput() {
  const t = (camInputEl.value?.value || '').trim()
  if (!t) return
  voice.client.sayText(t)
  voice.hostCaption.value = t
  voice.hostCaptionOn.value = true
  voice.hostCaptionPending.value = false
  if (camInputEl.value) camInputEl.value.value = ''
  closeTyping()
}

// ---------------------------------------------------------------- 快捷键
// ---------------- 开播的唯一入口（准备页这一颗）
// 控制台那边的「开始直播」已经撤掉：开播只在准备页发生，一次点完。
const going = ref(false)
const goErr = ref('')

async function goLive() {
  if (going.value || (S.phase || 'prep') !== 'prep') return
  going.value = true
  goErr.value = ''
  try {
    const r = await fetch('/__phase', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ phase: 'live' }),
    })
    const j = await r.json().catch(() => ({}))
    if (!j.ok) goErr.value = j.why || '没开成'
  } catch (e) {
    goErr.value = String(e)
  } finally {
    going.value = false
  }
}

function onKeydown(e: KeyboardEvent) {
  // 改标题的浮层开着：别让 ⌘↵ 顺手开播；Esc 关掉浮层。
  if (editOpen.value) {
    if (e.key === 'Escape') {
      e.preventDefault()
      editOpen.value = false
    }
    return
  }
  // 准备阶段：⌘↵ 开播，在输入框里也生效
  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter' && (S.phase || 'prep') === 'prep') {
    e.preventDefault()
    void goLive()
    return
  }
  if (isControl) return
  const tag = (e.target as HTMLElement).tagName || ''
  if (tag === 'INPUT' || tag === 'TEXTAREA') return
  const k = e.key
  const scenes: Record<string, string> = { '2': 'solo', '3': 'dual', '4': 'ai', '5': 'card', '6': 'blank', '7': 'media' }
  if (scenes[k]) {
    if (k === '5' && S.scene === 'card') nextCard(1)
    else setScene(scenes[k])
    e.preventDefault()
    return
  }
  if (k === ']') {
    postRundown({ action: 'next' })
    e.preventDefault()
    return
  }
  if (k === '[') {
    postRundown({ action: 'prev' })
    e.preventDefault()
    return
  }
  if (k === '0') {
    postRundown({ action: 'close' })
    e.preventDefault()
    return
  }
  if (k === ' ') {
    const v = document.querySelector<HTMLVideoElement>('.media-main video')
    if (v) {
      if (v.paused) v.play().catch(() => {})
      else v.pause()
    }
    e.preventDefault()
    return
  }
  if (k === 'h') {
    setScene('solo')
    e.preventDefault()
    return
  }
  if (k === 'j') {
    setScene('ai')
    e.preventDefault()
    return
  }
  if (k === 'k') {
    setScene('dual')
    e.preventDefault()
    return
  }
  if (k === '=' || k === '-') {
    faceScale = Math.max(0.7, Math.min(1.3, faceScale + (k === '=' ? 0.06 : -0.06)))
    face?.setScale(faceScale)
    e.preventDefault()
    return
  }
  switch (k) {
    case 'c':
    case 'C':
      toggleCam()
      break
    case 'm':
    case 'M':
      S.mirror = !S.mirror
      postStage({ mirror: S.mirror })
      break
    case 'a':
    case 'A':
      S.aiVisible = !S.aiVisible
      postStage({ aiVisible: S.aiVisible })
      break
    case 'g':
    case 'G':
      S.guides = !S.guides
      applyBodyAttrs()
      break
    case 'f':
    case 'F':
      if (document.fullscreenElement) document.exitFullscreen()
      else document.documentElement.requestFullscreen().catch(() => {})
      break
    case 'x':
    case 'X':
    case 'Escape':
      setScene('blank')
      break
    case 'ArrowRight':
      nextCard(1)
      break
    case 'ArrowLeft':
      nextCard(-1)
      break
  }
}

// ---------------------------------------------------------------- 拖放 / 粘贴
// 不拦 dragover 浏览器就不认这个 drop，会直接打开文件/链接
function onDragOver(e: DragEvent) {
  const dt = e.dataTransfer
  if (!dt) return
  const types = Array.from(dt.types || [])
  if (!types.includes('Files') && !types.includes('text/uri-list') && !types.includes('text/plain')) return
  e.preventDefault()
  dt.dropEffect = 'copy'
}

function onDrop(e: DragEvent) {
  const dt = e.dataTransfer
  if (!dt) return
  const types = Array.from(dt.types || [])
  const hasPayload = types.includes('Files') || types.includes('text/uri-list') || types.includes('text/plain')
  if (!hasPayload) return
  e.preventDefault()
  document.body.classList.remove('dragging')
  const files = Array.from(dt.files || [])
  const live = (S.phase || 'prep') === 'live'
  const f = files.find(
    (x) => /^image\/|^video\//.test(x.type || '') || /\.(png|jpe?g|gif|webp|avif|mp4|webm|mov|m4v)$/i.test(x.name || ''),
  )
  if (f) {
    if (live) uploadMediaFile(f, true)
    else prepUpload(f)
    return
  }
  const url = (dt.getData('text/uri-list') || dt.getData('text/plain') || '').trim().split('\n')[0]
  if (url && /^https?:\/\//i.test(url)) {
    applyMedia(mediaKindOf(url), url, live)
    return
  }
  files.forEach(prepUpload)
}

function onPaste(e: ClipboardEvent) {
  if (isControl || (S.phase || 'prep') !== 'live') return
  const tag = ((e.target as HTMLElement).tagName || '').toLowerCase()
  if (tag === 'input' || tag === 'textarea') return
  const cd = e.clipboardData
  if (!cd) return
  const img = Array.from(cd.items || []).find((it) => (it.type || '').startsWith('image/'))
  if (img) {
    e.preventDefault()
    const file = img.getAsFile()
    if (file) uploadMediaFile(file, true)
    return
  }
  const text = (cd.getData('text/plain') || '').trim()
  if (text && /^https?:\/\//i.test(text)) {
    e.preventDefault()
    applyMedia(mediaKindOf(text), text, true)
  }
}

// ---------------------------------------------------------------- 控制台操作
function ctlToggle(t: string) {
  if (t === 'cam') {
    S.camVisible = !S.camVisible
    postStage({ camVisible: S.camVisible })
  }
  if (t === 'mirror') {
    S.mirror = !S.mirror
    postStage({ mirror: S.mirror })
  }
  if (t === 'guides') {
    S.guides = !S.guides
    applyBodyAttrs()
  }
}

function ctlPush(status: string) {
  const t = feedText.value.trim()
  if (!t) return
  S.ai = { text: t, status, since: Date.now() }
  feedText.value = ''
  postStage({ ai: S.ai })
  if (status === 'typing' && t) voice.client.speak(t)
}

// ---------------------------------------------------------------- 启动
onMounted(async () => {
  applyBodyAttrs()
  offSse = store.startSync()
  await store.refresh()
  // 热词条两边的渐隐：条宽一变化（转屏、加词）就重新量一次还有没有可滑的。
  if (hwScrollEl.value) {
    hwRO = new ResizeObserver(() => measureHw())
    hwRO.observe(hwScrollEl.value)
  }
  void nextTick(measureHw)

  face = mountFace(faceEl.value, { name: personaName.value })
  face?.setScale(faceScale)
  presence = createPresence(haloEl.value, face, () => voice.client)
  void loadPersonaName()
  hostMeter = mountAudioDisplay(hostMeterEl.value, {
    name: 'host',
    label: '王哥的麦克风电平',
    levels: hostLevels,
    gain: HOST_METER_GAIN,
  })
  aiMeter = mountAudioDisplay(aiMeterEl.value, {
    name: 'ai',
    label: '半拍的播放电平',
    levels: aiLevels,
    gain: AI_METER_GAIN,
  })
  // 名签旁那颗拾音活度点：只读麦克风，关麦就熄。
  hostDot = mountMicDot(hostDotEl.value, {
    levels: hostLevels,
    on: () => voice.micOn.value,
    low: () => voice.micLow.value,
  })
  // 控制台窗口没有 WS（它不开麦），系统文案改从 SSE 来；直播前台一条都不收。
  if (isControl) {
    offChipSse = connectSse({ directive: (d) => voice.applyDirective(d) })
  }

  // 导演台点名的音源是唯一依据：刷新后先把它交给语音客户端再开麦，
  // 否则 openMic 会退回「USB 优先」的自动挑法，自己换一台。
  voice.client.setDevice(String((store.state && store.state.micDevice) || ''))
  await voice.start()

  // 初始拉取
  prepPoll()
  pollWork()
  try {
    const r = await fetch('/__cards', { cache: 'no-store' })
    const d = await r.json()
    if (d && Array.isArray(d.cards)) cards.value = d.cards
  } catch {
    /* ignore */
  }

  window.addEventListener('keydown', onKeydown)
  window.addEventListener('drop', onDrop)
  window.addEventListener('dragover', onDragOver)
  window.addEventListener('resize', applyBodyAttrs)
  document.addEventListener('paste', onPaste)
  prepTimer = setInterval(() => {
    if ((S.phase || 'prep') === 'prep') prepPoll()
  }, 1500)

  if (!isControl && S.camVisible && !camHold) camOn()
  // 准备阶段只申请权限、不开采集；到 live 由下面的 phase watcher 正式开麦。
  if (!isControl) micTimer = setTimeout(() => void voice.client.setMic((S.phase || 'prep') === 'live'), 500)
})

onUnmounted(() => {
  offSse?.()
  hwRO?.disconnect()
  voice.client.stop()
  presence?.destroy()
  hostMeter?.destroy()
  aiMeter?.destroy()
  hostDot?.destroy()
  offChipSse?.()
  face?.destroy()
  if (micTimer) clearTimeout(micTimer)
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('drop', onDrop)
  window.removeEventListener('dragover', onDragOver)
  window.removeEventListener('resize', applyBodyAttrs)
  document.removeEventListener('paste', onPaste)
  if (prepTimer) clearInterval(prepTimer)
  if (prepWorkTimer) clearInterval(prepWorkTimer)
  if (workTimer) clearInterval(workTimer)
  if (stream) {
    stream.getTracks().forEach((t) => t.stop())
    stream = null
  }
})

// phase=end 时加载结束页
watch(phase, (p) => {
  if (p === 'end' && !outroLoaded) {
    outroLoaded = true
    loadOutro()
  }
  if (p !== 'end') outroLoaded = false
  // 阶段切换时摄像头 + 麦克风开关
  if (!isControl) {
    // 开播才开麦；准备/收场关掉，暂停保持原样（服务端在 pause 本来就不收帧）。
    if (p === 'live') void voice.client.setMic(true)
    else if (p === 'prep' || p === 'end') void voice.client.setMic(false)
    if (p === 'prep' || p === 'end') camOff()
    else if (S.camVisible && !camDisabled && !camHold) camOn()
  }
})

const titleParts = computed(() => {
  const t = S.title || ''
  const i = t.indexOf('+')
  if (i >= 0) return { warm: t.slice(0, i), cool: t.slice(i + 1), hasPlus: true, plain: '' }
  return { warm: '', cool: '', hasPlus: false, plain: t }
})

const orientText = computed(() => bodyOrient.value)
</script>

<template>
  <div class="syschip" :hidden="!voice.sysChip.value" :data-state="voice.sysChip.value?.state">
    {{ voice.sysChip.value?.label }}
  </div>

  <div class="drop-veil" hidden>
    <div class="drop-mark">丢进来</div>
    <div class="drop-sub">图片、视频、链接都行</div>
  </div>

  <div class="busy-veil" :hidden="!voice.busy.value"
       :class="{ 'is-open': voice.busyMode.value === 'open' }">
    <div v-if="voice.busyMode.value === 'open'" class="opening">
      <p class="op-kicker">即将开始</p>
      <h1 class="op-title">{{ S.title || '这一场' }}</h1>
      <p class="op-sub" v-if="S.subtitle">{{ S.subtitle }}</p>
      <ol class="op-steps">
        <li v-for="(st, i) in voice.busySteps.value" :key="st"
            :class="{ 'is-done': i < voice.busyStep.value, 'is-now': i === voice.busyStep.value }">
          <span class="op-dot"></span>
          <span class="op-label">{{ st }}</span>
          <span class="op-tick">{{ i < voice.busyStep.value ? '✓' : (i === voice.busyStep.value ? busySec + 's' : '') }}</span>
        </li>
      </ol>
      <p class="op-note">{{ voice.busyNote.value }}</p>
      <div class="op-bar"><i :style="{ width: busyPct + '%' }"></i></div>
    </div>
    <div v-else-if="voice.busySteps.value.length" class="rx">
      <div class="rx-head">
        <span class="rx-kicker">收播</span>
        <span class="rx-clock">{{ busySec }}s</span>
      </div>
      <h2 class="rx-title">{{ voice.busyText.value }}</h2>
      <ol class="rx-steps">
        <li v-for="(s, i) in voice.busySteps.value" :key="s"
            :class="{ 'is-done': i < voice.busyStep.value, 'is-now': i === voice.busyStep.value }">
          <span class="rx-dot"></span>
          <span class="rx-label">{{ s }}</span>
          <span class="rx-tick">{{ i < voice.busyStep.value ? '✓' : (i === voice.busyStep.value ? busySec + 's' : '') }}</span>
        </li>
      </ol>
      <p class="rx-note">{{ voice.busyNote.value }}</p>
      <div class="rx-bar"><i :style="{ width: busyPct + '%' }"></i></div>
    </div>
    <template v-else>
      <div class="busy-spin"></div>
      <div class="busy-text">{{ voice.busyText.value }}</div>
    </template>
  </div>

  <div class="pause-veil" :hidden="phase !== 'pause'">
    <div class="pause-mark">暂停</div>
    <div class="pause-sub">马上回来</div>
  </div>

  <!-- ============ 准备阶段 ============ -->
  <section class="prep" :hidden="phase !== 'prep'">
    <div class="prep-main">
      <header class="prep-head">
        <h1 class="ph-title">
          <template v-if="titleParts.hasPlus">
            <span class="warm">{{ titleParts.warm }}</span><span class="plus">+</span><span class="cool">{{ titleParts.cool }}</span>
          </template>
          <template v-else>{{ titleParts.plain }}</template>
        </h1>
        <p class="ph-sub">{{ prepMeta.subtitle || S.subtitle }}</p>
        <div class="ph-hosts">
          <span class="host h1"><em>主播</em><b>王哥</b></span>
          <span class="host sep">·</span>
          <span class="host h2"><em>搭档</em><b>半拍</b></span>
        </div>
        <div class="ph-tax" :hidden="!prepMeta.category && !prepMeta.topics.length">
          <span v-if="prepMeta.category" class="cat">{{ prepMeta.category }}</span>
          <span v-for="(t, i) in prepMeta.topics" :key="i" class="tag">{{ t }}</span>
        </div>
        <button type="button" class="ph-edit" @click="openIdentityEdit" title="改标题 / 副标题 / 人设">
          ✎ 改标题 · 人设
        </button>
      </header>
      <div class="work-bar" :hidden="!work.label">
        <div class="work-main">{{ fmtWork() }}</div>
        <div class="work-steps">
          <div v-for="(s, i) in work.steps" :key="i" class="work-step">· {{ s }}</div>
        </div>
      </div>
      <div class="prep-log" ref="prepLogEl" @scroll.passive="onPrepScroll">
        <div
          v-for="(l, i) in prepLines"
          :key="i"
          class="prep-msg"
          :class="{ me: l.who !== '导演' && l.who !== '半拍' && l.who !== '后台', work: l.who === '后台', dir: l.who === '导演', done: l.done, [l.kind]: !!l.kind }"
        >
          <span class="who">{{ l.who === '后台' ? '' : l.who === '导演' ? '导演' : l.who === '半拍' ? '系统' : '王哥' }}</span>
          <span class="say">{{ plain(l.who === '导演' ? stripHotwords(l.text) : l.text) }}</span>
        </div>
        <div v-if="voice.prepStreamOn.value" class="prep-msg dir">
          <span class="who">导演</span><span class="say">{{ voice.prepStream.value }}</span>
        </div>
        <div v-if="prepPending" class="prep-msg pending">
          <span class="who"></span>
          <span class="say">⟳ {{ prepDoing ? '正在看：' + prepDoing : '导演正在看…' }}<em v-if="prepSec"> · {{ prepSec }}s</em></span>
        </div>
      </div>
      <div class="prep-hw">
        <div class="hw-head">
          <span class="hw-title">热词<em class="hw-count">{{ hwTerms.length }}</em></span>
          <form class="hw-add" autocomplete="off" @submit.prevent="addHotword">
            <input v-model="hwInput" maxlength="32" placeholder="加热词" aria-label="手动加热词" enterkeyhint="done" />
            <button type="submit" :disabled="!hwInput.trim() || hwBusy" aria-label="添加">+</button>
          </form>
        </div>
        <div class="hw-wrap" :class="{ 'fade-l': hwEdge.left, 'fade-r': hwEdge.right }">
          <div class="hw-chips" ref="hwScrollEl" tabindex="0" role="group" aria-label="热词，左右滑动看全部" @scroll.passive="measureHw">
            <span v-for="t in hwTerms" :key="t.canonical" class="hw-chip" :title="(t.variants || []).join(' / ')">
              <span class="hw-name">{{ t.canonical }}</span>
              <button type="button" title="删除" aria-label="删除热词" @click="removeHotword(t.canonical)">×</button>
            </span>
            <span v-if="!hwTerms.length" class="hw-empty">准备里出现专名会自动进来</span>
          </div>
        </div>
        <div v-if="hwErr" class="hw-err">{{ hwErr }}</div>
      </div>
    </div>
    <div class="prep-go">
      <span class="go-err" v-if="goErr">{{ goErr }}</span>
      <button class="go-live" :disabled="going" @click="goLive">
        {{ going ? '开播中…' : '开始直播' }}<kbd>⌘↵</kbd>
      </button>
    </div>
    <form class="prep-form" autocomplete="off" @submit.prevent="prepSend(($event.target as HTMLFormElement).prepText.value); ($event.target as HTMLFormElement).prepText.value = ''">
      <input ref="prepFileEl" type="file" multiple hidden @change="onPrepFileChange" />
      <button type="button" class="prep-btn" title="加文件、图片" @click="triggerPrepFile">＋</button>
      <input name="prepText" class="prep-text" placeholder="交办给导演 · 拖文件 · 贴链接" enterkeyhint="send" />
      <button type="submit" class="prep-send" aria-label="发送" title="发送">→</button>
    </form>

    <!-- 准备阶段就地改标题 / 副标题 / 人设：只写本场 meta，不重开一场 -->
    <div v-if="editOpen" class="pe-veil" @click.self="editOpen = false">
      <div class="pe" role="dialog" aria-modal="true" aria-label="改这一场">
        <div class="pe-head">
          <span>改这一场</span>
          <button type="button" class="pe-x" aria-label="关闭" @click="editOpen = false">✕</button>
        </div>
        <label class="pe-field">
          <span>标题</span>
          <input v-model="editTitle" maxlength="200" placeholder="这一场叫什么" enterkeyhint="next" @keydown.enter.prevent="saveIdentity" />
        </label>
        <label class="pe-field">
          <span>副标题</span>
          <input v-model="editSub" maxlength="200" placeholder="一句话说明这期聊什么" enterkeyhint="done" @keydown.enter.prevent="saveIdentity" />
        </label>
        <label class="pe-field">
          <span>AI 主播</span>
          <select v-model="editPersona">
            <option value="">默认「半拍」</option>
            <option v-for="p in editPersonas" :key="p.id" :value="p.id">{{ p.name }} · {{ p.tag }}</option>
          </select>
        </label>
        <div class="pe-hint">改完准备页立刻更新；人设从这场开播起生效。直播中不能再改，要换就收播后重开。</div>
        <div class="pe-err" v-if="editErr">{{ editErr }}</div>
        <div class="pe-actions">
          <button type="button" class="pe-cancel" @click="editOpen = false">取消</button>
          <button type="button" class="pe-save" :disabled="editBusy || !editTitle.trim() || !editSub.trim()" @click="saveIdentity">
            {{ editBusy ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>
    </div>
  </section>

  <!-- ============ 结束 ============ -->
  <section class="outro" :hidden="phase !== 'end'">
    <div class="outro-top">
      <div class="outro-kicker">本场结束</div>
      <h2 class="outro-title">{{ summary?.title || '这一场' }}</h2>
      <div class="outro-meta">{{ summary?.minutes || 0 }} 分钟 · {{ summary?.lines?.length || 0 }} 来句</div>
    </div>
    <div class="outro-roll">
      <div class="outro-lines">
        <!-- 复制一份列表：.outro-lines 上移 -50% 做无缝滚动 -->
        <template v-for="(l, i) in (summary?.lines || []).concat(summary?.lines || [])" :key="i">
          <div v-if="l.head" class="outro-line head"><span class="say">{{ l.text }}</span></div>
          <div v-else class="outro-line"><span class="who">{{ l.who }}</span><span class="say">{{ l.text }}</span></div>
        </template>
      </div>
    </div>
    <div class="outro-cards">
      <div v-for="(c, i) in (summary?.cards || []).slice(0, 4)" :key="i" class="outro-card">
        <div class="k">{{ c.kicker }}</div>
        <div class="t">{{ c.title }}</div>
        <div class="b">{{ c.body }}</div>
      </div>
    </div>
  </section>

  <!-- ============ 舞台 ============ -->
  <div class="stage" @click="onStageClick">
    <header class="topbar">
      <h1>{{ S.title }}</h1>
      <p>{{ S.subtitle }}</p>
    </header>

    <section class="media-main" :hidden="scene !== 'media'">
      <template v-if="scene === 'media'">
        <div v-if="S.media?.title" class="media-title">{{ S.media.title }}</div>
        <div v-if="(S.rundown || []).length > 1" class="media-count">{{ Math.max(0, S.rundownIndex) + 1 }} / {{ S.rundown.length }}</div>
        <div v-if="S.media?.kind === 'none' || !S.media?.url" class="media-ph"><span>主画面待命</span><em>拖图片/视频进来 · 粘贴链接</em></div>
        <img v-else-if="S.media?.kind === 'image'" :src="S.media.url" :alt="S.media.title || ''" @error="S.media = { kind: 'none', url: '', title: '', sound: false, mute_ai: true }" />
        <video
          v-else-if="S.media?.kind === 'video'"
          :src="S.media.url"
          autoplay
          loop
          :muted="!S.media.sound"
          playsinline
        ></video>
        <iframe
          v-else-if="mediaEmbed"
          :src="mediaEmbed"
          :title="S.media.title || '主画面'"
          allow="autoplay; encrypted-media; picture-in-picture; fullscreen"
          allowfullscreen
          referrerpolicy="strict-origin-when-cross-origin"
        ></iframe>
      </template>
    </section>

    <div class="cam-slot" :class="{ mirror: S.mirror }" :data-mic="micOff ? 'off' : 'on'" :hidden="!(S.camVisible && (phase === 'prep' || ['solo', 'dual', 'media', 'ai'].includes(scene)))">
      <div class="cam-name">
        <span class="nameplate">王哥</span>
        <i v-if="!isControl" ref="hostDotEl" class="livedot" role="img"
           :aria-label="voice.micOn.value ? '拾音中' : '麦克风已关'"></i>
      </div>
      <video ref="camEl" autoplay muted playsinline></video>
      <div ref="hostMeterEl" class="cam-meter"></div>
      <div class="cam-ph" :hidden="!camPhText">
        <span>{{ camPhText }}</span><em :hidden="!camPhHint">{{ camPhHint }}</em>
      </div>
      <div class="cam-prep">
        <div class="cp-title"></div>
        <div class="cp-sub"></div>
        <div class="cp-en">Preparing…</div>
      </div>
      <div class="cam-caption" :class="{ on: voice.hostCaptionOn.value, pending: voice.hostCaptionPending.value }">{{ voice.hostCaption.value }}</div>
    </div>

    <section class="ai-panel" :class="{ thinking: voice.thinking.value }" :hidden="!avatarOn">
      <div class="avatar">
        <span ref="haloEl" class="halo"></span>
        <div ref="faceEl" class="face" title="点我打字" @click="onFaceClick"></div>
        <span class="nameplate">{{ faceLabel }}</span>
      </div>
      <div ref="aiMeterEl" class="ai-meter"></div>
      <div ref="aiBodyEl" class="ai-body" :class="{ transcript: listening, empty: !listening && !voice.aiText.value, 'idle-ph': !listening && !voice.aiText.value && !voice.thinking.value }">
        <template v-if="!listening">{{ voice.aiText.value }}</template>
        <template v-else>
          <div v-for="(line, i) in voice.transcript.value" :key="i" class="tline" :data-known="line.known ? '1' : '0'">
            <span class="tsrc">{{ line.label || '现场' }}</span>
            <span class="ttext">{{ line.text }}</span>
            <span v-if="line.tr" class="ttr">
              <span class="tdir">{{ line.dir === 'zh2en' ? '英' : '中' }}</span>
              {{ line.tr }}
            </span>
          </div>
          <div v-if="voice.transcriptLive.value" class="tline live">
            <span class="tsrc">{{ voice.transcriptLiveLabel.value || '现场' }}</span>
            <span class="ttext">{{ voice.transcriptLive.value }}</span>
            <span class="live-caret"></span>
          </div>
        </template>
      </div>
    </section>

    <section class="card-scene" :hidden="scene !== 'card'">
      <div class="card-kicker">{{ currentCard.kicker }}</div>
      <h2 class="card-title">{{ currentCard.title }}</h2>
      <p class="card-body" :hidden="!currentCard.body">{{ currentCard.body }}</p>
      <div class="card-media">
        <img v-if="currentCard.media === 'image' && currentCard.src" :src="currentCard.src" />
        <video v-else-if="currentCard.media === 'video' && currentCard.src" :src="currentCard.src" autoplay loop muted playsinline></video>
      </div>
      <div class="card-count">{{ cards.length ? `${S.cardIndex + 1} / ${cards.length}` : '' }}</div>
    </section>

    <div class="guides-layer">
      <div class="g-top"></div>
      <div class="g-bottom"></div>
    </div>

    <form v-show="typingOpen" class="typing-bar" autocomplete="off" @submit.prevent="submitCamInput">
      <input ref="camInputEl" type="text" placeholder="打字也行 · ↑ 改上一句" enterkeyhint="send" @keydown.up="(e) => { if (!(e.target as HTMLInputElement).value && lastHeard) { (e.target as HTMLInputElement).value = lastHeard } }" />
    </form>
  </div>

  <!-- ============ 控制台：只在 ?control=1 时出现 ============ -->
  <aside v-if="isControl" class="ctl">
    <header>
      <h1>控制台</h1>
      <span class="ctl-hint">这个窗口不要投出去</span>
    </header>
    <div class="grp">
      <h2>场景</h2>
      <div class="row">
        <button :class="{ active: scene === 'solo' }" @click="setScene('solo')">2 看人</button>
        <button :class="{ active: scene === 'dual' }" @click="setScene('dual')">3 同台</button>
        <button :class="{ active: scene === 'ai' }" @click="setScene('ai')">4 看她</button>
        <button :class="{ active: scene === 'card' }" @click="setScene('card')">5 卡片</button>
        <button :class="{ active: scene === 'blank' }" @click="setScene('blank')">6 黑场</button>
        <button :class="{ active: scene === 'media' }" @click="setScene('media')">7 观看</button>
      </div>
    </div>
    <div class="grp">
      <h2>开关</h2>
      <div class="row">
        <button :class="{ on: S.camVisible }" @click="ctlToggle('cam')">摄像头 C</button>
        <button :class="{ on: S.mirror }" @click="ctlToggle('mirror')">镜像 M</button>
        <button :class="{ on: S.guides }" @click="ctlToggle('guides')">安全区 G</button>
      </div>
    </div>
    <div class="grp">
      <h2>喂稿</h2>
      <textarea v-model="feedText" rows="5" placeholder="把要显示的文本粘进来，Enter 推送（Shift+Enter 换行）" @keydown.enter.exact.prevent="ctlPush('typing')"></textarea>
      <div class="row">
        <button class="primary" @click="ctlPush('typing')">推送 · 打字机</button>
        <button @click="ctlPush('done')">立即出现</button>
        <button @click="S.ai = { text: '', status: 'thinking', since: Date.now() }; postStage({ ai: S.ai })">思考中</button>
        <button @click="S.ai = { text: '', status: 'idle', since: 0 }; postStage({ ai: S.ai })">清空</button>
      </div>
    </div>
    <div class="grp">
      <h2>卡片</h2>
      <div class="cards">
        <button v-for="(c, i) in cards" :key="i" @click="S.cardIndex = i; setScene('card')">{{ i + 1 }}  {{ c.title || c.kicker || '卡片' }}</button>
      </div>
    </div>
    <div class="grp">
      <h2>状态</h2>
      <div class="stat">{{ `scene   ${scene}\nmedia   ${S.media?.kind || 'none'}${S.media?.url ? '  ' + S.media.url : ''}\norient  ${orientText}\ncam     ${S.camVisible ? 'on' : 'off'}   stream=${stream ? 'live' : 'none'}\nai      ${S.ai?.status}\ncard    ${S.cardIndex + 1}/${cards.length}` }}</div>
    </div>
  </aside>
</template>
