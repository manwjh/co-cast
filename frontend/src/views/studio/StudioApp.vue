<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  LIGHT_PRESETS,
  mountStudioScene,
  type ShotView,
  type ScreenLayout,
  type StudioLight,
  type StudioSceneHandle,
  type StudioShot,
} from '@/lib/studio-scene'
import { createStudioDirector } from '@/lib/studio-director'
import { createMotionGate } from '@/lib/studio-motion'
import AvatarDemoPanel from '@/views/studio/AvatarDemoPanel.vue'
import { createStudioPerformance, type PerformanceEvent } from '@/lib/studio-performance'
import { DEMO_SEQUENCE } from '@/lib/studio-capabilities'
import type { Card, MotionEvent } from '@/api/types'
import type { AvatarPhase, OutfitVariant, BodyShape, SkinTone } from '@/lib/studio-avatar'
import { useStageStore } from '@/stores/stage'
import { useVoice } from '@/composables/useVoice'
import { connectSse } from '@/api/sse'
import { embedUrl } from '@/lib/media'

const shots: { id: StudioShot; number: string; name: string; english: string }[] = [
  { id: 'wide', number: '01', name: '空间全局', english: 'THE SPACE' },
  { id: 'human', number: '02', name: '人类特写', english: 'HUMAN SIGNAL' },
  { id: 'ai', number: '03', name: 'AI 主播特写', english: 'AI PRESENTER' },
  { id: 'content', number: '04', name: 'Slide 特写', english: 'THE CONTENT' },
  { id: 'dialogue', number: '05', name: '双人对话', english: 'THE DIALOGUE' },
  { id: 'telemetry', number: '06', name: '语音技术屏', english: 'VOICE TELEMETRY' },
  { id: 'exhibit', number: '07', name: '内容展板特写', english: 'THE EXHIBIT' },
]
const lightModes: { id: StudioLight; name: string; color: string }[] =
  (Object.keys(LIGHT_PRESETS) as StudioLight[]).map((id) => ({
    id,
    name: LIGHT_PRESETS[id].label,
    color: LIGHT_PRESETS[id].key,
  }))
const screenLayouts: { id: ScreenLayout; name: string; hint: string }[] = [
  { id: 'triple', name: '三区并列', hint: '主画面居中 · 人物左 · 技术右' },
  { id: 'main', name: '主画面全屏', hint: '媒体/幻灯铺满整面大屏' },
  { id: 'dual', name: '主画面 + 人物', hint: '内容为主，人物侧边同框' },
  { id: 'human', name: '人物为主', hint: '真人信号占主导' },
]
// 机位 → 大屏布局联动：切到聚焦大屏某分区的机位时，自动切到对应布局。
// ai（主播特写）与 exhibit（展板特写）不聚焦大屏，故不在此表，保持当前布局不变。
const SHOT_LAYOUT: Partial<Record<StudioShot, ScreenLayout>> = {
  wide: 'triple',
  human: 'human',
  content: 'main',
  dialogue: 'dual',
  telemetry: 'triple',
}
const outfits: { id: OutfitVariant; name: string; hint: string }[] = [
  { id: 'studio', name: '演播室蓝灰', hint: '低饱和主播套装' },
  { id: 'classic', name: '经典', hint: '原版造型' },
  { id: 'jk', name: 'JK 学院', hint: '白衬衫 + 格纹裙' },
  { id: 'scholar', name: '学院风', hint: '藏青 + 紫格' },
  { id: 'casual', name: '休闲', hint: '浅蓝 + 牛仔' },
  { id: 'formal', name: '正装', hint: '深灰西装' },
  { id: 'sport', name: '运动', hint: '亮色条纹' },
]
const bodyShapes: { id: BodyShape; name: string; hint: string }[] = [
  { id: 'standard', name: '标准', hint: '原本身材' },
  { id: 'tall', name: '高挑', hint: '整体更高' },
  { id: 'petite', name: '娇小', hint: '整体更小' },
  { id: 'athletic', name: '健硕', hint: '肩宽体壮' },
]
const skinTones: { id: SkinTone; name: string; hint: string }[] = [
  { id: 'fair', name: '白皙', hint: '偏白' },
  { id: 'natural', name: '自然', hint: '原肤色' },
  { id: 'tan', name: '小麦', hint: '偏暖' },
  { id: 'deep', name: '深色', hint: '偏深' },
]

interface LiveLine { id: number; speaker: string; text: string }

interface CustomShot {
  id: string
  name: string
  view: ShotView
}

const CUSTOM_SHOTS_KEY = 'studio.customShots'

function loadCustomShots(): CustomShot[] {
  try {
    const raw = localStorage.getItem(CUSTOM_SHOTS_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw) as unknown
    if (!Array.isArray(parsed)) return []
    return parsed.filter((s): s is CustomShot =>
      !!s && typeof (s as CustomShot).id === 'string' && typeof (s as CustomShot).name === 'string' &&
      Array.isArray((s as CustomShot).view?.position) && Array.isArray((s as CustomShot).view?.target) &&
      typeof (s as CustomShot).view?.fov === 'number')
  } catch {
    return []
  }
}

