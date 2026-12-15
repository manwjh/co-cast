import * as THREE from 'three'
import CameraControls from 'camera-controls'
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js'
import { mountStudioAvatar, type AvatarEventName, type AvatarEventPayload, type AvatarPhase, type AvatarGaze, type AvatarGesture, type AvatarMotion, type AvatarStateSnapshot, type MotionSemantic } from '@/lib/studio-avatar'
import {
  CENTER,
  ROOM_RADIUS,
  focusApproach,
  SCREEN_CENTER_Y,
  SCREEN_WALL_RADIUS,
  SCREEN_WALL_SPAN,
  SCREEN_ZONE_ARC,
  SCREEN_ZONE_ASPECT,
  SCREEN_ZONE_CENTER,
  SCREEN_ZONE_HEIGHT,
  SCREEN_ZONE_WIDTH,
  TARGETS,
  type BodyPosition,
  type ScreenZoneId,
} from '@/lib/studio-capabilities'
import {
  backdropModeFor,
  cylindricalWallUv,
  equirectWallUv,
  tileWallUv,
  wrap01,
  WALL_EYE_HEIGHT,
  type WallBackdropMode,
} from '@/lib/studio-backdrop'
import type { StudioLight, StudioShot, AvatarPoint, AvatarDance } from '@/lib/studio-types'
import type { FocusTarget } from '@/lib/studio-focus'

import { mountGlassScreen, type GlassScreenQuad, type GlassScreenSpec } from '@/lib/studio-glass-screen'
import { mountStudioSky, type SkyData } from '@/lib/studio-sky'
import { mountHoloWorld, type HoloGlbDebugOptions, type HoloWorldId } from '@/lib/studio-holo-world'

CameraControls.install({ THREE })

export type { StudioShot, StudioLight } from '@/lib/studio-types'

type Point = [number, number, number]

/** 窗口接入槽位：主屏右区 + 右侧第二块屏三个分区（都用来接「窗口接入」信号）。 */
export type WindowSlot = 'main.right' | 'side.left' | 'side.center' | 'side.right'

/** 全部窗口槽位（固定顺序，UI 与清理都按这份走）。 */
export const WINDOW_SLOTS: WindowSlot[] = ['main.right', 'side.left', 'side.center', 'side.right']

export interface ShotView {
  position: Point
  target: Point
  fov: number
}

/** 机位标记（检查布置用）：名称 + 视角。 */
export interface CameraGuideSpec {
  label: string
  view: ShotView
}

export interface WallBackdropSnapshot {
  url: string | null
  mode: WallBackdropMode | null
  yaw: number
  image: { width: number; height: number } | null
  repeat: { x: number; y: number } | null
  offset: { x: number; y: number } | null
}

/** 单幅画框的只读快照（供外部做「拖拽换图」的持久化与恢复）。 */
export interface WallArtSnapshot {
  id: string
  label: string
  /** 当前宽高比（宽/高）；换图后随图片比例更新。 */
  aspect: number
}

export interface StudioSceneHandle {
  setShot: (shot: StudioShot, animate?: boolean) => void
  /** 读取当前相机视角（position / target / fov），用于「保存自定义机位」。 */
  getView: () => ShotView
  /** 应用一个任意视角（自定义机位），等价于 setShot 但不走内置机位表。 */
  applyView: (view: ShotView, animate?: boolean) => void
  /** 机位标记：显示 / 隐藏内置机位与自定义机位的相机位置、朝向和目标点（检查布置用）。 */
  setCameraGuides: (on: boolean, custom?: CameraGuideSpec[]) => void
  /** 自检：画了几台机位标记、其中几台可见（相机自己所在的那台会隐藏）。 */
  getCameraGuides: () => {
    on: boolean
    total: number
    visible: number
    labels: string[]
    entries: Array<{ label: string; visible: boolean; frustum: boolean }>
  }
  setLight: (mode: StudioLight) => void
  setProgram: (title: string, subtitle: string) => void
  /** 悬浮全息玻璃屏（准备对词 / 直播对话共一块）：显示 / 收起（带全息收放动画）。 */
  setGlassScreen: (visible: boolean, immediate?: boolean) => void
  /** 玻璃屏前表面四角在视口中的位置；null 表示不在画面里（相机转开 / 已收起）。 */
  getGlassScreenQuad: () => GlassScreenQuad | null
  /** 指针是否落在数字人身上（直播阶段点击数字人弹出对话屏）。 */
  pickAvatar: (clientX: number, clientY: number) => boolean
  setMedia: (media: { kind: string; url: string; title: string }) => void
  setHostVideo: (video: HTMLVideoElement | null) => void
  /** 应用窗口画布贴到指定槽位的分区（画布按分区宽高比合成）；null 回到 Logo。slot ∈ WINDOW_SLOTS。 */
  setAppScreen: (slot: WindowSlot, canvas: HTMLCanvasElement | null) => void
  /** 页面重绘画布后调用，标记纹理需要上传。 */
  refreshAppScreen: (slot: WindowSlot) => void
  setAvatarLevel: (level: number) => void
  setAvatarPhase: (phase: AvatarPhase) => void
  setAvatarGaze: (target: AvatarGaze) => void
  setAvatarLookAt: (point: AvatarPoint) => void
  setAvatarWalk: (amount: number) => void
  setAvatarGesture: (gesture: AvatarGesture) => void
  /** 统一运动系统的语义入口：站 / 走 / 转身 / 弯腰 / 行礼；null 交还控制权。 */
  setAvatarSemantic: (semantic: MotionSemantic | null) => boolean
  setAvatarTransform: (position: { x: number; y: number; z: number }, yaw: number) => void
  setAvatarMotion: (motion: AvatarMotion | null) => void
  /** 暖场舞蹈：动作 + 当前拍数（由 BGM 时钟给出）；null 收回。 */
  setAvatarDance: (dance: AvatarDance | null) => void
  /** 跳舞时把 AI 主播机位换成全身取景（特写会裁掉腿）；关掉后恢复。 */
  setDanceFraming: (on: boolean) => void
  /** 热换形象（不刷新页面）。位置与朝向沿用旧的。 */
  setAvatarModel: (url: string) => void
  /** 渲染资源计数（几何/贴图/着色器）：验证 dispose 不泄漏用。 */
  memory: () => { geometries: number; textures: number; programs: number }
  /** 数字人当前状态（生产可用，不需要 ?debug）。 */
  avatarState: () => AvatarStateSnapshot
  /** 订阅数字人事件（modeChange / actionEnd）；返回取消订阅。 */
  onAvatarEvent: <K extends AvatarEventName>(
    name: K,
    cb: (payload: AvatarEventPayload[K]) => void,
  ) => () => void
  /** 指针下的可聚焦物件；被主播/家具挡住时返回 null。 */
  pickFocus: (clientX: number, clientY: number) => FocusTarget | null
  /** 场景登记的全部焦点物件（只读数据，供调试和外部编排）。 */
  getFocusTargets: () => FocusTarget[]
  /** 主播当前的世界位置与朝向。 */
  getAvatarPose: () => { position: AvatarPoint; yaw: number }
  /** 聚焦红点：位置取物件锚点，alpha<=0 或 null 时隐藏。 */
  showFocusRing: (anchor: AvatarPoint | null, alpha: number) => void
  /** 调试：读红点的实际渲染状态。 */
  getFocusRingState: () => { visible: boolean; opacity: number; x: number; y: number; z: number; scale: number }
  /** 环形墙贴图：url=null 回到默认灰墙。2:1 全景裁切铺满、宽幅全景整幅铺开、普通图平铺。 */
  setWallBackdrop: (url: string | null, options?: { yaw?: number }) => void
  /** 只水平旋转贴图，不重新加载图片（滑杆用）。 */
  setWallYaw: (yaw: number) => void
  getWallBackdrop: () => WallBackdropSnapshot
  /** 更换某幅画框的画心：传 DataURL，按图片比例重算画框宽度（中心沿弧长不动）。 */
  setWallArtImage: (id: string, dataUrl: string) => void
  /** 画框回到默认画心（换预设时撤掉上一套留下的自定义画）。 */
  resetWallArt: (id: string) => void
  /** 画框清单（只读）：id / 名字 / 当前宽高比。外部用它持久化 + 恢复已换图。 */
  getWallArt: () => WallArtSnapshot[]
  /** 拖拽悬停高亮：命中画框时点亮其边框；null / false 全部熄灭。 */
  setWallArtHighlight: (id: string | null, on: boolean) => void
  /** 开口处天空：按 /__sky 的「时间+天气」驱动太阳/云。 */
  setSky: (data: SkyData) => void
  getSky: () => SkyData | null
  /** 内层全息世界（圆圈内部叠加的 3D 影像）：null 关闭；数字人留在演播室。 */
  setHoloWorld: (id: HoloWorldId | null) => void
  getHoloWorld: () => HoloWorldId | null
  /** 世界改了参数：丢掉缓存按新定义重建。 */
  refreshHoloWorld: (id?: string) => void
  /** 调试用：直接加载任意地址的 GLB（不写进世界库、不持久化）；null 收起。 */
  setHoloWorldGlb: (url: string | null, options?: HoloGlbDebugOptions) => void
  /** 内层世界的 GLB 加载失败：返回取消订阅。 */
  onHoloWorldError: (listener: (id: string, message: string) => void) => () => void
  /** 地面贴字：数组前两项（主行 / 副行）；传 null 或空数组隐藏。 */
  setFloorText: (lines: string[] | null) => void
  /** 相机拖拽开始：返回取消订阅。用于把拖拽和点击区分开。 */
  onControlStart: (listener: () => void) => () => void
  destroy: () => void
}

// 房间半径 ROOM_RADIUS 来自 studio-capabilities.ts（与后端能力契约共用同一口径）。
const ROOM_FLOOR_Y = -0.28

// 环形墙开口：前方（+z，观众/相机侧）去掉 60°（1/6 圆周），剩 300° 墙。
// CylinderGeometry 的 theta=0 在 +z（逆时针增大），所以让开口中心对准 +z：
// 墙从 thetaStart=30° 画到 330°。天花板跟着切同一块楔形，顶部也透出天空。
const WALL_OPENING_ARC = (60 * Math.PI) / 180
const WALL_THETA_START = WALL_OPENING_ARC / 2                 // 30°
const WALL_THETA_LENGTH = Math.PI * 2 - WALL_OPENING_ARC      // 300°
// 天花板用 CircleGeometry（旋转 x=π/2 后 theta=90° 落在 +z），thetaStart/thetaLength
// 与墙对齐：120° → 420°（300°），空出 θ∈[60°,120°]（即 +z 前方）。
const CEILING_THETA_START = (120 * Math.PI) / 180
const CEILING_THETA_LENGTH = WALL_THETA_LENGTH

function wallPlacement(x: number, inset = 0.35) {
  const radius = ROOM_RADIUS - inset
  return { x, z: -Math.sqrt(radius * radius - x * x), rotY: -Math.asin(x / radius), radius }
}

// 沿环形墙按「弧长 + 内缩量」定位（全角度版）。
// wallPlacement 用弦坐标 x，只适用于后墙半圆（z < 0）；画框要铺到左墙前侧（z > 0），
// 弦坐标会折返，所以这里直接用弧长 arc 解角度：正弧长 = 东侧，负弧长 = 西侧（左墙）。
function arcPlacement(arc: number, inset = 0.1) {
  const radius = ROOM_RADIUS - inset
  const angle = arc / radius
  return {
    x: Math.sin(angle) * radius,
    z: -Math.cos(angle) * radius,
    rotY: -angle,
    radius,
  }
}

const MAIN_SCREEN_WALL = wallPlacement(0)

// ===== 演播室环境布局：房间/墙/天花板/灯带/挂画/粒子/灯光 的几何与外观。
// 只收「布局类」参数（位置 / 尺寸 / 数量 / 颜色 / 光强）；材质质感（roughness / metalness）
// 与相机交互参数留在 mountStudioScene 原地。调房间外观改这里，不用在函数体里翻字面量。
const STUDIO_LAYOUT = {
  floor: { size: 40, color: '#dedee3', roughness: 0.9, metalness: 0.04 },
  // 地面贴字：两行等大的字直接落在地板上（无底板），位于主持位前方的空地。
  floorText: {
    size: [16.8, 5.25] as [number, number],  // 宽 × 高（米），3 倍字号等比放大
    position: [0, -1.5] as [number, number], // x, z 落点；y 抬高 lift 避免与地板共面闪烁
    lift: 0.012,
    lines: ['Hello World', 'Hello humans'],
  },
  wall: { height: 8.6, baseY: 0, baseColor: '#5F6B76', roughness: 0.82, metalness: 0.03 },
  ceiling: {
    y: 8.55,
    color: '#f2f2f6',
    ring: { radius: 4.53, tube: 0.09, intensity: 2.6, y: 8.46 },
    trim: { radius: 4.65, tube: 0.025, y: 8.47 },
    glow: { color: '#ffffff', intensity: 45, distance: 21, decay: 1.6, position: [0, 7.9, 0] as Point },
  },
  lightStrips: {
    wallX: { left: -9.2, right: 9.2 },
    size: [0.055, 4.8, 0.08] as Point,
    y: 2.26,
    intensity: 1.5,
  },
  wallArt: {
    height: 2.1,
    hangY: 2.76,
    light: { color: '#fff1dc', intensity: 55, distance: 10, angle: 0.5, penumbra: 0.9, decay: 1.2, y: 5.31, forward: 1.4 },
    // 布局：沿环形墙按「弧长」等间距。arcStart = 第一幅（最靠大屏侧）中心弧长，
    // spacing = 每幅的弧长步进。负弧长 = 西侧/左墙；越负越靠西（往左前方绕），
    // 所以左墙「往大屏反方向铺」是弧长递减（spacing 取负）。
    // 宽画框居中、窄画框贴两端，避免横幅越过开口边缘悬空。
    arcStart: -12.5,
    spacing: -3.6,
    // 每幅规格：aspect = 宽/高（宽 = height × aspect）；src 为 null 时显示 AWAITING 占位。
    items: [
      { id: 'art.portrait', label: '做個俗人', aspect: 690 / 1497, src: '/wall-art/zuo-ge-su-ren.jpg' },
      { id: 'art.slow', label: '慢半拍', aspect: 0.46, src: null },
      { id: 'art.wide', label: '横幅挂画', aspect: 1.4, src: null },
      { id: 'art.square', label: '方形挂画', aspect: 1.0, src: null },
      { id: 'art.plain', label: '說人話', aspect: 0.46, src: null },
      { id: 'art.ink', label: '水墨', aspect: 1371 / 3057, src: '/wall-art/wall-art-02.webp' },
    ],
  },
  particles: {
    count: 90,
    spreadX: 18.7,
    yMin: 0.4,
    ySpan: 6.8,
    spreadZ: 17.3,
    zBase: -2,
    color: '#b8c4d8',
    size: 0.016,
    opacity: 0.2,
  },
  lights: {
    hemisphere: { sky: '#ffffff', ground: '#c8c8d0', intensity: 1.15 },
    key: {
      color: '#ffffff', intensity: 2.0, position: [-2, 8, 4] as Point,
      shadowMapSize: 1536, shadow: { left: -6, right: 6, top: 8, bottom: -6, bias: -0.00025 },
    },
    rim: { color: '#eaf4ff', intensity: 1.15, position: [3.33, 5, -2.67] as Point },
    warm: { color: '#fff2e0', intensity: 12, distance: 6, decay: 1.7, position: [-3, 3.5, 1] as Point },
  },
}

