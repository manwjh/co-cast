<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import {
  LIGHT_PRESETS,
  mountStudioScene,
  WINDOW_SLOTS,
  type WindowSlot,
  type StudioLight,
  type StudioSceneHandle,
  type StudioShot,
} from '@/lib/studio-scene'
import { WALL_BACKDROPS } from '@/lib/studio-backdrop'
import { holoWorldOptions, setCustomWorlds, type HoloWorldId, type HoloWorldOption } from '@/lib/studio-holo-world'
import {
  activePresetOf,
  isLiveLocked,
  isLivePhase,
  isPresetUntouched,
  sanitizeSnapshot,
  MAX_NAME,
  MAX_SHOTS,
  type StudioPreset,
  type StudioPresetPatch,
  type StudioPresetSnapshot,
  type StudioShot as PresetShot,
  type StudioWall,
} from '@/lib/studio-presets'
import {
  legacyDone,
  legacyIsEmpty,
  markLegacyDone,
  readLegacyState,
} from '@/lib/studio-preset-legacy'
import { createStudioDirector } from '@/lib/studio-director'
import { createMotionGate } from '@/lib/studio-motion'
import AvatarDemoPanel from '@/views/studio/AvatarDemoPanel.vue'
import { createStudioPerformance, type PerformanceEvent } from '@/lib/studio-performance'
import { focusApproach, type PerformanceAction } from '@/lib/studio-capabilities'
import { AVATAR_MODELS, resolveAvatarModel, type AvatarModel } from '@/lib/avatar-presets'
import { DRILLS, planRehearsalStart, type Drill, type RehearsalKind } from '@/lib/studio-rehearsal'
import { createCommandGate, describeReject, type RejectReason } from '@/lib/studio-command'
import { DANCE_MOVE_LABELS, DANCE_ROUTINES, createDancePlayer, type DancePlayer } from '@/lib/studio-dance'
import { createStudioMusic } from '@/lib/studio-music'
import { createWindowCapture, type WindowCaptureHandle } from '@/lib/studio-window-source'
import type { MotionEvent } from '@/api/types'
import type { AvatarPhase } from '@/lib/studio-avatar'
import { useStageStore } from '@/stores/stage'
import { useVoice } from '@/composables/useVoice'
import { connectSse } from '@/api/sse'
import { embedUrl } from '@/lib/media'
import {
  DEFAULT_FOCUS_SETTINGS,
  createStudioFocus,
  focusPoseFor,
  type FocusTarget,
  type StudioFocusController,
} from '@/lib/studio-focus'
import { DEFAULT_TURN_SETTINGS, createStudioTurn, type StudioTurnController } from '@/lib/studio-turn'

const shots: { id: StudioShot; number: string; name: string; english: string }[] = [
  { id: 'wide', number: '01', name: '空间全局', english: 'THE SPACE' },
  { id: 'ai', number: '02', name: 'AI 主播特写', english: 'AI PRESENTER' },
  { id: 'orbit', number: '03', name: '环视', english: 'LOOK AROUND' },
]
const lightModes: { id: StudioLight; name: string; color: string }[] =
  (Object.keys(LIGHT_PRESETS) as StudioLight[]).map((id) => ({
    id,
    name: LIGHT_PRESETS[id].label,
    color: LIGHT_PRESETS[id].key,
  }))
interface LiveLine { id: number; speaker: string; text: string }

// 自定义机位（视角 + 名字）现在存在预设库里，类型与校验都在 lib/studio-presets.ts。

const store = useStageStore()
const voice = useVoice(false)
if (new URLSearchParams(location.search).has('debug')) {
  ;(window as unknown as Record<string, unknown>).__voice = voice.client
  // 验证舞蹈时读当前拍数与动作，免得靠截图时间猜。
  ;(window as unknown as Record<string, unknown>).__dance = () => ({
    beat: music.beat(),
    active: danceActive.value,
    // 播放器建好之前（音乐还在载入）拍数是旧时钟，不能当数。
    started: !!dancePlayer,
    move: danceStatus.value?.move ?? '',
  })
  // 机位标记的自检钩子：读画了几台、几台可见，不靠肉眼看截图。
  ;(window as unknown as Record<string, unknown>).__guides = () => ({
    on: cameraGuidesOn.value,
    ...(scene?.getCameraGuides() ?? { total: 0, visible: 0, labels: [] }),
  })
  // 机位状态自检：内置选中项、自定义选中项、自定义清单与删除上膛状态。
  ;(window as unknown as Record<string, unknown>).__shots = () => ({
    active: activeShot.value,
    custom: activeCustomShotId.value,
    armed: deleteArmedId.value,
    list: customShots.value.map((shot) => ({ id: shot.id, name: shot.name })),
  })
  // 指针焦点的自检钩子：扫描屏幕找物件、读状态，不靠肉眼看截图。
  ;(window as unknown as Record<string, unknown>).__focus = () => ({
    phase: focus?.state().phase ?? 'idle',
    targetId: focus?.state().targetId ?? null,
    owned: focusOwned,
    bodyYaw: focusBodyYaw,
    homeYaw: focusHomeYaw,
    turnTarget: focusTurnTarget,
    turn: focusTurnFrame,
    targets: scene?.getFocusTargets().map((target) => target.id) ?? [],
    ring: scene?.getFocusRingState() ?? null,
  })
  ;(window as unknown as Record<string, unknown>).__focusPick = (x: number, y: number) =>
    scene?.pickFocus(x, y)?.id ?? null
  // 走位自检：状态、当前动作、点击目标、机位与相机视角；浏览器脚本据此断言。
  ;(window as unknown as Record<string, unknown>).__motion = () => ({
    status: performance?.getState() ?? null,
    focusWalk: focusWalkTarget?.id ?? null,
    focusWalkDoneAt,
    driving: performanceDriving,
    focusOwned,
    shot: activeShot.value,
    pose: scene?.getAvatarPose() ?? null,
    camera: scene?.getView() ?? null,
  })
  ;(window as unknown as Record<string, unknown>).__focusTargets = () =>
    scene?.getFocusTargets().map((target) => ({
      id: target.id,
      anchor: { ...target.anchor },
      approach: target.approach ? { ...target.approach } : null,
    })) ?? []
  ;(window as unknown as Record<string, unknown>).__shotSet = (shot: StudioShot) => {
    setShot(shot)
    return activeShot.value
  }
  ;(window as unknown as Record<string, unknown>).__focusWalk = (id: string) => {
    const target = focusTargets.get(id)
    if (!target) return false
    startFocusWalk(target)
    return true
  }
  ;(window as unknown as Record<string, unknown>).__cue = (actions: unknown[]) => {
    startPerformance(actions as PerformanceAction[], null)
    return true
  }
  // 窗口接入的自检：不靠截图判断「按钮亮了但槽位分区没画面」。
  ;(window as unknown as Record<string, unknown>).__appWindow = () => {
    const out: Record<string, unknown> = {}
    for (const slot of WINDOW_SLOTS) {
      out[slot] = { on: appWindowOn[slot], busy: appWindowBusy[slot], label: appWindowLabel[slot] }
    }
    return out
  }
  // 墙面氛围自检：读生效的贴法/采样参数，也方便截图脚本切预设。
  ;(window as unknown as Record<string, unknown>).__wall = () => ({
    choice: wallId.value,
    yaw: wallYaw.value,
    scene: scene?.getWallBackdrop() ?? null,
  })
  ;(window as unknown as Record<string, unknown>).__wallSet = (id: string) => selectWall(id)
  // 内层世界自检：读当前世界，并支持程序化切换（截图脚本用）。
  ;(window as unknown as Record<string, unknown>).__holoWorld = () => scene?.getHoloWorld() ?? null
  ;(window as unknown as Record<string, unknown>).__holoWorldSet = (id: HoloWorldId | null) => {
    selectHoloWorld(id)
    return scene?.getHoloWorld() ?? null
  }
  // 调试：直接加载任意地址的 GLB（不进清单、不持久化），用来先看效果再决定要不要进清单。
  ;(window as unknown as Record<string, unknown>).__holoWorldGlb = (
    url: string | null,
    options?: { clips?: string[]; place?: 'center' | 'left' | 'right' },
  ) => {
    scene?.setHoloWorldGlb(url, options)
    return scene?.getHoloWorld() ?? null
  }
  // 挂画自检：读画框清单（id/名字/宽高比），并支持程序化换图验证。
  ;(window as unknown as Record<string, unknown>).__wallArt = () => scene?.getWallArt() ?? []
  ;(window as unknown as Record<string, unknown>).__wallArtSet = (id: string, dataUrl: string) => scene?.setWallArtImage(id, dataUrl)
  ;(window as unknown as Record<string, unknown>).__artPos = () =>
    scene?.getFocusTargets().filter((t) => t.kind === 'art').map((t) => ({ id: t.id, x: +t.anchor.x.toFixed(2), z: +t.anchor.z.toFixed(2) })) ?? []
  // 镜头轴心自检：拖动前后读相机位置/看向点。
  ;(window as unknown as Record<string, unknown>).__cameraView = () => scene?.getView() ?? null
  // 天空自检：读 /__sky 数据是否到达场景（太阳/云量/天气）。
  ;(window as unknown as Record<string, unknown>).__sky = () => scene?.getSky() ?? null
  // 调试：直接注入一份天空数据（测试不同天气码的渲染效果）。
  ;(window as unknown as Record<string, unknown>).__setSky = (code: number, cloud: number, elev?: number, az?: number) => {
    scene?.setSky({
      ok: true,
      location: { lat: 22.54, lon: 114.06, name: '深圳', timezone: 'Asia/Shanghai' },
      time: { elevation: elev ?? 42, azimuth: az ?? 160, daylight: (elev ?? 42) > -0.8, iso: '', source: 'debug' },
      weather: { code, label: 'debug', cloudCover: cloud, tempC: null },
    })
  }
  // 直接摆机位看向开口（+z 前方）：验证墙开口 + 天空。传 position/target/fov。
  ;(window as unknown as Record<string, unknown>).__look = (pos: number[], tgt: number[], fov: number) => {
    scene?.applyView({ position: [pos[0], pos[1], pos[2]], target: [tgt[0], tgt[1], tgt[2]], fov }, false)
  }
}
const sceneEl = ref<HTMLElement | null>(null)
const hostVideoEl = ref<HTMLVideoElement | null>(null)
const activeShot = ref<StudioShot>('wide')
const customShots = ref<PresetShot[]>([])
const activeCustomShotId = ref<string | null>(null)
// 删除自定义机位是两段式：第一次点只是「上膛」，3 秒内再点才真删，避免直播里误触。
const deleteArmedId = ref<string | null>(null)
let deleteArmTimer: ReturnType<typeof setTimeout> | null = null
// 机位标记：把各机位的相机位置画进场景，检查布置用（设置里开关）。
const cameraGuidesOn = ref(false)
interface ShotNameDialog { mode: 'create' | 'rename'; id?: string; name: string }
const shotNameDialog = ref<ShotNameDialog | null>(null)
const shotNameInput = ref('')
const shotNameInputEl = ref<HTMLInputElement | null>(null)
const lightMode = ref<StudioLight>('neutral')
// 墙面氛围：贴图与旋转都在预设里（全局预设库 + 场次选用），页面只拿当前值。
const wallPresets = WALL_BACKDROPS
const wallId = ref('default')
const wallYaw = ref(0)
// 自定义上传的墙面图：先传 /__media 换站内地址，预设里只存地址（刷新、换机器都在）。
const wallCustomUrl = ref('')
// 内层世界：圆圈内部叠加的一层全息影像（原始 3D 世界全部保留）。选哪一套由预设决定。
// 选项现算：后端自动导出的模型是运行时登记的，登记完要刷新这份表。
const holoOptions = ref<HoloWorldOption[]>(holoWorldOptions())
// 自动导出的状态（排队 / 导出中 / 失败原因）；holo-src/ 里没有工程时是空数组。

const holoWorldId = ref<HoloWorldId | null>(null)
// 上一次登记过的世界（JSON 串比对）：参数变了才重建，普通状态推送不重建。
let appliedWorldsKey = '[]'
// GLB 加载失败时的提示（模型地址写错、文件不是 GLB 等）。
const holoWorldError = ref('')
const wallCustomName = ref('')
const wallUploadEl = ref<HTMLInputElement | null>(null)
// 墙面挂画：拖拽本地图片替换画框画心；换过的图存站内地址（预设里），刷新保留。
const wallArtImages = ref<Record<string, string>>({})
const avatarModels = AVATAR_MODELS
// 形象模型：整份 GLB。热换会重载骨架与动画，有 1~2s 空窗（setAvatarModel）。
const avatarModel = ref<AvatarModel>('default')
const transition = ref<'smooth' | 'cut'>('smooth')
const settingsOpen = ref(false)
// 排练互斥：表情 / 节目 / 步态 / 舞蹈，同一时刻只允许一段在跑。
// 规则只在 studio-rehearsal.ts:planRehearsalStart 里定义一次，这里只存「现在是谁」。
const rehearsalKind = ref<RehearsalKind | null>(null)
const rehearsalActive = computed(() => rehearsalKind.value !== null)