const store = useStageStore()
const voice = useVoice(false)
if (new URLSearchParams(location.search).has('debug')) {
  ;(window as unknown as Record<string, unknown>).__voice = voice.client
}
const sceneEl = ref<HTMLElement | null>(null)
const hostVideoEl = ref<HTMLVideoElement | null>(null)
const activeShot = ref<StudioShot>('wide')
const customShots = ref<CustomShot[]>(loadCustomShots())
const activeCustomShotId = ref<string | null>(null)
interface ShotNameDialog { mode: 'create' | 'rename'; id?: string; name: string }
const shotNameDialog = ref<ShotNameDialog | null>(null)
const shotNameInput = ref('')
const shotNameInputEl = ref<HTMLInputElement | null>(null)
const lightMode = ref<StudioLight>('neutral')
const screenLayout = ref<ScreenLayout>('triple')
const layoutAuto = ref(true)
const outfitMode = ref<OutfitVariant>('studio')
const bodyShape = ref<BodyShape>('standard')
const skinTone = ref<SkinTone>('natural')
const transition = ref<'smooth' | 'cut'>('smooth')
const autoDirector = ref(true)
const settingsOpen = ref(false)
const demoActive = ref(false)
const performanceDemoActive = ref(false)
const subtitlesOn = ref(true)
const commentsOn = ref(false)
const cleanMode = ref(false)
const ready = ref(false)
const error = ref('')
const signalConnected = ref(false)
const elapsed = ref(0)
const clockTick = ref(0)
const toast = ref('')
const liveCaption = ref('')
const liveSpeaker = ref('半拍')
const liveLines = ref<LiveLine[]>([])
const hostVideoOn = ref(false)
const hostVideoBusy = ref(false)
const telemetryHealth = ref<Record<string, unknown> | null>(null)
const telemetryLevels = ref<Record<string, unknown> | null>(null)
let scene: StudioSceneHandle | null = null
let hostStream: MediaStream | null = null
let clockTimer: ReturnType<typeof setInterval> | null = null
let directorTimer: ReturnType<typeof setInterval> | null = null
let healthTimer: ReturnType<typeof setInterval> | null = null
let idleTimer: ReturnType<typeof setTimeout> | null = null
let toastTimer: ReturnType<typeof setTimeout> | null = null
let avatarTimer: ReturnType<typeof setTimeout> | null = null
let stopStateSync: (() => void) | null = null
let stopVoiceSync: (() => void) | null = null
let performance: ReturnType<typeof createStudioPerformance> | null = null
let performanceContext: { session_id: string; turn_id: number } | null = null
let performanceFrame = 0
let performanceLast = 0
let performanceDriving = false
const performanceStatus = ref<PerformanceEvent | null>(null)
let healthPending = false
let aiBuffer = ''
let demoPreviousShot: StudioShot = 'wide'
let demoPreviousAuto = true
let liveLineId = 0

const director = createStudioDirector((shot) => {
  activeShot.value = shot
  activeCustomShotId.value = null
  scene?.setShot(shot, transition.value === 'smooth')
  if (layoutAuto.value) syncLayoutToShot(shot)
})
const motionGate = createMotionGate()
const activeMotion = ref<MotionEvent | null>(null)

const currentShot = computed(() => shots.find((shot) => shot.id === activeShot.value) || shots[0])
const activeCustomShot = computed(() => customShots.value.find((s) => s.id === activeCustomShotId.value) || null)

const readout = computed(() => {
  const custom = activeCustomShot.value
  if (custom) {
    const index = customShots.value.findIndex((s) => s.id === custom.id) + 1
    return { number: 'C' + String(index).padStart(2, '0'), name: custom.name, english: 'CUSTOM ANGLE' }
  }
  return currentShot.value
})
const phase = computed(() => signalConnected.value ? store.state?.phase || 'prep' : 'demo')
const phaseLabel = computed(() => {
  if (!signalConnected.value) return '离线演示'
  return { live: '直播中', pause: '已暂停', end: '已结束', prep: '准备中' }[phase.value] || '信号已连接'
})
const programTitle = computed(() => signalConnected.value && store.state?.title ? store.state.title : '未来演播室')
const programSubtitle = computed(() => signalConnected.value && store.state?.subtitle
  ? store.state.subtitle
  : 'HUMAN × AI × REAL-TIME SPACE')
const timecode = computed(() => {
  void clockTick.value
  const liveAt = signalConnected.value ? Number(store.state?.live_at || 0) : 0
  const total = liveAt > 0 ? Math.max(0, Math.floor(Date.now() / 1000 - liveAt)) : elapsed.value
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  return [hours, minutes, seconds].map((part) => String(part).padStart(2, '0')).join(':')
})
const hasMedia = computed(() => !!store.state?.media?.url && store.state.media.kind !== 'none')
const caption = computed(() => {
  if (signalConnected.value) {
    if (liveCaption.value) return liveCaption.value
    const persisted = store.state?.ai?.text?.trim()
    if (persisted) return persisted
    if (phase.value === 'prep') return '本场正在准备，等待直播信号。'
    if (phase.value === 'pause') return '直播已暂停，马上回来。'
    if (phase.value === 'end') return '本场直播已结束。'
    return ''
  }
  return '真实人物视频、AI 主播与内容，在同一个实时演播空间中。'
})
const captionSpeaker = computed(() => signalConnected.value ? liveSpeaker.value : '半拍')
const embedMediaUrl = computed(() => {
  if (!signalConnected.value || store.state?.media?.kind !== 'embed' || !store.state.media.url) return ''
  return embedUrl(store.state.media.url, !!store.state.media.sound)
})

