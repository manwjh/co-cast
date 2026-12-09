import * as THREE from 'three'
import CameraControls from 'camera-controls'
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js'
import { mountStudioAvatar, type AvatarPhase, type AvatarGaze, type AvatarGesture, type AvatarMotion, type OutfitVariant, type BodyShape, type SkinTone } from '@/lib/studio-avatar'
import { POSITIONS } from '@/lib/studio-capabilities'
import type { ExhibitMode, StudioLight, StudioShot, AvatarPoint } from '@/lib/studio-types'

CameraControls.install({ THREE })

export type { StudioShot, ExhibitMode, StudioLight } from '@/lib/studio-types'
export type { OutfitVariant, BodyShape, SkinTone } from '@/lib/studio-avatar'

type Point = [number, number, number]

interface ShotDefinition {
  position: Point
  target: Point
  fov: number
}

export interface StudioSceneHandle {
  setShot: (shot: StudioShot, animate?: boolean) => void
  setExhibit: (mode: ExhibitMode) => void
  setLight: (mode: StudioLight) => void
  setProgram: (title: string, subtitle: string) => void
  setMedia: (media: { kind: string; url: string; title: string }) => void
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

interface StudioSceneOptions {
  onExhibitChange: (mode: ExhibitMode) => void
}

const ROOM_RADIUS = 18
const ROOM_FLOOR_Y = -0.28

function wallPlacement(x: number, inset = 0.35) {
  const radius = ROOM_RADIUS - inset
  return { x, z: -Math.sqrt(radius * radius - x * x), rotY: -Math.asin(x / radius), radius }
}

const MAIN_SCREEN_WALL = wallPlacement(0)
const HUMAN_SCREEN_WALL = wallPlacement(-7.2)
const TECH_SCREEN_WALL = wallPlacement(7.2)
const EXHIBIT_WALL = wallPlacement(11.8, 0.65)

const SHOTS: Record<StudioShot, ShotDefinition> = {
  wide: { position: [9, 5.6, 13.5], target: [0, 2, -5], fov: 48 },
  human: { position: [-4.3, 3.3, -10.8], target: [HUMAN_SCREEN_WALL.x, 3.3, HUMAN_SCREEN_WALL.z], fov: 38 },
  ai: { position: [2.0, 3.05, POSITIONS.host.z + 5.95], target: [0.05, 1.65, POSITIONS.host.z], fov: 34 },
  content: { position: [1.2, 3.5, -7.8], target: [0, 3.35, MAIN_SCREEN_WALL.z], fov: 38 },
  dialogue: { position: [7, 4.2, 8], target: [-1, 2.05, -6], fov: 44 },
  telemetry: { position: [4.4, 3.4, -10.6], target: [TECH_SCREEN_WALL.x, 3.3, TECH_SCREEN_WALL.z], fov: 38 },
  exhibit: { position: [7.4, 3.3, -6.9], target: [EXHIBIT_WALL.x - 0.55, 1.55, EXHIBIT_WALL.z + 0.6], fov: 38 },
}

const PORTRAIT_SHOTS: Record<StudioShot, ShotDefinition> = {
  wide: { position: [9.8, 6, 14.5], target: [0, 2, -5], fov: 55 },
  human: { position: [-3.8, 3.45, -9.6], target: [HUMAN_SCREEN_WALL.x, 3.3, HUMAN_SCREEN_WALL.z], fov: 42 },
  ai: { position: [2.3, 3.2, POSITIONS.host.z + 7.25], target: [0.05, 1.65, POSITIONS.host.z], fov: 39 },
  content: { position: [2.1, 3.7, -7.8], target: [0, 3.35, MAIN_SCREEN_WALL.z], fov: 48 },
  dialogue: { position: [7.8, 4.8, 10], target: [-1, 2.05, -6], fov: 50 },
  telemetry: { position: [4.1, 3.6, -9.8], target: [TECH_SCREEN_WALL.x, 3.3, TECH_SCREEN_WALL.z], fov: 42 },
  exhibit: { position: [7.6, 3.45, -6.9], target: [EXHIBIT_WALL.x - 0.55, 1.55, EXHIBIT_WALL.z + 0.6], fov: 44 },
}

const EXHIBITS: ExhibitMode[] = ['object', 'data', 'story']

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

export function mountStudioScene(container: HTMLElement, options: StudioSceneOptions): StudioSceneHandle {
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
  renderer.domElement.setAttribute('aria-label', '可交互的开放圆形演播空间，点击壁挂展台切换展示内容')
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
  controls.minDistance = 4
  controls.maxDistance = 30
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

  const graphite = standard('#c2c2ca', 0.42, 0.72)   // 阳极氧化铝
  const aluminum = standard('#ececf1', 0.5, 0.06)    // 浅色面板
  const dark = standard('#2c2c31', 0.5, 0.55)        // 屏幕边框（深）
  const brass = standard('#c8b89a', 0.3, 0.62)       // 香槟金铝
  const lime = luminous('#0a84ff', 1.7)              // Apple 蓝
  const softLime = luminous('#8fd0ff', 0.7)          // 淡蓝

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

  const floor = addMesh(world, new THREE.PlaneGeometry(70, 70), standard('#dedee3', 0.9, 0.04), [0, ROOM_FLOOR_Y, 0])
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
    new THREE.TorusGeometry(6.8, 0.09, 12, 128),
    luminous('#ffffff', 2.6),
  )
  ceilingRing.rotation.x = Math.PI / 2
  ceilingRing.position.y = 8.46
  world.add(ceilingRing)

