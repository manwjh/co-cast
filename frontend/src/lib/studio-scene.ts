import * as THREE from 'three'
import CameraControls from 'camera-controls'
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js'
import { mountStudioAvatar, type AvatarPhase, type AvatarGaze, type AvatarGesture, type AvatarMotion, type OutfitVariant, type BodyShape, type SkinTone } from '@/lib/studio-avatar'
import { POSITIONS } from '@/lib/studio-capabilities'
import type { StudioLight, StudioShot, ScreenLayout, AvatarPoint } from '@/lib/studio-types'

CameraControls.install({ THREE })

export type { StudioShot, StudioLight, ScreenLayout } from '@/lib/studio-types'
export type { OutfitVariant, BodyShape, SkinTone } from '@/lib/studio-avatar'

type Point = [number, number, number]

export interface ShotView {
  position: Point
  target: Point
  fov: number
}

export interface StudioSceneHandle {
  setShot: (shot: StudioShot, animate?: boolean) => void
  /** 读取当前相机视角（position / target / fov），用于「保存自定义机位」。 */
  getView: () => ShotView
  /** 应用一个任意视角（自定义机位），等价于 setShot 但不走内置机位表。 */
  applyView: (view: ShotView, animate?: boolean) => void
  setLight: (mode: StudioLight) => void
  /** 切换一体化大屏的分区布局（triple/main/dual/human）。 */
  setScreenLayout: (layout: ScreenLayout) => void
  setProgram: (title: string, subtitle: string) => void
  setMedia: (media: { kind: string; url: string; title: string }) => void
  setCards: (cards: { kicker?: string; title?: string; body?: string }[], index: number) => void
  setHostVideo: (video: HTMLVideoElement | null) => void
  setAvatarLevel: (level: number) => void
  setAvatarPhase: (phase: AvatarPhase) => void
  setAvatarGaze: (target: AvatarGaze) => void
  setAvatarLookAt: (point: AvatarPoint) => void
  setAvatarWalk: (amount: number) => void
  setAvatarGesture: (gesture: AvatarGesture) => void
  setAvatarTransform: (position: { x: number; y: number; z: number }, yaw: number) => void
  setAvatarMotion: (motion: AvatarMotion | null) => void
  setAvatarOutfit: (variant: OutfitVariant) => void
  setAvatarBodyShape: (shape: BodyShape) => void
  setAvatarSkinTone: (tone: SkinTone) => void
  setTelemetry: (health: Record<string, unknown> | null, levels: Record<string, unknown> | null) => void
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
const HUMAN_SCREEN_WALL = wallPlacement(-4.8)
const EXHIBIT_WALL = wallPlacement(7.87, 0.65)

const SHOTS: Record<StudioShot, ShotView> = {
  wide: { position: [6, 5.6, 9], target: [0, 2, -3.33], fov: 48 },
  human: { position: [-2.87, 3.3, -7.2], target: [HUMAN_SCREEN_WALL.x, 3.3, HUMAN_SCREEN_WALL.z], fov: 38 },
  ai: { position: [1.33, 3.05, POSITIONS.host.z + 3.97], target: [0.03, 1.65, POSITIONS.host.z], fov: 34 },
  content: { position: [0.8, 3.5, -5.2], target: [0, 3.35, MAIN_SCREEN_WALL.z], fov: 38 },
  // 「人 + 屏」中景：相机降到胸口高度、fov 放大，让站位上的人与屏幕同框；
  // 人站在屏的侧面，不挡屏。human / content 仍是纯屏机位（人不在画内）。
  dialogue: { position: [-3, 2.1, -6.93], target: [-4.13, 2.3, -10.53], fov: 50 },
  telemetry: { position: [3, 2.1, -6.93], target: [4.13, 2.3, -10.53], fov: 50 },
  // 「人 + 展板」：人站在壁挂展板左后方，展板在画面右侧。
  exhibit: { position: [4.8, 2.3, -4.93], target: [7.87, 2.89, -8.18], fov: 40 },
}

const PORTRAIT_SHOTS: Record<StudioShot, ShotView> = {
  wide: { position: [6.53, 6, 9.67], target: [0, 2, -3.33], fov: 55 },
  human: { position: [-2.53, 3.45, -6.4], target: [HUMAN_SCREEN_WALL.x, 3.3, HUMAN_SCREEN_WALL.z], fov: 42 },
  ai: { position: [1.53, 3.2, POSITIONS.host.z + 4.83], target: [0.03, 1.65, POSITIONS.host.z], fov: 39 },
  // 竖屏下主屏 5.0 m 宽必须完整入画（屏幕加大后 fov 相应放大）。
  content: { position: [1.4, 3.7, -5.2], target: [0, 3.35, MAIN_SCREEN_WALL.z], fov: 70 },
  dialogue: { position: [-2.8, 2.6, -5.73], target: [-4, 2.9, -10.6], fov: 62 },
  telemetry: { position: [2.8, 2.6, -5.73], target: [4, 2.9, -10.6], fov: 62 },
  exhibit: { position: [5.47, 2.4, -3.73], target: [7.87, 2.89, -8.18], fov: 62 },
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
  renderer.domElement.setAttribute('aria-label', '可交互的开放圆形演播空间，壁挂内容展板随媒体信号实时切换')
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

  function addPanel(parent: THREE.Object3D, size: [number, number], position: Point, texture: THREE.Texture) {
    return addMesh(parent, new THREE.PlaneGeometry(...size), textMaterial(texture), position, false)
  }

  // 弧形屏幕几何：把平面沿水平方向弯曲成圆弧（弧长不变、UV 不变，画面随曲面自然弯曲）。
  function arcPanelGeometry(width: number, height: number, radius: number, segments = 64) {
    const geometry = new THREE.PlaneGeometry(width, height, segments, 1)
    const posAttr = geometry.attributes.position as THREE.BufferAttribute
    for (let i = 0; i < posAttr.count; i += 1) {
      const x = posAttr.getX(i)
      const angle = x / radius
      posAttr.setX(i, Math.sin(angle) * radius)
      posAttr.setZ(i, (1 - Math.cos(angle)) * radius)
    }
    geometry.computeVertexNormals()
    return geometry
  }

  const floor = addMesh(world, new THREE.PlaneGeometry(40, 40), standard('#dedee3', 0.9, 0.04), [0, ROOM_FLOOR_Y, 0])
  floor.rotation.x = -Math.PI / 2

  const roomWall = new THREE.Mesh(
    new THREE.CylinderGeometry(ROOM_RADIUS, ROOM_RADIUS, 8.6, 128, 1, true),
    new THREE.MeshStandardMaterial({ color: '#5F6B76', roughness: 0.82, metalness: 0.03, side: THREE.DoubleSide }),
  )
  roomWall.position.y = 4.3
  roomWall.receiveShadow = true
  world.add(roomWall)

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

  const mainScreenTexture = makeTexture(1600, 900, (ctx) => {
    const gradient = ctx.createLinearGradient(0, 0, 1600, 900)
    gradient.addColorStop(0, '#ffffff')
    gradient.addColorStop(0.58, '#f6f6f8')
    gradient.addColorStop(1, '#ececf1')
    ctx.fillStyle = gradient
    ctx.fillRect(0, 0, 1600, 900)
    ctx.strokeStyle = 'rgba(10,132,255,.06)'
    ctx.lineWidth = 1
    for (let x = 0; x < 1600; x += 80) {
      ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, 900); ctx.stroke()
    }
    for (let y = 0; y < 900; y += 80) {
      ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(1600, y); ctx.stroke()
    }
    ctx.fillStyle = '#0a84ff'
    ctx.fillRect(88, 82, 54, 7)
    ctx.font = '500 25px -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif'
    ctx.fillText('TONGTAI  /  SPATIAL BROADCAST', 88, 143)
    ctx.fillStyle = '#1d1d1f'
    ctx.font = '600 100px -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif'
    ctx.fillText('思想，在此', 88, 350)
    ctx.fillText('同场发生。', 88, 475)
    ctx.fillStyle = '#6e6e73'
    ctx.font = '400 28px -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif'
    ctx.fillText('一个空间，多种视角，让内容拥有新的现场感。', 94, 565)
    ctx.strokeStyle = '#0a84ff'
    ctx.lineWidth = 3
    ctx.beginPath(); ctx.arc(1270, 400, 180, 0, Math.PI * 2); ctx.stroke()
    ctx.strokeStyle = 'rgba(10,132,255,.3)'
    ctx.beginPath(); ctx.arc(1270, 400, 232, 0, Math.PI * 2); ctx.stroke()
    ctx.fillStyle = '#0a84ff'
    ctx.beginPath(); ctx.arc(1270, 400, 56, 0, Math.PI * 2); ctx.fill()
    ctx.fillStyle = '#ffffff'
    ctx.font = '700 34px -apple-system, sans-serif'
    ctx.textAlign = 'center'
    ctx.fillText('LIVE', 1270, 412)
    ctx.textAlign = 'left'
    ctx.fillStyle = '#86868b'
    ctx.font = '500 22px ui-monospace, monospace'
    ctx.fillText('EP. 001     /     THE FUTURE OF LIVE', 92, 785)
  })
  const humanPlaceholderTexture = makeTexture(600, 900, (ctx) => {
    const gradient = ctx.createLinearGradient(0, 0, 600, 900)
    gradient.addColorStop(0, '#ffffff')
    gradient.addColorStop(1, '#ececf1')
    ctx.fillStyle = gradient
    ctx.fillRect(0, 0, 600, 900)
    ctx.strokeStyle = '#d5d5da'
    ctx.lineWidth = 2
    for (let y = 0; y < 900; y += 60) {
      ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(600, y); ctx.stroke()
    }
    ctx.fillStyle = '#0a84ff'
    ctx.font = '600 25px ui-monospace, monospace'
    ctx.fillText('HUMAN / LIVE FEED', 52, 82)
    ctx.strokeStyle = '#c7c7cc'
    ctx.lineWidth = 3
    ctx.beginPath(); ctx.arc(300, 335, 82, 0, Math.PI * 2); ctx.stroke()
    ctx.beginPath(); ctx.arc(300, 475, 145, Math.PI * 1.12, Math.PI * 1.88); ctx.stroke()
    ctx.fillStyle = '#1d1d1f'
    ctx.font = '500 48px -apple-system, "PingFang SC", sans-serif'
    ctx.textAlign = 'center'
    ctx.fillText('人物信号未接入', 300, 650)
    ctx.fillStyle = '#86868b'
    ctx.font = '400 23px -apple-system, "PingFang SC", sans-serif'
    ctx.fillText('点击「人物接入」开启视频', 300, 704)
    ctx.textAlign = 'left'
    ctx.fillStyle = '#9a9aa0'
    ctx.font = '500 18px ui-monospace, monospace'
    ctx.fillText('CAM 01  /  LOCAL VIDEO', 52, 824)
  })
  const techCanvas = document.createElement('canvas')
  techCanvas.width = 700
  techCanvas.height = 1000
  const techContext = techCanvas.getContext('2d')
  if (!techContext) throw new Error('Canvas 2D is unavailable')
  const techTexture = new THREE.CanvasTexture(techCanvas)
  techTexture.colorSpace = THREE.SRGBColorSpace