function notify(message: string) {
  toast.value = message
  if (toastTimer) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toast.value = '' }, 1800)
}

function pushLiveLine(speaker: string, text: string) {
  const value = text.trim()
  if (!value) return
  const previous = liveLines.value[liveLines.value.length - 1]
  if (previous?.speaker === speaker && previous.text === value) return
  liveLines.value.push({ id: ++liveLineId, speaker, text: value })
  if (liveLines.value.length > 3) liveLines.value.shift()
}

function setShot(shot: StudioShot) {
  autoDirector.value = false
  activeCustomShotId.value = null
  director.manual(shot)
}

function persistCustomShots() {
  try {
    localStorage.setItem(CUSTOM_SHOTS_KEY, JSON.stringify(customShots.value))
  } catch {}
}

// 新增机位：先弹命名框，确定后再抓取当前视角存档。
function openCreateShot() {
  if (!scene) return
  shotNameDialog.value = { mode: 'create', name: `自定义视角 ${customShots.value.length + 1}` }
  shotNameInput.value = shotNameDialog.value.name
  void nextTick(() => {
    shotNameInputEl.value?.focus()
    shotNameInputEl.value?.select()
  })
}

// 修改机位：改名。
function openRenameShot(id: string) {
  const shot = customShots.value.find((s) => s.id === id)
  if (!shot) return
  shotNameDialog.value = { mode: 'rename', id, name: shot.name }
  shotNameInput.value = shot.name
  void nextTick(() => {
    shotNameInputEl.value?.focus()
    shotNameInputEl.value?.select()
  })
}

// 修改机位：用当前视角覆盖该机位的视角。
function updateShotView(id: string) {
  const shot = customShots.value.find((s) => s.id === id)
  if (!shot || !scene) return
  const view = scene.getView()
  customShots.value = customShots.value.map((s) => (s.id === id ? { ...s, view } : s))
  persistCustomShots()
  notify(`已用当前视角更新机位「${shot.name}」`)
}

function confirmShotName() {
  const dialog = shotNameDialog.value
  if (!dialog) return
  const name = shotNameInput.value.trim() || dialog.name
  if (dialog.mode === 'create') {
    if (!scene) return
    const view = scene.getView()
    const id = 'custom-' + Date.now().toString(36)
    customShots.value = [...customShots.value, { id, name, view }]
    persistCustomShots()
    activeCustomShotId.value = id
    autoDirector.value = false
    director.setAuto(false)
    notify(`已保存机位「${name}」`)
  } else if (dialog.id) {
    customShots.value = customShots.value.map((s) => (s.id === dialog.id ? { ...s, name } : s))
    persistCustomShots()
    notify(`机位已改名「${name}」`)
  }
  shotNameDialog.value = null
}

function cancelShotName() {
  shotNameDialog.value = null
}

function applyCustomShot(id: string) {
  const shot = customShots.value.find((s) => s.id === id)
  if (!shot || !scene) return
  activeCustomShotId.value = id
  autoDirector.value = false
  director.setAuto(false)
  scene.applyView(shot.view, transition.value === 'smooth')
  settingsOpen.value = false
}

function deleteCustomShot(id: string) {
  customShots.value = customShots.value.filter((s) => s.id !== id)
  if (activeCustomShotId.value === id) activeCustomShotId.value = null
  persistCustomShots()
}

function startDemo() {
  demoPreviousShot = activeShot.value
  demoPreviousAuto = autoDirector.value
  settingsOpen.value = false
  demoActive.value = true
  setShot('ai')
}

function stopDemo() {
  demoActive.value = false
  performance?.stop()
  scene?.setAvatarMotion(null)
  scene?.setAvatarLevel(0)
  scene?.setAvatarPhase('listening')
  activeShot.value = demoPreviousShot
  scene?.setShot(demoPreviousShot, transition.value === 'smooth')
  autoDirector.value = demoPreviousAuto
  director.setAuto(demoPreviousAuto)
  scene?.setAvatarGaze(demoPreviousShot === 'human' ? 'human' : demoPreviousShot === 'content' || demoPreviousShot === 'exhibit' ? 'content' : 'camera')
}

function onPerformanceEvent(event: PerformanceEvent) {
  performanceStatus.value = event
  const terminal = event.status === 'done' || event.status === 'stopped' || event.status === 'failed'
  // 动作导演跑序列期间持有导播台；结束后把机位还给语义导播。
  performanceDriving = !terminal
  if (terminal) director.release()
  if ((event.status === 'done' || event.status === 'failed') && performanceDemoActive.value) stopPerformanceDemo()
  if (!terminal || !performanceContext) return
  const context = performanceContext
  performanceContext = null
  void fetch('/__performance/ack', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      ...context,
      status: event.status,
      action: event.action?.action || '',
      index: event.index,
      position: event.position,
      reason: event.message || '',
    }),
  }).catch(() => {})
}

function restoreDemoState() {
  activeShot.value = demoPreviousShot
  scene?.setShot(demoPreviousShot, transition.value === 'smooth')
  autoDirector.value = demoPreviousAuto
  director.setAuto(demoPreviousAuto)
  scene?.setAvatarGaze(demoPreviousShot === 'human' ? 'human' : demoPreviousShot === 'content' || demoPreviousShot === 'exhibit' ? 'content' : 'camera')
}

