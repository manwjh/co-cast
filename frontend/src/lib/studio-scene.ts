import * as THREE from 'three'
import CameraControls from 'camera-controls'
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js'
import { mountStudioAvatar, type AvatarPhase, type AvatarGaze, type AvatarGesture, type AvatarMotion, type OutfitVariant, type BodyShape, type SkinTone } from '@/lib/studio-avatar'
import {
  POSITIONS,
  SCREEN_CENTER_Y,
  SCREEN_WALL_RADIUS,
  SCREEN_WALL_SPAN,
  SCREEN_ZONE_ARC,
  SCREEN_ZONE_ASPECT,
  SCREEN_ZONE_CENTER,
  SCREEN_ZONE_HEIGHT,
  SCREEN_ZONE_WIDTH,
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

CameraControls.install({ THREE })

export type { StudioShot, StudioLight } from '@/lib/studio-types'
export type { OutfitVariant, BodyShape, SkinTone } from '@/lib/studio-avatar'

type Point = [number, number, number]

export interface ShotView {
  position: Point
  target: Point
  fov: number
}

/** 准备阶段悬浮屏前表面四角在视口中的位置（TL / TR / BR / BL）；clip 是收放进度。 */
export interface PrepScreenQuad {
  points: Array<{ x: number; y: number }>
  clip: number
}

export interface WallBackdropSnapshot {
  url: string | null
  mode: WallBackdropMode | null
  yaw: number
  image: { width: number; height: number } | null
  repeat: { x: number; y: number } | null
  offset: { x: number; y: number } | null
}

export interface StudioSceneHandle {
  setShot: (shot: StudioShot, animate?: boolean) => void
  /** 读取当前相机视角（position / target / fov），用于「保存自定义机位」。 */
  getView: () => ShotView
  /** 应用一个任意视角（自定义机位），等价于 setShot 但不走内置机位表。 */
  applyView: (view: ShotView, animate?: boolean) => void
  setLight: (mode: StudioLight) => void
  setProgram: (title: string, subtitle: string) => void
  /** 准备阶段的悬浮对词屏：显示 / 收起（带全息收放动画）。 */
  setPrepScreen: (visible: boolean, immediate?: boolean) => void
  /** 悬浮屏前表面四角在视口中的位置；null 表示不在画面里（相机转开 / 已收起）。 */
  getPrepScreenQuad: () => PrepScreenQuad | null
  setMedia: (media: { kind: string; url: string; title: string }) => void
  setHostVideo: (video: HTMLVideoElement | null) => void
  /** 右区：任意应用窗口（页面已合成成 4:3 画布）；null 回到 Logo。 */
  setAppScreen: (canvas: HTMLCanvasElement | null) => void
  /** 页面重绘画布后调用，标记纹理需要上传。 */
  refreshAppScreen: () => void
  setAvatarLevel: (level: number) => void
  setAvatarPhase: (phase: AvatarPhase) => void
  setAvatarGaze: (target: AvatarGaze) => void
  setAvatarLookAt: (point: AvatarPoint) => void
  setAvatarWalk: (amount: number) => void
  setAvatarGesture: (gesture: AvatarGesture) => void
  setAvatarTransform: (position: { x: number; y: number; z: number }, yaw: number) => void
  setAvatarMotion: (motion: AvatarMotion | null) => void
  /** 暖场舞蹈：动作 + 当前拍数（由 BGM 时钟给出）；null 收回。 */
  setAvatarDance: (dance: AvatarDance | null) => void
  /** 跳舞时把 AI 主播机位换成全身取景（特写会裁掉腿）；关掉后恢复。 */
  setDanceFraming: (on: boolean) => void
  setAvatarOutfit: (variant: OutfitVariant) => void
  setAvatarBodyShape: (shape: BodyShape) => void
  setAvatarSkinTone: (tone: SkinTone) => void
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
  /** 相机拖拽开始：返回取消订阅。用于把拖拽和点击区分开。 */
  onControlStart: (listener: () => void) => () => void
  destroy: () => void
}

// 直径已缩小到原 2/3（ROOM_RADIUS 18 → 12）：水平坐标与水平尺寸均 ×2/3，垂直（y）保持不变。
const ROOM_RADIUS = 12
const ROOM_FLOOR_Y = -0.28

function wallPlacement(x: number, inset = 0.35) {
  const radius = ROOM_RADIUS - inset
  return { x, z: -Math.sqrt(radius * radius - x * x), rotY: -Math.asin(x / radius), radius }
}

const MAIN_SCREEN_WALL = wallPlacement(0)

// 准备阶段的悬浮对词屏：竖屏一块，悬在大屏右前方。
// 横屏放在主持位右前方（不挡人、不挡 NOW SHOWING）；竖屏机位更窄，收进画面中央。
// wide 机位拖动时的旋转轴心：演播室中轴（x=0, z=0），高度取腰胸之间。
const STUDIO_ORBIT: Point = [0, 2.5, 0]

const PREP_SCREEN = {
  width: 4.0,
  // 顶在 6.0m，往下落到地面（ROOM_FLOOR_Y=-0.28）：高度 6.28，中心 2.86。
  height: 6.28,
  // 不 billboard：屏钉在空间里，朝镜头方向偏转一点，镜头一动就会看到透视和视差。
  // 位置往大屏/墙那边收，底部落在演播室地面。
  landscape: { position: [4.8, 2.86, -2.0] as Point, scale: 1, yaw: -0.22, pitch: -0.06 },
  portrait: { position: [2.1, 3.02, -0.8] as Point, scale: 1.05, yaw: -0.10, pitch: -0.05 },
}

// 机位里的分区坐标：左区（人物视频，4:3）与中区（主画面，16:9）的中心。
const LEFT_ZONE = SCREEN_ZONE_CENTER.left
const CENTER_ZONE = SCREEN_ZONE_CENTER.center

// 纯屏机位：相机落在分区法线上（指向房间中心），距离按「整块分区完整入画」定。
function zoneShot(zone: BodyPosition, distance: number, fov: number): ShotView {
  const length = Math.hypot(zone.x, zone.z) || 1
  return {
    position: [zone.x - (zone.x / length) * distance, zone.y, zone.z - (zone.z / length) * distance],
    target: [zone.x, zone.y, zone.z],
    fov,
  }
}

const SHOTS: Record<StudioShot, ShotView> = {
  wide: { position: [6, 5.6, 9], target: [0, 2, -3.33], fov: 48 },
  // 左区特写（4:3，3.75 × 2.81 m）：4.3 m 外、fov 40，整块分区入画。
  human: zoneShot(LEFT_ZONE, 4.3, 40),
  ai: { position: [1.33, 3.05, POSITIONS.host.z + 3.97], target: [0.03, 1.65, POSITIONS.host.z], fov: 34 },
  // 中区特写（16:9，5.0 × 2.81 m）。
  content: { position: [0.8, 3.5, -5.2], target: [CENTER_ZONE.x, CENTER_ZONE.y, CENTER_ZONE.z], fov: 38 },
  // 「人 + 屏」中景：相机降到胸口高度、fov 放大，让交流位上的人与左区同框；
  // 人站在左区左侧外沿，不挡屏。human / content 仍是纯屏机位（人不在画内）。
  dialogue: { position: [-4.2, 2.0, -5.2], target: [-5.0, 2.6, -9.8], fov: 50 },
}

// 跳舞时的全身取景：AI 主播特写会裁掉腿，舞蹈要看全身。位置相对数字人，y 取绝对高度。
const DANCE_AI_SHOT: ShotView = { position: [0.95, 1.4, 5.3], target: [0, 0.98, 0], fov: 36 }
const DANCE_AI_SHOT_PORTRAIT: ShotView = { position: [0.95, 1.6, 6.3], target: [0, 1.0, 0], fov: 44 }

const PORTRAIT_SHOTS: Record<StudioShot, ShotView> = {
  // 竖屏宽度窄：机位收进房间内并略偏右，fov 放大，保证整面三区大屏完整入画。
  wide: { position: [3.0, 6.2, 10.6], target: [1.0, 2.4, -6.0], fov: 64 },
  // 竖屏宽度窄：退到 6.5 m、fov 64，左区 3.75 m 宽仍完整入画。
  human: zoneShot(LEFT_ZONE, 6.5, 64),
  ai: { position: [1.53, 3.2, POSITIONS.host.z + 4.83], target: [0.03, 1.65, POSITIONS.host.z], fov: 39 },
  // 竖屏下中区 5.0 m 宽必须完整入画（fov 相应放大）。
  content: { position: [1.4, 3.7, -5.2], target: [CENTER_ZONE.x, CENTER_ZONE.y, CENTER_ZONE.z], fov: 70 },
  dialogue: { position: [-3.6, 2.4, -3.0], target: [-4.9, 2.8, -9.6], fov: 62 },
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

export function mountStudioScene(container: HTMLElement): StudioSceneHandle {
  const scene = new THREE.Scene()
  scene.background = new THREE.Color('#e9e9ee')
  scene.fog = null

  const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 100)
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: 'high-performance' })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5))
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
    focusTargets.push(target)
    focusById.set(target.id, target)
    for (const object of objects) object.userData.focusId = target.id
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

  const floor = addMesh(world, new THREE.PlaneGeometry(40, 40), standard('#dedee3', 0.9, 0.04), [0, ROOM_FLOOR_Y, 0])
  floor.rotation.x = -Math.PI / 2

  // 环形墙：默认灰墙；贴图可以是 2:1 全景（裁地平线一带铺满）、
  // 手机全景（整幅纵向铺开）或普通图片（平铺墙纸）。UV 由 studio-backdrop 算。
  const WALL_HEIGHT = 8.6
  const WALL_BASE_Y = 0
  const WALL_BASE_COLOR = '#5F6B76'
  const wallMaterial = new THREE.MeshStandardMaterial({
    color: WALL_BASE_COLOR,
    roughness: 0.82,
    metalness: 0.03,
    side: THREE.DoubleSide,
  })
  const roomWall = new THREE.Mesh(
    new THREE.CylinderGeometry(ROOM_RADIUS, ROOM_RADIUS, WALL_HEIGHT, 128, 1, true),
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
    new THREE.CircleGeometry(ROOM_RADIUS, 128),
    new THREE.MeshStandardMaterial({ color: '#f2f2f6', roughness: 0.95, metalness: 0.02 }),
  )
  ceiling.rotation.x = Math.PI / 2
  ceiling.position.y = 8.55
  ceiling.receiveShadow = true
  world.add(ceiling)

  const ceilingRing = new THREE.Mesh(
    new THREE.TorusGeometry(4.53, 0.09, 12, 128),
    luminous('#ffffff', 2.6),
  )
  ceilingRing.rotation.x = Math.PI / 2
  ceilingRing.position.y = 8.46
  world.add(ceilingRing)

  const ceilingRingTrim = new THREE.Mesh(
    new THREE.TorusGeometry(4.65, 0.025, 8, 128),
    brass,
  )
  ceilingRingTrim.rotation.x = Math.PI / 2
  ceilingRingTrim.position.y = 8.47
  world.add(ceilingRingTrim)

  const ceilingGlow = new THREE.PointLight('#ffffff', 45, 21, 1.6)
  ceilingGlow.position.set(0, 7.9, 0)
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

  // ===== 一体化大屏：正面一整块连续弧面，固定三个独立显示分区。
  // 左 4:3（人物视频）· 中 16:9（主画面）· 右 4:3（预留）。
  // 分区尺寸与位置固定；每个分区有内容就显示内容，否则显示 PerfXLab Logo。
  // 一整块金框背板 + 深色底衬（分区之间露出深色拼接缝）。
  interface ScreenZone {
    id: ScreenZoneId
    mesh: THREE.Mesh
    material: THREE.MeshBasicMaterial
    fallback: THREE.Texture
    width: number
  }

  const ledGroup = new THREE.Group()
  {
    const p = MAIN_SCREEN_WALL
    ledGroup.position.set(p.x, SCREEN_CENTER_Y, p.z)
    ledGroup.rotation.y = p.rotY
    world.add(ledGroup)
    const half = SCREEN_WALL_SPAN / 2
    addMesh(ledGroup, arcPanelGeometry(-half - 0.07, half + 0.07, SCREEN_ZONE_HEIGHT + 0.16, SCREEN_WALL_RADIUS), brass, [0, 0, -0.03], false)
    addMesh(ledGroup, arcPanelGeometry(-half - 0.02, half + 0.02, SCREEN_ZONE_HEIGHT + 0.04, SCREEN_WALL_RADIUS), new THREE.MeshBasicMaterial({ color: '#0b0b0e', toneMapped: false }), [0, 0, 0], false)
  }

  function makeZone(id: ScreenZoneId): ScreenZone {
    const arc = SCREEN_ZONE_ARC[id]
    const fallback = makeLogoTexture(Math.round(900 * SCREEN_ZONE_ASPECT[id]), 900)
    const material = textMaterial(fallback)
    const mesh = addMesh(ledGroup, arcPanelGeometry(arc.start, arc.end, SCREEN_ZONE_HEIGHT, SCREEN_WALL_RADIUS), material, [0, 0, 0.04], false)
    return { id, mesh, material, fallback, width: SCREEN_ZONE_WIDTH[id] }
  }

  const zones: Record<ScreenZoneId, ScreenZone> = {
    left: makeZone('left'),
    center: makeZone('center'),
    right: makeZone('right'),
  }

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
  for (const id of Object.keys(zones) as ScreenZoneId[]) {
    registerFocus({
      id: `screen.${id}`,
      label: `大屏·${SCREEN_ZONE_LABEL[id]}`,
      kind: 'screen',
      anchor: { ...SCREEN_ZONE_CENTER[id] },
      bodyCapRad: SCREEN_ZONE_BODY_CAP[id],
    }, [zones[id].mesh])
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
    const material = luminous('#ffffff', 1.5)
    stripMaterials.push(material)
    const p = wallPlacement(side === 'left' ? -9.2 : 9.2, 0.25)
    const strip = addBox(world, [0.055, 4.8, 0.08], [p.x, 3.15, p.z + 0.05], material, false)
    strip.rotation.y = p.rotY
    registerFocus({
      id: `light.${side}`,
      label: side === 'left' ? '左灯带' : '右灯带',
      kind: 'light',
      anchor: { x: p.x, y: 3.15, z: p.z },
    }, [strip])
  }

  // 文字画：两幅一组，挂在左侧灯带（x=-9.2）之外的外圈墙上。
  // 弧形墙按弧长定间距：x 是弦坐标，不是直线距离，所以第二幅的 x 由角度递推。
  const wallArtFrame = standard('#221a14', 0.55, 0.1)
  const wallArtMat = standard('#ece4d3', 0.92, 0.02)
  const WALL_ART_HEIGHT = 2.1
  function addWallArt(url: string, x: number, aspect: number, focus: { id: string; label: string }) {
    const texture = new THREE.TextureLoader().load(url)
    texture.colorSpace = THREE.SRGBColorSpace
    texture.anisotropy = Math.min(renderer.capabilities.getMaxAnisotropy(), 8)
    // 画面用 Basic：纸白和墨色保持原样，不被环境光洗灰；墙上的光斑负责“被照亮”。
    const material = new THREE.MeshBasicMaterial({ map: texture, toneMapped: false })
    const p = wallPlacement(x, 0.1)
    const group = new THREE.Group()
    group.position.set(p.x, 3.65, p.z)
    group.rotation.y = p.rotY
    world.add(group)
    const width = WALL_ART_HEIGHT * aspect
    addBox(group, [width + 0.18, WALL_ART_HEIGHT + 0.18, 0.06], [0, 0, 0], wallArtFrame)
    addMesh(group, new THREE.PlaneGeometry(width + 0.04, WALL_ART_HEIGHT + 0.04), wallArtMat, [0, 0, 0.026], false)
    addMesh(group, new THREE.PlaneGeometry(width, WALL_ART_HEIGHT), material, [0, 0, 0.032], false)
    const artLight = new THREE.SpotLight('#fff1dc', 55, 10, 0.5, 0.9, 1.2)
    artLight.position.set(p.x, 6.2, p.z + 1.4)
    artLight.target.position.set(p.x, 3.65, p.z)
    scene.add(artLight, artLight.target)
    registerFocus({
      id: focus.id,
      label: focus.label,
      kind: 'art',
      anchor: { x: p.x, y: 3.65, z: p.z },
    }, [group])
  }
  addWallArt('/wall-art/zuo-ge-su-ren.jpg', -10.33, 690 / 1497, { id: 'art.portrait', label: '左墙挂画·人物' })
  // 第二幅：同高，外框间距缩到 1.2m，沿弧长 2.27m 一跨。
  addWallArt('/wall-art/wall-art-02.webp', -11.29, 1371 / 3057, { id: 'art.ink', label: '外圈挂画·水墨' })

  const avatar = mountStudioAvatar(new THREE.Vector3(POSITIONS.host.x, POSITIONS.host.y, POSITIONS.host.z))
  world.add(avatar.root)
  const avatarFollowPosition = avatar.root.position.clone()
  const followDelta = new THREE.Vector3()

  const particlesGeometry = new THREE.BufferGeometry()
  const particlePositions = new Float32Array(90 * 3)
  for (let i = 0; i < 90; i += 1) {
    particlePositions[i * 3] = (Math.random() - 0.5) * 18.7
    particlePositions[i * 3 + 1] = Math.random() * 6.8 + 0.4
    particlePositions[i * 3 + 2] = (Math.random() - 0.5) * 17.3 - 2
  }
  particlesGeometry.setAttribute('position', new THREE.BufferAttribute(particlePositions, 3))
  const particles = new THREE.Points(particlesGeometry, new THREE.PointsMaterial({ color: '#b8c4d8', size: 0.016, transparent: true, opacity: 0.2, depthWrite: false }))
  // 漂浮粒子不参与拾取：否则一根射线被随机尘埃挡住，会让指针焦点莫名其妙丢目标。
  particles.raycast = () => {}
  world.add(particles)

  const hemisphere = new THREE.HemisphereLight('#ffffff', '#c8c8d0', 1.15)
  scene.add(hemisphere)
  const key = new THREE.DirectionalLight('#ffffff', 2.0)
  key.position.set(-2, 8, 4)
  key.castShadow = true
  key.shadow.mapSize.set(1536, 1536)
  key.shadow.camera.left = -6
  key.shadow.camera.right = 6
  key.shadow.camera.top = 8
  key.shadow.camera.bottom = -6
  key.shadow.bias = -0.00025
  scene.add(key)
  const rim = new THREE.DirectionalLight('#eaf4ff', 1.15)
  rim.position.set(3.33, 5, -2.67)
  scene.add(rim)
  const warmLight = new THREE.PointLight('#fff2e0', 12, 6, 1.7)
  warmLight.position.set(-3, 3.5, 1)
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
  // AI 机位盯的高度：平时是胸口，跳舞时降到腰腿之间好让全身入画。
  let aiTargetHeight = 1.65
  let alive = true
  let frame = 0
  let lastRenderAt = 0
  const clock = new THREE.Clock()

  // ===== 准备阶段：凭空悬浮的全息对词屏 =====
  // 3D 层只负责玻璃、边框、扫描线和光；文字/输入放在 DOM 层，按这里返回的矩形贴上来。
  // 这样既有空间里的全息感，又能直接用原生 input 输入中文、滚动很长的对词记录。
  const prepGroup = new THREE.Group()
  prepGroup.visible = false
  world.add(prepGroup)

  function prepRoundRect(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
    const radius = Math.min(r, w / 2, h / 2)
    ctx.beginPath()
    ctx.moveTo(x + radius, y)
    ctx.arcTo(x + w, y, x + w, y + h, radius)
    ctx.arcTo(x + w, y + h, x, y + h, radius)
    ctx.arcTo(x, y + h, x, y, radius)
    ctx.arcTo(x, y, x + w, y, radius)
    ctx.closePath()
  }

  const prepPanelTexture = makeTexture(1024, 1608, (ctx) => {
    const w = 1024
    const h = 1608
    const pad = 8
    ctx.clearRect(0, 0, w, h)
    prepRoundRect(ctx, pad, pad, w - pad * 2, h - pad * 2, 34)
    const fill = ctx.createLinearGradient(0, 0, 0, h)
    fill.addColorStop(0, 'rgba(255, 255, 255, 0.10)')
    fill.addColorStop(0.42, 'rgba(214, 242, 255, 0.05)')
    fill.addColorStop(1, 'rgba(255, 255, 255, 0.12)')
    ctx.fillStyle = fill
    ctx.fill()

    // 顶部冷光
    const topGlow = ctx.createLinearGradient(0, pad, 0, 300)
    topGlow.addColorStop(0, 'rgba(255, 255, 255, 0.18)')
    topGlow.addColorStop(1, 'rgba(255, 255, 255, 0)')
    prepRoundRect(ctx, pad, pad, w - pad * 2, h - pad * 2, 34)
    ctx.fillStyle = topGlow
    ctx.fill()

    ctx.save()
    prepRoundRect(ctx, pad, pad, w - pad * 2, h - pad * 2, 34)
    ctx.clip()
    // 细扫描线 + 淡网格
    ctx.fillStyle = 'rgba(255, 255, 255, 0.04)'
    for (let y = pad; y < h - pad; y += 6) ctx.fillRect(pad, y, w - pad * 2, 1)
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.045)'
    ctx.lineWidth = 1
    for (let x = 64; x < w; x += 64) {
      ctx.beginPath()
      ctx.moveTo(x, pad)
      ctx.lineTo(x, h - pad)
      ctx.stroke()
    }
    // 斜向反光
    const sheen = ctx.createLinearGradient(0, 0, w, h)
    sheen.addColorStop(0, 'rgba(255,255,255,0.08)')
    sheen.addColorStop(0.28, 'rgba(255,255,255,0.02)')
    sheen.addColorStop(0.55, 'rgba(255,255,255,0)')
    ctx.fillStyle = sheen
    ctx.fillRect(0, 0, w, h)
    // 边缘压暗
    const edge = ctx.createRadialGradient(w / 2, h * 0.42, h * 0.18, w / 2, h * 0.42, h * 0.72)
    edge.addColorStop(0, 'rgba(0,0,0,0)')
    edge.addColorStop(1, 'rgba(18, 58, 78, 0.10)')
    ctx.fillStyle = edge
    ctx.fillRect(0, 0, w, h)
    ctx.restore()

    // 主边框 + 内侧细线
    prepRoundRect(ctx, pad + 2, pad + 2, w - pad * 2 - 4, h - pad * 2 - 4, 32)
    ctx.lineWidth = 3
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.46)'
    ctx.stroke()
    prepRoundRect(ctx, pad + 12, pad + 12, w - pad * 2 - 24, h - pad * 2 - 24, 26)
    ctx.lineWidth = 1
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.18)'
    ctx.stroke()

    // 四角括号
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.55)'
    ctx.lineWidth = 6
    const arm = 54
    const inset = 26
    const corners: [number, number, number, number][] = [
      [inset, inset, 1, 1],
      [w - inset, inset, -1, 1],
      [inset, h - inset, 1, -1],
      [w - inset, h - inset, -1, -1],
    ]
    for (const [x, y, sx, sy] of corners) {
      ctx.beginPath()
      ctx.moveTo(x + sx * arm, y)
      ctx.lineTo(x, y)
      ctx.lineTo(x, y + sy * arm)
      ctx.stroke()
    }

    // 顶/底分隔线，对应 DOM 的标题区和按钮区
    ctx.strokeStyle = 'rgba(0, 80, 110, 0.14)'
    ctx.lineWidth = 1
    ctx.beginPath()
    ctx.moveTo(48, 142)
    ctx.lineTo(w - 48, 142)
    ctx.stroke()
    ctx.beginPath()
    ctx.moveTo(48, 1448)
    ctx.lineTo(w - 48, 1448)
    ctx.stroke()
    // 侧边刻度
    ctx.strokeStyle = 'rgba(0, 80, 110, 0.10)'
    for (let y = 190; y < 1410; y += 110) {
      ctx.beginPath()
      ctx.moveTo(20, y)
      ctx.lineTo(38, y)
      ctx.stroke()
      ctx.beginPath()
      ctx.moveTo(w - 38, y)
      ctx.lineTo(w - 20, y)
      ctx.stroke()
    }
  })
  prepPanelTexture.colorSpace = THREE.SRGBColorSpace

  const prepPanelMaterial = new THREE.MeshBasicMaterial({
    map: prepPanelTexture,
    transparent: true,
    opacity: 0,
    depthWrite: false,
    toneMapped: false,
    side: THREE.DoubleSide,
  })
  const prepBody = new THREE.Group()
  prepGroup.add(prepBody)
  // 真正有厚度的一块玻璃板：前表面在 z=0，往后 0.08m。侧边/倒角在斜看时才会出现，
  // 这是“它在空间里”而不是一张贴在界面上的图的关键。
  const prepSlabMaterial = new THREE.MeshPhysicalMaterial({
    color: '#eaf9ff',
    metalness: 0,
    roughness: 0.42,
    transmission: 0.9,
    thickness: 0.16,
    ior: 1.42,
    clearcoat: 1,
    clearcoatRoughness: 0.22,
    iridescence: 0.38,
    iridescenceIOR: 1.32,
    iridescenceThicknessRange: [120, 420],
    attenuationColor: new THREE.Color('#bfeaff'),
    attenuationDistance: 2.6,
    transparent: true,
    opacity: 1,
    side: THREE.FrontSide,
  })
  const prepSlab = new THREE.Mesh(
    new THREE.BoxGeometry(PREP_SCREEN.width, PREP_SCREEN.height, 0.08),
    prepSlabMaterial,
  )
  prepSlab.position.z = -0.04
  prepSlab.renderOrder = 10
  prepSlab.frustumCulled = false
  prepBody.add(prepSlab)
  const prepPanel = new THREE.Mesh(new THREE.PlaneGeometry(PREP_SCREEN.width, PREP_SCREEN.height), prepPanelMaterial)
  prepPanel.position.z = 0.001
  prepPanel.renderOrder = 12
  prepPanel.frustumCulled = false
  prepBody.add(prepPanel)

  const prepGlowTexture = makeTexture(512, 804, (ctx) => {
    ctx.clearRect(0, 0, 512, 804)
    ctx.shadowColor = 'rgba(90, 230, 255, 0.85)'
    ctx.shadowBlur = 64
    ctx.strokeStyle = 'rgba(120, 242, 255, 0.55)'
    ctx.lineWidth = 10
    prepRoundRect(ctx, 56, 56, 400, 692, 42)
    ctx.stroke()
    const halo = ctx.createRadialGradient(256, 402, 60, 256, 402, 380)
    halo.addColorStop(0, 'rgba(120, 242, 255, 0.10)')
    halo.addColorStop(0.55, 'rgba(90, 220, 255, 0.045)')
    halo.addColorStop(1, 'rgba(90, 220, 255, 0)')
    ctx.fillStyle = halo
    ctx.fillRect(0, 0, 512, 804)
  })
  prepGlowTexture.colorSpace = THREE.SRGBColorSpace
  const prepGlowMaterial = new THREE.MeshBasicMaterial({
    map: prepGlowTexture,
    transparent: true,
    opacity: 0,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    toneMapped: false,
  })
  const prepGlow = new THREE.Mesh(
    new THREE.PlaneGeometry(PREP_SCREEN.width * 1.24, PREP_SCREEN.height * 1.18),
    prepGlowMaterial,
  )
  prepGlow.position.z = -0.10
  prepGlow.renderOrder = 9
  prepGlow.frustumCulled = false
  prepBody.add(prepGlow)

  const prepScanMaterial = new THREE.MeshBasicMaterial({
    color: '#9ff6ff',
    transparent: true,
    opacity: 0,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    toneMapped: false,
  })
  const prepScan = new THREE.Mesh(new THREE.PlaneGeometry(PREP_SCREEN.width, 0.038), prepScanMaterial)
  prepScan.position.z = 0.03
  prepScan.renderOrder = 13
  prepScan.frustumCulled = false
  prepGroup.add(prepScan)

  // 地面投影光斑：不是灯，只让「悬浮」有个落点。
  const prepFloorTexture = makeTexture(256, 256, (ctx) => {
    const g = ctx.createRadialGradient(128, 128, 8, 128, 128, 124)
    g.addColorStop(0, 'rgba(120, 242, 255, 0.36)')
    g.addColorStop(0.55, 'rgba(90, 220, 255, 0.10)')
    g.addColorStop(1, 'rgba(90, 220, 255, 0)')
    ctx.fillStyle = g
    ctx.fillRect(0, 0, 256, 256)
  })
  const prepFloorMaterial = new THREE.MeshBasicMaterial({
    map: prepFloorTexture,
    transparent: true,
    opacity: 0,
    depthWrite: false,
    toneMapped: false,
  })
  const prepFloor = new THREE.Mesh(
    new THREE.PlaneGeometry(PREP_SCREEN.width * 1.35, PREP_SCREEN.width * 0.9),
    prepFloorMaterial,
  )
  prepFloor.rotation.x = -Math.PI / 2
  prepFloor.renderOrder = 3
  world.add(prepFloor)

  const prepLight = new THREE.PointLight('#74eaff', 0, 7, 2)
  scene.add(prepLight)

  let prepTarget = 0
  let prepAnim = 0

  function applyPrepLayout() {
    const pose = portrait ? PREP_SCREEN.portrait : PREP_SCREEN.landscape
    prepGroup.position.set(...pose.position)
    prepGroup.scale.setScalar(pose.scale)
    prepGroup.rotation.set(pose.pitch, pose.yaw, 0)
    prepLight.position.set(pose.position[0], pose.position[1], pose.position[2])
    prepFloor.position.set(pose.position[0], ROOM_FLOOR_Y + 0.012, pose.position[2])
  }

  function applyPrepAnim(elapsed = 0) {
    const anim = Math.max(0, Math.min(1, prepAnim))
    prepBody.scale.set(1, Math.max(0.001, anim), 1)
    prepBody.position.y = (PREP_SCREEN.height / 2) * (1 - anim)
    prepPanelMaterial.opacity = anim
    prepGlowMaterial.opacity = anim * (0.32 + Math.sin(elapsed * 1.7) * 0.05)
    prepFloorMaterial.opacity = anim * 0.24
    prepLight.intensity = anim * 5.2
    const visible = anim > 0.001 || prepTarget > 0
    prepGroup.visible = visible
    prepScan.visible = visible
    prepGlow.visible = visible
    prepFloor.visible = visible
    prepLight.visible = visible
    if (prepScan.visible) {
      prepScanMaterial.opacity = anim < 0.999 ? 0.9 : 0.14 + Math.sin(elapsed * 2.1) * 0.03
      prepScan.position.y = anim < 0.999
        ? PREP_SCREEN.height / 2 - PREP_SCREEN.height * anim
        : -PREP_SCREEN.height / 2 + ((elapsed * 0.16) % 1) * PREP_SCREEN.height
    }
  }

  function setPrepScreen(visible: boolean, immediate = false) {
    prepTarget = visible ? 1 : 0
    if (visible) {
      prepGroup.visible = true
      prepScan.visible = true
      prepGlow.visible = true
      prepFloor.visible = true
      prepLight.visible = true
    }
    if (immediate) {
      prepAnim = prepTarget
      applyPrepAnim(clock.elapsedTime)
      if (!visible) prepGroup.visible = false
    }
  }

  function getPrepScreenQuad(): PrepScreenQuad | null {
    if (!prepGroup.visible || prepAnim < 0.001) return null
    const viewport = renderer.domElement.getBoundingClientRect()
    if (!viewport.width || !viewport.height) return null
    camera.updateMatrixWorld()
    prepGroup.updateMatrixWorld(true)
    const forward = camera.getWorldDirection(new THREE.Vector3())
    const center = new THREE.Vector3(0, 0, 0).applyMatrix4(prepGroup.matrixWorld)
    if (center.clone().sub(camera.position).dot(forward) < 0.2) return null
    const inverse = camera.matrixWorldInverse
    const points: Array<{ x: number; y: number }> = []
    const point = new THREE.Vector3()
    // 顺序固定 TL / TR / BR / BL；内容层按这四角做透视贴合。
    for (const [sx, sy] of [[-1, 1], [1, 1], [1, -1], [-1, -1]] as const) {
      point.set((sx * PREP_SCREEN.width) / 2, (sy * PREP_SCREEN.height) / 2, 0.002)
      point.applyMatrix4(prepGroup.matrixWorld)
      const view = point.clone().applyMatrix4(inverse)
      if (view.z > -0.2) return null
      point.project(camera)
      points.push({
        x: viewport.left + (point.x * 0.5 + 0.5) * viewport.width,
        y: viewport.top + (-point.y * 0.5 + 0.5) * viewport.height,
      })
    }
    const xs = points.map((p) => p.x)
    const ys = points.map((p) => p.y)
    if (Math.max(...xs) - Math.min(...xs) < 24 || Math.max(...ys) - Math.min(...ys) < 24) return null
    return { points, clip: prepAnim }
  }

  function syncCameraMode() {
    // wide 左键交给自定义轴心旋转；特写/自定义机位仍交给 CameraControls 绕被摄对象转。
    const wide = activeShot === 'wide' && !customViewActive
    controls.mouseButtons.left = wide ? CameraControls.ACTION.NONE : CameraControls.ACTION.ROTATE
    controls.touches.one = wide ? CameraControls.ACTION.NONE : CameraControls.ACTION.TOUCH_ROTATE
  }

  function applyViewInternal(view: ShotView, animate = true, custom = false) {
    cancelWideDrag()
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
        if (token === viewToken) viewTransitioning = false
      })
    } else {
      viewTransitioning = false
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

  function setShot(shot: StudioShot, animate = true) {
    activeShot = shot
    let definition: ShotView = (portrait ? PORTRAIT_SHOTS : SHOTS)[shot]
    if (shot === 'ai') {
      if (danceFraming) definition = portrait ? DANCE_AI_SHOT_PORTRAIT : DANCE_AI_SHOT
      aiTargetHeight = danceFraming ? definition.target[1] : 1.65
      const dx = avatar.root.position.x - POSITIONS.host.x
      const dz = avatar.root.position.z - POSITIONS.host.z
      definition = {
        ...definition,
        position: [definition.position[0] + dx, definition.position[1], definition.position[2] + dz],
        target: [avatar.root.position.x, avatar.root.position.y + aiTargetHeight, avatar.root.position.z],
      }
    }
    avatarFollowPosition.copy(avatar.root.position)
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
  let appScreenTexture: THREE.CanvasTexture | null = null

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

  // 右区：应用窗口。画面由页面在 canvas 上做 4:3 contain 合成，场景只负责贴图；
  // 画布尺寸固定，所以不需要像人物视频那样监听 resize。
  function setAppScreen(canvas: HTMLCanvasElement | null) {
    appScreenTexture?.dispose()
    appScreenTexture = null
    if (!canvas) {
      setZoneContent(zones.right, null)
      return
    }
    appScreenTexture = new THREE.CanvasTexture(canvas)
    appScreenTexture.colorSpace = THREE.SRGBColorSpace
    appScreenTexture.anisotropy = Math.min(renderer.capabilities.getMaxAnisotropy(), 8)
    setZoneContent(zones.right, appScreenTexture)
  }

  function refreshAppScreen() {
    if (appScreenTexture) appScreenTexture.needsUpdate = true
  }

  function setAvatarLevel(value: number) {
    avatar.setLevel(value)
  }

  function setAvatarPhase(value: AvatarPhase) {
    avatar.setPhase(value)
  }

  function setAvatarGaze(value: AvatarGaze) {
    avatar.setGaze(value)
  }

  function setAvatarLookAt(point: AvatarPoint) {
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

  function onWidePointerDown(event: PointerEvent) {
    if (event.button !== 0 || wideDrag) return
    if (activeShot !== 'wide' || customViewActive || viewTransitioning) return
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
    avatar.setWalk(value)
  }

  function setAvatarGesture(value: AvatarGesture) {
    avatar.setGesture(value)
  }

  function setAvatarTransform(position: { x: number; y: number; z: number }, yaw: number) {
    avatar.root.position.set(position.x, position.y, position.z)
    avatar.root.rotation.y = yaw
  }

  function setAvatarMotion(value: AvatarMotion | null) {
    avatar.setMotion(value)
  }

  function setAvatarDance(value: AvatarDance | null) {
    avatar.setDance(value)
  }

  function setAvatarOutfit(value: OutfitVariant) {
    avatar.setOutfit(value)
  }

  function setAvatarBodyShape(value: BodyShape) {
    avatar.setBodyShape(value)
  }

  function setAvatarSkinTone(value: SkinTone) {
    avatar.setSkinTone(value)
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
    applyPrepLayout()
  }

  const resizeObserver = new ResizeObserver(resize)
  resizeObserver.observe(container)
  resize()
  setShot('wide', false)
  renderer.domElement.addEventListener('pointerdown', onWidePointerDown)

  function animate(now = 0) {
    if (!alive) return
    frame = requestAnimationFrame(animate)
    if (now - lastRenderAt < 1000 / 60) return
    lastRenderAt = now
    const delta = Math.min(clock.getDelta(), 0.05)
    const elapsed = clock.elapsedTime
    controls.update(delta)
    if (activeShot === 'ai') {
      followDelta.subVectors(avatar.root.position, avatarFollowPosition)
      if (followDelta.lengthSq() > 1e-8) {
        camera.position.add(followDelta)
        controls.setTarget(avatar.root.position.x, avatar.root.position.y + aiTargetHeight, avatar.root.position.z, false)
        avatarFollowPosition.copy(avatar.root.position)
      }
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
    // 屏固定在空间里，不再跟着机位转；收放进度用阻尼，别让 3D 屏和 DOM 内容脱节。
    const nextPrep = THREE.MathUtils.damp(prepAnim, prepTarget, 9, delta)
    prepAnim = Math.abs(nextPrep - prepAnim) < 0.0004 ? prepTarget : nextPrep
    applyPrepAnim(elapsed)
    renderer.render(scene, camera)
  }
  animate()

  function destroy() {
    wallDisposed = true
    wallRequest += 1
    alive = false
    cancelAnimationFrame(frame)
    cancelWideDrag()
    renderer.domElement.removeEventListener('pointerdown', onWidePointerDown)
    resizeObserver.disconnect()
    controls.dispose()
    clearMedia()
    setHostVideo(null)
    setAppScreen(null)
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

  return { setShot, getView, applyView, setLight, setProgram, setPrepScreen, getPrepScreenQuad, setMedia, setHostVideo, setAppScreen, refreshAppScreen, setAvatarLevel, setAvatarPhase, setAvatarGaze, setAvatarLookAt, setAvatarWalk, setAvatarGesture, setAvatarTransform, setAvatarMotion, setAvatarDance, setDanceFraming, setAvatarOutfit, setAvatarBodyShape, setAvatarSkinTone, pickFocus, getFocusTargets, getAvatarPose, showFocusRing, getFocusRingState, onControlStart, setWallBackdrop, setWallYaw, getWallBackdrop, destroy }
}