  // ===== 一体化大屏：正面一整块连续弧面，内分三个显示分区（主画面 / 人物 / 技术）。
  // 一整块金框背板 + 深色底衬（分区间隙露出深色，模拟 LED 拼接缝），展板仍在侧面独立。
  const LED_WALL_WIDTH = 11.2
  const LED_WALL_HEIGHT = 2.81
  const ledWallRadius = ROOM_RADIUS - 0.35

  type ScreenZoneId = 'main' | 'human' | 'tech'
  interface ScreenZoneSpec { center: number; width: number }

  // 各布局下三个分区的 {center(相对大屏中心, 米), width(米)}，width<=0 表示隐藏。
  const SCREEN_LAYOUTS: Record<ScreenLayout, Record<ScreenZoneId, ScreenZoneSpec>> = {
    triple: { main: { center: 0, width: 5.0 }, human: { center: -4.8, width: 1.37 }, tech: { center: 4.8, width: 1.37 } },
    main: { main: { center: 0, width: 10.9 }, human: { center: -5.7, width: 0 }, tech: { center: 5.7, width: 0 } },
    dual: { main: { center: 2.55, width: 5.7 }, human: { center: -3.15, width: 4.3 }, tech: { center: 5.7, width: 0 } },
    human: { main: { center: 4.35, width: 2.6 }, human: { center: -2.7, width: 5.4 }, tech: { center: 5.7, width: 0 } },
  }