function startPerformanceDemo() {
  demoPreviousShot = activeShot.value
  demoPreviousAuto = autoDirector.value
  settingsOpen.value = false
  performanceDemoActive.value = true
  performanceContext = null
  performance?.reset()
  setShot('wide')
  performance?.execute(DEMO_SEQUENCE)
}

function startGaitDemo() {
  demoPreviousShot = activeShot.value
  demoPreviousAuto = autoDirector.value
  settingsOpen.value = false
  performanceDemoActive.value = true
  performanceContext = null
  performance?.reset()
  setShot('wide')
  performance?.execute([
    { action: 'walk_to', target: 'exhibit' },
    { action: 'face', target: 'audience' },
    { action: 'gesture', name: 'point', duration: 2 },
  ])
}

function stopPerformanceDemo() {
  performanceDemoActive.value = false
  performance?.stop()
  scene?.setAvatarPhase('listening')
  scene?.setAvatarLevel(0)
  restoreDemoState()
}

function performanceLoop(now: number) {
  const delta = performanceLast ? Math.min(0.05, (now - performanceLast) / 1000) : 0
  performanceLast = now
  performance?.update(delta)
  performanceFrame = requestAnimationFrame(performanceLoop)
}

function toggleAuto() {
  autoDirector.value = !autoDirector.value
  director.setAuto(autoDirector.value)
  if (autoDirector.value) director.idle(hasMedia.value)
  notify(autoDirector.value ? '语义导播已开启' : '已切换为手动机位')
}

function selectLight(id: StudioLight) {
  lightMode.value = id
  scene?.setLight(id)
}

// 纯应用布局到场景（不改联动状态），是联动与手动入口的公共底座。
function applyScreenLayout(id: ScreenLayout) {
  screenLayout.value = id
  scene?.setScreenLayout(id)
}

// 手动入口：用户在设置面板点布局 → 退出自动联动（手动优先，机位不再接管）。
function selectScreenLayout(id: ScreenLayout) {
  layoutAuto.value = false
  applyScreenLayout(id)
}

// 机位 → 布局联动：切机位时若处于自动模式，则同步布局。
function syncLayoutToShot(shot: StudioShot) {
  const layout = SHOT_LAYOUT[shot]
  if (layout) applyScreenLayout(layout)
}

// 联动开关：开启后立即按当前机位重算布局；关闭后保持手动布局不动。
function toggleLayoutAuto() {
  layoutAuto.value = !layoutAuto.value
  if (layoutAuto.value) {
    syncLayoutToShot(activeShot.value)
    notify('布局联动已开启，跟随机位')
  } else {
    notify('布局联动已关闭，手动布局生效')
  }
}

function setOutfit(variant: OutfitVariant) {
  outfitMode.value = variant
  scene?.setAvatarOutfit(variant)
}

function setBodyShape(shape: BodyShape) {
  bodyShape.value = shape
  scene?.setAvatarBodyShape(shape)
}

function setSkinTone(tone: SkinTone) {
  skinTone.value = tone
  scene?.setAvatarSkinTone(tone)
}

function stopHostVideo() {
  hostStream?.getTracks().forEach((track) => track.stop())
  hostStream = null
  if (hostVideoEl.value) hostVideoEl.value.srcObject = null
  hostVideoOn.value = false
  scene?.setHostVideo(null)
}

async function toggleHostVideo() {
  if (hostVideoBusy.value) return
  if (hostVideoOn.value) {
    stopHostVideo()
    notify('人物视频已断开')
    return
  }
  hostVideoBusy.value = true
  try {
    hostStream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 1280 }, height: { ideal: 720 }, facingMode: 'user' },
      audio: false,
    })
    if (!hostVideoEl.value) throw new Error('视频组件尚未就绪')
    hostVideoEl.value.srcObject = hostStream
    await hostVideoEl.value.play()
    scene?.setHostVideo(hostVideoEl.value)
    hostVideoOn.value = true
    notify('人物视频已接入')
  } catch (cause) {
    stopHostVideo()
    notify(cause instanceof Error ? `接入失败：${cause.message}` : '人物视频接入失败')
  } finally {
    hostVideoBusy.value = false
  }
}

function syncProgram() {
  if (signalConnected.value) scene?.setProgram(programTitle.value, programSubtitle.value)
  else scene?.setProgram('', '')
}

function syncMedia() {
  const media = signalConnected.value ? store.state?.media : null
  scene?.setMedia(media ? { kind: media.kind, url: media.url, title: media.title } : { kind: 'none', url: '', title: '' })
}

function syncTelemetry() {
  scene?.setTelemetry(telemetryHealth.value, telemetryLevels.value)
}

const cards = ref<Card[]>([])
const cardIndex = computed(() => {
  const idx = store.state?.cardIndex
  return typeof idx === 'number' && idx >= 0 ? idx : 0
})

function syncCards() {
  scene?.setCards(cards.value, cardIndex.value)
}

async function refreshCards() {
  if (!signalConnected.value) return
  try {
    const response = await fetch('/__cards', { cache: 'no-store' })
    if (!response.ok) return
    const data = await response.json() as { cards?: Card[] }
    cards.value = Array.isArray(data.cards) ? data.cards : []
    syncCards()
  } catch {
    /* 卡片拉取失败不影响直播 */
  }
}