const drillActive = computed(() => rehearsalKind.value === 'drill')
const cleanMode = ref(false)
const ready = ref(false)
const error = ref('')
/** 数字人模型加载/契约校验失败的原因（持久显示，直到热换成功才清空）。 */
const avatarLoadError = ref('')
const signalConnected = ref(false)
const elapsed = ref(0)
const clockTick = ref(0)
const toast = ref('')
const liveCaption = ref('')
// 直播对话屏的完整对话记录（历史对话统一收拢进玻璃屏）。
const liveLog = ref<LiveLine[]>([])
// 准备阶段的悬浮对词屏：3D 屏在场景里，文字/输入是贴在投影矩形上的 DOM 层。
const prepScreenOn = ref(false)
// 王哥手动收起对词屏后置位；下次进准备阶段前保持收起，直到他重新展开。
const prepDismissed = ref(false)
const prepScreenEl = ref<HTMLElement | null>(null)
const prepLogEl = ref<HTMLElement | null>(null)
const prepLines = ref<{ id: number; who: string; text: string }[]>([])
const prepLast = ref(0)
const prepPending = ref(false)
const prepInput = ref('')
const prepSending = ref(false)
const prepErr = ref('')
const goBusy = ref(false)
const goErr = ref('')
const prepBusy = computed(() => goBusy.value || (voice.busy.value && voice.busyMode.value === 'open'))
const prepSignalLabel = computed(() => prepBusy.value ? 'OPENING' : prepPending.value ? 'THINKING' : 'LINKED')
const prepDoingLabel = computed(() => prepBusy.value ? (voice.busyText.value || '正在开播') : '导演正在看…')
const prepBusyStep = computed(() => voice.busySteps.value[voice.busyStep.value] || '')
const prepMetaLabel = computed(() => `${prepLines.value.length} 条 · 准备阶段`)
// 直播阶段的对话屏：点数字人弹出，对话记录 + 键盘输入（文字直接喂给数字人说话）。
const liveScreenOn = ref(false)
const liveScreenEl = ref<HTMLElement | null>(null)
const liveLogEl = ref<HTMLElement | null>(null)
const liveInputEl = ref<HTMLInputElement | null>(null)
const liveInput = ref('')
const liveErr = ref('')
let liveStick = true
let liveAutoAt = 0
const hostVideoOn = ref(false)
const hostVideoBusy = ref(false)
const appWindowVideoElMainRight = ref<HTMLVideoElement | null>(null)
const appWindowVideoElSideLeft = ref<HTMLVideoElement | null>(null)
const appWindowVideoElSideCenter = ref<HTMLVideoElement | null>(null)
const appWindowVideoElSideRight = ref<HTMLVideoElement | null>(null)
function appWindowVideoEl(slot: WindowSlot): HTMLVideoElement | null {
  switch (slot) {
    case 'main.right': return appWindowVideoElMainRight.value
    case 'side.left': return appWindowVideoElSideLeft.value
    case 'side.center': return appWindowVideoElSideCenter.value
    case 'side.right': return appWindowVideoElSideRight.value
  }
}
function windowSlotMap<T>(init: T): Record<WindowSlot, T> {
  const out = {} as Record<WindowSlot, T>
  for (const slot of WINDOW_SLOTS) out[slot] = init
  return out
}
const appWindowOn = reactive(windowSlotMap(false))
const appWindowBusy = reactive(windowSlotMap(false))
const appWindowLabel = reactive(windowSlotMap(''))
const WINDOW_SLOT_LABEL: Record<WindowSlot, string> = {
  'main.right': '主屏右区',
  'side.left': '右屏左区',
  'side.center': '右屏中区',
  'side.right': '右屏右区',
}
// 各槽位合成画布尺寸：宽高比匹配对应分区（4:3 / 16:9），避免窗口被 cover 裁切。
const WINDOW_SLOT_CANVAS: Record<WindowSlot, { width: number; height: number }> = {
  'main.right': { width: 1280, height: 960 },
  'side.left': { width: 1280, height: 960 },
  'side.center': { width: 1280, height: 720 },
  'side.right': { width: 1280, height: 960 },
}
let scene: StudioSceneHandle | null = null
let avatarHeartbeat: number | null = null
let hostStream: MediaStream | null = null
const windowCaptures: Partial<Record<WindowSlot, WindowCaptureHandle>> = {}
let clockTimer: ReturnType<typeof setInterval> | null = null
let skyTimer: ReturnType<typeof setInterval> | null = null
let leaderPoll: ReturnType<typeof setInterval> | null = null
let toastTimer: ReturnType<typeof setTimeout> | null = null
let avatarTimer: ReturnType<typeof setTimeout> | null = null
let stopStateSync: (() => void) | null = null
let stopVoiceSync: (() => void) | null = null
let performance: ReturnType<typeof createStudioPerformance> | null = null
let performanceContext: { session_id: string; turn_id: number } | null = null
function preemptPerformance() {
  if (performance?.getState().status === 'running') performance.stop()
}

/** 开新序列前先停旧序列：旧 stopped 必须按旧 context 回执，不能算到新请求头上。 */
function startPerformance(actions: PerformanceAction[],
                          context: { session_id: string; turn_id: number } | null) {
  preemptPerformance()
  performanceContext = context
  performance?.execute(actions)
}

let performanceFrame = 0
let performanceLast = 0
let performanceDriving = false
// 指针焦点：物件表来自场景登记，状态机在 studio-focus，这里只做「指针 → 场景 → 主播」的接线。
let focus: StudioFocusController | null = null
let focusTargets = new Map<string, FocusTarget>()
let focusSurface: HTMLElement | null = null
let focusDown: { x: number; y: number; at: number } | null = null
let focusOwned = false
let focusReturning = false
let focusHomeYaw = 0
let focusBodyYaw = 0
// 调试：转身目标与当前曲线帧（?debug 下读，用来判断「转过去没有/峰值多大」）。
let focusTurnTarget = 0
let focusTurnFrame: { phase: string; rate: number; progress: number; active: boolean } | null = null
let focusAimId: string | null = null
let focusTurn: StudioTurnController | null = null
// 点击物件后的走位：走位由 performance 执行，焦点控制器只负责红点计时。
let focusWalkTarget: FocusTarget | null = null
let focusWalkDoneAt = 0
let stopControlStart: (() => void) | null = null
let stopHoloError: (() => void) | null = null
const danceRoutines = DANCE_ROUTINES
const danceActive = computed(() => rehearsalKind.value === 'dance')
const danceStatus = ref<{ name: string; move: string; index: number; total: number; bpm: number } | null>(null)
const musicVolume = ref(70)
const music = createStudioMusic()
let dancePlayer: DancePlayer | null = null
let aiBuffer = ''
let demoPreviousShot: StudioShot = 'wide'
let liveLineId = 0
let prepTimer: ReturnType<typeof setInterval> | null = null
let prepCloseTimer: ReturnType<typeof setTimeout> | null = null
let liveCloseTimer: ReturnType<typeof setTimeout> | null = null
let prepLineId = 0
let prepLoading = false
let prepStick = true
let prepAutoAt = 0

const director = createStudioDirector((shot) => {
  activeShot.value = shot
  activeCustomShotId.value = null
  scene?.setShot(shot, transition.value === 'smooth')
})
// 机位只由人手动切、cue 序列和排练/舞蹈的保存恢复决定。
const motionGate = createMotionGate()
const activeMotion = ref<MotionEvent | null>(null)

const currentShot = computed(() => shots.find((shot) => shot.id === activeShot.value) || shots[0])
const activeCustomShot = computed(() => customShots.value.find((s) => s.id === activeCustomShotId.value) || null)

const readout = computed(() => {
  const custom = activeCustomShot.value
  if (custom) {
    const index = customShots.value.findIndex((s) => s.id === custom.id) + 1
    return {
      number: 'C' + String(index).padStart(2, '0'),
      name: custom.name,
      english: 'CUSTOM ANGLE',
      total: Math.max(1, customShots.value.length),
    }
  }
  return { ...currentShot.value, total: shots.length }
})
const phase = computed(() => signalConnected.value ? store.state?.phase || 'prep' : 'demo')
const voiceUi = computed<{ label: string; kind: 'ok' | 'warn' | 'follower'; title: string }>(() => {
  if (voice.leader.value === false) {
    return { label: '只同步画面', kind: 'follower', title: '另一页正在直播，本页麦克风已关' }
  }
  const err = voice.micError.value.trim()
  if (err) return { label: '麦克风未开', kind: 'warn', title: '麦克风不可用：' + err }
  if (!voice.linkOk.value) {
    return { label: '语音连接中', kind: 'warn', title: '语音通道未连接，正在自动重连' }
  }
  if (signalConnected.value && phase.value === 'live' && !voice.micOn.value) {
    return { label: '麦克风已关', kind: 'warn', title: '本页麦克风已关闭' }
  }
  return { label: '语音就绪', kind: 'ok', title: '语音通道已连接' }
})

async function retryVoice() {
  if (voice.leader.value === false) return
  const ok = await voice.client.retry()
  if (!ok) return
  await voice.client.setMic(phase.value === 'live')
}

async function checkLeaderLoss() {
  if (voice.leader.value !== false) return
  try {
    const r = await fetch('/__health', { cache: 'no-store' })
    const d = await r.json()
    if (r.ok && d && d.leader === false) voice.client.reconnect()
  } catch {
    /* 健康检查失败：下一拍再试 */
  }
}

// ---------------------------------------------------------------- 演播室预设（L1 真源在服务端）
// 灯光 / 墙面氛围 / 内层世界 / 机位表 / 画框都不再存在浏览器里：真源是全局预设库，
// 场次只记「选了哪一套」。页面改一处就写回库；SSE 把新快照推回来时再对齐一次，
// 所以导演台改的、别的窗口改的，这里都会跟上。
const presetSnapshot = ref<StudioPresetSnapshot | null>(null)
const activePreset = computed(() => activePresetOf(presetSnapshot.value))
const presetOptions = computed(() => presetSnapshot.value?.presets ?? [])
/** 直播中（含暂停）锁住的分区：只放行内层世界与主播形象。服务端也强制同一口径。 */
function sectionLocked(section: string): boolean {
  return signalConnected.value && isLiveLocked(phase.value, section)
}
const presetsLocked = computed(() => signalConnected.value && isLivePhase(phase.value))
const presetNote = computed(() => (presetsLocked.value
  ? '直播中：只允许改内层世界与主播形象，其余已锁；换预设要等收播。'
  : ''))
let appliedPresetKey = ''

function applyPresetToScene(preset: StudioPreset) {
  lightMode.value = preset.light as StudioLight
  scene?.setLight(lightMode.value)
  wallId.value = preset.wall.id
  wallYaw.value = preset.wall.yaw
  wallCustomUrl.value = preset.wall.url ?? ''
  wallCustomName.value = ''
  applyWallChoice()
  // 预设指向一个不在世界库里的世界（被删、或旧内置 id）：清场，别让上一个世界留在台上。
  const wanted = (preset.holo ?? null) as HoloWorldId | null
  const holo = wanted && holoOptions.value.some((item) => item.id === wanted) ? wanted : null
  holoWorldId.value = holo
  holoWorldError.value = ''
  scene?.setHoloWorld(holo)
  customShots.value = preset.shots.map((shot) => ({ id: shot.id, name: shot.name, view: { ...shot.view } }))
  if (activeCustomShotId.value && !customShots.value.some((shot) => shot.id === activeCustomShotId.value)) {
    activeCustomShotId.value = null
  }
  wallArtImages.value = { ...preset.art }
  // 上一套留下的自定义画要撤掉，否则两套预设的画会叠在一起。
  for (const item of scene?.getWallArt() ?? []) {
    const url = wallArtImages.value[item.id]
    if (url) scene?.setWallArtImage(item.id, url)
    else scene?.resetWallArt(item.id)
  }
  applyCameraGuides()
}

/** 收下一份快照：校验不过就当没收到（宁可停在上一套，也不半新半旧）。 */
function adoptSnapshot(raw: unknown): boolean {
  const snapshot = sanitizeSnapshot(raw)
  if (!snapshot) return false
  presetSnapshot.value = snapshot
  // 世界先登记再判 holo：新建/改过参数的世界，这一帧就要能被认出来。
  const worldsKey = JSON.stringify(snapshot.holoWorlds)
  const worldsChanged = worldsKey !== appliedWorldsKey
  setCustomWorlds(snapshot.holoWorlds)
  holoOptions.value = holoWorldOptions()
  if (worldsChanged) {
    appliedWorldsKey = worldsKey
    scene?.refreshHoloWorld()
  }
  const preset = activePresetOf(snapshot)
  if (!preset) return false
  const key = JSON.stringify(preset)
  if (key === appliedPresetKey) return true
  appliedPresetKey = key
  applyPresetToScene(preset)
  return true
}

async function refreshPresets(): Promise<void> {
  try {
    const response = await fetch('/__studio', { cache: 'no-store' })
    if (!response.ok) return
    adoptSnapshot(await response.json())
  } catch {
    // 后端没起（纯前端开发）：保持出厂设置，不提示。
  }
}

/**
 * 保存被拒/网络失败后回到服务端已确认的预设。
 * 乐观修改后 appliedPresetKey 仍是上一次成功的 key，直接 refreshPresets 会被
 * adoptSnapshot 当成「没变」跳过；这里先作废旧 key 并立刻按已确认快照复位。
 */
function rollbackPreset() {
  const preset = activePreset.value
  if (preset) {
    appliedPresetKey = ''
    applyPresetToScene(preset)
    appliedPresetKey = JSON.stringify(preset)
  }
  void refreshPresets()
}

async function savePresetPatch(patch: StudioPresetPatch): Promise<boolean> {
  const preset = activePreset.value
  if (!preset) {
    notify('预设库还没连上，先等一下')
    return false
  }
  try {
    const response = await fetch('/__studio/preset', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'update', id: preset.id, patch }),
    })
    const data = await response.json().catch(() => ({} as Record<string, unknown>))
    if (!response.ok || data.ok !== true) {
      notify(typeof data.why === 'string' ? data.why : '没存上')
      rollbackPreset()
      return false
    }
    adoptSnapshot(data)
    return true
  } catch {
    notify('没存上：服务没应')
    rollbackPreset()
    return false
  }
}

/** 场次改选一套（直播中服务端会拒）。 */
async function selectPreset(id: string) {
  if (presetsLocked.value) {
    notify('直播中不能换预设')
    return
  }
  try {
    const response = await fetch('/__studio/select', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id }),
    })
    const data = await response.json().catch(() => ({} as Record<string, unknown>))
    if (!response.ok || data.ok !== true) {
      notify(typeof data.why === 'string' ? data.why : '没换成')
      return
    }
    adoptSnapshot(data)
    notify('已换预设：' + (activePreset.value?.name ?? id))
  } catch {
    notify('没换成：服务没应')
  }
}

function onPresetChange(event: Event) {
  const id = (event.target as HTMLSelectElement).value
  if (id) void selectPreset(id)
}

function onHoloChange(event: Event) {
  const id = (event.target as HTMLSelectElement).value
  selectHoloWorld(id ? (id as HoloWorldId) : null)
}

/** 图片先落站内 /media/，预设里只存地址（不再往 localStorage 塞 DataURL）。 */
async function uploadImage(dataUrl: string, name: string): Promise<string | null> {
  const comma = dataUrl.indexOf(',')
  const base64 = comma >= 0 ? dataUrl.slice(comma + 1) : dataUrl
  try {
    const response = await fetch('/__media', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, type: 'image/jpeg', data: base64 }),
    })
    const data = await response.json().catch(() => ({} as Record<string, unknown>))
    if (!response.ok || data.ok !== true || typeof data.url !== 'string') {
      notify(typeof data.why === 'string' ? data.why : '图片没传上去')
      return null
    }
    return data.url
  } catch {
    notify('图片没传上去：服务没应')
    return null
  }
}

/**
 * 一次性导入：重构前这些设置存在浏览器里。服务端这套预设还是出厂状态时导一次，
 * 导入完删掉旧键；服务端已经有人动过就不覆盖。
 */
async function migrateLegacyOnce(): Promise<void> {
  let storage: Storage | null = null
  try {
    storage = window.localStorage
  } catch {
    storage = null
  }
  if (!storage || legacyDone(storage)) return
  const preset = activePreset.value
  if (!preset) return // 预设库还没到：下次再试
  if (!isPresetUntouched(preset)) {
    markLegacyDone(storage)
    return
  }
  const legacy = readLegacyState(storage)
  if (legacyIsEmpty(legacy)) {
    markLegacyDone(storage)
    return
  }
  const art: Record<string, string> = {}
  for (const [id, value] of Object.entries(legacy.art)) {
    if (!value.startsWith('data:image/')) {
      art[id] = value
      continue
    }
    const url = await uploadImage(value, id.replace(/[^A-Za-z0-9_.-]/g, '_') + '.jpg')
    if (url) art[id] = url
  }
  const patch: StudioPresetPatch = {}
  if (legacy.shots.length) patch.shots = legacy.shots
  if (legacy.wall) patch.wall = legacy.wall
  if (legacy.holo) patch.holo = legacy.holo
  if (Object.keys(art).length) patch.art = art
  if (Object.keys(patch).length) await savePresetPatch(patch)
  markLegacyDone(storage)
}
/**
 * 命令边界：动作指令的唯一入口。来源只说明自己是谁，策略只有一份；
 * 被门禁挡下的指令会回报，不会出现「拿到 ok 却没有发生任何事」。
 */