// 右侧第二块大屏：与主大屏同尺寸，居中放在右灯带与墙开口之间（王哥确认）。
// 角度统一用「相对正后方」的弧角（screenPoint 约定：0=后，+90°=东，180°=前），
// 灯带与开口边缘各留约 1.3 m 边距。因为右屏越过 +90°（在右前方），不能套
// wallPlacement（它假设 z 为负），所以位置/朝向直接按圆心角写。
function sideScreenPlacement() {
  const strip = wallPlacement(STUDIO_LAYOUT.lightStrips.wallX.right, 0.25)
  const stripAngle = -strip.rotY // wallPlacement 的 rotY = -asin(x/radius)
  const openingAngle = Math.PI - WALL_OPENING_ARC / 2
  const centerAngle = (stripAngle + openingAngle) / 2
  return {
    x: Math.sin(centerAngle) * SCREEN_WALL_RADIUS,
    z: -Math.cos(centerAngle) * SCREEN_WALL_RADIUS,
    rotY: -centerAngle,
    arc: centerAngle * SCREEN_WALL_RADIUS,
  }
}

// wide 机位拖动时的旋转轴心：演播室中轴（x=0, z=0），高度取腰胸之间。
const STUDIO_ORBIT: Point = [0, 1.5, 0]

// 悬浮全息玻璃屏（准备对词屏 / 直播对话屏共用这一块）：跟随数字人，摆在其右手侧。
const GLASS_SCREEN_SPEC: GlassScreenSpec = {
  // 竖屏 2m 高、宽约 1.27m，与 DOM 内容层 340×534 宽高比一致、文字不变形。底部落地（ROOM_FLOOR_Y=-0.28）。
  width: 1.27,
  height: 2.0,
  floorY: ROOM_FLOOR_Y,
  // 数字人右手侧、略靠前：屏左缘离人约 0.6 m，不挡人也不挡大屏。
  // 数字人走位时屏跟着走，始终停在它侧面。
  follow: {
    lateral: 1.24,
    forward: 0.4,
    pitch: -0.05,
  },
}

// 环视机位：站在中轴观众点、高度对齐大屏中心，原地旋转（机位不位移）。
// 镜头保持平视（pitch=0），只转 yaw，不俯仰去够人——俯仰交给手动拖拽临时接管。
// z 沿用 TARGETS.camera 的观众点，和大屏中心线是同一条轴线。
const ORBIT_POSITION: Point = [TARGETS.camera.x, SCREEN_CENTER_Y, TARGETS.camera.z]
const ORBIT_TARGET: Point = [ORBIT_POSITION[0], SCREEN_CENTER_Y, -SCREEN_WALL_RADIUS]
const ORBIT_LOOK_DISTANCE = ORBIT_POSITION[2] - ORBIT_TARGET[2]
const ORBIT_FOV = 50
// 竖屏更窄，环视不追求整面大屏入画，只把中心区留在画面里。
const ORBIT_FOV_PORTRAIT = 60
const ORBIT_PITCH_LIMIT = 0.55
// 环视的视场角可调范围：滚轮 / 双指捏合在里面缩放（基准 50°/60°）。
// 放大走视场角，机位点仍钉在观众席 —— 环视是「站在台下转头看台」，不是推轨道车。
const ORBIT_FOV_MIN = 12
const ORBIT_FOV_MAX = 75
// 滚轮 / 捏合按 exp(delta × k) 缩放：一档滚轮（约 100 px）≈ 17%，手势里不跳档。
// 环视拿它收放视场角，AI 特写拿它收放推拉距离。
const CAMERA_ZOOM_PER_PX = 0.0016

// 主播特写对准的高度（相对数字人脚下，米）：脸的位置。相机比这再高 0.1 m 左右，基本平视。
const AI_TARGET_HEIGHT = 1.59
// AI 特写的推拉范围（米）：1.2 m 贴脸，9.5 m 能装下跳舞全身再留一点空地。
const AI_ZOOM_MIN = 1.2
const AI_ZOOM_MAX = 9.5
// AI 机位的俯仰边界按当前距离现算：镜头别钻到地板下（下限），也别顶穿天花板（上限）。
const AI_CAMERA_Y_MIN = 0.35
const AI_CAMERA_Y_MAX = STUDIO_LAYOUT.ceiling.y - 1.1

// 机位只有三档：空间全局 / 主播特写 / 环视跟拍。
const SHOTS: Record<StudioShot, ShotView> = {
  // 空间全局：站位在演播室中轴正前方、拉到观众席边缘，42° 收紧取景。
  // 三区大屏整幅入画、主播约 1/4 画高居中，左右挂画各留一点，避免大片空地。
  wide: { position: [0, 5.6, 11.2], target: [0, 2.4, -4.8], fov: 42 },
  // 主播特写：机位压到眼睛高度（相机 1.51、盯 1.45，俯角不到 2°），近景收在脸和上半身。
  ai: { position: [1.05, 1.51, CENTER.z + 3.2], target: [0.03, 1.45, CENTER.z], fov: 33 },
  orbit: { position: ORBIT_POSITION, target: ORBIT_TARGET, fov: ORBIT_FOV },
}

// 跳舞时的全身取景：AI 主播特写会裁掉腿，舞蹈要看全身。位置相对数字人，y 取绝对高度。
const DANCE_AI_SHOT: ShotView = { position: [0.95, 0.84, 5.3], target: [0, 0.59, 0], fov: 36 }
const DANCE_AI_SHOT_PORTRAIT: ShotView = { position: [0.95, 0.96, 6.3], target: [0, 0.6, 0], fov: 44 }

const PORTRAIT_SHOTS: Record<StudioShot, ShotView> = {
  // 竖屏宽度窄：机位收进房间内居中，fov 放大，保证整面三区大屏完整入画。
  wide: { position: [0, 6.2, 10.6], target: [0, 2.4, -6.0], fov: 64 },
  // 竖屏同样压到眼睛高度，只是退远一点、视场放大，别把人裁得只剩一张脸。
  ai: { position: [1.15, 1.53, CENTER.z + 3.6], target: [0.03, 1.43, CENTER.z], fov: 42 },
  orbit: { position: ORBIT_POSITION, target: ORBIT_TARGET, fov: ORBIT_FOV_PORTRAIT },
}

// 灯光颜色预设：主光(key)/轮廓光(rim)/氛围光(ambient)/曝光，覆盖 StudioLight 全部取值。
export interface LightPreset {
  key: string
  rim: string
  ambient: string
  ambientIntensity: number
  exposure: number
  label: string
}

export const LIGHT_PRESETS: Record<StudioLight, LightPreset> = {
  neutral: { key: '#ffffff', rim: '#eaf4ff', ambient: '#fff2e0', ambientIntensity: 14, exposure: 1.02, label: '标准白' },
  warm: { key: '#fff2df', rim: '#ffe0c0', ambient: '#ffd9b0', ambientIntensity: 18, exposure: 1.0, label: '暖金' },
  cool: { key: '#eaf5ff', rim: '#bfe3ff', ambient: '#cfe8ff', ambientIntensity: 8, exposure: 1.04, label: '冷蓝' },
  violet: { key: '#f0e6ff', rim: '#d0b3ff', ambient: '#e2ccff', ambientIntensity: 14, exposure: 1.0, label: '紫罗兰' },
  cyan: { key: '#e0f8ff', rim: '#a5eaff', ambient: '#bfefff', ambientIntensity: 12, exposure: 1.02, label: '青蓝' },
  mint: { key: '#e8fbf0', rim: '#b5efd4', ambient: '#c7f5dc', ambientIntensity: 12, exposure: 1.0, label: '薄荷绿' },
  rose: { key: '#ffeaf1', rim: '#ffc2d6', ambient: '#ffd2e0', ambientIntensity: 15, exposure: 1.0, label: '玫瑰粉' },
}

/** 挂载参数：形象模型的初始 URL；运行中热换走 setAvatarModel()。 */
export interface StudioSceneOptions {
  avatarModelUrl?: string
}