function syncAll() {
  syncProgram()
  syncMedia()
  syncTelemetry()
  syncCards()
  director.phase(phase.value)
}

async function refreshSessionMeta() {
  try {
    const response = await fetch('/__meta', { cache: 'no-store' })
    if (!response.ok) return
    const meta = await response.json() as { id?: string }
    motionGate.setSession(meta.id || '')
  } catch {
    /* 下轮开播再取 */
  }
}

async function refreshHealth() {
  if (healthPending || !signalConnected.value || document.hidden || !['wide', 'telemetry'].includes(activeShot.value)) return
  healthPending = true
  try {
    const response = await fetch('/__health', { cache: 'no-store' })
    if (!response.ok) return
    telemetryHealth.value = await response.json() as Record<string, unknown>
    syncTelemetry()
  } catch {
    /* 保留最后一次健康状态 */
  } finally {
    healthPending = false
  }
}

function scheduleIdle() {
  if (idleTimer) clearTimeout(idleTimer)
  idleTimer = setTimeout(() => director.idle(hasMedia.value), 1800)
}

function avatarPhase(value: AvatarPhase) {
  scene?.setAvatarPhase(value)
}

function outputGain(db: number | null | undefined) {
  if (db === null || db === undefined) return 0
  return Math.max(0, Math.min(1, (db + 48) / 32))
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && shotNameDialog.value) {
    cancelShotName()
    return
  }
  if ((event.target as HTMLElement).closest('input, textarea, select')) return
  const shot = shots[Number(event.key) - 1]
  if (shot) setShot(shot.id)
  if (event.key.toLowerCase() === 'a') toggleAuto()
  if (event.key.toLowerCase() === 'h') cleanMode.value = !cleanMode.value
  if (event.key === 'Escape') settingsOpen.value = false
}

watch([programTitle, programSubtitle], syncProgram)
watch(cardIndex, syncCards)
watch(() => store.state?.scene, (scene, previous) => {
  if (scene === 'card' && scene !== previous) void refreshCards()
})
watch(() => store.state?.rate, (rate) => voice.client.setRate(Number(rate) || 1), { immediate: true })
watch(() => store.state?.title, () => void refreshSessionMeta())
watch(activeShot, (shot) => {
  // 表演进行中视线由 face / gaze 动作决定，机位切换不能盖掉它。
  if (!performanceDriving) {
    scene?.setAvatarGaze(shot === 'human' ? 'human' : shot === 'content' || shot === 'exhibit' ? 'content' : 'camera')
  }
  void refreshHealth()
})
watch(() => store.state?.media, (next, previous) => {
  syncMedia()
  if (next?.url && next.url !== previous?.url) director.content()
}, { deep: true })
watch(phase, (next, previous) => {
  director.phase(next)
  if (next === 'live') {
    void voice.client.setMic(true)
    void refreshCards()
  } else if (next === 'prep' || next === 'end') {
    void voice.client.setMic(false)
  }
  if (next === previous || next !== 'prep') return
  liveCaption.value = ''
  liveLines.value = []
  aiBuffer = ''
  activeMotion.value = null
  motionGate.reset()
  void refreshSessionMeta()
})
watch(signalConnected, (connected) => {
  if (!connected) {
    liveCaption.value = ''
    liveLines.value = []
    telemetryHealth.value = null
  }
  syncAll()
  void refreshHealth()
})