  const ceilingRingTrim = new THREE.Mesh(
    new THREE.TorusGeometry(6.98, 0.025, 8, 128),
    brass,
  )
  ceilingRingTrim.rotation.x = Math.PI / 2
  ceilingRingTrim.position.y = 8.47
  world.add(ceilingRingTrim)

  const ceilingGlow = new THREE.PointLight('#ffffff', 45, 32, 1.6)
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
  let mainScreen: THREE.Mesh
  {
    const p = MAIN_SCREEN_WALL
    const mainGroup = new THREE.Group()
    mainGroup.position.set(p.x, 3.35, p.z)
    mainGroup.rotation.y = p.rotY
    world.add(mainGroup)
    addMesh(mainGroup, arcPanelGeometry(5.95, 3.52, p.radius), dark, [0, 0, -0.03], false)
    mainScreen = addMesh(mainGroup, arcPanelGeometry(5.7, 3.21, p.radius), textMaterial(mainScreenTexture), [0, 0, 0.08], false)
  }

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
  let humanScreen: THREE.Mesh
  {
    const p = HUMAN_SCREEN_WALL
    const humanGroup = new THREE.Group()
    humanGroup.position.set(p.x, 3.3, p.z)
    humanGroup.rotation.y = p.rotY
    world.add(humanGroup)
    addMesh(humanGroup, arcPanelGeometry(2.25, 3.28, p.radius), dark, [0, 0, -0.03], false)
    humanScreen = addMesh(humanGroup, arcPanelGeometry(2.05, 3.08, p.radius), textMaterial(humanPlaceholderTexture), [0, 0, 0.08], false)
  }

  const techCanvas = document.createElement('canvas')
  techCanvas.width = 700
  techCanvas.height = 1000
  const techContext = techCanvas.getContext('2d')
  if (!techContext) throw new Error('Canvas 2D is unavailable')
  const techTexture = new THREE.CanvasTexture(techCanvas)
  techTexture.colorSpace = THREE.SRGBColorSpace
  {
    const p = TECH_SCREEN_WALL
    const techGroup = new THREE.Group()
    techGroup.position.set(p.x, 3.3, p.z)
    techGroup.rotation.y = p.rotY
    world.add(techGroup)
    addMesh(techGroup, arcPanelGeometry(2.25, 3.28, p.radius), dark, [0, 0, -0.03], false)
    addMesh(techGroup, arcPanelGeometry(2.05, 3.08, p.radius), textMaterial(techTexture), [0, 0, 0.08], false)
  }