export function mountStudioScene(container: HTMLElement, options: StudioSceneOptions = {}): StudioSceneHandle {
  const scene = new THREE.Scene()
  scene.background = null
  scene.fog = null
  // 开口处天空：默认晴天兜底，/__sky 数据回来后按时间+天气驱动。
  const sky = mountStudioSky(scene)

  const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 100)
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: 'high-performance' })
  // 满 Retina 像素比渲染（不设上限）：舞台是主播形象展示面，锐度优先；
  // 若日后在高 dpr（3x/4x）设备上掉帧，再考虑按设备分档钳制。
  renderer.setPixelRatio(window.devicePixelRatio || 1)
  renderer.outputColorSpace = THREE.SRGBColorSpace
  renderer.toneMapping = THREE.ACESFilmicToneMapping
  renderer.toneMappingExposure = 1.02
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = THREE.PCFSoftShadowMap
  renderer.domElement.setAttribute('aria-label', '可交互的开放圆形演播空间，一体化大屏随媒体信号实时切换')
  renderer.domElement.setAttribute('role', 'img')
  container.appendChild(renderer.domElement)

  // PBR 环境反射：柔和室内环境贴图，让皮肤/头发/金属有自然高光与反射（质感关键）。
  const pmrem = new THREE.PMREMGenerator(renderer)
  const room = new RoomEnvironment()
  const environmentTarget = pmrem.fromScene(room, 0.04)
  scene.environment = environmentTarget.texture
  scene.environmentIntensity = 0.75
  room.dispose()
  pmrem.dispose()

  const controls = new CameraControls(camera, renderer.domElement)
  controls.minDistance = 2.7
  controls.maxDistance = 20
  controls.minPolarAngle = Math.PI * 0.16
  controls.maxPolarAngle = Math.PI * 0.48
  controls.smoothTime = 0.72
  controls.draggingSmoothTime = 0.16
  controls.dollySpeed = 0.55
  controls.truckSpeed = 0.45

  const world = new THREE.Group()
  scene.add(world)

  // 指针焦点物件表：搭场景时登记，锚点全部来自场景几何。
  // 这里只存数据（id / 名字 / 锚点 / 类型），角度在 studio-focus.ts 里按主播位置现算，
  // 所以换站位、加物件不需要改焦点逻辑。
  const focusTargets: FocusTarget[] = []
  const focusById = new Map<string, FocusTarget>()

  function registerFocus(target: FocusTarget, objects: THREE.Object3D[]) {
    // 点击后站到哪：墙面物件取同方位角的走道点，其他物件沿半径向内退。
    // 在这里补一次，物件表和走位共用同一份几何，不在 StudioApp 里另算。
    const placed: FocusTarget = { ...target, approach: target.approach ?? focusApproach(target.anchor) }
    focusTargets.push(placed)
    focusById.set(placed.id, placed)
    for (const object of objects) object.userData.focusId = placed.id
  }

  const standard = (color: string, roughness = 0.65, metalness = 0.08) =>
    new THREE.MeshStandardMaterial({ color, roughness, metalness })
  const luminous = (color: string, intensity = 2) =>
    new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: intensity, roughness: 0.35 })

  const brass = standard('#c8b89a', 0.3, 0.62)       // 香槟金铝

  function addMesh(
    parent: THREE.Object3D,
    geometry: THREE.BufferGeometry,
    material: THREE.Material,
    position: Point = [0, 0, 0],
    shadow = true,
  ) {
    const item = new THREE.Mesh(geometry, material)
    item.position.set(...position)
    item.castShadow = shadow
    item.receiveShadow = shadow
    parent.add(item)
    return item
  }

  function addBox(parent: THREE.Object3D, size: Point, position: Point, material: THREE.Material, shadow = true) {
    return addMesh(parent, new THREE.BoxGeometry(...size), material, position, shadow)
  }

  function makeTexture(width: number, height: number, paint: (ctx: CanvasRenderingContext2D) => void) {
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const ctx = canvas.getContext('2d')
    if (!ctx) throw new Error('Canvas 2D is unavailable')
    paint(ctx)
    const texture = new THREE.CanvasTexture(canvas)
    texture.colorSpace = THREE.SRGBColorSpace
    texture.anisotropy = Math.min(renderer.capabilities.getMaxAnisotropy(), 8)
    return texture
  }

  function textMaterial(texture: THREE.Texture) {
    return new THREE.MeshBasicMaterial({ map: texture, toneMapped: false })
  }

  // 地面贴字贴图：只有字，没有底板。两行字直接落在地板上，用深色 + 轻微投影
  // 保证在浅灰地面上依然读得清。画布顶部对应世界 -z（屏幕方向），所以从观众侧（+z）看是正的。
  function makeFloorTextTexture(lines: readonly string[]): THREE.Texture {
    const W = 6720
    const H = 2100
    const line1 = (lines[0] ?? '').trim()
    const line2 = (lines[1] ?? '').trim()
    return makeTexture(W, H, (ctx) => {
      ctx.clearRect(0, 0, W, H)
      ctx.textAlign = 'center'
      ctx.textBaseline = 'alphabetic'
      // 轻微投影：让字从浅灰地板上浮起来一点。
      ctx.shadowColor = 'rgba(0, 0, 0, 0.28)'
      ctx.shadowBlur = 30
      ctx.shadowOffsetY = 12

      // 两行一样大，用颜色区分：主行深蓝灰、副行品牌蓝。
      const font = '600 450px -apple-system, BlinkMacSystemFont, "Helvetica Neue", "PingFang SC", sans-serif'
      ctx.font = font
      ctx.fillStyle = '#243240'
      ctx.fillText(line1, W / 2, 1020)

      ctx.fillStyle = '#0a84ff'
      ctx.fillText(line2, W / 2, 1620)

      // 关掉阴影，避免影响后续绘制（这里没有后续，但保持干净）。
      ctx.shadowColor = 'transparent'
      ctx.shadowBlur = 0
      ctx.shadowOffsetY = 0
    })
  }

  // 聚焦红点：激光笔的光晕。用 Sprite 始终面向相机，按距离缩放保持屏幕上大小恒定；
  // 加法混合让它在亮屏上也读得出来。射线检测时跳过它，否则红点会挡住自己。
  const FOCUS_RING = {
    scalePerMeter: 0.03,
    minScale: 0.08,
    maxScale: 0.62,
    // 大屏面板在锚点前 0.04m，偏移必须大于它，否则红点会被屏幕自己挡住。
    surfaceOffset: 0.12,
    pulseHz: 6.2,
  }
  const focusRing = new THREE.Sprite(new THREE.SpriteMaterial({
    map: makeTexture(128, 128, (ctx) => {
      ctx.clearRect(0, 0, 128, 128)
      // 外光晕（普通混合：白底屏幕上不会像加法那样洗成纯白）。
      const glow = ctx.createRadialGradient(64, 64, 10, 64, 64, 62)
      glow.addColorStop(0, 'rgba(255,60,48,0.55)')
      glow.addColorStop(0.45, 'rgba(255,45,34,0.22)')
      glow.addColorStop(1, 'rgba(255,30,22,0)')
      ctx.fillStyle = glow
      ctx.beginPath()
      ctx.arc(64, 64, 62, 0, Math.PI * 2)
      ctx.fill()
      // 实体红点：白热心 + 红边。
      const core = ctx.createRadialGradient(64, 64, 1, 64, 64, 26)
      core.addColorStop(0, 'rgba(255,255,255,1)')
      core.addColorStop(0.3, 'rgba(255,120,100,1)')
      core.addColorStop(0.75, 'rgba(240,40,26,1)')
      core.addColorStop(1, 'rgba(210,20,12,0.92)')
      ctx.fillStyle = core
      ctx.beginPath()
      ctx.arc(64, 64, 26, 0, Math.PI * 2)
      ctx.fill()
    }),
    transparent: true,
    opacity: 0,
    depthWrite: false,
    toneMapped: false,
  }))
  focusRing.visible = false
  focusRing.renderOrder = 20
  focusRing.raycast = () => {}
  scene.add(focusRing)

  const focusRaycaster = new THREE.Raycaster()
  const focusNdc = new THREE.Vector2()
  const ringOffset = new THREE.Vector3()

  // 弧形屏幕几何：把平面沿水平方向弯曲成圆弧，贴合大屏所在的圆柱面。
  // arcStart / arcEnd 是相对大屏中心的沿墙弧长；UV 仍按面板自身 0..1 铺满。
  function arcPanelGeometry(arcStart: number, arcEnd: number, height: number, radius: number, segments = 64) {
    const width = arcEnd - arcStart
    const geometry = new THREE.PlaneGeometry(width, height, segments, 1)
    const posAttr = geometry.attributes.position as THREE.BufferAttribute
    for (let i = 0; i < posAttr.count; i += 1) {
      const angle = (arcStart + posAttr.getX(i) + width / 2) / radius
      posAttr.setX(i, Math.sin(angle) * radius)
      posAttr.setZ(i, (1 - Math.cos(angle)) * radius)
    }
    geometry.computeVertexNormals()
    return geometry
  }

  const floor = addMesh(
    world,
    new THREE.PlaneGeometry(STUDIO_LAYOUT.floor.size, STUDIO_LAYOUT.floor.size),
    standard(STUDIO_LAYOUT.floor.color, STUDIO_LAYOUT.floor.roughness, STUDIO_LAYOUT.floor.metalness),
    [0, ROOM_FLOOR_Y, 0],
  )
  floor.rotation.x = -Math.PI / 2

  // 地面贴字：只有字没有底板，平铺在地板上（抬高一点避免 z-fighting）。
  // MeshBasic + toneMapped:false 保证字不被灯光/色调映射洗灰，永远清晰。
  const floorTextMaterial = new THREE.MeshBasicMaterial({
    map: makeFloorTextTexture(STUDIO_LAYOUT.floorText.lines),
    transparent: true,
    depthWrite: false,
    toneMapped: false,
  })
  const floorText = addMesh(
    world,
    new THREE.PlaneGeometry(STUDIO_LAYOUT.floorText.size[0], STUDIO_LAYOUT.floorText.size[1]),
    floorTextMaterial,
    [
      STUDIO_LAYOUT.floorText.position[0],
      ROOM_FLOOR_Y + STUDIO_LAYOUT.floorText.lift,
      STUDIO_LAYOUT.floorText.position[1],
    ],
    false,
  )
  floorText.rotation.x = -Math.PI / 2

  // 更换地面贴字：数组前两项（主行 / 副行）；传 null 或空数组隐藏。
  function setFloorText(lines: readonly string[] | null) {
    const text = (lines ?? []).map((line) => String(line).trim()).filter(Boolean).slice(0, 2)
    floorText.visible = text.length > 0
    if (!text.length) return
    const next = makeFloorTextTexture(text)
    const previous = floorTextMaterial.map
    floorTextMaterial.map = next
    floorTextMaterial.needsUpdate = true
    previous?.dispose()
  }

  // 环形墙：默认灰墙；贴图可以是 2:1 全景（裁地平线一带铺满）、
  // 手机全景（整幅纵向铺开）或普通图片（平铺墙纸）。UV 由 studio-backdrop 算。
  const WALL_HEIGHT = STUDIO_LAYOUT.wall.height
  const WALL_BASE_Y = STUDIO_LAYOUT.wall.baseY
  const WALL_BASE_COLOR = STUDIO_LAYOUT.wall.baseColor
  const wallMaterial = new THREE.MeshStandardMaterial({
    color: WALL_BASE_COLOR,
    roughness: STUDIO_LAYOUT.wall.roughness,
    metalness: STUDIO_LAYOUT.wall.metalness,
    side: THREE.DoubleSide,
  })
  const roomWall = new THREE.Mesh(
    new THREE.CylinderGeometry(
      ROOM_RADIUS, ROOM_RADIUS, WALL_HEIGHT, 128, 1, true,
      WALL_THETA_START, WALL_THETA_LENGTH,
    ),
    wallMaterial,
  )
  roomWall.position.y = WALL_BASE_Y + WALL_HEIGHT / 2
  roomWall.receiveShadow = true
  world.add(roomWall)

  let wallTexture: THREE.Texture | null = null
  let wallRequest = 0
  let wallDisposed = false
  const wallBackdrop: WallBackdropSnapshot = {
    url: null,
    mode: null,
    yaw: 0,
    image: null,
    repeat: null,
    offset: null,
  }

  function wallUvFor(mode: WallBackdropMode, width: number, height: number, yaw: number) {
    if (mode === 'equirect') return equirectWallUv(ROOM_RADIUS, WALL_HEIGHT, WALL_BASE_Y, WALL_EYE_HEIGHT, yaw)
    if (mode === 'cylindrical') return cylindricalWallUv(WALL_HEIGHT, WALL_BASE_Y, WALL_EYE_HEIGHT, yaw)
    const circumference = Math.PI * 2 * ROOM_RADIUS
    return tileWallUv(circumference, WALL_HEIGHT, width / Math.max(1, height), yaw)
  }

  function applyWallUv(texture: THREE.Texture, width: number, height: number, mode: WallBackdropMode, yaw: number) {
    const uv = wallUvFor(mode, width, height, yaw)
    // 只有换 wrap 才需要重传纹理；拖水平旋转只改 offset，每帧重传 4K 原图会卡。
    const wrapChanged = texture.wrapS !== THREE.RepeatWrapping || texture.wrapT !== THREE.ClampToEdgeWrapping
    texture.wrapS = THREE.RepeatWrapping
    // 纵向采样区间由 offset/repeat 限定在图片内，夹边即可，避免墙顶墙脚跳图。
    texture.wrapT = THREE.ClampToEdgeWrapping
    texture.repeat.set(uv.repeatX, uv.repeatY)
    texture.offset.set(uv.offsetX, uv.offsetY)
    if (wrapChanged) texture.needsUpdate = true
    wallBackdrop.repeat = { x: uv.repeatX, y: uv.repeatY }
    wallBackdrop.offset = { x: uv.offsetX, y: uv.offsetY }
  }

  function setWallYaw(yaw: number) {
    wallBackdrop.yaw = wrap01(yaw)
    if (!wallTexture || !wallBackdrop.mode || !wallBackdrop.image) return
    applyWallUv(wallTexture, wallBackdrop.image.width, wallBackdrop.image.height, wallBackdrop.mode, wallBackdrop.yaw)
  }

  function setWallBackdrop(url: string | null, options: { yaw?: number } = {}) {
    const request = ++wallRequest
    const yaw = wrap01(options.yaw ?? wallBackdrop.yaw)
    if (!url) {
      wallTexture?.dispose()
      wallTexture = null
      wallMaterial.map = null
      wallMaterial.color.set(WALL_BASE_COLOR)
      wallMaterial.needsUpdate = true
      Object.assign(wallBackdrop, { url: null, mode: null, yaw, image: null, repeat: null, offset: null })
      return
    }
    // 先记住本次的 yaw：图片回来前用户可能已经拖过滑杆，回来的图要按最新的转。
    wallBackdrop.yaw = yaw
    new THREE.TextureLoader().load(
      url,
      (texture) => {
        if (wallDisposed || request !== wallRequest) {
          texture.dispose()
          return
        }
        texture.colorSpace = THREE.SRGBColorSpace
        texture.anisotropy = Math.min(renderer.capabilities.getMaxAnisotropy(), 8)
        const image = texture.image as { width?: number; height?: number } | undefined
        const width = image?.width ?? 0
        const height = image?.height ?? 0
        const mode = backdropModeFor(width, height)
        const previous = wallTexture
        wallTexture = texture
        wallMaterial.map = texture
        // map 会和 material.color 相乘：有贴图时必须用白色，否则灰色会把图压暗。
        wallMaterial.color.set('#ffffff')
        wallMaterial.needsUpdate = true
        Object.assign(wallBackdrop, {
          url,
          mode,
          yaw: wallBackdrop.yaw,
          image: width && height ? { width, height } : null,
        })
        applyWallUv(texture, width, height, mode, wallBackdrop.yaw)
        previous?.dispose()
      },
      undefined,
      (cause) => {
        // 加载失败保持当前墙面：宁可还是上一张图，也别把场景刷成默认灰墙。
        if (request === wallRequest) console.warn('[studio] 墙面贴图加载失败', url, cause)
      },
    )
  }

  function getWallBackdrop(): WallBackdropSnapshot {
    return { ...wallBackdrop }
  }

  const ceiling = new THREE.Mesh(
    new THREE.CircleGeometry(ROOM_RADIUS, 128, CEILING_THETA_START, CEILING_THETA_LENGTH),
    new THREE.MeshStandardMaterial({ color: STUDIO_LAYOUT.ceiling.color, roughness: 0.95, metalness: 0.02 }),
  )
  ceiling.rotation.x = Math.PI / 2
  ceiling.position.y = STUDIO_LAYOUT.ceiling.y
  ceiling.receiveShadow = true
  world.add(ceiling)

  const ceilingRing = new THREE.Mesh(
    new THREE.TorusGeometry(STUDIO_LAYOUT.ceiling.ring.radius, STUDIO_LAYOUT.ceiling.ring.tube, 12, 128),
    luminous('#ffffff', STUDIO_LAYOUT.ceiling.ring.intensity),
  )
  ceilingRing.rotation.x = Math.PI / 2
  ceilingRing.position.y = STUDIO_LAYOUT.ceiling.ring.y
  world.add(ceilingRing)

  const ceilingRingTrim = new THREE.Mesh(
    new THREE.TorusGeometry(STUDIO_LAYOUT.ceiling.trim.radius, STUDIO_LAYOUT.ceiling.trim.tube, 8, 128),
    brass,
  )
  ceilingRingTrim.rotation.x = Math.PI / 2
  ceilingRingTrim.position.y = STUDIO_LAYOUT.ceiling.trim.y
  world.add(ceilingRingTrim)

  const ceilingGlow = new THREE.PointLight(
    STUDIO_LAYOUT.ceiling.glow.color,
    STUDIO_LAYOUT.ceiling.glow.intensity,
    STUDIO_LAYOUT.ceiling.glow.distance,
    STUDIO_LAYOUT.ceiling.glow.decay,
  )
  ceilingGlow.position.set(...STUDIO_LAYOUT.ceiling.glow.position)
  scene.add(ceilingGlow)

  // PerfXLab 待机标：分区没有内容时显示。纯代码绘制，换成品牌图只需替换这里。
  function makeLogoTexture(width: number, height: number) {
    return makeTexture(width, height, (ctx) => {
      const gradient = ctx.createLinearGradient(0, 0, 0, height)
      gradient.addColorStop(0, '#11141c')
      gradient.addColorStop(1, '#0a0c11')
      ctx.fillStyle = gradient
      ctx.fillRect(0, 0, width, height)
      const unit = Math.min(width, height)
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.fillStyle = '#ffffff'
      ctx.font = `600 ${Math.round(unit * 0.17)}px -apple-system, BlinkMacSystemFont, "Helvetica Neue", "PingFang SC", sans-serif`
      ctx.fillText('PerfXLab', width / 2, height / 2 - unit * 0.015)
      ctx.fillStyle = '#0a84ff'
      const barWidth = unit * 0.22
      ctx.fillRect(width / 2 - barWidth / 2, height / 2 + unit * 0.115, barWidth, Math.max(3, Math.round(unit * 0.009)))
      ctx.textAlign = 'left'
      ctx.textBaseline = 'alphabetic'
    })
  }

  // ===== 一体化大屏：一整块连续弧面，固定三个独立显示分区。
  // 左 4:3（人物视频）· 中 16:9（主画面）· 右 4:3（应用窗口）。
  // 分区尺寸与位置固定；每个分区有内容就显示内容，否则显示 PerfXLab Logo。
  // 一整块金框背板 + 深色底衬（分区之间露出深色拼接缝）。
  // 同一套分区结构可挂多块：正面主大屏 + 右侧第二块；窗口接入槽位覆盖主屏右区 + 右侧屏左/中/右。
  interface ScreenZone {
    id: ScreenZoneId
    mesh: THREE.Mesh
    material: THREE.MeshBasicMaterial
    fallback: THREE.Texture
    width: number
  }

  interface LedScreen {
    group: THREE.Group
    zones: Record<ScreenZoneId, ScreenZone>
    /** 屏中心沿墙弧长（相对主大屏中心，米）：算各分区世界锚点用。 */
    baseArc: number
  }

  function buildLedScreen(x: number, z: number, rotY: number, baseArc: number): LedScreen {
    const group = new THREE.Group()
    group.position.set(x, SCREEN_CENTER_Y, z)
    group.rotation.y = rotY
    world.add(group)
    const half = SCREEN_WALL_SPAN / 2
    addMesh(group, arcPanelGeometry(-half - 0.07, half + 0.07, SCREEN_ZONE_HEIGHT + 0.16, SCREEN_WALL_RADIUS), brass, [0, 0, -0.03], false)
    addMesh(group, arcPanelGeometry(-half - 0.02, half + 0.02, SCREEN_ZONE_HEIGHT + 0.04, SCREEN_WALL_RADIUS), new THREE.MeshBasicMaterial({ color: '#0b0b0e', toneMapped: false }), [0, 0, 0], false)
    const makeZone = (id: ScreenZoneId): ScreenZone => {
      const arc = SCREEN_ZONE_ARC[id]
      const fallback = makeLogoTexture(Math.round(900 * SCREEN_ZONE_ASPECT[id]), 900)
      const material = textMaterial(fallback)
      const mesh = addMesh(group, arcPanelGeometry(arc.start, arc.end, SCREEN_ZONE_HEIGHT, SCREEN_WALL_RADIUS), material, [0, 0, 0.04], false)
      return { id, mesh, material, fallback, width: SCREEN_ZONE_WIDTH[id] }
    }
    return {
      group,
      zones: { left: makeZone('left'), center: makeZone('center'), right: makeZone('right') },
      baseArc,
    }
  }

  const mainScreen = buildLedScreen(MAIN_SCREEN_WALL.x, MAIN_SCREEN_WALL.z, MAIN_SCREEN_WALL.rotY, 0)
  const zones = mainScreen.zones

  const sideScreenPos = sideScreenPlacement()
  const sideScreen = buildLedScreen(sideScreenPos.x, sideScreenPos.z, sideScreenPos.rotY, sideScreenPos.arc)
  const sideZones = sideScreen.zones

  // 大屏三个分区各自可聚焦：锚点取分区中心（由弧长算出来的世界坐标，不另写一份）。
  const SCREEN_ZONE_LABEL: Record<ScreenZoneId, string> = {
    left: '人物视频',
    center: '主画面',
    right: '应用画面',
  }
  // 中区在主播正后方：要看它必须转约 180°，留出颈眼 52° 后身体需要 128°。
  // 只给中区放宽到 130°；左右区和挂画仍在默认 100° 内，构图不至于全背对观众。
  const SCREEN_ZONE_BODY_CAP: Partial<Record<ScreenZoneId, number>> = {
    center: (130 * Math.PI) / 180,
  }
  // 右侧第二块屏同样可聚焦；右屏中心在约 100° 方向，中区同样放宽到 130°。
  const SIDE_ZONE_NAME: Record<ScreenZoneId, string> = { left: '左区', center: '中区', right: '右区' }
  const sideZoneAnchor = (id: ScreenZoneId): BodyPosition => {
    const angle = (sideScreen.baseArc + SCREEN_ZONE_ARC[id].center) / SCREEN_WALL_RADIUS
    return { x: Math.sin(angle) * SCREEN_WALL_RADIUS, y: SCREEN_CENTER_Y, z: -Math.cos(angle) * SCREEN_WALL_RADIUS }
  }
  for (const id of Object.keys(zones) as ScreenZoneId[]) {
    registerFocus({
      id: `screen.${id}`,
      label: `大屏·${SCREEN_ZONE_LABEL[id]}`,
      kind: 'screen',
      anchor: { ...SCREEN_ZONE_CENTER[id] },
      bodyCapRad: SCREEN_ZONE_BODY_CAP[id],
    }, [zones[id].mesh])
  }
  for (const id of Object.keys(sideZones) as ScreenZoneId[]) {
    registerFocus({
      id: `side.${id}`,
      label: `右屏·${SIDE_ZONE_NAME[id]}`,
      kind: 'screen',
      anchor: sideZoneAnchor(id),
      bodyCapRad: SCREEN_ZONE_BODY_CAP[id],
    }, [sideZones[id].mesh])
  }

  function textureSize(texture: THREE.Texture): { w: number; h: number } {
    const img = texture.image as { width?: number; height?: number; videoWidth?: number; videoHeight?: number } | undefined
    return { w: img?.videoWidth || img?.width || 0, h: img?.videoHeight || img?.height || 0 }
  }

  // cover 裁剪：内容保持宽高比铺满分区，超出部分居中裁掉。
  function applyZoneCover(zone: ScreenZone) {
    const texture = zone.material.map
    if (!texture) return
    const { w, h } = textureSize(texture)
    if (!w || !h) {
      texture.repeat.set(1, 1)
      texture.offset.set(0, 0)
      return
    }
    const texAspect = w / h
    const zoneAspect = zone.width / SCREEN_ZONE_HEIGHT
    if (texAspect > zoneAspect) {
      texture.repeat.set(zoneAspect / texAspect, 1)
      texture.offset.set((1 - zoneAspect / texAspect) / 2, 0)
    } else {
      texture.repeat.set(1, texAspect / zoneAspect)
      texture.offset.set(0, (1 - texAspect / zoneAspect) / 2)
    }
  }

  // 分区内容：给纹理就显示内容，null 回到 PerfXLab Logo。
  function setZoneContent(zone: ScreenZone, texture: THREE.Texture | null) {
    zone.material.map = texture || zone.fallback
    zone.material.needsUpdate = true
    applyZoneCover(zone)
  }

  const stripMaterials: THREE.MeshStandardMaterial[] = []
  for (const side of ['left', 'right'] as const) {
    const material = luminous('#ffffff', STUDIO_LAYOUT.lightStrips.intensity)
    stripMaterials.push(material)
    const p = wallPlacement(side === 'left' ? STUDIO_LAYOUT.lightStrips.wallX.left : STUDIO_LAYOUT.lightStrips.wallX.right, 0.25)
    const strip = addBox(world, STUDIO_LAYOUT.lightStrips.size, [p.x, STUDIO_LAYOUT.lightStrips.y, p.z + 0.05], material, false)
    strip.rotation.y = p.rotY
    registerFocus({
      id: `light.${side}`,
      label: side === 'left' ? '左灯带' : '右灯带',
      kind: 'light',
      anchor: { x: p.x, y: STUDIO_LAYOUT.lightStrips.y, z: p.z },
    }, [strip])
  }

  // 墙面挂画：挂在左侧灯带（x=-9.2）之外的外圈墙上，沿弧长等间距铺 6 幅。
  // 每幅 = 深胡桃木框 + 米白卡纸 + 画心（MeshBasic 不被环境光洗灰）+ 一盏射灯。
  // 画心「宽 = 高 × aspect」：默认图按各自比例，占位（src 为 null）显示 AWAITING，
  // 拖拽换图时按新图比例重算宽度，画框中心沿弧长不动。
  const wallArtFrame = standard('#221a14', 0.55, 0.1)
  const wallArtMat = standard('#ece4d3', 0.92, 0.02)
  const WALL_ART_HEIGHT = STUDIO_LAYOUT.wallArt.height

  interface WallArtRuntime {
    id: string
    label: string
    group: THREE.Group
    frame: THREE.Mesh
    mat: THREE.Mesh
    art: THREE.Mesh
    material: THREE.MeshBasicMaterial
    light: THREE.SpotLight
    highlight: THREE.LineSegments
    aspect: number
    /** 用户拖拽换过图：换图后默认图异步加载回来也不能覆盖。 */
    customized: boolean
  }
  const wallArtEntries: WallArtRuntime[] = []
  const wallArtById = new Map<string, WallArtRuntime>()

  // AWAITING 占位画心：米白宣纸底 + 墨色字，比例跟画框一致，换图前也有东西看。
  function makeAwaitingTexture(aspect: number): THREE.Texture {
    const height = 1024
    const width = Math.max(1, Math.round(height * aspect))
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const ctx = canvas.getContext('2d')
    if (!ctx) throw new Error('Canvas 2D is unavailable')
    const bg = ctx.createLinearGradient(0, 0, width, height)
    bg.addColorStop(0, '#f0ead9')
    bg.addColorStop(0.5, '#e9e1cf')
    bg.addColorStop(1, '#e3dac6')
    ctx.fillStyle = bg
    ctx.fillRect(0, 0, width, height)
    const inset = Math.max(3, Math.round(height * 0.02))
    ctx.strokeStyle = '#c9bda4'
    ctx.lineWidth = Math.max(1, Math.round(height * 0.004))
    ctx.strokeRect(inset, inset, width - inset * 2, height - inset * 2)
    ctx.fillStyle = '#3a332a'
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    const fontSize = Math.min(height * 0.1, (width * 0.86) / 8)
    ctx.font = `600 ${fontSize}px Georgia, "STKaiti", "KaiTi", serif`
    ctx.fillText('AWAITING', width / 2, height / 2)
    const texture = new THREE.CanvasTexture(canvas)
    texture.colorSpace = THREE.SRGBColorSpace
    texture.anisotropy = Math.min(renderer.capabilities.getMaxAnisotropy(), 8)
    return texture
  }

  // 用 Image 加载（要读 naturalWidth/naturalHeight 算比例）。
  function loadArtTexture(url: string, done: (texture: THREE.Texture, aspect: number) => void) {
    const img = new Image()
    img.onload = () => {
      const texture = new THREE.Texture(img)
      texture.colorSpace = THREE.SRGBColorSpace
      texture.anisotropy = Math.min(renderer.capabilities.getMaxAnisotropy(), 8)
      texture.needsUpdate = true
      done(texture, img.naturalWidth / Math.max(1, img.naturalHeight))
    }
    img.src = url
  }

  function resizeWallArt(entry: WallArtRuntime, aspect: number) {
    const width = WALL_ART_HEIGHT * aspect
    entry.aspect = aspect
    entry.frame.geometry.dispose()
    entry.frame.geometry = new THREE.BoxGeometry(width + 0.18, WALL_ART_HEIGHT + 0.18, 0.06)
    entry.mat.geometry.dispose()
    entry.mat.geometry = new THREE.PlaneGeometry(width + 0.04, WALL_ART_HEIGHT + 0.04)
    entry.art.geometry.dispose()
    entry.art.geometry = new THREE.PlaneGeometry(width, WALL_ART_HEIGHT)
    entry.highlight.geometry.dispose()
    entry.highlight.geometry = new THREE.EdgesGeometry(new THREE.BoxGeometry(width + 0.18, WALL_ART_HEIGHT + 0.18, 0.06))
  }

  function createWallArt(spec: { id: string; label: string; aspect: number; src: string | null }, arc: number) {
    const p = arcPlacement(arc, 0.1)
    const width = WALL_ART_HEIGHT * spec.aspect
    const group = new THREE.Group()
    group.position.set(p.x, STUDIO_LAYOUT.wallArt.hangY, p.z)
    group.rotation.y = p.rotY
    world.add(group)

    const material = new THREE.MeshBasicMaterial({ toneMapped: false })
    const frame = addBox(group, [width + 0.18, WALL_ART_HEIGHT + 0.18, 0.06], [0, 0, 0], wallArtFrame)
    const mat = addMesh(group, new THREE.PlaneGeometry(width + 0.04, WALL_ART_HEIGHT + 0.04), wallArtMat, [0, 0, 0.026], false)
    const art = addMesh(group, new THREE.PlaneGeometry(width, WALL_ART_HEIGHT), material, [0, 0, 0.032], false)

    // 拖拽悬停高亮边框：暖黄描边，默认熄灭；不参与射线（不挡画心命中）。
    const highlight = new THREE.LineSegments(
      new THREE.EdgesGeometry(new THREE.BoxGeometry(width + 0.18, WALL_ART_HEIGHT + 0.18, 0.06)),
      new THREE.LineBasicMaterial({ color: '#ffb84d', transparent: true, opacity: 0 }),
    )
    highlight.position.set(0, 0, 0.035)
    highlight.visible = false
    highlight.raycast = () => {}
    group.add(highlight)

    const artLight = new THREE.SpotLight(
      STUDIO_LAYOUT.wallArt.light.color,
      STUDIO_LAYOUT.wallArt.light.intensity,
      STUDIO_LAYOUT.wallArt.light.distance,
      STUDIO_LAYOUT.wallArt.light.angle,
      STUDIO_LAYOUT.wallArt.light.penumbra,
      STUDIO_LAYOUT.wallArt.light.decay,
    )
    artLight.position.set(p.x, STUDIO_LAYOUT.wallArt.light.y, p.z + STUDIO_LAYOUT.wallArt.light.forward)
    artLight.target.position.set(p.x, STUDIO_LAYOUT.wallArt.hangY, p.z)
    scene.add(artLight, artLight.target)

    const entry: WallArtRuntime = {
      id: spec.id, label: spec.label, group, frame, mat, art, material, light: artLight, highlight,
      aspect: spec.aspect, customized: false,
    }
    wallArtEntries.push(entry)
    wallArtById.set(spec.id, entry)

    if (spec.src) {
      loadArtTexture(spec.src, (texture, aspect) => {
        if (entry.customized) { texture.dispose(); return }
        if (Math.abs(aspect - entry.aspect) > 0.001) resizeWallArt(entry, aspect)
        entry.material.map = texture
        entry.material.needsUpdate = true
      })
    } else {
      entry.material.map = makeAwaitingTexture(spec.aspect)
      entry.material.needsUpdate = true
    }

    registerFocus({
      id: spec.id,
      label: spec.label,
      kind: 'art',
      anchor: { x: p.x, y: STUDIO_LAYOUT.wallArt.hangY, z: p.z },
    }, [group])
  }

  STUDIO_LAYOUT.wallArt.items.forEach((item, index) => {
    createWallArt(item, STUDIO_LAYOUT.wallArt.arcStart + index * STUDIO_LAYOUT.wallArt.spacing)
  })

  /**
   * 画框回到默认画心（预设里没有这一幅时用）：默认图重新加载，没有默认图的回占位。
   * 换预设时靠它把上一套留下的自定义画撤掉，否则两套预设的画面会叠在一起。
   */
  function resetWallArt(id: string) {
    const entry = wallArtById.get(id)
    if (!entry) return
    const spec = STUDIO_LAYOUT.wallArt.items.find((item) => item.id === id)
    entry.customized = false
    if (spec?.src) {
      loadArtTexture(spec.src, (texture, aspect) => {
        if (entry.customized) { texture.dispose(); return }
        if (Math.abs(aspect - entry.aspect) > 0.001) resizeWallArt(entry, aspect)
        const previous = entry.material.map
        entry.material.map = texture
        entry.material.needsUpdate = true
        if (previous && previous !== texture) previous.dispose()
      })
      return
    }
    if (spec && Math.abs(spec.aspect - entry.aspect) > 0.001) resizeWallArt(entry, spec.aspect)
    const previous = entry.material.map
    entry.material.map = makeAwaitingTexture(entry.aspect)
    entry.material.needsUpdate = true
    if (previous) previous.dispose()
  }

  function setWallArtImage(id: string, dataUrl: string) {
    const entry = wallArtById.get(id)
    if (!entry) return
    loadArtTexture(dataUrl, (texture, aspect) => {
      if (Math.abs(aspect - entry.aspect) > 0.001) resizeWallArt(entry, aspect)
      const old = entry.material.map
      entry.material.map = texture
      entry.material.needsUpdate = true
      entry.customized = true
      if (old && old !== texture) old.dispose()
    })
  }

  function getWallArt(): WallArtSnapshot[] {
    return wallArtEntries.map((e) => ({ id: e.id, label: e.label, aspect: e.aspect }))
  }

  function setWallArtHighlight(id: string | null, on: boolean) {
    for (const entry of wallArtEntries) {
      const active = on && entry.id === id
      entry.highlight.visible = active
      ;(entry.highlight.material as THREE.LineBasicMaterial).opacity = active ? 0.95 : 0
    }
  }

  let avatar = mountStudioAvatar(new THREE.Vector3(CENTER.x, CENTER.y, CENTER.z), options.avatarModelUrl)
  world.add(avatar.root)
  // 热换形象时回放的最近状态：新实例从 mountStudioAvatar 的默认值起步，
  // 不回放的话说话中换形象会掉回 listening、正在播的语义/表情/手势也会丢。
  let avatarLevel = 0
  let avatarPhase: AvatarPhase = 'listening'
  let avatarGaze: AvatarGaze = 'camera'
  let avatarLookAt: AvatarPoint | null = null
  let avatarWalk = 0
  let avatarGesture: AvatarGesture = 'neutral'
  let avatarSemantic: MotionSemantic | null = null
  let avatarMotion: AvatarMotion | null = null
  let avatarDance: AvatarDance | null = null

  const particlesGeometry = new THREE.BufferGeometry()
  const particlePositions = new Float32Array(STUDIO_LAYOUT.particles.count * 3)
  for (let i = 0; i < STUDIO_LAYOUT.particles.count; i += 1) {
    particlePositions[i * 3] = (Math.random() - 0.5) * STUDIO_LAYOUT.particles.spreadX
    particlePositions[i * 3 + 1] = Math.random() * STUDIO_LAYOUT.particles.ySpan + STUDIO_LAYOUT.particles.yMin
    particlePositions[i * 3 + 2] = (Math.random() - 0.5) * STUDIO_LAYOUT.particles.spreadZ + STUDIO_LAYOUT.particles.zBase
  }
  particlesGeometry.setAttribute('position', new THREE.BufferAttribute(particlePositions, 3))
  const particles = new THREE.Points(particlesGeometry, new THREE.PointsMaterial({
    color: STUDIO_LAYOUT.particles.color,
    size: STUDIO_LAYOUT.particles.size,
    transparent: true,
    opacity: STUDIO_LAYOUT.particles.opacity,
    depthWrite: false,
  }))
  // 漂浮粒子不参与拾取：否则一根射线被随机尘埃挡住，会让指针焦点莫名其妙丢目标。
  particles.raycast = () => {}
  world.add(particles)

  const hemisphere = new THREE.HemisphereLight(
    STUDIO_LAYOUT.lights.hemisphere.sky,
    STUDIO_LAYOUT.lights.hemisphere.ground,
    STUDIO_LAYOUT.lights.hemisphere.intensity,
  )
  scene.add(hemisphere)
  const key = new THREE.DirectionalLight(STUDIO_LAYOUT.lights.key.color, STUDIO_LAYOUT.lights.key.intensity)
  key.position.set(...STUDIO_LAYOUT.lights.key.position)
  key.castShadow = true
  key.shadow.mapSize.set(STUDIO_LAYOUT.lights.key.shadowMapSize, STUDIO_LAYOUT.lights.key.shadowMapSize)
  key.shadow.camera.left = STUDIO_LAYOUT.lights.key.shadow.left
  key.shadow.camera.right = STUDIO_LAYOUT.lights.key.shadow.right
  key.shadow.camera.top = STUDIO_LAYOUT.lights.key.shadow.top
  key.shadow.camera.bottom = STUDIO_LAYOUT.lights.key.shadow.bottom
  key.shadow.bias = STUDIO_LAYOUT.lights.key.shadow.bias
  scene.add(key)
  const rim = new THREE.DirectionalLight(STUDIO_LAYOUT.lights.rim.color, STUDIO_LAYOUT.lights.rim.intensity)
  rim.position.set(...STUDIO_LAYOUT.lights.rim.position)
  scene.add(rim)
  const warmLight = new THREE.PointLight(
    STUDIO_LAYOUT.lights.warm.color,
    STUDIO_LAYOUT.lights.warm.intensity,
    STUDIO_LAYOUT.lights.warm.distance,
    STUDIO_LAYOUT.lights.warm.decay,
  )
  warmLight.position.set(...STUDIO_LAYOUT.lights.warm.position)
  scene.add(warmLight)

  let activeShot: StudioShot = 'wide'
  let targetFov = camera.fov
  let portrait = false
  let danceFraming = false
  // 自定义机位不套演播室轴心；镜头过渡期间也不要改轴心。
  let customViewActive = false
  let viewTransitioning = false
  let viewToken = 0
  // wide 的自定义旋转：绕演播室轴心转相机，look-at 留在主持位/大屏上。
  const WIDE_ORBIT = new THREE.Vector3(STUDIO_ORBIT[0], STUDIO_ORBIT[1], STUDIO_ORBIT[2])
  let wideDrag: {
    id: number
    startX: number
    startY: number
    p0: THREE.Vector3
    t0: THREE.Vector3
    right: THREE.Vector3
  } | null = null
  // 环视机位：机位钉在中轴观众点，拖动只改 yaw / pitch，不位移。
  let orbitYaw = 0
  let orbitPitch = 0
  // 环视自动跟拍：人走位时把镜头对过去。操作员一拖，镜头就归他 —— 不再自己抢回来，
  // 重新点「环视」才恢复跟拍并回正。
  let orbitLastMoveAt = 0
  let orbitManual = false
  const orbitLastPos = new THREE.Vector3()
  let orbitDrag: {
    id: number
    startX: number
    startY: number
    yaw: number
    pitch: number
  } | null = null
  // 触屏两指捏合：手势开始时的两指间距 + 当时的环视 fov / 特写推拉距离。
  let cameraPinch: { spread: number; fov: number; distance: number } | null = null
  const DEFAULT_MIN_POLAR = Math.PI * 0.16
  const DEFAULT_MAX_POLAR = Math.PI * 0.48
  // AI 机位盯的高度：平时盯脸（见 AI_TARGET_HEIGHT），跳舞时降到腰腿之间好让全身入画。
  let aiTargetHeight = AI_TARGET_HEIGHT
  // AI 特写 = 绕数字人的一台「虚拟导轨」：推拉距离 + 相对正前方的偏角 + 俯仰。
  // 三个量都由机位定义推出来，之后归操作员：跟着人走位、转身，但不会被自动构图改回去。
  let aiDistance = 0
  let aiOrbitYaw = 0
  let aiOrbitPitch = 0
  let aiDrag: {
    id: number
    startX: number
    startY: number
    yaw: number
    pitch: number
  } | null = null
  let alive = true
  let frame = 0
  let lastRenderAt = 0
  const clock = new THREE.Clock()

  // ===== 悬浮全息玻璃屏（组件化）：准备对词屏 + 直播对话屏共用一块 =====
  // 准备阶段对词、直播阶段点数字人对话，同一块屏随阶段切换内容、随数字人走位。
  const glassDeps = {
    scene,
    world,
    camera,
    renderer,
    makeTexture,
    getFollow: () => ({
      x: avatar.root.position.x,
      y: avatar.root.position.y,
      z: avatar.root.position.z,
      yaw: avatar.root.rotation.y,
    }),
  }
  const glassScreen = mountGlassScreen(glassDeps, GLASS_SCREEN_SPEC)

  // ===== 内层全息世界：圆圈内部再虚拟出来的一层 3D 影像（程序化城市 / 沙漠 / GLB 模型） =====
  // 原始 3D 世界全部保留；影像收在房间半径内，数字人站位周围与镜头走廊留空。
  const holoErrorListeners = new Set<(id: string, message: string) => void>()
  const holoWorld = mountHoloWorld({
    world,
    camera,
    onError: (id, message) => { for (const listener of holoErrorListeners) listener(id, message) },
  }, {
    center: { x: 0, z: 0 },
    radius: ROOM_RADIUS - 0.6,
    floorY: ROOM_FLOOR_Y,
    ceilingY: STUDIO_LAYOUT.ceiling.y,
    home: { x: CENTER.x, z: CENTER.z },
    seed: 20261214,
  })

  function setGlassScreen(visible: boolean, immediate = false) {
    glassScreen.setVisible(visible, immediate)
  }

  function getGlassScreenQuad(): GlassScreenQuad | null {
    return glassScreen.getQuad()
  }

  function isOrbitView() {
    return activeShot === 'orbit' && !customViewActive
  }

  function isAiView() {
    return activeShot === 'ai' && !customViewActive
  }

  function restorePolarLimits() {
    controls.minPolarAngle = DEFAULT_MIN_POLAR
    controls.maxPolarAngle = DEFAULT_MAX_POLAR
  }

  function syncCameraMode() {
    // wide / 环视 / AI 特写的转动和缩放都由我们自己接管（调完就停住，不回弹、不被抢回去）；
    // 只有自定义机位仍交给 CameraControls 绕被摄对象转。
    const wide = activeShot === 'wide' && !customViewActive
    const manual = wide || isOrbitView() || isAiView()
    const orbit = isOrbitView()
    controls.mouseButtons.left = manual ? CameraControls.ACTION.NONE : CameraControls.ACTION.ROTATE
    controls.mouseButtons.right = manual ? CameraControls.ACTION.NONE : CameraControls.ACTION.TRUCK
    controls.mouseButtons.middle = manual ? CameraControls.ACTION.NONE : CameraControls.ACTION.DOLLY
    controls.mouseButtons.wheel = manual ? CameraControls.ACTION.NONE : CameraControls.ACTION.DOLLY
    controls.touches.one = manual ? CameraControls.ACTION.NONE : CameraControls.ACTION.TOUCH_ROTATE
    controls.touches.two = manual ? CameraControls.ACTION.NONE : CameraControls.ACTION.TOUCH_DOLLY_TRUCK
    controls.touches.three = manual ? CameraControls.ACTION.NONE : CameraControls.ACTION.TOUCH_TRUCK
    // 环视机位与 target 等高，极角到 90°，先放开限制；离开环视的过渡结束后再收回。
    if (orbit) {
      controls.minPolarAngle = 0.02
      controls.maxPolarAngle = Math.PI - 0.02
    }
  }

  function applyViewInternal(view: ShotView, animate = true, custom = false) {
    cancelWideDrag()
    cancelOrbitDrag()
    cancelAiDrag()
    customViewActive = custom
    syncCameraMode()
    targetFov = view.fov
    if (!animate) {
      camera.fov = targetFov
      camera.updateProjectionMatrix()
    }
    const token = ++viewToken
    viewTransitioning = true
    const promise = controls.normalizeRotations().setLookAt(...view.position, ...view.target, animate)
    if (animate) {
      void promise.then(() => {
        if (token !== viewToken) return
        viewTransitioning = false
        if (!isOrbitView()) restorePolarLimits()
      })
    } else {
      viewTransitioning = false
      if (!isOrbitView()) restorePolarLimits()
    }
  }

  function applyView(view: ShotView, animate = true) {
    applyViewInternal(view, animate, true)
  }

  function getView(): ShotView {
    const position = controls.getPosition(new THREE.Vector3())
    const target = controls.getTarget(new THREE.Vector3())
    return { position: [position.x, position.y, position.z], target: [target.x, target.y, target.z], fov: camera.fov }
  }

  // ===== 机位标记：检查布置用 =====
  // 每个机位画一台朝向 target 的小相机、一条指向 target 的线、target 上的小圆点，头顶挂名称牌。
  // 相机自己所在的机位不画 —— 标记就在镜头里，会糊住画面（每帧按距离隐藏）。
  const GUIDE_COLOR = '#0a84ff'
  const GUIDE_CUSTOM_COLOR = '#ff9f0a'
  let cameraGuides: THREE.Group | null = null
  let cameraGuideEntries: Array<{ group: THREE.Group; position: THREE.Vector3; label: string }> = []
  let cameraGuidesCustom: CameraGuideSpec[] = []

  function disposeCameraGuides() {
    if (!cameraGuides) return
    scene.remove(cameraGuides)
    cameraGuides.traverse((item) => {
      // Sprite 用的是模块级共享几何体，不能 dispose；网格和线是自己的。
      if (item instanceof THREE.Mesh || item instanceof THREE.Line) item.geometry.dispose()
      const material = (item as THREE.Mesh).material
      const materials = Array.isArray(material) ? material : material ? [material] : []
      for (const one of materials) {
        const map = (one as THREE.MeshBasicMaterial).map
        if (map) map.dispose()
        one.dispose()
      }
    })
    cameraGuides = null
    cameraGuideEntries = []
  }

  function guideLabelSprite(label: string, color: string) {
    const texture = makeTexture(512, 128, (ctx) => {
      ctx.clearRect(0, 0, 512, 128)
      ctx.fillStyle = 'rgba(10, 12, 17, 0.88)'
      ctx.fillRect(6, 6, 500, 116)
      ctx.strokeStyle = color
      ctx.lineWidth = 6
      ctx.strokeRect(6, 6, 500, 116)
      ctx.fillStyle = '#ffffff'
      ctx.font = '600 42px -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif'
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.fillText(label, 256, 66)
    })
    const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map: texture, depthTest: false, toneMapped: false }))
    sprite.scale.set(1.7, 0.425, 1)
    sprite.renderOrder = 999
    return sprite
  }

  const GUIDE_UP = new THREE.Vector3(0, 1, 0)

  /**
   * 取景范围：从相机位置画四条棱到「目标点距离处」的取景框，框内半透明填充。
   * 宽高比用当前画面比例，fov 用机位自己的视场角 —— 框有多大，这台机位就拍多大。
   */
  function buildFrustum(position: THREE.Vector3, target: THREE.Vector3, fov: number, color: string) {
    const group = new THREE.Group()
    group.name = 'frustum'
    const distance = THREE.MathUtils.clamp(position.distanceTo(target), 1.5, 14)
    const halfHeight = distance * Math.tan(THREE.MathUtils.degToRad(fov) / 2)
    const halfWidth = halfHeight * camera.aspect
    const forward = target.clone().sub(position).normalize()
    const right = new THREE.Vector3().crossVectors(forward, GUIDE_UP)
    // 正俯视 / 正仰视时 forward 与 up 共线，叉积为零向量：退回用 +x 当右方向。
    if (right.lengthSq() < 1e-6) right.set(1, 0, 0)
    right.normalize()
    const up = new THREE.Vector3().crossVectors(right, forward).normalize()
    const center = position.clone().addScaledVector(forward, distance)
    const corners = [
      center.clone().addScaledVector(right, -halfWidth).addScaledVector(up, halfHeight),
      center.clone().addScaledVector(right, halfWidth).addScaledVector(up, halfHeight),
      center.clone().addScaledVector(right, halfWidth).addScaledVector(up, -halfHeight),
      center.clone().addScaledVector(right, -halfWidth).addScaledVector(up, -halfHeight),
    ]
    const points: THREE.Vector3[] = []
    for (let index = 0; index < 4; index++) {
      points.push(position, corners[index])
      points.push(corners[index], corners[(index + 1) % 4])
    }
    const edges = new THREE.LineSegments(
      new THREE.BufferGeometry().setFromPoints(points),
      new THREE.LineBasicMaterial({ color, toneMapped: false, transparent: true, opacity: 0.75 }),
    )
    const frame = new THREE.Mesh(
      new THREE.BufferGeometry().setFromPoints(corners).setIndex([0, 1, 2, 0, 2, 3]),
      new THREE.MeshBasicMaterial({
        color,
        toneMapped: false,
        transparent: true,
        opacity: 0.1,
        depthWrite: false,
        side: THREE.DoubleSide,
      }),
    )
    group.add(edges, frame)
    return group
  }

  function buildCameraGuides() {
    disposeCameraGuides()
    const table = portrait ? PORTRAIT_SHOTS : SHOTS
    const specs: Array<{ label: string; view: ShotView; color: string }> = [
      { label: 'CAM 01 空间全局', view: table.wide, color: GUIDE_COLOR },
      { label: 'CAM 02 AI 主播特写', view: table.ai, color: GUIDE_COLOR },
      { label: 'CAM 03 环视', view: table.orbit, color: GUIDE_COLOR },
      ...cameraGuidesCustom.map((item) => ({ label: item.label, view: item.view, color: GUIDE_CUSTOM_COLOR })),
    ]
    const root = new THREE.Group()
    root.name = 'camera-guides'
    for (const spec of specs) {
      const position = new THREE.Vector3(...spec.view.position)
      const target = new THREE.Vector3(...spec.view.target)
      const entry = new THREE.Group()
      // lookAt 让 +Z 指向 target（Object3D 的约定；相机/灯光才反过来）。
      const rig = new THREE.Group()
      rig.position.copy(position)
      rig.lookAt(target)
      const body = new THREE.Mesh(new THREE.BoxGeometry(0.34, 0.22, 0.46), new THREE.MeshBasicMaterial({ color: spec.color, toneMapped: false }))
      body.position.z = -0.1
      const lens = new THREE.Mesh(new THREE.CylinderGeometry(0.09, 0.11, 0.18, 20), new THREE.MeshBasicMaterial({ color: '#11141c', toneMapped: false }))
      lens.rotation.x = Math.PI / 2
      lens.position.z = 0.2
      rig.add(body, lens)
      const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints([position, target]), new THREE.LineBasicMaterial({ color: spec.color, toneMapped: false }))
      const dot = new THREE.Mesh(new THREE.SphereGeometry(0.07, 16, 12), new THREE.MeshBasicMaterial({ color: spec.color, toneMapped: false }))
      dot.position.copy(target)
      const label = guideLabelSprite(spec.label, spec.color)
      label.position.copy(position)
      label.position.y += 0.42
      const frustum = buildFrustum(position, target, spec.view.fov, spec.color)
      entry.add(rig, line, dot, label, frustum)
      root.add(entry)
      cameraGuideEntries.push({ group: entry, position, label: spec.label })
    }
    scene.add(root)
    cameraGuides = root
  }

  function setCameraGuides(on: boolean, custom: CameraGuideSpec[] = []) {
    cameraGuidesCustom = custom
    if (!on) {
      disposeCameraGuides()
      return
    }
    buildCameraGuides()
  }

  function getCameraGuides() {
    return {
      on: !!cameraGuides,
      total: cameraGuideEntries.length,
      visible: cameraGuideEntries.filter((entry) => entry.group.visible).length,
      labels: cameraGuideEntries.map((entry) => entry.label),
      entries: cameraGuideEntries.map((entry) => ({
        label: entry.label,
        visible: entry.group.visible,
        frustum: !!entry.group.getObjectByName('frustum'),
      })),
    }
  }

  /** 按「绕人的虚拟导轨」摆 AI 机位：中心是人脸高度，偏角/俯仰/距离由操作员控制。 */
  function computeAiView(fov: number): ShotView {
    const yaw = avatar.root.rotation.y
    const rightX = Math.cos(yaw), rightZ = -Math.sin(yaw)
    const fwdX = Math.sin(yaw), fwdZ = Math.cos(yaw)
    const targetX = avatar.root.position.x
    const targetY = avatar.root.position.y + aiTargetHeight
    const targetZ = avatar.root.position.z
    const horizontal = aiDistance * Math.cos(aiOrbitPitch)
    return {
      position: [
        targetX + (rightX * Math.sin(aiOrbitYaw) + fwdX * Math.cos(aiOrbitYaw)) * horizontal,
        targetY + aiDistance * Math.sin(aiOrbitPitch),
        targetZ + (rightZ * Math.sin(aiOrbitYaw) + fwdZ * Math.cos(aiOrbitYaw)) * horizontal,
      ],
      target: [targetX, targetY, targetZ],
      fov,
    }
  }

  function setShot(shot: StudioShot, animate = true) {
    activeShot = shot
    let definition: ShotView = (portrait ? PORTRAIT_SHOTS : SHOTS)[shot]
    if (shot === 'orbit') {
      // 切到环视时直接对准数字人当前方位，不要先归零再甩过去；同时把镜头交回自动跟拍。
      const bearing = orbitBearing()
      orbitYaw = bearing.yaw
      orbitPitch = bearing.pitch
      orbitManual = false
      orbitLastPos.copy(avatar.root.position)
      const point = orbitTarget()
      definition = { ...definition, target: [point.x, point.y, point.z] }
    }
    if (shot === 'ai') {
      if (danceFraming) definition = portrait ? DANCE_AI_SHOT_PORTRAIT : DANCE_AI_SHOT
      aiTargetHeight = danceFraming ? definition.target[1] : AI_TARGET_HEIGHT
      // 机位定义是「数字人站在 CENTER、面向观众」时的绝对位置，换成绕人的偏角 + 俯仰 + 距离。
      // 之后这三个量归操作员：跟着人走位/转身，但不再被机位定义改回去（重新点特写才回正）。
      const dx = definition.position[0] - CENTER.x
      const dz = definition.position[2] - CENTER.z
      const dy = definition.position[1] - (CENTER.y + aiTargetHeight)
      aiDistance = Math.hypot(dx, dy, dz)
      aiOrbitYaw = Math.atan2(dx, dz)
      aiOrbitPitch = Math.asin(Math.max(-1, Math.min(1, dy / Math.max(aiDistance, 0.001))))
      clampAiPitch()
      definition = computeAiView(definition.fov)
    }
    applyViewInternal(definition, animate, false)
  }

  function setDanceFraming(on: boolean) {
    if (danceFraming === on) return
    danceFraming = on
    if (activeShot === 'ai') setShot('ai', true)
  }

  function setLight(mode: StudioLight) {
    const preset = LIGHT_PRESETS[mode]
    key.color.set(preset.key)
    rim.color.set(preset.rim)
    warmLight.color.set(preset.ambient)
    warmLight.intensity = preset.ambientIntensity
    renderer.toneMappingExposure = preset.exposure
  }

  let programTexture: THREE.CanvasTexture | null = null
  let mediaTexture: THREE.Texture | null = null
  let mediaVideo: HTMLVideoElement | null = null
  let mediaKey = ''
  let hostVideoTexture: THREE.VideoTexture | null = null
  let hostVideoElement: HTMLVideoElement | null = null
  let hostVideoCrop: (() => void) | null = null
  const appScreenTextures: Partial<Record<WindowSlot, THREE.CanvasTexture>> = {}

  // 中区（主画面）优先级：媒体（图片/视频）> 幻灯标题 > PerfXLab Logo。
  // setProgram / setMedia 都走这里，避免互相覆盖。
  function applyCenterZone() {
    setZoneContent(zones.center, mediaTexture || programTexture || null)
  }

  function setProgram(title: string, subtitle: string) {
    const previous = programTexture
    programTexture = null
    if (title.trim()) {
      programTexture = makeTexture(1600, 900, (ctx) => {
        const gradient = ctx.createLinearGradient(0, 0, 1600, 900)
        gradient.addColorStop(0, '#ffffff')
        gradient.addColorStop(1, '#ececf1')
        ctx.fillStyle = gradient
        ctx.fillRect(0, 0, 1600, 900)
        ctx.fillStyle = '#0a84ff'
        ctx.fillRect(88, 82, 54, 7)
        ctx.font = '500 25px -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif'
        ctx.fillText('TONGTAI  /  LIVE SIGNAL', 88, 143)
        ctx.fillStyle = '#1d1d1f'
        ctx.font = '600 88px -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif'
        const chars = Array.from(title)
        const lines: string[] = []
        let line = ''
        for (const char of chars) {
          if (ctx.measureText(line + char).width > 1320 && line) {
            lines.push(line)
            line = char
          } else {
            line += char
          }
        }
        if (line) lines.push(line)
        lines.slice(0, 3).forEach((text, index) => ctx.fillText(text, 88, 330 + index * 116))
        ctx.fillStyle = '#6e6e73'
        ctx.font = '400 30px -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif'
        ctx.fillText(subtitle.slice(0, 72), 92, 735)
        ctx.fillStyle = '#86868b'
        ctx.font = '500 22px ui-monospace, monospace'
        ctx.fillText('REAL-TIME PROGRAM  /  3D STUDIO', 92, 805)
      })
    }
    applyCenterZone()
    previous?.dispose()
  }

  function clearMedia() {
    mediaKey = ''
    mediaTexture?.dispose()
    mediaTexture = null
    if (mediaVideo) {
      mediaVideo.pause()
      mediaVideo.removeAttribute('src')
      mediaVideo.load()
      mediaVideo = null
    }
    applyCenterZone()
  }

  function showMedia(texture: THREE.Texture) {
    mediaTexture = texture
    applyCenterZone()
  }

  function setMedia(media: { kind: string; url: string; title: string }) {
    const keyValue = `${media.kind}:${media.url}`
    if (keyValue === mediaKey) return
    clearMedia()
    if (!media.url || (media.kind !== 'image' && media.kind !== 'video')) return
    mediaKey = keyValue
    if (media.kind === 'image') {
      new THREE.TextureLoader().setCrossOrigin('anonymous').load(
        media.url,
        (texture) => {
          if (!alive || mediaKey !== keyValue) {
            texture.dispose()
            return
          }
          texture.colorSpace = THREE.SRGBColorSpace
          showMedia(texture)
        },
        undefined,
        () => {},
      )
      return
    }
    const video = document.createElement('video')
    video.crossOrigin = 'anonymous'
    video.muted = true
    video.loop = true
    video.playsInline = true
    video.src = media.url
    mediaVideo = video
    const texture = new THREE.VideoTexture(video)
    texture.colorSpace = THREE.SRGBColorSpace
    showMedia(texture)
    void video.play().catch(() => {})
  }

  function setHostVideo(video: HTMLVideoElement | null) {
    if (hostVideoElement && hostVideoCrop) hostVideoElement.removeEventListener('loadedmetadata', hostVideoCrop)
    hostVideoElement = video
    hostVideoCrop = null
    hostVideoTexture?.dispose()
    hostVideoTexture = null
    if (!video) {
      setZoneContent(zones.left, null)
      return
    }
    hostVideoTexture = new THREE.VideoTexture(video)
    hostVideoTexture.colorSpace = THREE.SRGBColorSpace
    setZoneContent(zones.left, hostVideoTexture)
    const crop = () => {
      if (!hostVideoTexture || hostVideoElement !== video) return
      applyZoneCover(zones.left)
    }
    hostVideoCrop = crop
    video.addEventListener('loadedmetadata', crop)
    video.addEventListener('resize', crop)
    crop()
  }

  // 窗口接入：画面由页面在 canvas 上按分区宽高比 contain 合成，场景只负责贴图；
  // 画布尺寸固定，所以不需要像人物视频那样监听 resize。
  // 每个槽位对应一块具体分区：主屏右区 + 右侧屏左/中/右（右侧屏三块都可接信号）。
  function windowZone(slot: WindowSlot): ScreenZone {
    switch (slot) {
      case 'main.right': return zones.right
      case 'side.left': return sideZones.left
      case 'side.center': return sideZones.center
      case 'side.right': return sideZones.right
    }
  }

  function setAppScreen(slot: WindowSlot, canvas: HTMLCanvasElement | null) {
    appScreenTextures[slot]?.dispose()
    delete appScreenTextures[slot]
    if (!canvas) {
      setZoneContent(windowZone(slot), null)
      return
    }
    const texture = new THREE.CanvasTexture(canvas)
    texture.colorSpace = THREE.SRGBColorSpace
    texture.anisotropy = Math.min(renderer.capabilities.getMaxAnisotropy(), 8)
    appScreenTextures[slot] = texture
    setZoneContent(windowZone(slot), texture)
  }

  function refreshAppScreen(slot: WindowSlot) {
    const texture = appScreenTextures[slot]
    if (texture) texture.needsUpdate = true
  }

  function setAvatarLevel(value: number) {
    avatarLevel = value
    avatar.setLevel(value)
  }

  function setAvatarPhase(value: AvatarPhase) {
    avatarPhase = value
    avatar.setPhase(value)
  }

  function setAvatarGaze(value: AvatarGaze) {
    avatarGaze = value
    // avatar.setGaze 会清掉 gazePoint，回放时也要保持同样的覆盖关系。
    avatarLookAt = null
    avatar.setGaze(value)
  }

  function setAvatarLookAt(point: AvatarPoint) {
    avatarLookAt = point ? { x: point.x, y: point.y, z: point.z } : null
    avatar.setGazePoint(point)
  }

  function getAvatarPose() {
    return {
      position: { x: avatar.root.position.x, y: avatar.root.position.y, z: avatar.root.position.z },
      yaw: avatar.root.rotation.y,
    }
  }

  function getFocusTargets() {
    return focusTargets.slice()
  }

  // 射线只认「第一个命中的东西」：主播、家具、墙都会挡住后面的物件，
  // 所以指针在主播身上时不会隔着她去聚焦大屏。
  function pickFocus(clientX: number, clientY: number): FocusTarget | null {
    const rect = renderer.domElement.getBoundingClientRect()
    if (!rect.width || !rect.height) return null
    focusNdc.set(
      ((clientX - rect.left) / rect.width) * 2 - 1,
      -((clientY - rect.top) / rect.height) * 2 + 1,
    )
    focusRaycaster.setFromCamera(focusNdc, camera)
    const hits = focusRaycaster.intersectObject(world, true)
    if (!hits.length) return null
    let node: THREE.Object3D | null = hits[0].object
    while (node) {
      const id = node.userData?.focusId as string | undefined
      if (id) return focusById.get(id) ?? null
      node = node.parent
    }
    return null
  }

  // 指针是否落在数字人身上：直播阶段点数字人弹出对话屏，走的是这条独立射线，
  // 不跟 focus 转身逻辑混在一起（点自己不该转身）。
  const avatarRaycaster = new THREE.Raycaster()
  const avatarNdc = new THREE.Vector2()
  function pickAvatar(clientX: number, clientY: number): boolean {
    const rect = renderer.domElement.getBoundingClientRect()
    if (!rect.width || !rect.height) return false
    avatarNdc.set(
      ((clientX - rect.left) / rect.width) * 2 - 1,
      -((clientY - rect.top) / rect.height) * 2 + 1,
    )
    avatarRaycaster.setFromCamera(avatarNdc, camera)
    return avatarRaycaster.intersectObject(avatar.root, true).length > 0
  }

  // 红点永远贴在物件锚点上，不跟鼠标走：鼠标移开物件，红点就跟着消失。
  function showFocusRing(anchor: AvatarPoint | null, alpha: number) {
    const opacity = THREE.MathUtils.clamp(alpha, 0, 1)
    if (!anchor || opacity <= 0.01) {
      focusRing.visible = false
      focusRing.material.opacity = 0
      return
    }
    focusRing.position.set(anchor.x, anchor.y, anchor.z)
    const distance = camera.position.distanceTo(focusRing.position)
    const scale = THREE.MathUtils.clamp(distance * FOCUS_RING.scalePerMeter, FOCUS_RING.minScale, FOCUS_RING.maxScale)
    focusRing.scale.setScalar(scale)
    // 贴面偏移：避免和大屏/墙共面时 z-fighting，也让光晕浮在表面一点。
    ringOffset.copy(camera.position).sub(focusRing.position).normalize().multiplyScalar(FOCUS_RING.surfaceOffset)
    focusRing.position.add(ringOffset)
    focusRing.material.opacity = opacity * (0.86 + Math.sin(clock.elapsedTime * FOCUS_RING.pulseHz) * 0.14)
    focusRing.visible = true
  }

  function getFocusRingState() {
    return {
      visible: focusRing.visible,
      opacity: focusRing.material.opacity,
      x: focusRing.position.x,
      y: focusRing.position.y,
      z: focusRing.position.z,
      scale: focusRing.scale.x,
    }
  }

  function cancelWideDrag() {
    if (!wideDrag) return
    wideDrag = null
    window.removeEventListener('pointermove', onWidePointerMove)
    window.removeEventListener('pointerup', onWidePointerUp)
    window.removeEventListener('pointercancel', onWidePointerUp)
  }

  function cancelOrbitDrag() {
    if (!orbitDrag) return
    orbitDrag = null
    window.removeEventListener('pointermove', onOrbitPointerMove)
    window.removeEventListener('pointerup', onOrbitPointerUp)
    window.removeEventListener('pointercancel', onOrbitPointerUp)
  }

  function cancelAiDrag() {
    if (!aiDrag) return
    aiDrag = null
    window.removeEventListener('pointermove', onAiPointerMove)
    window.removeEventListener('pointerup', onAiPointerUp)
    window.removeEventListener('pointercancel', onAiPointerUp)
  }

  /** 当前数字人在环视机位里的方位：只跟水平 yaw，俯仰恒为 0（平视，机位与屏幕中心等高）。 */
  function orbitBearing(): { yaw: number; pitch: number } {
    const dx = avatar.root.position.x - ORBIT_POSITION[0]
    const dz = avatar.root.position.z - ORBIT_POSITION[2]
    return {
      yaw: Math.atan2(dx, -dz),
      pitch: 0,
    }
  }

  function orbitTarget(): THREE.Vector3 {
    // yaw=0 看向大屏；拖动只改视角方向，机位钉死在 ORBIT_POSITION。
    const cosPitch = Math.cos(orbitPitch)
    return new THREE.Vector3(
      ORBIT_POSITION[0] + Math.sin(orbitYaw) * cosPitch * ORBIT_LOOK_DISTANCE,
      ORBIT_POSITION[1] + Math.sin(orbitPitch) * ORBIT_LOOK_DISTANCE,
      ORBIT_POSITION[2] - Math.cos(orbitYaw) * cosPitch * ORBIT_LOOK_DISTANCE,
    )
  }

  function applyOrbitLook(animate = false) {
    const target = orbitTarget()
    controls.setLookAt(ORBIT_POSITION[0], ORBIT_POSITION[1], ORBIT_POSITION[2], target.x, target.y, target.z, animate)
  }

  /** 环视缩放：只改视场角，机位不动；render loop 阻尼追 targetFov，所以手感是连续的。 */
  function zoomOrbit(fov: number) {
    targetFov = Math.min(ORBIT_FOV_MAX, Math.max(ORBIT_FOV_MIN, fov))
  }

  /** AI 特写缩放：沿虚拟导轨推拉，跟 wide 的滚轮推拉同一套手感。 */
  function zoomAi(distance: number) {
    aiDistance = Math.min(AI_ZOOM_MAX, Math.max(AI_ZOOM_MIN, distance))
    clampAiPitch()
  }

  /** AI 机位俯仰边界：按当前距离现算，镜头别钻到地板下，也别顶穿天花板。 */
  function clampAiPitch() {
    const pivotY = avatar.root.position.y + aiTargetHeight
    const reach = Math.max(0.3, aiDistance)
    const lo = Math.asin(Math.max(-1, Math.min(1, (AI_CAMERA_Y_MIN - pivotY) / reach)))
    const hi = Math.asin(Math.max(-1, Math.min(1, (AI_CAMERA_Y_MAX - pivotY) / reach)))
    aiOrbitPitch = Math.max(Math.min(lo, hi), Math.min(Math.max(lo, hi), aiOrbitPitch))
  }

  /**
   * 立刻把相机摆到当前导轨位（拖拽 / 缩放的即时反馈；渲染循环里也会每帧摆一次）。
   * 必须走 setLookAt 而不是直接改 camera.position + setTarget：CameraControls 的
   * getPosition/getTarget（保存机位、getView）读的是它自己那份球形状态，直接改相机
   * 会让这两份状态脱节 —— 画面上动了，导出来的视角还是旧的。
   */
  function applyAiLook() {
    const view = computeAiView(targetFov)
    controls.setLookAt(view.position[0], view.position[1], view.position[2], view.target[0], view.target[1], view.target[2], false)
  }

  /**
   * 环视 / 特写的滚轮是「3D 世界放大」，不是浏览器整页放大。
   * CameraControls 的 mouseButtons.wheel 在这两个机位是 ACTION.NONE，它会直接 return、
   * 连 preventDefault 都不做 —— 浏览器于是把 macOS 触控板的捏合（ctrl + wheel）当成
   * 页面缩放，画面糊成一张位图。所以这两个机位自己收滚轮：环视收放视场角，特写收放距离。
   */
  function onCameraWheel(event: WheelEvent) {
    const orbit = isOrbitView()
    const ai = isAiView()
    if (!orbit && !ai) return
    event.preventDefault()
    const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 100 : 1
    const delta = Math.max(-240, Math.min(240, event.deltaY * unit))
    if (!delta) return
    // 向上滚 / 捏合张开（deltaY < 0）= 放大：环视收窄视场角，特写往前推。
    const factor = Math.exp(delta * CAMERA_ZOOM_PER_PX)
    if (orbit) zoomOrbit(targetFov * factor)
    else zoomAi(aiDistance * factor)
  }

  /** 触屏两指间距（px）：捏合用它算比例。 */
  function touchSpread(touches: TouchList) {
    const dx = touches[0].clientX - touches[1].clientX
    const dy = touches[0].clientY - touches[1].clientY
    return Math.hypot(dx, dy) || 1
  }

  function onCameraTouchStart(event: TouchEvent) {
    if ((!isOrbitView() && !isAiView()) || event.touches.length !== 2) return
    // 第二根手指落下 = 改捏合：先收掉单指拖动，免得同一个手势里又转又缩。
    cancelOrbitDrag()
    cancelAiDrag()
    cameraPinch = { spread: touchSpread(event.touches), fov: targetFov, distance: aiDistance }
  }

  function onCameraTouchMove(event: TouchEvent) {
    if (!cameraPinch || event.touches.length !== 2) return
    const orbit = isOrbitView()
    if (!orbit && !isAiView()) return
    event.preventDefault()
    // 两指张开（当前间距更大）= 放大。
    const ratio = cameraPinch.spread / touchSpread(event.touches)
    if (orbit) zoomOrbit(cameraPinch.fov * ratio)
    else zoomAi(cameraPinch.distance * ratio)
  }

  function onCameraTouchEnd() {
    cameraPinch = null
  }

  function onCameraPointerDown(event: PointerEvent) {
    if (event.button !== 0 || wideDrag || orbitDrag || aiDrag) return
    if (customViewActive || viewTransitioning) return
    if (activeShot === 'orbit') {
      orbitDrag = {
        id: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        yaw: orbitYaw,
        pitch: orbitPitch,
      }
      window.addEventListener('pointermove', onOrbitPointerMove, { passive: false })
      window.addEventListener('pointerup', onOrbitPointerUp)
      window.addEventListener('pointercancel', onOrbitPointerUp)
      return
    }
    if (activeShot === 'ai') {
      aiDrag = {
        id: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        yaw: aiOrbitYaw,
        pitch: aiOrbitPitch,
      }
      window.addEventListener('pointermove', onAiPointerMove, { passive: false })
      window.addEventListener('pointerup', onAiPointerUp)
      window.addEventListener('pointercancel', onAiPointerUp)
      return
    }
    if (activeShot !== 'wide') return
    const p0 = controls.getPosition(new THREE.Vector3())
    const t0 = controls.getTarget(new THREE.Vector3())
    const direction = t0.clone().sub(p0).normalize()
    const right = new THREE.Vector3().crossVectors(direction, camera.up).normalize()
    if (right.lengthSq() < 1e-6) right.set(1, 0, 0)
    wideDrag = { id: event.pointerId, startX: event.clientX, startY: event.clientY, p0, t0, right }
    window.addEventListener('pointermove', onWidePointerMove, { passive: false })
    window.addEventListener('pointerup', onWidePointerUp)
    window.addEventListener('pointercancel', onWidePointerUp)
  }

  function onOrbitPointerMove(event: PointerEvent) {
    if (!orbitDrag || event.pointerId !== orbitDrag.id) return
    event.preventDefault()
    // 操作员一动手，环视就不再自动跟人（直到重新点「环视」）。
    orbitManual = true
    const height = renderer.domElement.clientHeight || 1
    // 抓画面：向右拖看左边，向下拖抬头；yaw 不设限可以转满一圈，pitch 夹在 ±31°。
    orbitYaw = orbitDrag.yaw - ((event.clientX - orbitDrag.startX) / height) * Math.PI * 1.6
    orbitPitch = Math.max(
      -ORBIT_PITCH_LIMIT,
      Math.min(ORBIT_PITCH_LIMIT, orbitDrag.pitch + ((event.clientY - orbitDrag.startY) / height) * Math.PI * 0.8),
    )
    applyOrbitLook(false)
  }

  function onOrbitPointerUp(event: PointerEvent) {
    if (!orbitDrag || event.pointerId !== orbitDrag.id) return
    cancelOrbitDrag()
  }

  function onAiPointerMove(event: PointerEvent) {
    if (!aiDrag || event.pointerId !== aiDrag.id) return
    event.preventDefault()
    const height = renderer.domElement.clientHeight || 1
    // 抓画面：向右拖绕到右前方看，向下拖把镜头压低（抬眼看人）。
    aiOrbitYaw = aiDrag.yaw - ((event.clientX - aiDrag.startX) / height) * Math.PI * 1.6
    aiOrbitPitch = aiDrag.pitch - ((event.clientY - aiDrag.startY) / height) * Math.PI * 0.8
    clampAiPitch()
    applyAiLook()
  }

  function onAiPointerUp(event: PointerEvent) {
    if (!aiDrag || event.pointerId !== aiDrag.id) return
    cancelAiDrag()
  }

  function onWidePointerMove(event: PointerEvent) {
    if (!wideDrag || event.pointerId !== wideDrag.id) return
    event.preventDefault()
    const height = renderer.domElement.clientHeight || 1
    // 横向绕房间 Y 轴；纵向给一点俯仰，绕初始相机右轴，避免把房间转roll。
    const yaw = -((event.clientX - wideDrag.startX) / height) * Math.PI * 1.6
    const pitch = Math.max(-0.28, Math.min(0.28, -((event.clientY - wideDrag.startY) / height) * Math.PI * 0.8))
    const qYaw = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), yaw)
    const qPitch = new THREE.Quaternion().setFromAxisAngle(wideDrag.right, pitch)
    const q = qYaw.multiply(qPitch)
    const p = wideDrag.p0.clone().sub(WIDE_ORBIT).applyQuaternion(q).add(WIDE_ORBIT)
    controls.setLookAt(p.x, p.y, p.z, wideDrag.t0.x, wideDrag.t0.y, wideDrag.t0.z, false)
  }

  function onWidePointerUp(event: PointerEvent) {
    if (!wideDrag || event.pointerId !== wideDrag.id) return
    cancelWideDrag()
  }

  function onControlStart(listener: () => void) {
    const handler = () => listener()
    controls.addEventListener('controlstart', handler)
    return () => controls.removeEventListener('controlstart', handler)
  }


  function setAvatarWalk(value: number) {
    avatarWalk = value
    avatar.setWalk(value)
  }

  function setAvatarGesture(value: AvatarGesture) {
    avatarGesture = value
    avatar.setGesture(value)
  }

  function setAvatarSemantic(value: MotionSemantic | null) {
    const ok = avatar.setSemantic(value)
    if (ok) avatarSemantic = value
    return ok
  }

  function setAvatarTransform(position: { x: number; y: number; z: number }, yaw: number) {
    // 位移的写入权在 avatar（locomotion）：scene 只转发意图，不直接改 root。
    avatar.setTransform(position, yaw)
  }

  function setAvatarMotion(value: AvatarMotion | null) {
    avatarMotion = value
    avatar.setMotion(value)
  }

  function setAvatarDance(value: AvatarDance | null) {
    avatarDance = value
    avatar.setDance(value)
  }

  /** 状态与事件直接转发——scene 不加工，保证只有一个来源。 */
  function avatarState() {
    return avatar.state()
  }

  // 热换会替换 avatar 实例；订阅得记下来，换完重新挂到新实例上，
  // 否则 modeChange / actionEnd / loadError 会停在旧的（已 dispose）avatar 上。
  const avatarSubscriptions: Array<{
    name: AvatarEventName
    cb: (payload: AvatarEventPayload[AvatarEventName]) => void
    off: () => void
  }> = []

  function onAvatarEvent<K extends AvatarEventName>(
    name: K,
    cb: (payload: AvatarEventPayload[K]) => void,
  ) {
    const entry = {
      name,
      cb: cb as (payload: AvatarEventPayload[AvatarEventName]) => void,
      off: () => {},
    }
    entry.off = avatar.on(name, cb)
    avatarSubscriptions.push(entry)
    return () => {
      const at = avatarSubscriptions.indexOf(entry)
      if (at >= 0) avatarSubscriptions.splice(at, 1)
      entry.off()
    }
  }

  /** 场景侧广播（热换空窗）：不经过 avatar 实例，直接交给订阅者。 */
  function notifyAvatarEvent<K extends AvatarEventName>(name: K, payload: AvatarEventPayload[K]) {
    for (const sub of [...avatarSubscriptions]) {
      if (sub.name !== name) continue
      try { (sub.cb as (p: AvatarEventPayload[K]) => void)(payload) } catch { /* 订阅者出错不影响场景 */ }
    }
  }

  function resize() {
    const width = container.clientWidth
    const height = container.clientHeight
    if (!width || !height) return
    const nextPortrait = height > width * 1.08
    const orientationChanged = nextPortrait !== portrait
    portrait = nextPortrait
    renderer.setSize(width, height, false)
    camera.aspect = width / height
    camera.updateProjectionMatrix()
    if (orientationChanged) setShot(activeShot, false)
    // 横竖屏换的是机位表，窗口缩放换的是取景框宽高比：两种情况都要重建标记。
    if (cameraGuides) buildCameraGuides()
  }

  const resizeObserver = new ResizeObserver(resize)
  resizeObserver.observe(container)
  resize()
  setShot('wide', false)
  renderer.domElement.addEventListener('pointerdown', onCameraPointerDown)
  // 滚轮 / 捏合：环视拿来缩放（见 onCameraWheel），其余机位由 CameraControls 消费。
  renderer.domElement.addEventListener('wheel', onCameraWheel, { passive: false })
  renderer.domElement.addEventListener('touchstart', onCameraTouchStart, { passive: false })
  renderer.domElement.addEventListener('touchmove', onCameraTouchMove, { passive: false })
  renderer.domElement.addEventListener('touchend', onCameraTouchEnd)
  renderer.domElement.addEventListener('touchcancel', onCameraTouchEnd)

  function animate(now = 0) {
    if (!alive) return
    frame = requestAnimationFrame(animate)
    if (now - lastRenderAt < 1000 / 60) return
    lastRenderAt = now
    const delta = Math.min(clock.getDelta(), 0.05)
    const elapsed = clock.elapsedTime
    controls.update(delta)
    if (activeShot === 'orbit' && !customViewActive && !viewTransitioning && !orbitDrag) {
      const moved = avatar.root.position.distanceToSquared(orbitLastPos) > 1e-6
      if (moved) {
        orbitLastMoveAt = now
        orbitLastPos.copy(avatar.root.position)
      }
      // 走位期间跟人；操作员自己拖过之后镜头就归他，不再抢回来。
      if (!orbitManual && now - orbitLastMoveAt < 1500) {
        const bearing = orbitBearing()
        const factor = 1 - Math.exp(-2.5 * delta)
        const deltaYaw = Math.atan2(Math.sin(bearing.yaw - orbitYaw), Math.cos(bearing.yaw - orbitYaw))
        orbitYaw += deltaYaw * factor
        orbitPitch += (bearing.pitch - orbitPitch) * factor
        applyOrbitLook(false)
      }
    }
    if (isAiView() && !viewTransitioning) {
      // 机位 = 人脸 + 操作员调出来的偏角/推拉距离：人走位、转身都跟，
      // 但角度和距离一直是他调的那份，不会过两秒自己弹回默认构图。
      applyAiLook()
    }
    if (Math.abs(camera.fov - targetFov) > 0.01) {
      camera.fov = THREE.MathUtils.damp(camera.fov, targetFov, 8, delta)
      camera.updateProjectionMatrix()
    }
    avatar.update(elapsed, delta)
    particles.rotation.y = elapsed * 0.008
    stripMaterials.forEach((material, index) => {
      material.emissiveIntensity = 1.5 + Math.sin(elapsed * 0.7 + index) * 0.18
    })
    // 屏跟随数字人走位；收放进度用阻尼，别让 3D 屏和 DOM 内容脱节。
    glassScreen.update(elapsed, delta)
    holoWorld.update(elapsed, delta)
    sky.update(elapsed, delta)
    // 相机自己所在的机位不画：标记就在镜头里，会糊住画面。
    if (cameraGuides) {
      for (const entry of cameraGuideEntries) {
        entry.group.visible = camera.position.distanceTo(entry.position) > 0.6
      }
    }
    renderer.render(scene, camera)
  }
  animate()

  /**
   * 热换形象：释放旧模型、在同一位置挂新的，不刷新页面。
   */
  function setAvatarModel(url: string) {
    const position = avatar.root.position.clone()
    const yaw = avatar.root.rotation.y
    // 先摘掉旧实例上的转发，免得已释放实例的在途加载再往宿主发事件。
    for (const sub of avatarSubscriptions) sub.off()
    world.remove(avatar.root)
    avatar.dispose()
    avatar = mountStudioAvatar(position, url)
    avatar.root.rotation.y = yaw
    world.add(avatar.root)
    // 重新挂订阅：新实例的 modeChange / actionEnd / loadError 才能继续到宿主。
    for (const sub of avatarSubscriptions) sub.off = avatar.on(sub.name, sub.cb)
    // 回放最近一次设置：位置沿用旧实例，其余体态 / 语义 / 表情 / 手势 / 舞蹈都不丢。
    avatar.setTransform(position, yaw)
    avatar.setLevel(avatarLevel)
    avatar.setPhase(avatarPhase)
    avatar.setGaze(avatarGaze)
    if (avatarLookAt) avatar.setGazePoint(avatarLookAt)
    avatar.setWalk(avatarWalk)
    avatar.setGesture(avatarGesture)
    avatar.setSemantic(avatarSemantic)
    avatar.setMotion(avatarMotion)
    avatar.setDance(avatarDance)
    // 新实例 lastReady 从 false 起步，首次 update 不会发 ready=false 的 modeChange：
    // 这里显式广播重载空窗，宿主与后端的动作门禁才会在加载期间收紧。
    notifyAvatarEvent('modeChange', avatar.state())
  }

  function memory() {
    return {
      geometries: renderer.info.memory.geometries,
      textures: renderer.info.memory.textures,
      programs: renderer.info.programs?.length ?? 0,
    }
  }

  function destroy() {
    wallDisposed = true
    wallRequest += 1
    alive = false
    cancelAnimationFrame(frame)
    avatar.dispose()
    cancelWideDrag()
    cancelOrbitDrag()
    disposeCameraGuides()
    renderer.domElement.removeEventListener('pointerdown', onCameraPointerDown)
    renderer.domElement.removeEventListener('wheel', onCameraWheel)
    renderer.domElement.removeEventListener('touchstart', onCameraTouchStart)
    renderer.domElement.removeEventListener('touchmove', onCameraTouchMove)
    renderer.domElement.removeEventListener('touchend', onCameraTouchEnd)
    renderer.domElement.removeEventListener('touchcancel', onCameraTouchEnd)
    resizeObserver.disconnect()
    controls.dispose()
    clearMedia()
    setHostVideo(null)
    for (const slot of WINDOW_SLOTS) setAppScreen(slot, null)
    glassScreen.dispose()
    holoWorld.dispose()
    sky.dispose()
    programTexture?.dispose()
    scene.traverse((item) => {
      if (!(item instanceof THREE.Mesh) && !(item instanceof THREE.Points)) return
      item.geometry.dispose()
      const materials = Array.isArray(item.material) ? item.material : [item.material]
      materials.forEach((material) => {
        if (material instanceof THREE.MeshBasicMaterial || material instanceof THREE.MeshStandardMaterial || material instanceof THREE.PointsMaterial) {
          material.map?.dispose()
        }
        material.dispose()
      })
    })
    focusRing.material.map?.dispose()
    focusRing.material.dispose()
    renderer.dispose()
    environmentTarget.dispose()
    renderer.domElement.remove()
  }

  return { setShot, getView, applyView, setCameraGuides, getCameraGuides, setLight, setProgram, setGlassScreen, getGlassScreenQuad, pickAvatar, setMedia, setHostVideo, setAppScreen, refreshAppScreen, setAvatarLevel, setAvatarPhase, setAvatarGaze, setAvatarLookAt, setAvatarWalk, setAvatarGesture, setAvatarSemantic, setAvatarTransform, setAvatarMotion, setAvatarDance, setDanceFraming, setAvatarModel, memory, avatarState, onAvatarEvent, pickFocus, getFocusTargets, getAvatarPose, showFocusRing, getFocusRingState, onControlStart, setWallBackdrop, setWallYaw, getWallBackdrop, setWallArtImage, resetWallArt, getWallArt, setWallArtHighlight, setSky: sky.setSky, getSky: sky.getSky, setHoloWorld: holoWorld.setWorld, getHoloWorld: holoWorld.getWorld, refreshHoloWorld: holoWorld.invalidate, setHoloWorldGlb: holoWorld.setGlbUrl, onHoloWorldError: (listener) => { holoErrorListeners.add(listener); return () => { holoErrorListeners.delete(listener) } }, setFloorText, destroy }
}