onMounted(async () => {
  await nextTick()
  try {
    if (!sceneEl.value) return
    scene = mountStudioScene(sceneEl.value)
    scene.setAvatarOutfit(outfitMode.value)
    scene.setAvatarBodyShape(bodyShape.value)
    scene.setAvatarSkinTone(skinTone.value)
    // 适配器：表演的机位切换必须同步到导播读数（activeShot）并让语义导播让位，
    // 否则读数会停在旧机位、语义导播还会在表演中途抢镜。
    performance = createStudioPerformance({
      setAvatarTransform: (position, yaw) => { scene?.setAvatarTransform(position, yaw) },
      setAvatarWalk: (amount) => { scene?.setAvatarWalk(amount) },
      setAvatarGesture: (gesture) => { scene?.setAvatarGesture(gesture) },
      setAvatarGaze: (target) => { scene?.setAvatarGaze(target) },
      setAvatarLookAt: (position) => { scene?.setAvatarLookAt(position) },
      setAvatarMotion: (motion) => { scene?.setAvatarMotion(motion) },
      setShot: (shot, animate) => {
        activeShot.value = shot
        director.hold(shot)
        scene?.setShot(shot, animate)
      },
    }, onPerformanceEvent)
    performanceFrame = requestAnimationFrame(performanceLoop)
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) transition.value = 'cut'
    ready.value = true
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '当前设备无法启动 3D 场景'
  }

  stopStateSync = store.startSync()
  void refreshSessionMeta()
  stopVoiceSync = connectSse({
    onopen: () => {
      signalConnected.value = true
      syncAll()
      void refreshHealth()
    },
    onerror: () => { signalConnected.value = false },
    asr: (event) => {
      if (demoActive.value || performanceDemoActive.value) return
      if (!event.text || event.filler) return
      liveSpeaker.value = '王哥'
      liveCaption.value = event.text
      director.human()
      if (event.final) pushLiveLine('王哥', event.text)
    },
    turn: (event) => {
      if (demoActive.value || performanceDemoActive.value || event.state !== 'start') return
      performance?.stop()
      motionGate.start(event.turn_id)
      activeMotion.value = null
      aiBuffer = ''
      liveSpeaker.value = '半拍'
      liveCaption.value = ''
      avatarPhase('thinking')
      director.ai()
    },
    phase: (event) => {
      if (demoActive.value || performanceDemoActive.value) return
      if (event.phase === 'listening') avatarPhase('listening')
      if (event.phase === 'responding' || event.phase === 'awaiting') avatarPhase('thinking')
    },
    decide: () => { if (!demoActive.value && !performanceDemoActive.value) avatarPhase('listening') },
    interrupted: () => {
      if (demoActive.value || performanceDemoActive.value) return
      avatarPhase('interrupted')
      if (avatarTimer) clearTimeout(avatarTimer)
      avatarTimer = setTimeout(() => avatarPhase('listening'), 700)
    },
    aiText: (event) => {
      if (demoActive.value || performanceDemoActive.value) return
      aiBuffer += event.text || ''
      liveSpeaker.value = '半拍'
      liveCaption.value = aiBuffer
      avatarPhase('speaking')
      director.ai()
    },
    aiCut: (event) => {
      if (demoActive.value || performanceDemoActive.value) return
      aiBuffer = event.text || ''
      liveCaption.value = aiBuffer
    },
    aiDone: () => {
      if (demoActive.value || performanceDemoActive.value) return
      avatarPhase('listening')
      if (aiBuffer.trim()) pushLiveLine('半拍', aiBuffer)
      scheduleIdle()
    },
    levels: (event) => {
      telemetryLevels.value = event as unknown as Record<string, unknown>
      if (!demoActive.value && !performanceDemoActive.value) scene?.setAvatarLevel(outputGain(event.spk))
      syncTelemetry()
    },
    motion: (event) => {
      if (demoActive.value || performanceDemoActive.value || phase.value !== 'live' || !motionGate.accept(event)) return
      activeMotion.value = event
      scene?.setAvatarMotion({
        mood: event.mood,
        head: event.head,
        arms: event.arms,
        smile: event.smile,
        brows: event.brows,
        reason: event.reason,
      })
      if (event.sequence?.length) {
        performanceContext = { session_id: event.session_id, turn_id: event.turn_id }
        performance?.execute(event.sequence)
      }
    },
  })
  const state = await store.refresh()
  if (state) {
    signalConnected.value = true
    syncAll()
    void refreshHealth()
  }

  voice.client.setDevice(String(store.state?.micDevice || ''))
  await voice.start()
  await voice.client.setMic(store.state?.phase === 'live')

  clockTimer = setInterval(() => {
    elapsed.value += 1
    clockTick.value += 1
  }, 1000)
  directorTimer = setInterval(() => director.update(window.performance.now()), 250)
  healthTimer = setInterval(() => void refreshHealth(), 1500)
  window.addEventListener('keydown', onKeydown)
})