  const stripMaterials: THREE.MeshStandardMaterial[] = []
  for (const x of [-13.8, 13.8]) {
    const material = luminous('#ffffff', 1.5)
    stripMaterials.push(material)
    const p = wallPlacement(x, 0.25)
    const strip = addBox(world, [0.055, 4.8, 0.08], [p.x, 3.15, p.z + 0.05], material, false)
    strip.rotation.y = p.rotY
  }

  // 文字画：两幅一组，挂在左侧灯带（x=-13.8）之外的外圈墙上。
  // 弧形墙按弧长定间距：x 是弦坐标，不是直线距离，所以第二幅的 x 由角度递推。
  const wallArtFrame = standard('#221a14', 0.55, 0.1)
  const wallArtMat = standard('#ece4d3', 0.92, 0.02)
  const WALL_ART_HEIGHT = 3.15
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
  addWallArt('/wall-art/zuo-ge-su-ren.jpg', -15.5, 690 / 1497)
  // 第二幅：同高，外框间距拉到 1.8m，沿弧长 3.41m 一跨（角度 +0.1895 rad）。
  addWallArt('/wall-art/wall-art-02.webp', -16.94, 1371 / 3057)

  const avatar = mountStudioAvatar(new THREE.Vector3(POSITIONS.host.x, POSITIONS.host.y, POSITIONS.host.z))
  world.add(avatar.root)
  const avatarFollowPosition = avatar.root.position.clone()
  const followDelta = new THREE.Vector3()

  const pedestal = new THREE.Group()
  pedestal.position.set(EXHIBIT_WALL.x, ROOM_FLOOR_Y, EXHIBIT_WALL.z)
  pedestal.rotation.y = EXHIBIT_WALL.rotY
  world.add(pedestal)
  addBox(pedestal, [2.35, 0.12, 0.16], [0, 0.72, -0.02], graphite)
  for (const x of [-0.72, 0.72]) {
    addBox(pedestal, [0.1, 0.85, 0.12], [x, 0.43, 0], brass)
    addBox(pedestal, [0.12, 0.12, 1.15], [x, 0.78, 0.5], brass)
  }
  addMesh(pedestal, new THREE.CylinderGeometry(1.02, 1.02, 0.16, 64), aluminum, [0, 0.88, 0.72])
  addMesh(pedestal, new THREE.CylinderGeometry(0.98, 0.98, 0.06, 64), standard('#2c2c31', 0.3, 0.6), [0, 0.99, 0.72])
  const pedestalRing = addMesh(pedestal, new THREE.TorusGeometry(0.965, 0.026, 10, 80), lime, [0, 1.025, 0.72], false)
  pedestalRing.rotation.x = Math.PI / 2
  addBox(pedestal, [0.36, 0.055, 0.025], [0, 0.82, 1.735], lime, false)

  const exhibitRoot = new THREE.Group()
  exhibitRoot.position.set(0, 1.08, 0.72)
  pedestal.add(exhibitRoot)

  const objectExhibit = new THREE.Group()
  exhibitRoot.add(objectExhibit)
  const core = addMesh(objectExhibit, new THREE.IcosahedronGeometry(0.58, 1), standard('#d7d0bd', 0.28, 0.62), [0, 0.7, 0])
  core.rotation.set(0.3, 0.2, -0.12)
  const orbitA = addMesh(objectExhibit, new THREE.TorusGeometry(0.92, 0.027, 10, 96), lime, [0, 0.7, 0], false)
  orbitA.rotation.set(0.85, 0.2, 0.2)
  const orbitB = addMesh(objectExhibit, new THREE.TorusGeometry(0.77, 0.018, 10, 96), brass, [0, 0.7, 0], false)
  orbitB.rotation.set(-0.4, 0.7, 1.1)
  for (const point of [[0.73, 1.13, 0.25], [-0.68, 0.25, 0.32], [0.1, 0.62, -0.82]] as Point[]) {
    addMesh(objectExhibit, new THREE.SphereGeometry(0.07, 16, 12), lime, point, false)
  }