const commandGate = createCommandGate()
watch(
  rehearsalActive,
  () => commandGate.update({ rehearsal: rehearsalActive.value }),
  { immediate: true },
)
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
// 玻璃屏顶部实时字幕：只显示王哥的语音转写（有 partial 中间态）。
// 半拍的回复是流式且确定性的，直接整段进对话记录，不在这里逐字滚动。
const caption = computed(() => liveCaption.value)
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
  const previous = liveLog.value[liveLog.value.length - 1]
  if (previous?.speaker === speaker && previous.text === value) return
  liveLog.value.push({ id: ++liveLineId, speaker, text: value })
  if (liveLog.value.length > 160) liveLog.value.splice(0, liveLog.value.length - 160)
}

function setShot(shot: StudioShot) {
  activeCustomShotId.value = null
  clearDeleteArm()
  director.manual(shot)
}

/**
 * 离开直播回到全景：这是唯一的收场规则。
 * 只在真的从 live 离开的那一刻生效 —— 准备/结束阶段的状态刷新、 SSE 重连都不能把
 * 手动选好的机位重置掉；动作序列持锁（held）或正在驱动表演时一律不碰。
 */
function settleShot(value: string, previous: string) {
  // 断线时 phase 会回落到 demo（signalConnected=false），那不是收场，不能动机位。
  if (previous !== 'live' || value === 'live' || value === 'demo') return
  if (performanceDriving || director.held) return
  if (director.focus === 'wide') return
  director.manual('wide')
}

/** 机位标记：内置机位 + 自定义机位一起画进场景。 */
function applyCameraGuides() {
  scene?.setCameraGuides(cameraGuidesOn.value, customShots.value.map((shot, index) => ({
    label: `C${String(index + 1).padStart(2, '0')} ${shot.name}`,
    view: shot.view,
  })))
}

function toggleCameraGuides() {
  cameraGuidesOn.value = !cameraGuidesOn.value
  applyCameraGuides()
}

/** 机位表写回预设库（真源在服务端，不再落 localStorage）。 */
function commitShots(): Promise<boolean> {
  return savePresetPatch({
    shots: customShots.value.map((shot) => ({ id: shot.id, name: shot.name, view: { ...shot.view } })),
  })
}