  interface ScreenZone {
    id: ScreenZoneId
    mesh: THREE.Mesh
    material: THREE.MeshBasicMaterial
    fallback: THREE.Texture
    center: number
    width: number
    targetCenter: number
    targetWidth: number
  }

  const ledGroup = new THREE.Group()
  {
    const p = MAIN_SCREEN_WALL
    ledGroup.position.set(p.x, 3.35, p.z)
    ledGroup.rotation.y = p.rotY
    world.add(ledGroup)
    // 一整块金框 + 深色底衬 + 三个分区 mesh（分区贴底衬前方，只露出底衬的拼接缝）。
    addMesh(ledGroup, arcPanelGeometry(11.3, 2.97, ledWallRadius), brass, [0, 0, -0.03], false)
    addMesh(ledGroup, arcPanelGeometry(LED_WALL_WIDTH, LED_WALL_HEIGHT, ledWallRadius), new THREE.MeshBasicMaterial({ color: '#0b0b0e', toneMapped: false }), [0, 0, 0.0], false)
  }

  function makeZone(id: ScreenZoneId, fallback: THREE.Texture): ScreenZone {
    const material = textMaterial(fallback)
    const mesh = addMesh(ledGroup, arcPanelGeometry(1, LED_WALL_HEIGHT, ledWallRadius), material, [0, 0, 0.04], false)
    mesh.visible = false
    return { id, mesh, material, fallback, center: 0, width: 0, targetCenter: 0, targetWidth: 0 }
  }