onUnmounted(() => {
  stopStateSync?.()
  stopVoiceSync?.()
  stopHostVideo()
  voice.client.stop()
  cancelAnimationFrame(performanceFrame)
  scene?.destroy()
  for (const timer of [clockTimer, directorTimer, healthTimer]) {
    if (timer) clearInterval(timer)
  }
  for (const timer of [idleTimer, toastTimer, avatarTimer]) {
    if (timer) clearTimeout(timer)
  }
  window.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <main class="studio-shell" :class="[`shot-${activeShot}`, { 'is-clean': cleanMode, 'is-connected': signalConnected }]">
    <div ref="sceneEl" class="scene-canvas"></div>
    <div class="scene-vignette" aria-hidden="true"></div>
    <div class="scene-grain" aria-hidden="true"></div>

    <header class="studio-top interface-layer">
      <div class="studio-brand">
        <svg class="brand-mark" viewBox="0 0 34 34" aria-hidden="true">
          <path d="M4 7h10v20H4zM20 3h10v20H20z" fill="currentColor" />
          <path d="M13 27h17v4H13z" fill="currentColor" opacity=".45" />
        </svg>
        <span class="brand-word">同台</span>
        <span class="brand-divider"></span>
        <span class="brand-sub">SPATIAL<br />STUDIO</span>
      </div>
      <div class="broadcast-name"><span>{{ programTitle }}</span><em>{{ signalConnected ? 'LIVE SIGNAL' : 'STUDIO 02' }}</em></div>
      <div class="top-actions">
        <button class="human-connect" :class="{ active: hostVideoOn }" type="button" :disabled="hostVideoBusy" @click="toggleHostVideo">
          <i></i>{{ hostVideoBusy ? '接入中' : hostVideoOn ? '人物已接入' : '人物接入' }}
        </button>
        <div class="live-status" :data-phase="phase"><i></i><span>{{ phaseLabel }}</span><b>{{ timecode }}</b></div>
        <button class="icon-button" type="button" title="纯净画面 H" aria-label="切换纯净画面" @click="cleanMode = true">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 3H3v5M16 3h5v5M8 21H3v-5M16 21h5v-5" /></svg>
        </button>
      </div>
    </header>

    <section v-if="activeShot === 'wide'" class="program-note interface-layer" aria-label="本场主题">
      <div class="eyebrow"><span></span> {{ signalConnected ? 'LIVE PROGRAM' : 'FUTURE STUDIO' }}</div>
      <h1>{{ programTitle }}</h1>
      <p>{{ programSubtitle }}</p>
      <div class="program-index"><b>{{ signalConnected ? '●' : '02' }}</b><span>/</span>{{ signalConnected ? '语义导播' : '本地实时渲染' }}</div>
    </section>

    <aside class="shot-readout interface-layer" aria-live="polite">
      <span class="readout-label">NOW SHOWING</span>
      <div class="readout-number">{{ readout.number }}<small>/ {{ String(shots.length).padStart(2, '0') }}</small></div>
      <h2>{{ readout.name }}</h2>
      <p>{{ readout.english }}</p>
      <div class="readout-line"><i></i><span>PROGRAM</span></div>
    </aside>

    <aside v-if="commentsOn && liveLines.length" class="audience-feed interface-layer" aria-label="现场信号">
      <div class="feed-title"><i></i> 现场信号 <span>SYNC</span></div>
      <div v-for="line in liveLines" :key="line.id" class="comment"><b>{{ line.speaker }}</b><p>{{ line.text }}</p></div>
    </aside>

    <section v-if="subtitlesOn && caption" class="subtitle-band interface-layer" aria-live="polite">
      <div class="speaker"><i></i><span>{{ captionSpeaker }}</span><em>{{ captionSpeaker === '王哥' ? '主播' : 'AI 主播' }}</em></div>
      <p>{{ caption }}</p>
    </section>

    <section v-if="embedMediaUrl" class="embed-surface interface-layer" aria-label="直播嵌入内容">
      <header><span>{{ store.state?.media?.title || '主画面' }}</span><em>LIVE MEDIA</em></header>
      <iframe :src="embedMediaUrl" :title="store.state?.media?.title || '直播主画面'" allow="autoplay; encrypted-media; picture-in-picture; fullscreen" allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe>
    </section>

    <footer class="director-dock interface-layer">
      <div class="dock-meta">
        <button class="auto-director" type="button" :class="{ active: autoDirector }" @click="toggleAuto">
          <i></i>{{ autoDirector ? '自动导播' : '手动机位' }}
        </button>
        <div class="dock-meta-actions">
          <button class="save-view-button" type="button" title="将当前视角保存为自定义机位" @click="openCreateShot">
            ＋ 保存机位
          </button>
          <button class="settings-toggle" type="button" @click="settingsOpen = true">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M4 17h16M8 4v6M16 14v6" /></svg>
            设置
          </button>
        </div>
      </div>

      <div class="shot-list" role="group" aria-label="选择演播室机位">
        <button v-for="shot in shots" :key="shot.id" class="shot-button" :class="{ active: activeShot === shot.id }" type="button" :aria-pressed="activeShot === shot.id" @click="setShot(shot.id)">
          <span class="shot-preview" :class="`preview-${shot.id}`" aria-hidden="true">
            <i class="preview-wall"></i><i class="preview-person one"></i><i class="preview-person two"></i><i class="preview-plinth"></i><em>{{ shot.number }}</em>
          </span>
          <span class="shot-copy"><b>{{ shot.name }}</b><small>CAM {{ shot.number }}</small></span>
          <kbd>{{ Number(shot.number) }}</kbd>
        </button>
        <button v-for="(shot, i) in customShots" :key="shot.id" class="shot-button custom" :class="{ active: activeCustomShotId === shot.id }" type="button" :aria-pressed="activeCustomShotId === shot.id" @click="applyCustomShot(shot.id)">
          <span class="shot-preview preview-custom" aria-hidden="true">
            <i class="preview-wall"></i><em>{{ 'C' + String(i + 1).padStart(2, '0') }}</em>
          </span>
          <span class="shot-copy"><b>{{ shot.name }}</b><small>CUSTOM</small></span>
          <button class="shot-edit" type="button" :aria-label="`重命名机位 ${shot.name}`" @click.stop="openRenameShot(shot.id)">✎</button>
        </button>
      </div>

      <div class="dock-foot">
        <span class="dock-readout"><b>{{ readout.number }}</b> {{ readout.name }}</span>
        <div v-if="activeCustomShot" class="custom-shot-ops">
          <button type="button" @click="openRenameShot(activeCustomShot.id)">改名</button>
          <button type="button" @click="updateShotView(activeCustomShot.id)">更新视角</button>
          <button type="button" class="danger" @click="deleteCustomShot(activeCustomShot.id)">删除</button>
        </div>
        <span v-else class="dock-hint">左右滑动查看更多机位</span>
        <span class="render-status"><i></i>{{ signalConnected ? 'LOCAL 3D · LINKED' : 'LOCAL 3D · DEMO' }}</span>
      </div>
    </footer>

    <div v-if="settingsOpen" class="settings-veil interface-layer" @click.self="settingsOpen = false">
      <aside class="settings-panel" aria-label="演播室设置">
        <header><div><span>演播室设置</span><em>STUDIO CONTROLS</em></div><button type="button" aria-label="关闭设置" @click="settingsOpen = false">×</button></header>
        <section>
          <h3>灯光颜色</h3>
          <div class="secondary-shots light-grid">
            <button v-for="item in lightModes" :key="item.id" type="button" :class="{ active: lightMode === item.id }" @click="selectLight(item.id)">
              <i class="light-swatch" :style="{ background: item.color }" aria-hidden="true"></i>
              <span>{{ item.name }}</span>
            </button>
          </div>
        </section>
        <section>
          <h3>一体化大屏 · 显示分区</h3>
          <button class="layout-auto-toggle" type="button" :class="{ on: layoutAuto }" @click="toggleLayoutAuto">
            <span>布局联动</span><b>{{ layoutAuto ? '自动 · 跟随机位' : '手动 · 已固定' }}</b>
          </button>
          <div class="secondary-shots layout-grid">
            <button v-for="item in screenLayouts" :key="item.id" type="button" :class="{ active: screenLayout === item.id }" @click="selectScreenLayout(item.id)">
              <span>{{ item.name }}</span><em>{{ item.hint }}</em>
            </button>
          </div>
        </section>
        <section class="settings-grid">
          <button type="button" @click="transition = transition === 'smooth' ? 'cut' : 'smooth'"><span>转场</span><b>{{ transition === 'smooth' ? '平滑移动' : '直接硬切' }}</b></button>
          <button type="button" @click="subtitlesOn = !subtitlesOn"><span>字幕</span><b>{{ subtitlesOn ? '显示' : '隐藏' }}</b></button>
          <button type="button" @click="commentsOn = !commentsOn"><span>现场文本</span><b>{{ commentsOn ? '显示' : '隐藏' }}</b></button>
        </section>
        <section v-if="activeMotion" class="motion-status">
          <h3>动作导演 · TURN {{ activeMotion.turn_id }}</h3>
          <div class="motion-summary">
            <span>{{ activeMotion.mood }} / {{ activeMotion.head }}</span>
            <p>{{ activeMotion.reason || '已应用当前回合动作' }}</p>
          </div>
        </section>
        <section>
          <h3>动作系统</h3>
          <button class="demo-launch" type="button" @click="startDemo">
            <span>表情与动作排练</span><em>12 项本地演示</em>
          </button>
          <button class="demo-launch performance-launch" type="button" @click="startPerformanceDemo">
            <span>完整节目排练</span><em>行走 · 交流 · 指示 · 返回</em>
          </button>
          <button class="demo-launch performance-launch" type="button" @click="startGaitDemo">
            <span>步态专项</span><em>主持位 → 展示位</em>
          </button>
        </section>
        <section>
          <h3>主播形象</h3>
          <h4 class="sub-head">身体</h4>
          <div class="secondary-shots outfit-grid">
            <button v-for="item in bodyShapes" :key="item.id" type="button" :class="{ active: bodyShape === item.id }" @click="setBodyShape(item.id)">
              <span>{{ item.name }}</span><em>{{ item.hint }}</em>
            </button>
          </div>
          <h4 class="sub-head">肤色</h4>
          <div class="secondary-shots outfit-grid">
            <button v-for="item in skinTones" :key="item.id" type="button" :class="{ active: skinTone === item.id }" @click="setSkinTone(item.id)">
              <span>{{ item.name }}</span><em>{{ item.hint }}</em>
            </button>
          </div>
          <h4 class="sub-head">服装</h4>
          <div class="secondary-shots outfit-grid">
            <button v-for="item in outfits" :key="item.id" type="button" :class="{ active: outfitMode === item.id }" @click="setOutfit(item.id)">
              <span>{{ item.name }}</span><em>{{ item.hint }}</em>
            </button>
          </div>
        </section>
      </aside>
    </div>

    <div v-if="shotNameDialog" class="shot-name-veil interface-layer" @click.self="cancelShotName">
      <form class="shot-name-dialog" @submit.prevent="confirmShotName">
        <header>
          <span>{{ shotNameDialog.mode === 'create' ? '新增机位' : '重命名机位' }}</span>
          <em>CUSTOM SHOT</em>
        </header>
        <input ref="shotNameInputEl" v-model="shotNameInput" type="text" maxlength="24" placeholder="输入机位名称" aria-label="机位名称" />
        <footer>
          <button type="button" class="dialog-cancel" @click="cancelShotName">取消</button>
          <button type="submit" class="dialog-confirm">{{ shotNameDialog.mode === 'create' ? '保存机位' : '确定' }}</button>
        </footer>
      </form>
    </div>

    <AvatarDemoPanel v-if="demoActive" :scene="scene" @close="stopDemo" />
    <aside v-if="performanceDemoActive" class="performance-rehearsal interface-layer">
      <div><span>完整节目排练</span><em>{{ performanceStatus?.status || 'prepare' }}</em></div>
      <b>{{ performanceStatus?.action?.action || 'prepare' }}</b>
      <small>STEP {{ (performanceStatus?.index || 0) + 1 }} / {{ DEMO_SEQUENCE.length }}</small>
      <button type="button" @click="stopPerformanceDemo">停止排练</button>
    </aside>
    <video ref="hostVideoEl" class="host-video-source" autoplay muted playsinline></video>
    <div v-if="toast" class="studio-toast" role="status">{{ toast }}</div>
    <button v-if="cleanMode" class="restore-ui" type="button" @click="cleanMode = false">显示导播界面 <kbd>H</kbd></button>
    <div v-if="!ready && !error" class="scene-loading"><span class="loading-mark"></span><p>正在布置未来演播空间</p><em>LOCAL AVATAR + REAL-TIME 3D</em></div>
    <div v-if="error" class="scene-error"><h1>3D 场景暂时无法启动</h1><p>{{ error }}</p></div>
  </main>
</template>