function newCustomShotId(): string {
  const uuid = typeof globalThis.crypto?.randomUUID === 'function' ? globalThis.crypto.randomUUID() : ''
  return 'custom-' + (uuid || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`)
}

function clearDeleteArm() {
  deleteArmedId.value = null
  if (deleteArmTimer) {
    clearTimeout(deleteArmTimer)
    deleteArmTimer = null
  }
}

// 两段式删除：第一次点只上膛，3 秒内再点才真删。
function requestDeleteShot(id: string) {
  if (sectionLocked('shots')) {
    notify('直播中机位表已锁')
    return
  }
  if (deleteArmedId.value === id) {
    deleteCustomShot(id)
    return
  }
  deleteArmedId.value = id
  if (deleteArmTimer) clearTimeout(deleteArmTimer)
  deleteArmTimer = setTimeout(() => {
    deleteArmedId.value = null
    deleteArmTimer = null
  }, 3000)
}

// 新增机位：先弹命名框，确定后再抓取当前视角存档。
function openCreateShot() {
  if (!scene) return
  if (sectionLocked('shots')) {
    notify('直播中机位表已锁')
    return
  }
  clearDeleteArm()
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
  if (sectionLocked('shots')) {
    notify('直播中机位表已锁')
    return
  }
  clearDeleteArm()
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
  void commitShots()
  clearDeleteArm()
  notify(`已用当前视角更新机位「${shot.name}」`)
}

function confirmShotName() {
  const dialog = shotNameDialog.value
  if (!dialog) return
  if (sectionLocked('shots')) {
    notify('直播中机位表已锁')
    shotNameDialog.value = null
    return
  }
  const name = (shotNameInput.value.trim() || dialog.name).slice(0, MAX_NAME)
  if (dialog.mode === 'create') {
    if (!scene) return
    if (customShots.value.length >= MAX_SHOTS) {
      notify(`最多保存 ${MAX_SHOTS} 个自定义机位`)
      shotNameDialog.value = null
      return
    }
    const view = scene.getView()
    const id = newCustomShotId()
    customShots.value = [...customShots.value, { id, name, view }]
    void commitShots()
    activeCustomShotId.value = id
    clearDeleteArm()
    notify(`已保存机位「${name}」`)
  } else if (dialog.id) {
    customShots.value = customShots.value.map((s) => (s.id === dialog.id ? { ...s, name } : s))
    void commitShots()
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
  clearDeleteArm()
  scene.applyView(shot.view, transition.value === 'smooth')
  settingsOpen.value = false
}

function deleteCustomShot(id: string) {
  const shot = customShots.value.find((s) => s.id === id)
  if (!shot) return
  const wasActive = activeCustomShotId.value === id
  const fallback = activeShot.value
  customShots.value = customShots.value.filter((s) => s.id !== id)
  clearDeleteArm()
  void commitShots()
  if (wasActive) {
    // 删掉的只是自定义视角：镜头要回落到删除前选中的内置机位，不能停在已删除的构图上。
    activeCustomShotId.value = null
    setShot(fallback)
  }
  notify(`已删除机位「${shot.name}」`)
}

// ---------------------------------------------------------------- 排练
// 设置菜单里那几段「不是直播、只为观察」的编排：表情 / 节目 / 步态 / 舞蹈。
//
// 四类互斥：每段都在直接写人物的动作层（步态、手势、表情、舞蹈），叠着跑会
// 互相抢权重。启动前先把上一段收干净 —— 规则在 studio-rehearsal.ts 里只写一次。
// 排练期间 rehearsalActive 同时挡住 DSH 的 motion、语音回合和点击焦点。

/** 把一段排练收干净（不负责清 rehearsalKind，调用方决定顺序）。 */
function teardownRehearsal(kind: RehearsalKind) {
  if (kind === 'dance') {
    const player = dancePlayer
    dancePlayer = null
    player?.stop()
    danceStatus.value = null
    music.stop()
    scene?.setAvatarDance(null)
    scene?.setDanceFraming(false)
    scene?.setAvatarPhase('listening')
    return
  }
  performance?.stop()
  performanceContext = null
  scene?.setAvatarMotion(null)
  scene?.setAvatarLevel(0)
  scene?.setAvatarPhase('listening')
  restoreDemoState()
}

/** 启动一段排练：先收掉上一段。返回 false 表示这一段已经在跑（不重入）。 */
function beginRehearsal(kind: RehearsalKind): boolean {
  const plan = planRehearsalStart(rehearsalKind.value, kind)
  if (plan.noop) return false
  rehearsalKind.value = null
  if (plan.previous) teardownRehearsal(plan.previous)
  rehearsalKind.value = kind
  return true
}

function stopRehearsal() {
  const kind = rehearsalKind.value
  if (!kind) return
  rehearsalKind.value = null
  teardownRehearsal(kind)
}

/** 演练一项：表情/视线/体态直接写场景，走位/姿态/手势/机位交给动作队列。 */
function applyDrill(drill: Drill) {
  if (!scene) return
  // 排练是"占用者"，但同样经过门禁：这样"谁能动"只有一处判断，
  // 而不是 SSE 一套、排练一套。
  const verdict = commandGate.run('rehearsal', () => { applyDrillBody(drill) })
  if (!verdict.ok) notify(describeReject(verdict.reason))
}

function applyDrillBody(drill: Drill) {
  if (!scene) return
  if (drill.cue) {
    // 队列本身就是「一次一段」：execute 会顶掉上一段，不会叠着跑。
    startPerformance(drill.cue, null)
    return
  }
  const look = drill.look
  if (!look) return
  if (look.mood || look.head || look.arms !== undefined || look.smile !== undefined || look.brows !== undefined) {
    scene.setAvatarMotion({
      mood: look.mood || 'neutral',
      head: look.head || 'neutral',
      arms: look.arms ?? 0.3,
      smile: look.smile ?? 0.2,
      brows: look.brows ?? 0.05,
      reason: drill.name,
    })
  } else {
    scene.setAvatarMotion(null)
  }
  if (look.phase) scene.setAvatarPhase(look.phase)
  if (look.level !== undefined) scene.setAvatarLevel(look.level)
}

function startDemo() {
  if (!beginRehearsal('drill')) return
  endFocus()
  demoPreviousShot = activeShot.value
  settingsOpen.value = false
  setShot('wide')
}

/**
 * 动作指令被门禁挡下时回报给下发端，MCP 才能知道指令没有生效。
 */
function reportCommandRejected(event: MotionEvent, reason: RejectReason | null) {
  void fetch('/__performance/ack', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      session_id: event.session_id || '',
      turn_id: event.turn_id || 0,
      status: 'rejected',
      action: '',
      index: 0,
      position: {},
      reason: describeReject(reason),
    }),
  }).catch(() => {})
}

/**
 * 把数字人的实时状态推给后端，供 MCP 的 avatar_status 读"现在在干什么"。
 * 只在模式变化时推（很少），不做心跳轮询。
 */
function publishAvatarState() {
  if (!scene) return
  const state = scene.avatarState()
  commandGate.update({ ready: state.ready })
  // 模型加载失败：如实反映在页面上，而不是只留 console 里一条 error 让舞台空转。
  if (state.loadError) {
    if (avatarLoadError.value !== state.loadError) {
      avatarLoadError.value = state.loadError
      notify('形象加载失败：' + state.loadError)
    }
  } else if (avatarLoadError.value) {
    avatarLoadError.value = ''
  }
  void fetch('/__motion/state', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(state),
  }).catch(() => {})
}

function onPerformanceEvent(event: PerformanceEvent) {
  const terminal = event.status === 'done' || event.status === 'stopped' || event.status === 'failed'
  // 动作导演跑序列期间持有导播台；结束后释放。
  performanceDriving = !terminal
  if (terminal) director.release()
  if (terminal && focusWalkTarget) focusWalkDoneAt = window.performance.now()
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

// ---------------------------------------------------------------- 准备屏
// 准备阶段只有王哥和导演。对话落在悬浮屏里，开播后屏自动收起。
async function loadPrep(reset = false) {
  if (prepLoading) return
  prepLoading = true
  try {
    if (reset) {
      prepLines.value = []
      prepLast.value = 0
      prepStick = true
    }
    const since = reset ? 0 : prepLast.value
    const response = await fetch('/__prep?since=' + since, { cache: 'no-store' })
    if (!response.ok) return
    const data = await response.json() as { rows?: Array<{ who?: string; text?: string; t?: number }>; last?: number }
    const rows = Array.isArray(data.rows) ? data.rows : []
    for (const row of rows) {
      const text = String(row?.text || '').trim()
      if (!text) continue
      prepLines.value.push({ id: ++prepLineId, who: String(row?.who || '王哥'), text })
      if (String(row?.who || '') === '导演') prepPending.value = false
      const at = Number(row?.t || 0)
      if (at > prepLast.value) prepLast.value = at
    }
    const last = Number(data.last || 0)
    if (last > prepLast.value) prepLast.value = last
    if (prepLines.value.length > 160) prepLines.value.splice(0, prepLines.value.length - 160)
    if (reset) {
      prepPending.value = prepLines.value[prepLines.value.length - 1]?.who === '王哥'
    }
    void prepToBottom(reset)
  } catch {
    /* 网络抖一下不打断对词 */
  } finally {
    prepLoading = false
  }
}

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
  if (Date.now() - prepAutoAt < 120) return
  prepStick = el.scrollHeight - el.scrollTop - el.clientHeight < 48
}

async function submitPrep() {
  const text = prepInput.value.trim()
  if (!text || prepSending.value || prepBusy.value || phase.value !== 'prep') return
  prepErr.value = ''
  prepPending.value = true
  prepSending.value = true
  try {
    const response = await fetch('/__prep', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ who: '王哥', text, kind: 'text' }),
    })
    const data = await response.json().catch(() => ({} as { ok?: boolean; why?: string }))
    if (!response.ok || !data.ok) {
      prepPending.value = false
      prepErr.value = data.why || '没发出去'
      return
    }
    prepInput.value = ''
    void loadPrep()
  } catch (cause) {
    prepPending.value = false
    prepErr.value = '没发出去：' + (cause instanceof Error ? cause.message : '服务没应')
  } finally {
    prepSending.value = false
  }
}

function onPrepEnter(event: KeyboardEvent) {
  if (event.isComposing) return
  event.preventDefault()
  void submitPrep()
}

async function startLive() {
  if (goBusy.value || phase.value !== 'prep') return
  goBusy.value = true
  goErr.value = ''
  try {
    const response = await fetch('/__phase', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ phase: 'live' }),
    })
    const data = await response.json().catch(() => ({} as { ok?: boolean; why?: string }))
    if (!response.ok || !data.ok) goErr.value = data.why || '没开成'
  } catch (cause) {
    goErr.value = '没开成：' + (cause instanceof Error ? cause.message : '服务没应')
  } finally {
    goBusy.value = false
  }
}

// ---------------------------------------------------------------- 快捷层：暂停 / 收播
// 机位之外，直播中只留两件安全的事：暂停/继续、收播。
// 收播要跑一次总结（实测 9~14 秒），所以做成两段式上膛：3 秒内再点一次才真收。
const phaseBusy = ref(false)
const endArmed = ref(false)
let endArmTimer: ReturnType<typeof setTimeout> | null = null

function clearEndArm() {
  endArmed.value = false
  if (endArmTimer) {
    clearTimeout(endArmTimer)
    endArmTimer = null
  }
}

async function postPhase(next: 'live' | 'pause' | 'end') {
  if (phaseBusy.value) return
  phaseBusy.value = true
  try {
    const response = await fetch('/__phase', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ phase: next }),
    })
    const data = await response.json().catch(() => ({} as { ok?: boolean; why?: string }))
    if (!response.ok || !data.ok) notify(data.why || '没切成')
  } catch (cause) {
    notify('没切成：' + (cause instanceof Error ? cause.message : '服务没应'))
  } finally {
    phaseBusy.value = false
  }
}

function togglePause() {
  if (phase.value === 'live') void postPhase('pause')
  else if (phase.value === 'pause') void postPhase('live')
}

function requestEnd() {
  if (phaseBusy.value) return
  if (endArmed.value) {
    clearEndArm()
    void postPhase('end')
    return
  }
  endArmed.value = true
  if (endArmTimer) clearTimeout(endArmTimer)
  endArmTimer = setTimeout(() => {
    endArmed.value = false
    endArmTimer = null
  }, 3000)
}

function startPrepPoll() {
  if (prepTimer) return
  prepTimer = setInterval(() => {
    if (phase.value === 'prep') void loadPrep()
  }, 1600)
}

function stopPrepPoll() {
  if (!prepTimer) return
  clearInterval(prepTimer)
  prepTimer = null
}

// 阶段/连接变了就同步悬浮屏：准备进、直播出。场次重开时自动重新展开。
function syncPrepScreen(immediate = false) {
  const on = signalConnected.value && phase.value === 'prep' && !prepDismissed.value
  if (on) {
    if (prepCloseTimer) {
      clearTimeout(prepCloseTimer)
      prepCloseTimer = null
    }
    const fresh = !prepScreenOn.value
    prepScreenOn.value = true
    scene?.setGlassScreen(true, immediate)
    if (fresh) {
      void loadPrep(true)
      void prepToBottom(true)
    }
    startPrepPoll()
    return
  }
  scene?.setGlassScreen(false)
  stopPrepPoll()
  if (!prepScreenOn.value) return
  if (prepCloseTimer) clearTimeout(prepCloseTimer)
  prepCloseTimer = setTimeout(() => {
    prepScreenOn.value = false
    prepCloseTimer = null
    // 动画可能因为切后台停在半路：到点强制落到最终态，别留一块残影。
    scene?.setGlassScreen(false, true)
  }, 900)
}

// 王哥点屏上的 × 手动收起对词屏：记下 dismissed，底部 dock 亮出「对词」入口重新展开。
function dismissPrepScreen() {
  prepDismissed.value = true
  syncPrepScreen()
}

function reopenPrepScreen() {
  prepDismissed.value = false
  prepScreenOn.value = true
  scene?.setGlassScreen(true)
  void loadPrep(true)
  void prepToBottom(true)
  startPrepPoll()
}

// 把 340x534 的内容平面映射到 3D 屏前表面的四个投影角点。
// 这不是简单的 translate+scale：透视投影下四角不构成矩形，必须用 matrix3d 做单应变换，
// 内容才会跟着屏一起“斜过去”，而不是始终正对镜头浮在界面上。
function glassQuadMatrix(w: number, h: number, points: Array<{ x: number; y: number }>): string {
  const [p0, p1, p2, p3] = points
  const x0 = p0.x, y0 = p0.y
  const x1 = p1.x, y1 = p1.y
  const x2 = p2.x, y2 = p2.y
  const x3 = p3.x, y3 = p3.y
  const dx1 = x1 - x2
  const dx2 = x3 - x2
  const dx3 = x0 - x1 + x2 - x3
  const dy1 = y1 - y2
  const dy2 = y3 - y2
  const dy3 = y0 - y1 + y2 - y3
  let a = 0, b = 0, c = 0, d = 0, e = 0, f = 0, g = 0, k = 0
  if (Math.abs(dx3) < 1e-8 && Math.abs(dy3) < 1e-8) {
    a = x1 - x0
    b = x3 - x0
    c = x0
    d = y1 - y0
    e = y3 - y0
    f = y0
  } else {
    const det = dx1 * dy2 - dx2 * dy1
    if (Math.abs(det) < 1e-8) return ''
    g = (dx3 * dy2 - dx2 * dy3) / det
    k = (dx1 * dy3 - dx3 * dy1) / det
    a = x1 - x0 + g * x1
    b = x3 - x0 + k * x3
    c = x0
    d = y1 - y0 + g * y1
    e = y3 - y0 + k * y3
    f = y0
  }
  const m11 = a / w
  const m12 = b / h
  const m13 = c
  const m21 = d / w
  const m22 = e / h
  const m23 = f
  const m31 = g / w
  const m32 = k / h
  return `matrix3d(${m11}, ${m21}, 0, ${m31}, ${m12}, ${m22}, 0, ${m32}, 0, 0, 1, 0, ${m13}, ${m23}, 0, 1)`
}

// 把 DOM 内容贴到 3D 屏前表面；收屏时同步裁切，文字不会先于玻璃消失。
// 准备对词屏与直播对话屏共用同一块 3D 玻璃，这里只按传入的 DOM 元素贴合。
function syncGlassDom(el: HTMLElement | null) {
  if (!el) return
  const quad = scene?.getGlassScreenQuad()
  if (!quad) {
    el.style.visibility = 'hidden'
    return
  }
  const transform = glassQuadMatrix(340, 534, quad.points)
  if (!transform) {
    el.style.visibility = 'hidden'
    return
  }
  el.style.visibility = 'visible'
  el.style.transform = transform
  el.style.clipPath = `inset(0 0 ${Math.max(0, Math.min(100, (1 - quad.clip) * 100))}% 0)`
  el.style.opacity = String(Math.min(1, Math.max(0, quad.clip * quad.clip * 1.35)))
  el.style.pointerEvents = quad.clip > 0.55 ? 'auto' : 'none'
}

async function liveToBottom(force = false) {
  await nextTick()
  const el = liveLogEl.value
  if (!el) return
  if (!force && !liveStick) return
  const last = el.lastElementChild as HTMLElement | null
  if (!force && last && last.offsetHeight > el.clientHeight * 0.6) {
    const top = last.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop
    el.scrollTop = Math.max(0, top - 8)
  } else {
    el.scrollTop = el.scrollHeight
  }
  liveAutoAt = Date.now()
}

function onLiveScroll() {
  const el = liveLogEl.value
  if (!el) return
  if (Date.now() - liveAutoAt < 120) return
  liveStick = el.scrollHeight - el.scrollTop - el.clientHeight < 48
}

async function syncLiveHistory() {
  // 每次打开玻璃屏都从服务端拉一份完整历史（落盘 audio.jsonl），
  // 这样刷新页面 / 断线重连后，内存里丢掉的对话也能恢复出来。
  try {
    const response = await fetch('/__transcript', { cache: 'no-store' })
    if (!response.ok) return
    const data = await response.json() as { lines?: { t: number; speaker: string; text: string }[] }
    const remote = data.lines || []
    const remoteKeys = new Set(remote.map((l) => `${l.speaker}\u0000${l.text}`))
    // 服务端历史为权威，先整体替换；再把内存里「还没落盘」的新句补回末尾，避免竞态丢句。
    const pending = liveLog.value.filter((l) => !remoteKeys.has(`${l.speaker}\u0000${l.text}`))
    liveLog.value = [
      ...remote.map((l) => ({ id: ++liveLineId, speaker: l.speaker, text: l.text })),
      ...pending,
    ]
    void liveToBottom(true)
  } catch {
    /* 拉不到历史就用内存里已有的 */
  }
}

function openLiveScreen() {
  if (liveCloseTimer) {
    clearTimeout(liveCloseTimer)
    liveCloseTimer = null
  }
  liveScreenOn.value = true
  scene?.setGlassScreen(true)
  void syncLiveHistory()
  nextTick(() => {
    liveInputEl.value?.focus()
    void liveToBottom(true)
  })
}

function closeLiveScreen() {
  if (!liveScreenOn.value) return
  if (!prepScreenOn.value) scene?.setGlassScreen(false)
  if (liveCloseTimer) clearTimeout(liveCloseTimer)
  liveCloseTimer = setTimeout(() => {
    liveScreenOn.value = false
    liveCloseTimer = null
    // 动画可能因为切后台停在半路：到点强制落到最终态，别留一块残影。
    if (!prepScreenOn.value) scene?.setGlassScreen(false, true)
  }, 900)
}

function toggleLiveScreen() {
  if (liveScreenOn.value) closeLiveScreen()
  else openLiveScreen()
}

function submitLiveInput() {
  const text = liveInput.value.trim()
  if (!text) return
  liveErr.value = ''
  const ok = voice.client.sayText(text)
  if (!ok) {
    liveErr.value = '没发出去：语音通道未就绪'
    return
  }
  liveInput.value = ''
  // 本地立即回显王哥这句；服务端转写回来若连续相同会去重。
  pushLiveLine('王哥', text)
  void liveToBottom(true)
}

watch([() => liveLog.value.length], () => {
  if (!liveScreenOn.value) return
  // 新内容固化后永远停在最底（即使刚才往上翻过历史）。
  liveStick = true
  void liveToBottom(true)
})

function restoreDemoState() {
  activeShot.value = demoPreviousShot
  activeCustomShotId.value = null
  scene?.setShot(demoPreviousShot, transition.value === 'smooth')
  scene?.setAvatarGaze('camera')
}

// ---------------------------------------------------------------- 暖场舞蹈
// 音乐时钟是主时钟：每帧把当前拍数喂给播放器，播放器返回这一步该摆的动作。
// 舞蹈只驱动动作与音乐，不切机位：镜头保持在开跳时的那一档，由操作员或 cue 决定。
// 唯一的镜头动作是 setDanceFraming：把 ai 特写临时放成全身取景（不改变当前机位）。
async function startDance(id: string) {
  const routine = DANCE_ROUTINES.find((item) => item.id === id)
  if (!routine || !scene) return
  // 换曲子 = 换一段编排：舞蹈的「段」是曲目，不是 dance 这个类别，所以要先收再起。
  if (rehearsalKind.value === 'dance') stopRehearsal()
  if (!beginRehearsal('dance')) return
  endFocus()
  settingsOpen.value = false
  scene.setAvatarPhase('idle')
  scene.setAvatarMotion(null)
  scene.setDanceFraming(true)
  danceStatus.value = { name: routine.name, move: '', index: 0, total: routine.steps.length, bpm: routine.bpm }
  await music.load({ url: routine.track, bpm: routine.bpm, offset: routine.offset })
  // 音乐载入期间可能已经被停掉/换段：别再把播放器装上。
  if (rehearsalKind.value !== 'dance') return
  dancePlayer = createDancePlayer(routine, {
    onEvent: (event) => {
      if (event.status === 'done' || event.status === 'stopped') {
        finishDance()
        return
      }
      if (event.status === 'step' && event.step) {
        danceStatus.value = {
          name: routine.name,
          move: DANCE_MOVE_LABELS[event.step.move],
          index: event.index + 1,
          total: event.total,
          bpm: routine.bpm,
        }
      }
    },
  })
  dancePlayer.start()
  await music.play()
}

// 曲子跳完（或被停掉）：走统一的收尾路径，当前机位不动。
function finishDance() {
  if (rehearsalKind.value !== 'dance') return
  stopRehearsal()
}

function applyMusicVolume() {
  music.setVolume(musicVolume.value / 100)
}

// ---------------------------------------------------------------- 指针焦点
// 鼠标下的物件 → 身体朝向 + 视线。物件表和锚点在场景里登记，这里只负责接线与仲裁：
// 表演 / 排练 / 舞蹈期间让位；机位切换不能盖掉正在进行的聚焦。

function focusBlocked(): boolean {
  if (!scene || !focus || rehearsalActive.value) return true
  // 走位/等待可以被点击打断；鞠躬/行礼/手势等一次性动作用 canInterrupt 挡住。
  const state = performance?.getState()
  return state?.status === 'running' && !performance?.canInterrupt()
}

function endFocus(snap = true, restoreGaze = true) {
  focusWalkTarget = null
  focusWalkDoneAt = 0
  focus?.abort()
  // 表演/舞蹈接管时不要回写站姿或视线：下一帧就有别的动作在写，回写会盖掉它。
  if (snap && focusOwned && scene) {
    const avatar = scene.getAvatarPose()
    scene.setAvatarTransform(avatar.position, focusHomeYaw)
    focusTurn?.cancel(focusHomeYaw)
  } else {
    focusTurn?.cancel(focusBodyYaw)
  }
  focusOwned = false
  focusReturning = false
  focusAimId = null
  if (restoreGaze) scene?.setAvatarGaze('camera')
  scene?.showFocusRing(null, 0)
}

function startFocusWalk(target: FocusTarget) {
  if (!performance || !scene) return
  endFocus(false, false)
  // 先停旧表演（若有），再挂新目标：stop 的 stopped 事件不能把新走位的红点计时提前打开。
  performance.stop()
  performanceContext = null
  focusWalkTarget = target
  focusWalkDoneAt = 0
  scene.showFocusRing(target.anchor, 1)
  // 直播中点击物件 = 一次「去找它」的镜头：切到环视跟拍，人在画面里始终有位置。
  // 其他阶段只走位、不切机位（准备阶段的悬浮对词屏按 wide 构图摆的，保持 wide）。
  if (phase.value === 'live' && activeShot.value !== 'orbit') setShot('orbit')
  performance.execute([
    { action: 'walk_focus', focus: target.id },
    // 走到位置后转身面向观众；物件只留红点标记，不让人背对镜头站住。
    { action: 'face', target: 'audience' },
  ])
}

/** 外部动作/阶段切换接管时，只收红点，不动身体（身体归新的表演）。 */
function clearFocusWalk() {
  focusWalkTarget = null
  focusWalkDoneAt = 0
  scene?.showFocusRing(null, 0)
}

function onScenePointerDown(event: PointerEvent) {
  focusDown = { x: event.clientX, y: event.clientY, at: window.performance.now() }
}

function onScenePointerUp(event: PointerEvent) {
  const down = focusDown
  focusDown = null
  if (!down || !scene || !focus || focusBlocked()) return
  const moved = Math.hypot(event.clientX - down.x, event.clientY - down.y)
  if (moved > DEFAULT_FOCUS_SETTINGS.clickSlopPx) return
  if (window.performance.now() - down.at > DEFAULT_FOCUS_SETTINGS.clickMaxMs) return
  // 直播阶段点数字人 → 弹出/收起对话屏（对话记录 + 文字输入），不抢聚焦转身。
  if (phase.value === 'live' && scene.pickAvatar(event.clientX, event.clientY)) {
    toggleLiveScreen()
    return
  }
  // 对话屏展开时点空白 → 收起。
  if (liveScreenOn.value) {
    closeLiveScreen()
    return
  }
  const hit = scene.pickFocus(event.clientX, event.clientY)
  if (!hit) {
    // 点空白：停掉走位，原地站。
    if (focusWalkTarget) performance?.stop()
    endFocus()
    return
  }
  // 任何阶段点物件：走过去 → 面向 → 站住（机位切换仍只在直播阶段自动发生）。
  startFocusWalk(hit)
}

function updateFocus(now: number, delta: number) {
  if (!scene || !focus) return
  if (focusBlocked()) {
    if (focusOwned || focusWalkTarget) endFocus(false, false)
    else focus.abort()
    return
  }
  if (focusWalkTarget) {
    const target = focusWalkTarget
    const running = performance?.getState().status === 'running'
    if (!running && !focusWalkDoneAt) focusWalkDoneAt = now
    const holdUntil = focusWalkDoneAt + DEFAULT_FOCUS_SETTINGS.holdMs
    const alpha = !focusWalkDoneAt
      ? 1
      : now < holdUntil
        ? 1
        : Math.max(0, 1 - (now - holdUntil) / DEFAULT_FOCUS_SETTINGS.fadeMs)
    scene.showFocusRing(target.anchor, alpha)
    if (alpha <= 0) {
      focusWalkTarget = null
      focusWalkDoneAt = 0
      scene.showFocusRing(null, 0)
    }
    return
  }
  const snapshot = focus.update(now)
  const target = snapshot.targetId ? focusTargets.get(snapshot.targetId) ?? null : null
  const avatar = scene.getAvatarPose()

  if (snapshot.phase === 'active' && target) {
    const fresh = !focusOwned
    if (fresh) {
      focusOwned = true
      focusHomeYaw = avatar.yaw
      focusBodyYaw = avatar.yaw
      focusAimId = null
      focusTurn?.cancel(avatar.yaw)
    }
    focusReturning = false
    if (focusAimId !== target.id) {
      const pose = focusPoseFor(target, avatar.position, DEFAULT_FOCUS_SETTINGS, focusHomeYaw)
      focusAimId = target.id
      focusTurnTarget = pose.bodyYaw
      // 一次新的聚焦先留预备给视线；中途换目标不留，免得顿一下。
      focusTurn?.aim(focusBodyYaw, pose.bodyYaw, { anticipate: fresh })
    }
    const frame = focusTurn?.update(delta)
    if (frame) {
      focusBodyYaw = frame.yaw
      focusTurnFrame = { phase: frame.phase, rate: frame.rate, progress: frame.progress, active: frame.active }
    }
    scene.setAvatarTransform(avatar.position, focusBodyYaw)
    scene.setAvatarLookAt(target.anchor)
    scene.showFocusRing(target.anchor, snapshot.alpha)
    return
  }

  if (snapshot.phase === 'releasing' && target) {
    if (!focusReturning) {
      focusReturning = true
      focusAimId = null
      scene.setAvatarGaze('camera')
      focusTurn?.aim(focusBodyYaw, focusHomeYaw, {
        anticipate: false,
        returning: true,
      })
    }
    const frame = focusTurn?.update(delta)
    if (frame) {
      focusBodyYaw = frame.yaw
      focusTurnFrame = { phase: frame.phase, rate: frame.rate, progress: frame.progress, active: frame.active }
    }
    scene.setAvatarTransform(avatar.position, focusBodyYaw)
    scene.showFocusRing(target.anchor, snapshot.alpha)
    return
  }

  // 淡出结束后身体可能还在回正：继续走 turn，直到真正到位。
  if (focusOwned) {
    const frame = focusTurn?.update(delta)
    if (frame) {
      focusBodyYaw = frame.yaw
      focusTurnFrame = { phase: frame.phase, rate: frame.rate, progress: frame.progress, active: frame.active }
    }
    scene.setAvatarTransform(avatar.position, focusBodyYaw)
    if (!focusTurn?.isActive()) {
      focusOwned = false
      focusReturning = false
      focusAimId = null
    }
  }
  scene.showFocusRing(null, 0)
}

function performanceLoop(now: number) {
  const delta = performanceLast ? Math.min(0.05, (now - performanceLast) / 1000) : 0
  performanceLast = now
  performance?.update(delta)
  updateFocus(now, delta)
  if (danceActive.value && dancePlayer) {
    const dance = dancePlayer.update(music.beat())
    scene?.setAvatarDance(dance)
    if (!dance) finishDance()
  }
  if (prepScreenOn.value) syncGlassDom(prepScreenEl.value)
  if (liveScreenOn.value) syncGlassDom(liveScreenEl.value)
  performanceFrame = requestAnimationFrame(performanceLoop)
}

function lightSwatchOf(id: StudioLight): string {
  return lightModes.find((item) => item.id === id)?.color ?? 'transparent'
}

function onLightChange(event: Event) {
  const id = (event.target as HTMLSelectElement).value as StudioLight
  if (id) selectLight(id)
}

const avatarModelHint = computed(() => avatarModels.find((item) => item.id === avatarModel.value)?.hint ?? '')

function onAvatarModelChange(event: Event) {
  const id = (event.target as HTMLSelectElement).value as AvatarModel
  if (id) setAvatarModel(id)
}

function selectLight(id: StudioLight) {
  if (sectionLocked('light')) {
    notify('直播中灯光已锁')
    return
  }
  lightMode.value = id
  scene?.setLight(id)
  void savePresetPatch({ light: id })
}

/** 墙面写回预设库（真源在服务端，不再落 localStorage）。 */
function commitWall(): Promise<boolean> {
  const wall: StudioWall = { id: wallId.value, yaw: wallYaw.value }
  if (wallId.value === 'custom' && wallCustomUrl.value) wall.url = wallCustomUrl.value
  return savePresetPatch({ wall })
}

// 场景建好后把当前氛围贴回去（预设走静态路径，刷新后仍然有效）。
function applyWallChoice() {
  const preset = wallPresets.find((item) => item.id === wallId.value)
  const url = wallId.value === 'custom' ? (wallCustomUrl.value || null) : (preset?.url ?? null)
  scene?.setWallBackdrop(url, { yaw: wallYaw.value })
}

function selectWall(id: string) {
  if (sectionLocked('wall')) {
    notify('直播中墙面已锁')
    return
  }
  wallId.value = id
  wallCustomName.value = ''
  if (id !== 'custom') wallCustomUrl.value = ''
  applyWallChoice()
  void commitWall()
}

function selectHoloWorld(id: HoloWorldId | null) {
  holoWorldId.value = id
  holoWorldError.value = ''
  scene?.setHoloWorld(id)
  // 内层世界是直播中唯一放行的演播室项：换它不会让画面跳。
  void savePresetPatch({ holo: id })
}

let wallYawTimer: ReturnType<typeof setTimeout> | null = null

function onWallYawInput(event: Event) {
  if (sectionLocked('wall')) return
  const degrees = Number((event.target as HTMLInputElement).value)
  wallYaw.value = ((degrees % 360) / 360 + 1) % 1
  scene?.setWallYaw(wallYaw.value)
  // 拖滑杆时先只动画面，停下来再写回预设库。
  if (wallYawTimer) clearTimeout(wallYawTimer)
  wallYawTimer = setTimeout(() => {
    wallYawTimer = null
    void commitWall()
  }, 500)
}

function openWallUpload() {
  if (sectionLocked('wall')) {
    notify('直播中墙面已锁')
    return
  }
  wallUploadEl.value?.click()
}

async function onWallUpload(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  // 清空 value，同一张图连选两次也会触发 change。
  input.value = ''
  if (!file) return
  if (sectionLocked('wall')) {
    notify('直播中墙面已锁')
    return
  }
  try {
    const dataUrl = await compressImage(file)
    const url = await uploadImage(dataUrl, file.name.replace(/[^A-Za-z0-9_.-]/g, '_') || 'wall.jpg')
    if (!url) return
    wallId.value = 'custom'
    wallCustomUrl.value = url
    wallCustomName.value = file.name
    // 贴法由场景按图片比例判断，这里只负责把图递过去。
    applyWallChoice()
    void commitWall()
  } catch {
    notify('图片读取失败')
  }
}

// 拖拽换图：把文件压成 DataURL（localStorage 有配额，最长边压到 1400px）。
function compressImage(file: File, maxDim = 1400): Promise<string> {
  return new Promise((resolve, reject) => {
    const img = new Image()
    const objectUrl = URL.createObjectURL(file)
    img.onload = () => {
      URL.revokeObjectURL(objectUrl)
      const scale = Math.min(1, maxDim / Math.max(img.naturalWidth, img.naturalHeight))
      const canvas = document.createElement('canvas')
      canvas.width = Math.max(1, Math.round(img.naturalWidth * scale))
      canvas.height = Math.max(1, Math.round(img.naturalHeight * scale))
      const ctx = canvas.getContext('2d')
      if (!ctx) { reject(new Error('Canvas 2D is unavailable')); return }
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
      resolve(canvas.toDataURL('image/jpeg', 0.88))
    }
    img.onerror = () => { URL.revokeObjectURL(objectUrl); reject(new Error('图片读取失败')) }
    img.src = objectUrl
  })
}

function onWallArtDragOver(event: DragEvent) {
  const types = event.dataTransfer?.types
  if (!scene || !types || !Array.from(types).includes('Files')) return
  event.preventDefault()
  event.dataTransfer.dropEffect = 'copy'
  const hit = scene.pickFocus(event.clientX, event.clientY)
  scene.setWallArtHighlight(hit?.kind === 'art' ? hit.id : null, true)
}

function onWallArtDragLeave() {
  scene?.setWallArtHighlight(null, false)
}

async function onWallArtDrop(event: DragEvent) {
  event.preventDefault()
  scene?.setWallArtHighlight(null, false)
  const file = event.dataTransfer?.files?.[0]
  if (!file || !file.type.startsWith('image/')) return
  const hit = scene?.pickFocus(event.clientX, event.clientY)
  if (!hit || hit.kind !== 'art') return
  if (sectionLocked('art')) {
    notify('直播中画框已锁')
    return
  }
  try {
    const dataUrl = await compressImage(file)
    const url = await uploadImage(dataUrl, file.name.replace(/[^A-Za-z0-9_.-]/g, '_') || 'art.jpg')
    if (!url) return
    scene?.setWallArtImage(hit.id, url)
    wallArtImages.value = { ...wallArtImages.value, [hit.id]: url }
    void savePresetPatch({ art: { ...wallArtImages.value } })
  } catch {
    // 图片读取失败静默忽略。
  }
}

// 天空：拉 /__sky（位置由后端固定，默认深圳），喂给场景。
// 天气带缓存，刷新间隔大于缓存 TTL 即可；不做浏览器定位。
async function fetchSky() {
  try {
    const res = await fetch('/__sky', { cache: 'no-store' })
    if (!res.ok) return
    const data = await res.json() as import('@/lib/studio-sky').SkyData
    scene?.setSky(data)
  } catch {
    // 拉不到就保持默认晴天，不打断页面。
  }
}

// 中区（主画面）现在显示什么：媒体 > 标题卡 > PerfXLab Logo。
const centerZoneLabel = computed(() => {
  const media = store.state?.media
  if (signalConnected.value && media?.url && (media.kind === 'image' || media.kind === 'video')) return '主画面 · 媒体'
  if (signalConnected.value && store.state?.title) return '主画面 · 标题卡'
  return 'PerfXLab Logo'
})

// 各窗口槽位现在显示什么：窗口标题只作辅助信息，太长就靠 CSS 省略。
function windowSlotLabel(slot: WindowSlot) {
  if (!appWindowOn[slot]) return 'PerfXLab Logo'
  const label = appWindowLabel[slot]
  return label && label !== '应用窗口' ? `应用窗口 · ${label}` : '应用窗口'
}

/** 换形象模型：热换（释放旧模型、原地挂新的），不刷新页面。 */
function setAvatarModel(id: AvatarModel) {
  if (id === avatarModel.value) return
  const next = resolveAvatarModel(id)
  if (!next) {
    notify('形象模型不存在：' + id)
    return
  }
  avatarModel.value = id
  pushAvatar()
  scene?.setAvatarModel(next.url)
  notify('形象模型已切换')
}

/** 重新加载当前形象（同一模型也重建实例），模型文件恢复后可在页面内原地重试。 */
function retryAvatarLoad() {
  const next = resolveAvatarModel(avatarModel.value)
  if (!next || !scene) return
  avatarLoadError.value = ''
  scene.setAvatarModel(next.url)
}

function stopHostVideo() {
  hostStream?.getTracks().forEach((track) => track.stop())
  hostStream = null
  if (hostVideoEl.value) hostVideoEl.value.srcObject = null
  hostVideoOn.value = false
  scene?.setHostVideo(null)
  stopVision()
}

async function startHostVideo(silent = false): Promise<boolean> {
  if (hostVideoBusy.value) return false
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
    startVision()
    if (!silent) notify('人物视频已接入 · 左区显示人物画面')
    return true
  } catch (cause) {
    stopHostVideo()
    if (!silent) notify(cause instanceof Error ? `接入失败：${cause.message}` : '人物视频接入失败')
    return false
  } finally {
    hostVideoBusy.value = false
  }
}

async function toggleHostVideo() {
  if (hostVideoBusy.value) return
  if (hostVideoOn.value) {
    stopHostVideo()
    notify('人物视频已断开')
    return
  }
  await startHostVideo()
}

// ── 本地视觉感知：摄像头接入后自动抓帧 → POST /__vision → Cactus 感知 → 注入半拍 ──
// 后台自动：人物视频一接入就每 5 秒看一次，断开即停。不占界面、不强制发言。
const visionBusy = ref(false)
let visionTimer: ReturnType<typeof setInterval> | null = null

function captureCameraFrame(): string | null {
  const v = hostVideoEl.value
  if (!v || !v.videoWidth || !v.videoHeight) return null
  const canvas = document.createElement('canvas')
  canvas.width = v.videoWidth
  canvas.height = v.videoHeight
  const ctx = canvas.getContext('2d')
  if (!ctx) return null
  ctx.drawImage(v, 0, 0, canvas.width, canvas.height)
  return canvas.toDataURL('image/jpeg', 0.72)
}

async function sendVision() {
  if (visionBusy.value) return
  const camDataUrl = captureCameraFrame()
  if (!camDataUrl) return
  visionBusy.value = true
  try {
    await fetch('/__vision', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ image_b64: camDataUrl.split(',')[1] || '' }),
    })
  } catch {
    // 视觉是旁路感知，失败静默，不影响直播主链路
  } finally {
    visionBusy.value = false
  }
}

function startVision() {
  if (visionTimer) return
  visionTimer = setInterval(() => void sendVision(), 5000)
}

function stopVision() {
  if (visionTimer) { clearInterval(visionTimer); visionTimer = null }
}

// 窗口槽位：任意应用窗口。浏览器只允许通过系统选择器选一个窗口，不能预置/记住；
// 也不尝试自动恢复——getDisplayMedia 没有持久授权，刷新后必须人工重新接入。
// 每个槽位独立一个窗口位：主屏右区 + 右侧屏左/中/右（右侧屏三块都可接信号），互不干扰。
function stopAppWindow(slot: WindowSlot, announce = true) {
  windowCaptures[slot]?.stop()
  scene?.setAppScreen(slot, null)
  appWindowOn[slot] = false
  appWindowLabel[slot] = ''
  if (announce) notify(`${WINDOW_SLOT_LABEL[slot]}窗口已断开`)
}

async function startAppWindow(slot: WindowSlot) {
  if (appWindowBusy[slot]) return
  if (!scene) {
    notify('演播室尚未就绪')
    return
  }
  const videoEl = appWindowVideoEl(slot)
  if (!videoEl) {
    notify('视频组件尚未就绪')
    return
  }
  appWindowBusy[slot] = true
  try {
    let capture = windowCaptures[slot]
    if (!capture) {
      capture = createWindowCapture({
        ...WINDOW_SLOT_CANVAS[slot],
        onFrame: () => scene?.refreshAppScreen(slot),
        onEnd: () => {
          if (!appWindowOn[slot]) return
          appWindowOn[slot] = false
          appWindowLabel[slot] = ''
          scene?.setAppScreen(slot, null)
          notify(`${WINDOW_SLOT_LABEL[slot]}窗口已断开`)
        },
      })
      windowCaptures[slot] = capture
    }
    const { label } = await capture.start(videoEl)
    scene.setAppScreen(slot, capture.canvas)
    appWindowLabel[slot] = label
    appWindowOn[slot] = true
    const where = WINDOW_SLOT_LABEL[slot]
    notify(label === '应用窗口' ? `应用窗口已接入 · ${where}显示窗口画面` : `应用窗口已接入 · ${where}显示「${label}」`)
  } catch (cause) {
    stopAppWindow(slot, false)
    const canceled = cause instanceof DOMException && cause.name === 'NotAllowedError'
    notify(canceled ? '未选择窗口 · 若未弹窗请检查屏幕录制权限' : cause instanceof Error ? `窗口接入失败：${cause.message}` : '窗口接入失败')
  } finally {
    appWindowBusy[slot] = false
  }
}

function toggleAppWindow(slot: WindowSlot) {
  if (appWindowBusy[slot]) return
  if (appWindowOn[slot]) {
    stopAppWindow(slot)
    return
  }
  void startAppWindow(slot)
}

// 刷新/重新进入后，若浏览器已持久授权摄像头，静默恢复人物视频接入。
async function tryAutoReconnectHostVideo() {
  if (hostVideoOn.value || hostVideoBusy.value) return
  try {
    const permission = await navigator.permissions.query({ name: 'camera' as PermissionName })
    if (permission.state !== 'granted') return
  } catch {
    return // Permissions API 不可用则不自动重连
  }
  await startHostVideo(true)
}

// 中区标题卡只用后端真实标题：没有标题就不算内容，中区回落到 PerfXLab Logo。
function syncProgram() {
  if (signalConnected.value) scene?.setProgram(store.state?.title || '', store.state?.subtitle || '')
  else scene?.setProgram('', '')
}

function syncMedia() {
  const media = signalConnected.value ? store.state?.media : null
  scene?.setMedia(media ? { kind: media.kind, url: media.url, title: media.title } : { kind: 'none', url: '', title: '' })
}

function syncAll() {
  syncProgram()
  syncMedia()
}

let lastSessionId = ''
async function refreshSessionMeta() {
  try {
    const response = await fetch('/__meta', { cache: 'no-store' })
    if (!response.ok) return
    const meta = await response.json() as { id?: string }
    motionGate.setSession(meta.id || '')
    // 新场次：重置对词屏的「手动收起」标记，让准备屏在新场次里默认重新展开。
    if (meta.id && meta.id !== lastSessionId) {
      lastSessionId = meta.id
      prepDismissed.value = false
    }
  } catch {
    /* 下轮开播再取 */
  }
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
  // 准备阶段：⌘↵ 开播，跟准备屏里那颗按钮同一个动作。
  if ((event.metaKey || event.ctrlKey) && event.key === 'Enter' && phase.value === 'prep') {
    event.preventDefault()
    void startLive()
    return
  }
  if (event.target instanceof HTMLElement && event.target.closest('input, textarea, select')) return
  // 准备阶段机位是 wide 构图：数字键切走会让悬浮屏跑出画面，先不给切。
  if (phase.value !== 'prep') {
    const shot = shots[Number(event.key) - 1]
    if (shot) setShot(shot.id)
  }
  if (event.key.toLowerCase() === 'h') cleanMode.value = !cleanMode.value
  if (event.key === 'Escape') {
    if (liveScreenOn.value) closeLiveScreen()
    settingsOpen.value = false
  }
}

/**
 * 演播室整页不跟着浏览器缩放。触控板捏合在 Chrome 里是 ctrl + wheel，落在这页任何地方
 * （包括底部机位条和顶栏）都会把整页连同 3D 画面一起放大成位图 —— 看上去就像「镜头放大坏了」。
 * 这里只拦 ctrl + wheel：环视机位的放大由 scene 自己接（改视场角），普通滚动照旧；
 * 键盘 ⌘+ / ⌘- 以及菜单里的缩放仍然归浏览器。
 */
function blockPageZoom(event: WheelEvent) {
  if (event.ctrlKey) event.preventDefault()
}

watch(() => [store.state?.title, store.state?.subtitle], syncProgram)
watch(() => store.state?.rate, (rate) => voice.client.setRate(Number(rate) || 1), { immediate: true })
watch(() => store.state?.title, () => void refreshSessionMeta())
// /__restart 直播中换场且标题不变时，title 不会触发；live_at 由服务端重置。
watch(() => store.state?.live_at, () => void refreshSessionMeta())
watch(activeShot, () => {
  // 表演进行中视线由 face / gaze 动作决定、指针聚焦期间由焦点接管；机位切换不能盖掉它们。
  if (!performanceDriving && !focusOwned) scene?.setAvatarGaze('camera')
})
watch(customShots, () => {
  if (cameraGuidesOn.value) applyCameraGuides()
})
// 预设快照跟着场次状态走：导演台或别的窗口改了库，这里立刻对齐。
watch(() => store.state?.studioPresets, (raw) => {
  if (raw) adoptSnapshot(raw)
})
watch(() => store.state?.media, () => {
  syncMedia()
}, { deep: true })

// ---------------------------------------------------------------- 形象同步
// 形象参数以场次状态为准：导演台人设卡改了体型/肤色/服装，这里立刻跟上；
// 舞台自己改了也写回去，刷新后不至于又变回预设。
// 只比「三个 id 拼出来的 key」，不比对象引用 —— SSE 每帧都是新对象，
// 直接 watch 对象会在任何状态变更时重贴一遍贴图。
let avatarAppliedKey = ''
let avatarLocalAt = 0

type AvatarLookPatch = { model?: string }

function avatarKey(a?: AvatarLookPatch) {
  return a ? (a.model || '') : ''
}

/** 只贴确实变了的模型：换模型骨架与动画都要换，这里必须真的调 scene。 */
function applyAvatarLook(a?: AvatarLookPatch) {
  if (!a) return
  if (a.model && a.model !== avatarModel.value) {
    const next = resolveAvatarModel(a.model)
    if (!next) {
      // 状态里带了一个不认识的模型 id：如实报出来，不静默换成默认（否则"存了没反应"）。
      notify('形象模型不认识：' + a.model)
      return
    }
    if (next.id !== avatarModel.value) {
      avatarModel.value = next.id
      scene?.setAvatarModel(next.url)
      notify('形象模型已切换')
    }
  }
}

/** 本页改的形象写回服务端：回声明媚（next 状态里会带回来），先记 key 再发。 */
function pushAvatar() {
  const look = { model: avatarModel.value }
  avatarAppliedKey = avatarKey(look)
  avatarLocalAt = Date.now()
  void fetch('/__stage', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ avatar: look }),
  }).catch(() => {
    /* 服务没应不影响本页：刷新后会回到上一次成功落盘的样子 */
  })
}

watch(() => store.state?.avatar, (a) => {
  const key = avatarKey(a)
  if (!key || key === avatarAppliedKey) return
  // 刚在本页点过：等自己的回声，别被上一帧的旧快照打回去（连点两下时尤其明显）。
  if (Date.now() - avatarLocalAt < 800) return
  avatarAppliedKey = key
  applyAvatarLook(a)
}, { immediate: true })
watch(phase, (next, previous) => {
  settleShot(next, previous)
  if (next === 'live') {
    if (voice.leader.value !== false) void voice.client.setMic(true)
  } else if (next === 'prep' || next === 'end') {
    void voice.client.setMic(false)
  }
  if (next === 'prep' && previous !== 'demo') {
    // 悬浮屏是按 wide 构图摆的：上一场手动机位留下的特写会让屏跑出画面。
    // previous === 'demo' 是断线重连回到准备阶段，不是新的一场，手动机位要留着。
    activeShot.value = 'wide'
    activeCustomShotId.value = null
    scene?.setShot('wide', transition.value === 'smooth')
    scene?.setAvatarGaze('camera')
  }
  if (next === 'prep') {
    // 准备阶段回中心站立：上一场走位留下的位置/队列在这里清掉。
    // 断线重连（previous === 'demo'）也清位置，只是不重置手动机位。
    performance?.stop()
    performance?.reset()
    clearFocusWalk()
  }
  if (next === 'pause' || next === 'end') {
    performance?.stop()
    clearFocusWalk()
  }
  if (next === previous || next !== 'prep') return
  liveCaption.value = ''
  liveLog.value = []
  aiBuffer = ''
  activeMotion.value = null
  motionGate.reset()
  void refreshSessionMeta()
})
watch(() => voice.leader.value, (leader, previous) => {
  if (leader === false) {
    void voice.client.setMic(false)
    if (!leaderPoll) leaderPoll = setInterval(() => { void checkLeaderLoss() }, 1200)
  } else {
    if (leaderPoll) {
      clearInterval(leaderPoll)
      leaderPoll = null
    }
    if (leader === true && phase.value === 'live') {
      void voice.client.setMic(true)
      if (previous === false) notify('已接手直播的语音通道')
    }
  }
})
watch(signalConnected, () => {
  if (!signalConnected.value) {
    liveCaption.value = ''
    liveLog.value = []
  }
  syncAll()
})
watch([phase, signalConnected], () => syncPrepScreen())
watch(phase, (next) => {
  if (next === 'prep') void prepToBottom(true)
  // 离开直播阶段，对话屏自动收起；收播上膛也作废。
  if (next !== 'live') closeLiveScreen()
  if (next !== 'live' && next !== 'pause') clearEndArm()
})
watch(
  [() => prepLines.value.length, () => voice.prepStream.value, () => prepPending.value],
  () => { void prepToBottom() },
)

onMounted(async () => {
  await nextTick()
  try {
    if (!sceneEl.value) return
    scene = mountStudioScene(sceneEl.value, {
      // avatarModel 是 AvatarModel（已知 id），resolve 一定非空；空 url 宁可崩也不静默换默认。
      avatarModelUrl: resolveAvatarModel(avatarModel.value)!.url,
    })
    // 状态一变就推给后端：MCP 才能回答"现在在干什么"。
    // modeChange 很少（走路/动作/舞蹈进出），不需要节流。
    scene.onAvatarEvent('modeChange', publishAvatarState)
    scene.onAvatarEvent('actionEnd', publishAvatarState)
    publishAvatarState()
    // 心跳：事件只在"模式变化"时上报，连续量（walking / 动作进度）会停在
    // 上一次事件那一刻的值上——外部读到的是一个冻结快照。走动/动作期间补一次
    // 低频推送，avatar_status 才是"现在"而不是"刚才"。
    if (avatarHeartbeat) clearInterval(avatarHeartbeat)
    avatarHeartbeat = window.setInterval(() => {
      if (!scene) return
      const s = scene.avatarState()
      if (s.busy || s.walking > 0.02) publishAvatarState()
    }, 600)
    // 焦点物件表由场景登记（锚点来自几何），这里只建索引，不写任何坐标。
    focusTargets = new Map(scene.getFocusTargets().map((target) => [target.id, target]))
    focus = createStudioFocus(DEFAULT_FOCUS_SETTINGS)
    focusTurn = createStudioTurn(DEFAULT_TURN_SETTINGS)
    stopControlStart = scene.onControlStart(() => {
      // 拖拽转视角不产生焦点：清掉按下记录，松手时就不会被当成点击。
      focusDown = null
    })
    focusSurface = sceneEl.value
    focusSurface.addEventListener('pointerdown', onScenePointerDown)
    focusSurface.addEventListener('pointerup', onScenePointerUp)
    focusSurface.addEventListener('dragover', onWallArtDragOver)
    focusSurface.addEventListener('dragleave', onWallArtDragLeave)
    focusSurface.addEventListener('drop', onWallArtDrop)
    // 仅 ?debug：让验收脚本能直接热换/销毁，不必刷新页面。
    if (new URLSearchParams(location.search).has('debug')) {
      ;(window as unknown as Record<string, unknown>).__scene = scene
    }
    stopHoloError = scene.onHoloWorldError((id, message) => {
      const name = holoOptions.value.find((item) => item.id === id)?.name ?? id
      holoWorldError.value = `「${name}」加载失败：${message}`
    })
    // 预设可能在场景建好之前就到了：建好后再贴一次；没到就拉一次，拿到后做一次性导入。
    if (presetSnapshot.value) {
      appliedPresetKey = ''
      adoptSnapshot(presetSnapshot.value)
    }
    void refreshPresets().then(() => migrateLegacyOnce())
    void fetchSky()
    // 适配器：表演的机位切换必须同步到导播读数（activeShot）。
    performance = createStudioPerformance({
      setAvatarTransform: (position, yaw) => { scene?.setAvatarTransform(position, yaw) },
      setAvatarWalk: (amount) => { scene?.setAvatarWalk(amount) },
      setAvatarGesture: (gesture) => { scene?.setAvatarGesture(gesture) },
      setAvatarGaze: (target) => { scene?.setAvatarGaze(target) },
      setAvatarLookAt: (position) => { scene?.setAvatarLookAt(position) },
      setAvatarMotion: (motion) => { scene?.setAvatarMotion(motion) },
      setAvatarSemantic: (semantic) => scene?.setAvatarSemantic(semantic) ?? false,
      setShot: (shot, animate) => {
        activeShot.value = shot
        activeCustomShotId.value = null
        director.hold(shot)
        scene?.setShot(shot, animate)
      },
    }, onPerformanceEvent, (id) => {
      const target = focusTargets.get(id)
      if (!target) return null
      return { anchor: target.anchor, approach: target.approach ?? focusApproach(target.anchor) }
    })
    performanceFrame = requestAnimationFrame(performanceLoop)
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) transition.value = 'cut'
    ready.value = true
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '当前设备无法启动 3D 场景'
  }

  stopStateSync = store.startSync()
  void refreshSessionMeta()
  void tryAutoReconnectHostVideo()
  stopVoiceSync = connectSse({
    onopen: () => {
      signalConnected.value = true
      syncAll()
    },
    onerror: () => { signalConnected.value = false },
    stopPlay: () => voice.client.stopPlayback(),
    prep: () => { if (phase.value === 'prep') void loadPrep() },
    asr: (event) => {
      if (rehearsalActive.value) return
      if (!event.text || event.filler) return
      if (event.final) {
        // 定稿：字幕划入历史最底，覆盖层立即收掉。
        liveCaption.value = ''
        pushLiveLine('王哥', event.text)
      } else {
        liveCaption.value = event.text
      }
    },
    turn: (event) => {
      if (rehearsalActive.value || event.state !== 'start') return
      performance?.stop()
      motionGate.start(event.turn_id)
      activeMotion.value = null
      aiBuffer = ''
      liveCaption.value = ''
      avatarPhase('thinking')
    },
    phase: (event) => {
      if (rehearsalActive.value) return
      if (event.phase === 'listening') avatarPhase('listening')
      if (event.phase === 'responding' || event.phase === 'awaiting') avatarPhase('thinking')
    },
    decide: () => { if (!rehearsalActive.value) avatarPhase('listening') },
    interrupted: () => {
      if (rehearsalActive.value) return
      voice.client.stopPlayback()
      avatarPhase('interrupted')
      if (avatarTimer) clearTimeout(avatarTimer)
      avatarTimer = setTimeout(() => avatarPhase('listening'), 700)
    },
    aiText: (event) => {
      if (rehearsalActive.value) return
      aiBuffer += event.text || ''
      // 半拍流式文本不进实时字幕，累积在 aiBuffer 里，aiDone 时整段进对话记录。
      avatarPhase('speaking')
    },
    aiCut: (event) => {
      if (rehearsalActive.value) return
      aiBuffer = event.text || ''
    },
    aiDone: () => {
      if (rehearsalActive.value) return
      avatarPhase('listening')
      if (aiBuffer.trim()) pushLiveLine('半拍', aiBuffer)
    },
    levels: (event) => {
      if (!rehearsalActive.value) scene?.setAvatarLevel(outputGain(event.spk))
    },
    micDevice: (event) => {
      if (event.label) voice.client.setDevice(String(event.label))
    },
    motion: (event) => {
      const source = event.source === 'mcp' ? 'mcp' : 'sse'
      const verdict = commandGate.check(source)
      if (!verdict.ok) {
        reportCommandRejected(event, verdict.reason)
        return
      }
      if (focusWalkTarget) clearFocusWalk()
      if (event.source === 'mcp') {
        // 外部工具调用：只查时间戳，不占用当前回合的 DSH 名额。
        if (!motionGate.acceptExternal(event)) return
        activeMotion.value = event
        if (event.mood || event.head || event.smile !== undefined) {
          scene?.setAvatarMotion({
            mood: event.mood || 'neutral',
            head: event.head || 'neutral',
            arms: event.arms ?? 0.3,
            smile: event.smile ?? 0.2,
            brows: event.brows ?? 0.05,
            reason: event.reason || 'MCP',
          })
        }
        const steps = event.sequence || []
        if (steps.length) {
          // stop 是 cue 的截断标记：后面的步骤后端已丢弃，前面这些照跑。
          // 外部 cue 也发回执：MCP 的 avatar_status 靠它拿终态。
          startPerformance(steps, {
            session_id: event.session_id || '',
            turn_id: event.turn_id || 0,
          })
        } else if (event.stop) {
          preemptPerformance()
          performanceContext = {
            session_id: event.session_id || '',
            turn_id: event.turn_id || 0,
          }
          performance?.stop()
        } else {
          performanceContext = null
        }
        return
      }
      if (!motionGate.accept(event)) return
      // stop 也必须先过回合闸门，旧回合迟到的 stop 不能打断当前回合。
      if (event.stop && !event.sequence?.length) {
        performance?.stop()
        return
      }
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
        startPerformance(event.sequence, {
          session_id: event.session_id,
          turn_id: event.turn_id,
        })
      }
    },
  })
  const state = await store.refresh()
  if (state) {
    signalConnected.value = true
    syncAll()
  }
  // 首帧直接按当前阶段摆放悬浮屏；之后的阶段变化交给 watch。
  syncPrepScreen(true)

  voice.client.setDevice(String(store.state?.micDevice || ''))
  await voice.start()
  await voice.client.setMic(store.state?.phase === 'live')

  clockTimer = setInterval(() => {
    elapsed.value += 1
    clockTick.value += 1
  }, 1000)
  // 天气 10 分钟一刷（/__sky 后端缓存 LIVE_SKY_TTL 秒），太阳随本地时间推进。
  skyTimer = setInterval(() => { void fetchSky() }, 600000)
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('wheel', blockPageZoom, { passive: false })
})

onUnmounted(() => {
  if (avatarHeartbeat) { clearInterval(avatarHeartbeat); avatarHeartbeat = null }
  stopStateSync?.()
  stopVoiceSync?.()
  stopHostVideo()
  for (const slot of WINDOW_SLOTS) stopAppWindow(slot, false)
  stopControlStart?.()
  stopHoloError?.()
  focusSurface?.removeEventListener('pointerdown', onScenePointerDown)
  focusSurface?.removeEventListener('pointerup', onScenePointerUp)
  focus?.abort()
  stopPrepPoll()
  music.stop()
  voice.client.stop()
  cancelAnimationFrame(performanceFrame)
  scene?.destroy()
  for (const timer of [clockTimer, skyTimer, leaderPoll]) {
    if (timer) clearInterval(timer)
  }
  for (const timer of [toastTimer, avatarTimer, prepCloseTimer, liveCloseTimer, deleteArmTimer, endArmTimer, wallYawTimer]) {
    if (timer) clearTimeout(timer)
  }
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('wheel', blockPageZoom)
})
</script>

<template>
  <main class="studio-shell" :class="[`shot-${activeShot}`, { 'is-clean': cleanMode, 'is-connected': signalConnected, 'is-prep': prepScreenOn }]">
    <div ref="sceneEl" class="scene-canvas"></div>
    <div class="scene-vignette" aria-hidden="true"></div>
    <div class="scene-grain" aria-hidden="true"></div>

    <!-- 准备阶段：悬在空中的全息对词屏。3D 玻璃在场景里，这层是贴在投影上的文字与输入。 -->
    <div
      v-if="prepScreenOn"
      ref="prepScreenEl"
      class="glass-screen prep-screen"
      :class="{ 'is-busy': prepBusy }"
      aria-label="准备阶段：导演对词"
    >
      <header class="prep-screen-head">
        <div class="prep-screen-id">
          <span class="prep-kicker">PREP // 导演对词</span>
          <b>{{ store.state?.title || '本场' }}</b>
        </div>
        <div class="prep-screen-actions">
          <button class="prep-gear" type="button" title="演播室设置" aria-label="演播室设置" @click="settingsOpen = true">⚙</button>
          <span class="prep-signal"><i></i>{{ prepSignalLabel }}</span>
          <button class="screen-close" type="button" title="收起对词屏" aria-label="收起对词屏" @click="dismissPrepScreen">×</button>
        </div>
      </header>
      <div ref="prepLogEl" class="prep-screen-log" role="log" aria-live="polite" @scroll.passive="onPrepScroll">
        <div v-if="!prepLines.length && !voice.prepStreamOn.value && !prepPending" class="prep-empty">
          <b>还没有交办</b>
          <span>把想法、材料发进来，导演会回。</span>
        </div>
        <div
          v-for="line in prepLines"
          :key="line.id"
          class="prep-line"
          :class="{ dir: line.who === '导演', sys: line.who === '系统' || line.who === '后台' }"
        >
          <span class="prep-who">{{ line.who === '导演' ? '导演' : line.who === '系统' ? '系统' : line.who === '后台' ? '后台' : '王哥' }}</span>
          <p>{{ line.text }}</p>
        </div>
        <div v-if="voice.prepStreamOn.value" class="prep-line dir live">
          <span class="prep-who">导演</span>
          <p>{{ voice.prepStream.value }}<i class="prep-caret"></i></p>
        </div>
        <div v-if="prepPending && !voice.prepStreamOn.value" class="prep-line pending">
          <span class="prep-who">导演</span>
          <p><i class="prep-spin"></i>{{ prepDoingLabel }}</p>
        </div>
      </div>
      <div v-if="prepBusy" class="prep-progress">
        <span>{{ prepDoingLabel }}</span>
        <b>{{ prepBusyStep }}</b>
      </div>
      <form class="prep-screen-form" autocomplete="off" @submit.prevent="submitPrep">
        <input
          v-model="prepInput"
          :disabled="prepBusy"
          maxlength="2000"
          enterkeyhint="send"
          placeholder="发想法、材料；导演会回"
          aria-label="给导演发想法或材料"
          @keydown.enter.exact="onPrepEnter"
        />
        <button type="submit" :disabled="!prepInput.trim() || prepSending || prepBusy">发</button>
      </form>
      <div v-if="prepErr || goErr" class="prep-screen-err" role="alert">{{ prepErr || goErr }}</div>
      <footer class="prep-screen-foot">
        <span class="prep-meta">{{ prepMetaLabel }}</span>
        <button type="button" class="prep-go" :disabled="prepBusy" @click="startLive">
          {{ prepBusy ? '开播中…' : '开始直播' }}<kbd>⌘↵</kbd>
        </button>
      </footer>
    </div>

    <!-- 直播阶段：点数字人弹出的对话屏。3D 玻璃复用同一套，这层是对话记录 + 键盘输入。 -->
    <div
      v-if="liveScreenOn"
      ref="liveScreenEl"
      class="glass-screen live-screen"
      aria-label="直播对话屏"
    >
      <header class="live-screen-head">
        <div class="live-screen-id">
          <span class="live-kicker">LIVE // 对话</span>
          <b>{{ programTitle }}</b>
        </div>
        <div class="live-screen-actions">
          <span class="live-signal" :class="{ warn: voiceUi.kind === 'warn' }" :title="voiceUi.title"><i></i>{{ voiceUi.kind === 'ok' ? 'LINKED' : voiceUi.label }}</span>
          <button class="screen-close" type="button" title="关闭对话屏" aria-label="关闭对话屏" @click="closeLiveScreen">×</button>
        </div>
      </header>
      <!-- 实时字幕：王哥正在说的那句话，绝对定位盖在历史区底部，不占排版高度。
           定稿后进历史列表并强制滚到最底（见 pushLiveLine / watch）。 -->
      <div class="live-screen-logwrap">
        <div ref="liveLogEl" class="live-screen-log" role="log" aria-live="polite" @scroll.passive="onLiveScroll">
          <div v-if="!liveLog.length" class="live-empty">
            <b>点数字人，打字跟她聊</b>
            <span>你说的每句话，她都会接。</span>
          </div>
          <div
            v-for="line in liveLog"
            :key="line.id"
            class="live-line"
            :class="{ ai: line.speaker === '半拍', host: line.speaker !== '半拍' }"
          >
            <span class="live-who">{{ line.speaker }}</span>
            <p>{{ line.text }}</p>
          </div>
        </div>
        <div v-if="caption" class="live-screen-live" aria-live="polite">
          <span class="live-screen-speaker">王哥</span>
          <p>{{ caption }}</p>
        </div>
      </div>
      <form class="live-screen-form" autocomplete="off" @submit.prevent="submitLiveInput">
        <input
          ref="liveInputEl"
          v-model="liveInput"
          maxlength="2000"
          enterkeyhint="send"
          placeholder="打字跟她聊 · 回车发送"
          aria-label="给数字人发消息"
          @keydown.esc="closeLiveScreen"
        />
        <button type="submit" :disabled="!liveInput.trim()">发</button>
      </form>
      <div v-if="liveErr" class="live-screen-err" role="alert">{{ liveErr }}</div>
      <footer class="live-screen-foot">
        <span class="live-meta">{{ liveLog.length }} 条 · 直播对话</span>
        <span class="live-hint">Esc 关闭</span>
      </footer>
    </div>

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
      <div class="broadcast-name"><span>{{ programTitle }}</span><em>{{ signalConnected ? (phase === 'prep' ? 'PREP SIGNAL' : 'LIVE SIGNAL') : 'STUDIO 02' }}</em></div>
      <div class="top-actions">
        <button
          class="human-connect voice-connect"
          :class="{ active: voiceUi.kind === 'ok', warn: voiceUi.kind === 'warn' }"
          type="button"
          :title="voiceUi.title"
          :aria-label="'语音状态：' + voiceUi.label"
          @click="retryVoice"
        >
          <i></i>{{ voiceUi.label }}
        </button>
        <button class="human-connect" :class="{ active: hostVideoOn }" type="button" :disabled="hostVideoBusy" @click="toggleHostVideo">
          <i></i>{{ hostVideoBusy ? '接入中' : hostVideoOn ? '人物已接入' : '人物接入' }}
        </button>
        <button class="human-connect window-connect" :class="{ active: appWindowOn['main.right'] }" type="button" :disabled="appWindowBusy['main.right']" title="把任意应用窗口接到主大屏右区（在系统选择器里选窗口）" @click="toggleAppWindow('main.right')">
          <i></i>{{ appWindowBusy['main.right'] ? '选择中' : appWindowOn['main.right'] ? '主屏已接入' : '主屏窗口' }}
        </button>
        <button class="human-connect window-connect" :class="{ active: appWindowOn['side.right'] }" type="button" :disabled="appWindowBusy['side.right']" title="把任意应用窗口接到右侧屏右区（在系统选择器里选窗口）" @click="toggleAppWindow('side.right')">
          <i></i>{{ appWindowBusy['side.right'] ? '选择中' : appWindowOn['side.right'] ? '右屏右区已接入' : '右屏窗口' }}
        </button>
        <div class="live-status" :data-phase="phase"><i></i><span>{{ phaseLabel }}</span><b v-if="phase !== 'prep'">{{ timecode }}</b></div>
        <button class="icon-button" type="button" title="纯净画面 H" aria-label="切换纯净画面" @click="cleanMode = true">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 3H3v5M16 3h5v5M8 21H3v-5M16 21h5v-5" /></svg>
        </button>
      </div>
    </header>

    <section v-if="activeShot === 'wide'" class="program-note interface-layer" aria-label="本场主题">
      <div class="eyebrow"><span></span> {{ signalConnected ? (phase === 'prep' ? 'PREP ROOM' : 'LIVE PROGRAM') : 'FUTURE STUDIO' }}</div>
      <h1>{{ programTitle }}</h1>
      <p>{{ programSubtitle }}</p>
      <div class="program-index"><b>{{ signalConnected ? (phase === 'prep' ? '○' : '●') : '02' }}</b><span>/</span>{{ signalConnected ? (phase === 'prep' ? '准备对词' : '手动机位') : '本地实时渲染' }}</div>
    </section>

    <aside class="shot-readout interface-layer" aria-live="polite">
      <span class="readout-label">NOW SHOWING</span>
      <div class="readout-number">{{ readout.number }}<small>/ {{ String(readout.total).padStart(2, '0') }}</small></div>
      <h2>{{ readout.name }}</h2>
      <p>{{ readout.english }}</p>
      <div class="readout-line"><i></i><span>PROGRAM</span></div>
    </aside>

    <section v-if="embedMediaUrl" class="embed-surface interface-layer" aria-label="直播嵌入内容">
      <header><span>{{ store.state?.media?.title || '主画面' }}</span><em>LIVE MEDIA</em></header>
      <iframe :src="embedMediaUrl" :title="store.state?.media?.title || '直播主画面'" allow="autoplay; encrypted-media; picture-in-picture; fullscreen" allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe>
    </section>

    <footer class="director-dock interface-layer">
      <div class="dock-meta">
        <span class="auto-director"><i></i>手动机位</span>
        <button v-if="phase === 'prep' && prepDismissed" class="prep-reopen" type="button" @click="reopenPrepScreen">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16v14H4zM8 9h8v6H8z" /></svg>
          对词
        </button>
        <div class="dock-meta-actions">
          <button
            v-if="signalConnected && (phase === 'live' || phase === 'pause')"
            class="quick-phase"
            type="button"
            :disabled="phaseBusy"
            @click="togglePause"
          >{{ phase === 'pause' ? '继续' : '暂停' }}</button>
          <button
            v-if="signalConnected && (phase === 'live' || phase === 'pause')"
            class="quick-phase danger"
            :class="{ armed: endArmed }"
            type="button"
            :disabled="phaseBusy"
            @click="requestEnd"
          >{{ endArmed ? '再点一次收播' : '收播' }}</button>
          <button class="save-view-button" type="button" :disabled="sectionLocked('shots')" title="将当前视角保存为自定义机位" @click="openCreateShot">
            ＋ 保存机位
          </button>
          <button class="settings-toggle" type="button" @click="settingsOpen = true">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M4 17h16M8 4v6M16 14v6" /></svg>
            设置
          </button>
        </div>
      </div>

      <div class="shot-list" role="group" aria-label="选择演播室机位">
        <button v-for="shot in shots" :key="shot.id" class="shot-button" :class="{ active: activeShot === shot.id && !activeCustomShotId }" type="button" :aria-pressed="activeShot === shot.id && !activeCustomShotId" @click="setShot(shot.id)">
          <span class="shot-preview" :class="`preview-${shot.id}`" aria-hidden="true">
            <i class="preview-wall"></i><i class="preview-person one"></i><i class="preview-person two"></i><i class="preview-plinth"></i><em>{{ shot.number }}</em>
          </span>
          <span class="shot-copy"><b>{{ shot.name }}</b><small>CAM {{ shot.number }}</small></span>
          <kbd>{{ Number(shot.number) }}</kbd>
        </button>
        <div v-for="(shot, i) in customShots" :key="shot.id" class="shot-slot custom" :class="{ active: activeCustomShotId === shot.id }">
          <button class="shot-button custom" :class="{ active: activeCustomShotId === shot.id }" type="button" :aria-pressed="activeCustomShotId === shot.id" @click="applyCustomShot(shot.id)">
            <span class="shot-preview preview-custom" aria-hidden="true">
              <i class="preview-wall"></i><em>{{ 'C' + String(i + 1).padStart(2, '0') }}</em>
            </span>
            <span class="shot-copy"><b>{{ shot.name }}</b><small>CUSTOM</small></span>
          </button>
          <div class="shot-actions">
            <button class="shot-edit" type="button" :disabled="sectionLocked('shots')" :aria-label="`重命名机位 ${shot.name}`" title="改名" @click.stop="openRenameShot(shot.id)">✎</button>
            <button class="shot-edit shot-delete" :class="{ armed: deleteArmedId === shot.id }" type="button" :aria-label="deleteArmedId === shot.id ? `再点一次删除机位 ${shot.name}` : `删除机位 ${shot.name}`" :title="deleteArmedId === shot.id ? '再点一次确认删除' : '删除机位'" @click.stop="requestDeleteShot(shot.id)">{{ deleteArmedId === shot.id ? '确认' : '删' }}</button>
          </div>
        </div>
      </div>

      <div class="dock-foot">
        <span class="dock-readout"><b>{{ readout.number }}</b> {{ readout.name }}</span>
        <div v-if="activeCustomShot" class="custom-shot-ops">
          <button type="button" :disabled="sectionLocked('shots')" @click="openRenameShot(activeCustomShot.id)">改名</button>
          <button type="button" :disabled="sectionLocked('shots')" @click="updateShotView(activeCustomShot.id)">更新视角</button>
          <button type="button" class="danger" :disabled="sectionLocked('shots')" @click="requestDeleteShot(activeCustomShot.id)">{{ deleteArmedId === activeCustomShot.id ? '确认删除' : '删除' }}</button>
        </div>
        <span v-else-if="activeShot === 'orbit'" class="dock-hint">拖动环视 · 滚轮 / 双指捏合缩放 · 再点「环视」回正</span>
        <span v-else class="dock-hint">左右滑动查看更多机位</span>
        <span class="render-status"><i></i>{{ signalConnected ? 'LOCAL 3D · LINKED' : 'LOCAL 3D · DEMO' }}</span>
      </div>
    </footer>

    <div v-if="settingsOpen" class="settings-veil interface-layer" @click.self="settingsOpen = false">
      <aside class="settings-panel" aria-label="演播室设置">
        <header><div><span>演播室设置</span><em>STUDIO CONTROLS</em></div><button type="button" aria-label="关闭设置" @click="settingsOpen = false">×</button></header>
        <section class="preset-bar">
          <h3>演播室预设</h3>
          <div class="preset-row">
            <select
              :value="activePreset?.id || ''"
              :disabled="presetsLocked || !presetOptions.length"
              aria-label="本场用哪一套预设"
              @change="onPresetChange"
            >
              <option v-for="item in presetOptions" :key="item.id" :value="item.id">{{ item.name }}</option>
            </select>
            <span class="preset-count">{{ presetOptions.length }} 套</span>
          </div>
          <p class="settings-note">灯光 / 墙面 / 内层世界 / 机位表 / 画框都存在这套预设里，全局共用；新增、改名、删除在导演台「演播室与元素」。</p>
          <p v-if="presetNote" class="settings-note preset-lock">{{ presetNote }}</p>
        </section>
        <section>
          <h3>灯光颜色</h3>
          <div class="preset-row">
            <select
              :value="lightMode"
              :disabled="sectionLocked('light')"
              aria-label="灯光颜色"
              @change="onLightChange"
            >
              <option v-for="item in lightModes" :key="item.id" :value="item.id">{{ item.name }}</option>
            </select>
            <i class="light-swatch" :style="{ background: lightSwatchOf(lightMode) }" aria-hidden="true"></i>
          </div>
        </section>
        <section>
          <h3>墙面氛围</h3>
          <div class="wall-grid">
            <button type="button" class="wall-default" :disabled="sectionLocked('wall')" :class="{ active: wallId === 'default' }" @click="selectWall('default')">
              <i class="wall-thumb is-default" aria-hidden="true"></i>
              <span>默认灰墙</span>
            </button>
            <button v-for="preset in wallPresets" :key="preset.id" type="button" :disabled="sectionLocked('wall')" :class="{ active: wallId === preset.id }" @click="selectWall(preset.id)">
              <i class="wall-thumb" :style="{ backgroundImage: `url(${preset.thumb})` }" aria-hidden="true"></i>
              <span>{{ preset.name }}</span>
              <em>{{ preset.hint }}</em>
            </button>
          </div>
          <button class="wall-upload" type="button" :disabled="sectionLocked('wall')" @click="openWallUpload">
            <span>{{ wallId === 'custom' ? wallCustomName || '已上传贴图' : '上传全景 / 贴图' }}</span>
            <em>2:1 全景 · 宽幅全景 · 普通图片</em>
          </button>
          <label v-if="wallId !== 'default'" class="wall-yaw">
            <span>水平旋转</span>
            <input type="range" min="0" max="355" step="5" :disabled="sectionLocked('wall')" :value="Math.round(wallYaw * 360)" @input="onWallYawInput" />
            <b>{{ Math.round(wallYaw * 360) }}°</b>
          </label>
          <input ref="wallUploadEl" class="wall-file" type="file" accept="image/*" @change="onWallUpload" />
        </section>
        <section>
          <h3>内层世界</h3>
          <div class="preset-row">
            <select
              :value="holoWorldId ?? ''"
              aria-label="内层世界"
              @change="onHoloChange"
            >
              <option value="">关闭</option>
              <option v-for="item in holoOptions" :key="item.id" :value="item.id">{{ item.name }}</option>
            </select>
            <span class="preset-count">{{ holoOptions.length }} 个</span>
          </div>
          <p class="settings-note">圆圈内部叠加一层全息影像；墙、地面和数字人保持原样，人留在演播室。</p>
          <p v-if="holoWorldError" class="settings-note" style="color: #b42318">{{ holoWorldError }}</p>
        </section>
        <section>
          <h3>一体化大屏 · 固定三区</h3>
          <div class="zone-status">
            <div class="zone-row" :class="{ live: hostVideoOn }">
              <span>主屏左区 · 4:3</span><b>{{ hostVideoOn ? '人物视频' : 'PerfXLab Logo' }}</b>
            </div>
            <div class="zone-row" :class="{ live: centerZoneLabel !== 'PerfXLab Logo' }">
              <span>主屏中区 · 16:9</span><b>{{ centerZoneLabel }}</b>
            </div>
            <div class="zone-row" :class="{ live: appWindowOn['main.right'] }">
              <span>主屏右区 · 4:3</span><b>{{ windowSlotLabel('main.right') }}</b>
              <button class="zone-connect" type="button" :disabled="appWindowBusy['main.right']" @click="toggleAppWindow('main.right')">{{ appWindowBusy['main.right'] ? '选择中' : appWindowOn['main.right'] ? '断开' : '接入' }}</button>
            </div>
            <div class="zone-row" :class="{ live: appWindowOn['side.left'] }">
              <span>右屏左区 · 4:3</span><b>{{ windowSlotLabel('side.left') }}</b>
              <button class="zone-connect" type="button" :disabled="appWindowBusy['side.left']" @click="toggleAppWindow('side.left')">{{ appWindowBusy['side.left'] ? '选择中' : appWindowOn['side.left'] ? '断开' : '接入' }}</button>
            </div>
            <div class="zone-row" :class="{ live: appWindowOn['side.center'] }">
              <span>右屏中区 · 16:9</span><b>{{ windowSlotLabel('side.center') }}</b>
              <button class="zone-connect" type="button" :disabled="appWindowBusy['side.center']" @click="toggleAppWindow('side.center')">{{ appWindowBusy['side.center'] ? '选择中' : appWindowOn['side.center'] ? '断开' : '接入' }}</button>
            </div>
            <div class="zone-row" :class="{ live: appWindowOn['side.right'] }">
              <span>右屏右区 · 4:3</span><b>{{ windowSlotLabel('side.right') }}</b>
              <button class="zone-connect" type="button" :disabled="appWindowBusy['side.right']" @click="toggleAppWindow('side.right')">{{ appWindowBusy['side.right'] ? '选择中' : appWindowOn['side.right'] ? '断开' : '接入' }}</button>
            </div>
          </div>
        </section>
        <section class="settings-grid">
          <button type="button" @click="transition = transition === 'smooth' ? 'cut' : 'smooth'"><span>转场</span><b>{{ transition === 'smooth' ? '平滑移动' : '直接硬切' }}</b></button>
          <button type="button" @click="toggleCameraGuides"><span>机位标记</span><b>{{ cameraGuidesOn ? '显示中' : '已隐藏' }}</b></button>
        </section>
        <p v-if="cameraGuidesOn" class="settings-note">切到「空间全局」机位后拖动画面，可以环视检查各机位的位置、朝向与取景范围（半透明框 = 目标点处的取景框）；当前机位自己的标记会自动隐藏。</p>
        <section v-if="activeMotion" class="motion-status">
          <h3>动作导演 · TURN {{ activeMotion.turn_id }}</h3>
          <div class="motion-summary">
            <span>{{ activeMotion.mood }} / {{ activeMotion.head }}</span>
            <p>{{ activeMotion.reason || '已应用当前回合动作' }}</p>
          </div>
        </section>
        <section>
          <h3>动作系统</h3>
          <button class="demo-launch drill-launch" type="button" @click="startDemo">
            <span>全动作演练</span>
            <em>{{ DRILLS.length }} 项 · 表情 / 头部 / 姿态 / 手势 / 阶段 / 走位 / 机位</em>
          </button>
          <p class="settings-note">逐项走一遍并按组切换；每一屏都显示当前项实际传给人物的是什么值。</p>
        </section>
        <section>
          <h3>暖场舞蹈</h3>
          <button v-for="item in danceRoutines" :key="item.id" class="demo-launch dance-launch" type="button" @click="startDance(item.id)">
            <span>{{ item.name }}</span><em>{{ item.hint }}</em>
          </button>
          <label class="music-volume">
            <span>背景音乐音量</span>
            <input v-model.number="musicVolume" type="range" min="0" max="100" step="5" @input="applyMusicVolume" />
            <b>{{ musicVolume }}%</b>
          </label>
        </section>
        <section>
          <h3>主播形象</h3>
          <p class="settings-note">形象跟人设卡走：这里改了会同步到场次状态；导演台保存那张卡时，以卡上的形象为准。</p>
          <h4 class="sub-head">形象模型</h4>
          <div class="preset-row">
            <select
              :value="avatarModel"
              aria-label="形象模型"
              @change="onAvatarModelChange"
            >
              <option v-for="item in avatarModels" :key="item.id" :value="item.id">{{ item.name }}</option>
            </select>
            <span class="preset-count">{{ avatarModels.length }} 个</span>
          </div>
          <p v-if="avatarModelHint" class="settings-note">{{ avatarModelHint }}</p>
          <p class="settings-note">{{ avatarModels.length }} 个模型都验过契约（20 骨 + 9 表情），切换是热换不刷新。体型/肤色/服装的差异已由模型本身覆盖，这里只换模型。</p>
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

    <AvatarDemoPanel v-if="drillActive" :drills="DRILLS" :on-apply="applyDrill" @close="stopRehearsal" />
    <aside v-if="danceActive && danceStatus" class="performance-rehearsal dance-rehearsal interface-layer">
      <div><span>{{ danceStatus.name }}</span><em>{{ danceStatus.bpm }} BPM</em></div>
      <b>{{ danceStatus.move || '准备' }}</b>
      <small>STEP {{ danceStatus.index }} / {{ danceStatus.total }}</small>
      <button type="button" @click="stopRehearsal">停止舞蹈</button>
    </aside>
    <video ref="hostVideoEl" class="host-video-source" autoplay muted playsinline></video>
    <video ref="appWindowVideoElMainRight" class="host-video-source" autoplay muted playsinline></video>
    <video ref="appWindowVideoElSideLeft" class="host-video-source" autoplay muted playsinline></video>
    <video ref="appWindowVideoElSideCenter" class="host-video-source" autoplay muted playsinline></video>
    <video ref="appWindowVideoElSideRight" class="host-video-source" autoplay muted playsinline></video>
    <div v-if="toast" class="studio-toast" role="status">{{ toast }}</div>
    <button v-if="cleanMode" class="restore-ui" type="button" @click="cleanMode = false">显示导播界面 <kbd>H</kbd></button>
    <div v-if="!ready && !error" class="scene-loading"><span class="loading-mark"></span><p>正在布置未来演播空间</p><em>LOCAL AVATAR + REAL-TIME 3D</em></div>
    <div v-if="error" class="scene-error"><h1>3D 场景暂时无法启动</h1><p>{{ error }}</p></div>
    <div v-if="avatarLoadError" class="scene-error is-avatar" role="alert">
      <div class="scene-error-card">
        <h1>数字人形象无法加载</h1>
        <p>{{ avatarLoadError }}</p>
        <div class="scene-error-actions">
          <button type="button" @click="settingsOpen = true">打开设置换模型</button>
          <button type="button" @click="retryAvatarLoad">重试</button>
        </div>
      </div>
    </div>
  </main>
</template>