  const zones: Record<ScreenZoneId, ScreenZone> = {
    main: makeZone('main', mainScreenTexture),
    human: makeZone('human', humanPlaceholderTexture),
    tech: makeZone('tech', techTexture),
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
    if (!w || !h || zone.width <= 0) {
      texture.repeat.set(1, 1)
      texture.offset.set(0, 0)
      return
    }
    const texAspect = w / h
    const zoneAspect = zone.width / LED_WALL_HEIGHT
    if (texAspect > zoneAspect) {
      texture.repeat.set(zoneAspect / texAspect, 1)
      texture.offset.set((1 - zoneAspect / texAspect) / 2, 0)
    } else {
      texture.repeat.set(1, texAspect / zoneAspect)
      texture.offset.set(0, (1 - texAspect / zoneAspect) / 2)
    }
  }

  function setZoneContent(zone: ScreenZone, texture: THREE.Texture | null) {
    zone.material.map = texture || zone.fallback
    zone.material.needsUpdate = true
    applyZoneCover(zone)
  }

  // 分区过渡：center / width 用同一套阻尼逼近 target，与相机平滑移动同节奏（见 animate 循环）。
  let layoutReady = false
  let zonesAnimating = false

  function applyZoneTransform(zone: ScreenZone) {
    const width = Math.max(0.02, zone.width)
    zone.mesh.geometry.dispose()
    zone.mesh.geometry = arcPanelGeometry(width, LED_WALL_HEIGHT, ledWallRadius)
    zone.mesh.position.x = zone.center
    applyZoneCover(zone)
  }

  function setScreenLayout(layout: ScreenLayout, animate = true) {
    const spec = SCREEN_LAYOUTS[layout]
    ;(Object.keys(spec) as ScreenZoneId[]).forEach((id) => {
      const zone = zones[id]
      zone.targetCenter = spec[id].center
      zone.targetWidth = spec[id].width
      if (spec[id].width > 0.01) zone.mesh.visible = true
    })
    if (!layoutReady || !animate) {
      // 首次或硬切：直接到位，不做动画。
      ;(Object.keys(spec) as ScreenZoneId[]).forEach((id) => {
        const zone = zones[id]
        zone.center = zone.targetCenter
        zone.width = zone.targetWidth
        if (zone.targetWidth <= 0.01) {
          zone.mesh.visible = false
        } else {
          applyZoneTransform(zone)
        }
      })
      layoutReady = true
      zonesAnimating = false
      return
    }
    zonesAnimating = true
  }

  function updateZones(delta: number) {
    let settling = true
    ;(Object.keys(zones) as ScreenZoneId[]).forEach((id) => {
      const zone = zones[id]
      zone.center = THREE.MathUtils.damp(zone.center, zone.targetCenter, 6, delta)
      zone.width = THREE.MathUtils.damp(zone.width, zone.targetWidth, 6, delta)
      const done = Math.abs(zone.center - zone.targetCenter) < 0.002 && Math.abs(zone.width - zone.targetWidth) < 0.002
      if (done) {
        zone.center = zone.targetCenter
        zone.width = zone.targetWidth
        if (zone.targetWidth <= 0.01) zone.mesh.visible = false
        else applyZoneTransform(zone)
      } else {
        settling = false
        applyZoneTransform(zone)
      }
    })
    if (settling) zonesAnimating = false
  }