  const dataExhibit = new THREE.Group()
  dataExhibit.visible = false
  exhibitRoot.add(dataExhibit)
  const bars: THREE.Mesh[] = []
  const heights = [0.45, 0.78, 0.58, 1.12, 0.88, 1.4, 1.16]
  heights.forEach((height, index) => {
    const bar = addBox(dataExhibit, [0.18, height, 0.24], [-0.72 + index * 0.24, height / 2 + 0.08, 0], index === 5 ? lime : standard(index % 2 ? '#5ac8fa' : '#d3d3d8', 0.45, 0.25))
    bars.push(bar)
  })
  addBox(dataExhibit, [2, 0.045, 0.75], [0, 0.045, 0], standard('#d0d0d6', 0.5, 0.3))
  const dataLine = addMesh(dataExhibit, new THREE.TorusGeometry(1.12, 0.012, 8, 80, Math.PI), softLime, [0, 0.12, -0.18], false)
  dataLine.rotation.x = Math.PI / 2

  const storyExhibit = new THREE.Group()
  storyExhibit.visible = false
  exhibitRoot.add(storyExhibit)
  const storyTexture = makeTexture(900, 1000, (ctx) => {
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, 900, 1000)
    ctx.fillStyle = '#0a84ff'
    ctx.font = '600 30px ui-monospace, monospace'
    ctx.fillText('EXHIBIT / 003', 70, 90)
    ctx.fillStyle = '#1d1d1f'
    ctx.font = '600 82px -apple-system, "PingFang SC", sans-serif'
    ctx.fillText('内容，拥有', 70, 270)
    ctx.fillText('自己的位置。', 70, 380)
    ctx.fillStyle = '#6e6e73'
    ctx.font = '400 30px -apple-system, "PingFang SC", sans-serif'
    ctx.fillText('模型、数据、影像与每一次演示', 74, 480)
    ctx.strokeStyle = '#c7c7cc'
    ctx.lineWidth = 2
    ctx.strokeRect(74, 585, 750, 190)
    ctx.fillStyle = '#0a84ff'
    ctx.font = '500 28px ui-monospace, monospace'
    ctx.fillText('SPACE  →  CAMERA  →  STORY', 110, 695)
    ctx.fillStyle = '#86868b'
    ctx.fillRect(74, 870, 260, 5)
  })
  const storyBoard = addPanel(storyExhibit, [1.75, 1.95], [0, 1.03, 0], storyTexture)
  storyBoard.rotation.y = -0.12
  const storyBack = addBox(storyExhibit, [1.86, 2.05, 0.055], [0.1, 1.03, -0.08], brass)

  const particlesGeometry = new THREE.BufferGeometry()
  const particlePositions = new Float32Array(90 * 3)
  for (let i = 0; i < 90; i += 1) {
    particlePositions[i * 3] = (Math.random() - 0.5) * 28
    particlePositions[i * 3 + 1] = Math.random() * 6.8 + 0.4
    particlePositions[i * 3 + 2] = (Math.random() - 0.5) * 26 - 3
  }
  particlesGeometry.setAttribute('position', new THREE.BufferAttribute(particlePositions, 3))
  const particles = new THREE.Points(particlesGeometry, new THREE.PointsMaterial({ color: '#b8c4d8', size: 0.016, transparent: true, opacity: 0.2, depthWrite: false }))
  world.add(particles)

  const hemisphere = new THREE.HemisphereLight('#ffffff', '#c8c8d0', 1.15)
  scene.add(hemisphere)
  const key = new THREE.DirectionalLight('#ffffff', 2.0)
  key.position.set(-3, 8, 6)
  key.castShadow = true
  key.shadow.mapSize.set(1536, 1536)
  key.shadow.camera.left = -9
  key.shadow.camera.right = 9
  key.shadow.camera.top = 8
  key.shadow.camera.bottom = -6
  key.shadow.bias = -0.00025
  scene.add(key)
  const rim = new THREE.DirectionalLight('#eaf4ff', 1.15)
  rim.position.set(5, 5, -4)
  scene.add(rim)
  const exhibitLight = new THREE.SpotLight('#ffffff', 34, 12, Math.PI * 0.22, 0.55, 1.3)
  exhibitLight.position.set(8, 6, -7)
  exhibitLight.target.position.set(EXHIBIT_WALL.x - 0.5, 0.8, EXHIBIT_WALL.z + 0.5)
  scene.add(exhibitLight, exhibitLight.target)
  const warmLight = new THREE.PointLight('#fff2e0', 12, 9, 1.7)
  warmLight.position.set(-4.5, 3.5, 1.5)
  scene.add(warmLight)

  let activeShot: StudioShot = 'wide'
  let targetFov = camera.fov
  let exhibitMode: ExhibitMode = 'object'
  let portrait = false
  let alive = true
  let frame = 0
  let lastRenderAt = 0
  const clock = new THREE.Clock()
  const raycaster = new THREE.Raycaster()
  const pointer = new THREE.Vector2()
  let pointerStart: [number, number] | null = null

  function setShot(shot: StudioShot, animate = true) {
    activeShot = shot
    let definition = (portrait ? PORTRAIT_SHOTS : SHOTS)[shot]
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
    targetFov = definition.fov
    if (!animate) {
      camera.fov = targetFov
      camera.updateProjectionMatrix()
    }
    controls.normalizeRotations().setLookAt(...definition.position, ...definition.target, animate)
  }

  function setExhibit(mode: ExhibitMode) {
    exhibitMode = mode
    objectExhibit.visible = mode === 'object'
    dataExhibit.visible = mode === 'data'
    storyExhibit.visible = mode === 'story'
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
  const mainScreenMaterial = mainScreen.material as THREE.MeshBasicMaterial
  const humanScreenMaterial = humanScreen.material as THREE.MeshBasicMaterial
  const storyBoardMaterial = storyBoard.material as THREE.MeshBasicMaterial

  function applyScreenTexture() {
    mainScreenMaterial.map = mediaTexture || programTexture || mainScreenTexture
    mainScreenMaterial.needsUpdate = true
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
    applyScreenTexture()
    previous?.dispose()
  }

  function resetStoryBoard() {
    storyBoardMaterial.map = storyTexture
    storyBoardMaterial.needsUpdate = true
    storyBoard.scale.set(1, 1, 1)
    storyBack.visible = true
  }

  function fitStoryBoard(width: number, height: number) {
    const aspect = width > 0 && height > 0 ? width / height : 16 / 9
    const boardWidth = aspect > 1.25 ? 2.8 : Math.min(1.75, 2 * aspect)
    const boardHeight = boardWidth / aspect
    storyBoard.scale.set(boardWidth / 1.75, boardHeight / 1.95, 1)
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
    resetStoryBoard()
    applyScreenTexture()
  }

  function showMedia(texture: THREE.Texture, width: number, height: number) {
    mediaTexture = texture
    applyScreenTexture()
    storyBoardMaterial.map = texture
    storyBoardMaterial.needsUpdate = true
    storyBack.visible = false
    fitStoryBoard(width, height)
    setExhibit('story')
    options.onExhibitChange('story')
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
          showMedia(texture, texture.image.width, texture.image.height)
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
    showMedia(texture, 16, 9)
    video.addEventListener('loadedmetadata', () => {
      if (mediaVideo === video) fitStoryBoard(video.videoWidth, video.videoHeight)
    })
    void video.play().catch(() => {})
  }

  function setHostVideo(video: HTMLVideoElement | null) {
    if (hostVideoElement && hostVideoCrop) hostVideoElement.removeEventListener('loadedmetadata', hostVideoCrop)
    hostVideoElement = video
    hostVideoCrop = null
    hostVideoTexture?.dispose()
    hostVideoTexture = null
    if (!video) {
      humanScreenMaterial.map = humanPlaceholderTexture
      humanScreenMaterial.needsUpdate = true
      return
    }
    hostVideoTexture = new THREE.VideoTexture(video)
    hostVideoTexture.colorSpace = THREE.SRGBColorSpace
    humanScreenMaterial.map = hostVideoTexture
    humanScreenMaterial.needsUpdate = true
    const crop = () => {
      if (!hostVideoTexture || hostVideoElement !== video || !video.videoWidth || !video.videoHeight) return
      const videoAspect = video.videoWidth / video.videoHeight
      const targetAspect = 2.05 / 3.08
      if (videoAspect > targetAspect) {
        hostVideoTexture.repeat.set(targetAspect / videoAspect, 1)
        hostVideoTexture.offset.set((1 - targetAspect / videoAspect) / 2, 0)
      } else {
        hostVideoTexture.repeat.set(1, videoAspect / targetAspect)
        hostVideoTexture.offset.set(0, (1 - videoAspect / targetAspect) / 2)
      }
    }
    hostVideoCrop = crop
    video.addEventListener('loadedmetadata', crop)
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

  function updatePointer(event: PointerEvent) {
    const bounds = renderer.domElement.getBoundingClientRect()
    pointer.x = ((event.clientX - bounds.left) / bounds.width) * 2 - 1
    pointer.y = -((event.clientY - bounds.top) / bounds.height) * 2 + 1
    raycaster.setFromCamera(pointer, camera)
  }

  function hitsExhibit(event: PointerEvent) {
    updatePointer(event)
    return raycaster.intersectObject(pedestal, true).length > 0
  }

  function onPointerDown(event: PointerEvent) {
    pointerStart = [event.clientX, event.clientY]
  }

  function onPointerUp(event: PointerEvent) {
    if (!pointerStart) return
    const distance = Math.hypot(event.clientX - pointerStart[0], event.clientY - pointerStart[1])
    pointerStart = null
    if (distance > 7 || !hitsExhibit(event)) return
    const next = EXHIBITS[(EXHIBITS.indexOf(exhibitMode) + 1) % EXHIBITS.length]
    setExhibit(next)
    options.onExhibitChange(next)
  }

  function onPointerMove(event: PointerEvent) {
    if (pointerStart) return
    renderer.domElement.style.cursor = hitsExhibit(event) ? 'pointer' : 'grab'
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
  }

  renderer.domElement.addEventListener('pointerdown', onPointerDown)
  renderer.domElement.addEventListener('pointerup', onPointerUp)
  renderer.domElement.addEventListener('pointermove', onPointerMove)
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
    objectExhibit.rotation.y = elapsed * 0.24
    objectExhibit.position.y = Math.sin(elapsed * 1.25) * 0.055
    orbitA.rotation.z = elapsed * 0.18
    orbitB.rotation.y = elapsed * 0.16
    dataExhibit.rotation.y = Math.sin(elapsed * 0.42) * 0.14
    bars.forEach((bar, index) => {
      bar.scale.y = 1 + Math.sin(elapsed * 1.35 + index * 0.65) * 0.025
    })
    storyExhibit.position.y = Math.sin(elapsed * 0.9) * 0.035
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
    renderer.domElement.removeEventListener('pointerdown', onPointerDown)
    renderer.domElement.removeEventListener('pointerup', onPointerUp)
    renderer.domElement.removeEventListener('pointermove', onPointerMove)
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

  return { setShot, setExhibit, setLight, setProgram, setMedia, setHostVideo, setAvatarLevel, setAvatarPhase, setAvatarGaze, setAvatarLookAt, setAvatarWalk, setAvatarGesture, setAvatarTransform, setAvatarMotion, setAvatarOutfit, setAvatarBodyShape, setAvatarSkinTone, setTelemetry, destroy }
}