  const stripMaterials: THREE.MeshStandardMaterial[] = []
  for (const x of [-9.2, 9.2]) {
    const material = luminous('#ffffff', 1.5)
    stripMaterials.push(material)
    const p = wallPlacement(x, 0.25)
    const strip = addBox(world, [0.055, 4.8, 0.08], [p.x, 3.15, p.z + 0.05], material, false)
    strip.rotation.y = p.rotY
  }

  // 文字画：两幅一组，挂在左侧灯带（x=-9.2）之外的外圈墙上。
  // 弧形墙按弧长定间距：x 是弦坐标，不是直线距离，所以第二幅的 x 由角度递推。
  const wallArtFrame = standard('#221a14', 0.55, 0.1)
  const wallArtMat = standard('#ece4d3', 0.92, 0.02)
  const WALL_ART_HEIGHT = 2.1
  function addWallArt(url: string, x: number, aspect: number) {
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
  }
  addWallArt('/wall-art/zuo-ge-su-ren.jpg', -10.33, 690 / 1497)
  // 第二幅：同高，外框间距缩到 1.2m，沿弧长 2.27m 一跨。
  addWallArt('/wall-art/wall-art-02.webp', -11.29, 1371 / 3057)

  const avatar = mountStudioAvatar(new THREE.Vector3(POSITIONS.host.x, POSITIONS.host.y, POSITIONS.host.z))
  world.add(avatar.root)
  const avatarFollowPosition = avatar.root.position.clone()
  const followDelta = new THREE.Vector3()

  // 内容展板：壁挂在弧形墙上，展示舞台卡片（cards.json，跟 cardIndex 翻）。
  // 主屏专注媒体，卡片不再和媒体争一块屏；无卡片时显示占位。
  const storyExhibit = new THREE.Group()
  storyExhibit.position.set(EXHIBIT_WALL.x, 2.2, EXHIBIT_WALL.z)
  storyExhibit.rotation.y = EXHIBIT_WALL.rotY
  world.add(storyExhibit)
  const storyTexture = makeTexture(900, 1000, (ctx) => {
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, 900, 1000)
    ctx.fillStyle = '#0a84ff'
    ctx.fillRect(70, 74, 54, 7)
    ctx.font = '600 30px ui-monospace, monospace'
    ctx.fillText('CARDS  /  本场要点', 70, 150)
    ctx.strokeStyle = '#d5d5da'
    ctx.lineWidth = 2
    ctx.strokeRect(70, 240, 760, 470)
    ctx.fillStyle = '#1d1d1f'
    ctx.font = '600 58px -apple-system, "PingFang SC", sans-serif'
    ctx.fillText('卡片待接入', 70, 430)
    ctx.fillStyle = '#86868b'
    ctx.font = '400 28px -apple-system, "PingFang SC", sans-serif'
    ctx.fillText('开播编好卡片后，这里跟机位翻页', 70, 520)
    ctx.fillStyle = '#86868b'
    ctx.font = '500 22px ui-monospace, monospace'
    ctx.fillText('CARD 01  /  SYNCED', 70, 900)
    ctx.fillRect(70, 930, 260, 5)
  })
  const storyBoard = addPanel(storyExhibit, [1.17, 1.3], [0, 0.69, 0], storyTexture)
  storyBoard.rotation.y = -0.12
  const storyBack = addBox(storyExhibit, [1.24, 1.37, 0.037], [0.07, 0.69, -0.05], brass)

  const particlesGeometry = new THREE.BufferGeometry()
  const particlePositions = new Float32Array(90 * 3)
  for (let i = 0; i < 90; i += 1) {
    particlePositions[i * 3] = (Math.random() - 0.5) * 18.7
    particlePositions[i * 3 + 1] = Math.random() * 6.8 + 0.4
    particlePositions[i * 3 + 2] = (Math.random() - 0.5) * 17.3 - 2
  }
  particlesGeometry.setAttribute('position', new THREE.BufferAttribute(particlePositions, 3))
  const particles = new THREE.Points(particlesGeometry, new THREE.PointsMaterial({ color: '#b8c4d8', size: 0.016, transparent: true, opacity: 0.2, depthWrite: false }))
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
  const exhibitLight = new THREE.SpotLight('#ffffff', 34, 8, Math.PI * 0.22, 0.55, 1.3)
  exhibitLight.position.set(5.33, 6, -4.67)
  exhibitLight.target.position.set(EXHIBIT_WALL.x - 0.33, 0.8, EXHIBIT_WALL.z + 0.33)
  scene.add(exhibitLight, exhibitLight.target)
  const warmLight = new THREE.PointLight('#fff2e0', 12, 6, 1.7)
  warmLight.position.set(-3, 3.5, 1)
  scene.add(warmLight)

  let activeShot: StudioShot = 'wide'
  let targetFov = camera.fov
  let portrait = false
  let alive = true
  let frame = 0
  let lastRenderAt = 0
  const clock = new THREE.Clock()

  function applyView(view: ShotView, animate = true) {
    targetFov = view.fov
    if (!animate) {
      camera.fov = targetFov
      camera.updateProjectionMatrix()
    }
    controls.normalizeRotations().setLookAt(...view.position, ...view.target, animate)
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
      const dx = avatar.root.position.x - POSITIONS.host.x
      const dz = avatar.root.position.z - POSITIONS.host.z
      definition = {
        ...definition,
        position: [definition.position[0] + dx, definition.position[1], definition.position[2] + dz],
        target: [avatar.root.position.x, avatar.root.position.y + 1.65, avatar.root.position.z],
      }
    }
    avatarFollowPosition.copy(avatar.root.position)
    applyView(definition, animate)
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
  const storyBoardMaterial = storyBoard.material as THREE.MeshBasicMaterial

  // 主分区优先级：媒体（图片/视频）> 幻灯标题 > 占位。setProgram / setMedia 都走这里，避免互相覆盖。
  function applyMainZone() {
    setZoneContent(zones.main, mediaTexture || programTexture || null)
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
    applyMainZone()
    previous?.dispose()
  }

  function resetStoryBoard() {
    storyBoardMaterial.map = storyTexture
    storyBoardMaterial.needsUpdate = true
    storyBoard.scale.set(1, 1, 1)
    storyBack.visible = true
  }

  let cardsTexture: THREE.CanvasTexture | null = null
  let cardsContext: CanvasRenderingContext2D | null = null

  /** 展板显示卡片：cards 是 cards.json，index 是 cardIndex（0 起）。越界/空则回占位。 */
  function setCards(cards: { kicker?: string; title?: string; body?: string }[], index: number) {
    const card = cards && Number.isFinite(index) && cards[index] ? cards[index] : null
    if (!card) {
      resetStoryBoard()
      return
    }
    if (!cardsTexture || !cardsContext) {
      const canvas = document.createElement('canvas')
      canvas.width = 900
      canvas.height = 1000
      const ctx = canvas.getContext('2d')
      if (!ctx) return
      cardsTexture = new THREE.CanvasTexture(canvas)
      cardsTexture.colorSpace = THREE.SRGBColorSpace
      cardsContext = ctx
    }
    const ctx = cardsContext
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, 900, 1000)
    ctx.fillStyle = '#0a84ff'
    ctx.fillRect(70, 74, 54, 7)
    ctx.font = '600 30px ui-monospace, monospace'
    ctx.fillText((card.kicker || ('CARD ' + String(index + 1).padStart(2, '0'))) + '  /  本场', 70, 150)
    ctx.strokeStyle = '#d5d5da'
    ctx.lineWidth = 2
    ctx.strokeRect(70, 220, 760, 540)
    // 标题：长标题自动折行，最多 3 行。
    ctx.fillStyle = '#1d1d1f'
    ctx.font = '600 64px -apple-system, "PingFang SC", sans-serif'
    const title = (card.title || '').trim() || '未命名'
    const titleLines: string[] = []
    let line = ''
    for (const ch of Array.from(title)) {
      if (ctx.measureText(line + ch).width > 690 && line) {
        titleLines.push(line)
        line = ch
      } else {
        line += ch
      }
    }
    if (line) titleLines.push(line)
    titleLines.slice(0, 3).forEach((text, i) => ctx.fillText(text, 70, 330 + i * 90))
    // 正文：要点/说明。
    ctx.fillStyle = '#6e6e73'
    ctx.font = '400 32px -apple-system, "PingFang SC", sans-serif'
    const body = (card.body || '').trim()
    const bodyLines: string[] = []
    let bline = ''
    for (const ch of Array.from(body)) {
      if (ctx.measureText(bline + ch).width > 690 && bline) {
        bodyLines.push(bline)
        bline = ch
      } else {
        bline += ch
      }
    }
    if (bline) bodyLines.push(bline)
    bodyLines.slice(0, 4).forEach((text, i) => ctx.fillText(text, 70, 640 + i * 44))
    ctx.fillStyle = '#86868b'
    ctx.font = '500 22px ui-monospace, monospace'
    ctx.fillText('CARD ' + String(index + 1).padStart(2, '0') + '  /  ' + String(Math.max(1, cards.length)), 70, 900)
    ctx.fillRect(70, 930, 260, 5)
    cardsTexture.needsUpdate = true
    storyBoardMaterial.map = cardsTexture
    storyBoardMaterial.needsUpdate = true
    storyBoard.scale.set(1, 1, 1)
    storyBack.visible = true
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
    applyMainZone()
  }

  function showMedia(texture: THREE.Texture) {
    mediaTexture = texture
    applyMainZone()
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
      setZoneContent(zones.human, null)
      return
    }
    hostVideoTexture = new THREE.VideoTexture(video)
    hostVideoTexture.colorSpace = THREE.SRGBColorSpace
    setZoneContent(zones.human, hostVideoTexture)
    const crop = () => {
      if (!hostVideoTexture || hostVideoElement !== video) return
      applyZoneCover(zones.human)
    }
    hostVideoCrop = crop
    video.addEventListener('loadedmetadata', crop)
    video.addEventListener('resize', crop)
    crop()
  }

  let telemetryHealth: Record<string, unknown> | null = null
  let telemetryLevels: Record<string, unknown> | null = null
  let telemetryDirty = true
  let lastTelemetryPaint = 0

  function telemetryNumber(source: Record<string, unknown> | null, key: string, fallback = '—') {
    const value = source?.[key]
    return value === null || value === undefined || value === '' ? fallback : String(value)
  }

  function drawTelemetry() {
    const ctx = techContext!
    const online = !!telemetryHealth
    const uplink = (telemetryHealth?.uplink || null) as Record<string, unknown> | null
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, 700, 1000)
    ctx.strokeStyle = 'rgba(10,132,255,.1)'
    ctx.lineWidth = 1
    for (let y = 0; y < 1000; y += 50) {
      ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(700, y); ctx.stroke()
    }
    ctx.fillStyle = '#0a84ff'
    ctx.fillRect(46, 48, 44, 5)
    ctx.font = '600 22px ui-monospace, monospace'
    ctx.fillText('VOICE / WEBSOCKET', 46, 100)
    ctx.fillStyle = online ? '#0a84ff' : '#86868b'
    ctx.font = '600 54px ui-monospace, monospace'
    ctx.fillText(online ? 'LINKED' : 'OFFLINE', 46, 182)
    ctx.fillStyle = '#9a9aa0'
    ctx.font = '500 17px ui-monospace, monospace'
    ctx.fillText('REAL-TIME DIAGNOSTICS', 48, 222)
    const rows = [
      ['LEADER', telemetryNumber(telemetryHealth, 'leader')],
      ['STREAM', telemetryNumber(telemetryHealth, 'stream')],
      ['CLIENTS', telemetryNumber(telemetryHealth, 'clients')],
      ['ENGINE', telemetryNumber(telemetryHealth, 'engine')],
      ['ASR AGE', telemetryNumber(telemetryHealth, 'last_asr_age')],
      ['AI DONE', telemetryNumber(telemetryHealth, 'last_ai_done_age')],
      ['AUDIO SENT', telemetryNumber(telemetryHealth, 'audio_bytes_sent')],
      ['UP FRAMES', telemetryNumber(uplink, 'pushed')],
      ['DROPS', telemetryNumber(uplink, 'drops')],
    ]
    rows.forEach(([label, value], index) => {
      const y = 292 + index * 54
      ctx.fillStyle = '#86868b'
      ctx.font = '500 17px ui-monospace, monospace'
      ctx.fillText(label, 48, y)
      ctx.fillStyle = '#1d1d1f'
      ctx.font = '500 20px ui-monospace, monospace'
      ctx.textAlign = 'right'
      ctx.fillText(value, 650, y)
      ctx.textAlign = 'left'
      ctx.strokeStyle = 'rgba(10,132,255,.1)'
      ctx.beginPath(); ctx.moveTo(48, y + 17); ctx.lineTo(650, y + 17); ctx.stroke()
    })
    const wave = (telemetryLevels?.wave || {}) as Record<string, unknown>
    const points = Array.isArray(wave.down) ? wave.down.slice(-42) : []
    ctx.fillStyle = '#86868b'
    ctx.font = '500 15px ui-monospace, monospace'
    ctx.fillText('AI OUTPUT / 20MS PEAKS', 48, 816)
    points.forEach((point, index) => {
      const values = point as number[]
      const peak = Math.min(1, Math.max(Math.abs(values[1] || 0), Math.abs(values[2] || 0)) / 32768)
      ctx.fillStyle = index === points.length - 1 ? '#0a84ff' : '#5ac8fa'
      ctx.fillRect(48 + index * 14, 920 - peak * 76, 7, Math.max(2, peak * 76))
    })
    ctx.fillStyle = '#9a9aa0'
    ctx.font = '500 14px ui-monospace, monospace'
    ctx.fillText('SSE + HEALTH / LOCAL ONLY', 48, 962)
    techTexture.needsUpdate = true
    telemetryDirty = false
  }

  function setTelemetry(health: Record<string, unknown> | null, levels: Record<string, unknown> | null) {
    telemetryHealth = health
    telemetryLevels = levels
    telemetryDirty = true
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

  function setAvatarOutfit(value: OutfitVariant) {
    avatar.setOutfit(value)
  }

  function setAvatarBodyShape(value: BodyShape) {
    avatar.setBodyShape(value)
  }

  function setAvatarSkinTone(value: SkinTone) {
    avatar.setSkinTone(value)
  }

  drawTelemetry()
  setScreenLayout('triple')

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
  }

  const resizeObserver = new ResizeObserver(resize)
  resizeObserver.observe(container)
  resize()
  setShot('wide', false)

  function animate(now = 0) {
    if (!alive) return
    frame = requestAnimationFrame(animate)
    if (now - lastRenderAt < 1000 / 60) return
    lastRenderAt = now
    const delta = Math.min(clock.getDelta(), 0.05)
    const elapsed = clock.elapsedTime
    controls.update(delta)
    if (zonesAnimating) updateZones(delta)
    if (activeShot === 'ai') {
      followDelta.subVectors(avatar.root.position, avatarFollowPosition)
      if (followDelta.lengthSq() > 1e-8) {
        camera.position.add(followDelta)
        controls.setTarget(avatar.root.position.x, avatar.root.position.y + 1.65, avatar.root.position.z, false)
        avatarFollowPosition.copy(avatar.root.position)
      }
    }
    if (Math.abs(camera.fov - targetFov) > 0.01) {
      camera.fov = THREE.MathUtils.damp(camera.fov, targetFov, 8, delta)
      camera.updateProjectionMatrix()
    }
    avatar.update(elapsed, delta)
    if (telemetryDirty && (activeShot === 'wide' || activeShot === 'telemetry') && elapsed - lastTelemetryPaint > 0.2) {
      lastTelemetryPaint = elapsed
      drawTelemetry()
    }
    particles.rotation.y = elapsed * 0.008
    stripMaterials.forEach((material, index) => {
      material.emissiveIntensity = 1.5 + Math.sin(elapsed * 0.7 + index) * 0.18
    })
    renderer.render(scene, camera)
  }
  animate()

  function destroy() {
    alive = false
    cancelAnimationFrame(frame)
    resizeObserver.disconnect()
    controls.dispose()
    clearMedia()
    setHostVideo(null)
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
    renderer.dispose()
    environmentTarget.dispose()
    renderer.domElement.remove()
  }

  return { setShot, getView, applyView, setLight, setScreenLayout, setProgram, setMedia, setCards, setHostVideo, setAvatarLevel, setAvatarPhase, setAvatarGaze, setAvatarLookAt, setAvatarWalk, setAvatarGesture, setAvatarTransform, setAvatarMotion, setAvatarOutfit, setAvatarBodyShape, setAvatarSkinTone, setTelemetry, destroy }
}
