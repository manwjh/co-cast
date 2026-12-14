import * as THREE from 'three'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { MeshoptDecoder } from 'three/addons/libs/meshopt_decoder.module.js'
import { cityLayout, DEFAULT_CITY_PARAMS, type CityLot, type CityParams } from './studio-holo-city'
import { duneSample, DEFAULT_DESERT_PARAMS, type DesertParams } from './studio-holo-desert'
import type { HoloWorldDef } from './studio-presets'
import {
  DEFAULT_GLB_MAX_HEIGHT,
  GLB_FIT_RATIO,
  fitGlb,
  glbSpot,
  glbTint,
  pickGlbClips,
  type GlbPlace,
  type HoloGlbEntry,
  type HoloGlbId,
} from './studio-holo-glb'

/**
 * 内层全息世界：圆圈内部再虚拟出来的一层 3D 影像（虚拟世界里的虚拟世界）。
 *
 * 原始 3D 世界（墙、地面、数字人、现有物件）全部保留；这里只往圆圈内部叠加一层
 * 半透明全息影像，墙和地面仍隐约可见。数字人留在演播室：影像不参与碰撞、不参与
 * 点击拾取；先写一遍深度再上色，每个像素只叠一层，叠多少栋楼都不会把墙遮死。
 *
 * 舞台层（L1）模块：不碰 avatar，不解释命令。场景组装在 studio-scene。
 * 世界分三类：程序化城市、程序化沙漠，以及清单里的 GLB 模型（清单见 studio-holo-glb）。
 * GLB 自带的网格、骨骼和动画照常用，材质一律换成同一套全息着色器。
 */

export type HoloWorldId = 'city' | 'desert' | HoloGlbId | `world:${string}`

export interface HoloWorldOption {
  id: HoloWorldId
  name: string
  hint: string
}

export function holoWorldOptions(): HoloWorldOption[] {
  // 只有一套：世界库里有什么就列什么。没有内置世界，没有清单项。
  return CUSTOM_WORLDS.map((world) => ({
    id: world.id as HoloWorldId,
    name: world.name,
    hint: world.hint || (world.kind === 'glb' ? '模型' : world.kind === 'desert' ? '沙丘' : '天际线'),
  }))
}

/**
 * 世界库登记表：由 StudioApp 从快照喂进来（服务端是唯一真源）。
 * 模块级而不是塞进 mount 的 spec：设置面板、调试钩子和挂载点读的是同一份。
 */
let CUSTOM_WORLDS: HoloWorldDef[] = []

export function setCustomWorlds(list: readonly HoloWorldDef[] | null | undefined): void {
  CUSTOM_WORLDS = Array.isArray(list)
    ? list.filter((world) => world && world.id.startsWith('world:')
      && (world.kind === 'city' || world.kind === 'desert' || world.kind === 'glb'))
    : []
}

export function customWorldOf(id: string): HoloWorldDef | undefined {
  return CUSTOM_WORLDS.find((world) => world.id === id)
}

export interface HoloWorldSpec {
  /** 圆心（世界 x / z）。 */
  center: { x: number; z: number }
  /** 内层世界的外半径（米）：房间半径再往里收一点，不贴墙。 */
  radius: number
  /** 演播室地面 y。 */
  floorY: number
  /** 天花板 y：影像在它下沿渐隐。 */
  ceilingY: number
  /** 数字人站位（世界 x / z）：周围留空，不让影像盖住人。 */
  home: { x: number; z: number }
  seed: number
  /** 作者世界写的参数（覆盖默认值）；内置世界不传。 */
  params?: Record<string, unknown>
  /** 配色覆盖（#rrggbb）：city 认 base/edge/window，desert 认 base/edge/sun。 */
  palette?: Record<string, string>
}

export interface HoloWorldDeps {
  world: THREE.Group
  /** 相机：内层世界里始终面向镜头的元素（太阳）每帧对齐它。 */
  camera: THREE.PerspectiveCamera
  /** GLB 加载失败时回调（设置面板据此提示）；程序化世界不会触发。 */
  onError?: (id: string, message: string) => void
}

/** 调试钩子的可选项：播哪段动画、摆在哪。 */
export interface HoloGlbDebugOptions {
  clips?: readonly string[]
  place?: GlbPlace
}

export interface HoloWorldHandle {
  /** 切换内层世界；null 关闭。切换带淡出 / 显形过渡。 */
  setWorld: (id: HoloWorldId | null) => void
  /** 当前选中的世界（null = 关闭）。 */
  getWorld: () => HoloWorldId | null
  /** 调试用：直接加载任意地址的 GLB（不进清单、不持久化）；null 收起。 */
  setGlbUrl: (url: string | null, options?: HoloGlbDebugOptions) => void
  /** 作者世界改了参数：丢掉缓存、按新定义重建（正在展示的那个立刻重建）。 */
  invalidate: (id?: string) => void
  /** 每帧推进时间与显形进度。 */
  update: (elapsed: number, delta: number) => void
  dispose: () => void
}

interface HoloWorldLayer {
  group: THREE.Group
  uniforms: { uTime: { value: number }; uOpacity: { value: number }; uReveal: { value: number } }
  /** 每帧额外同步（朝向相机、推进动画等）。 */
  tick?: (elapsed: number, delta: number) => void
  dispose: () => void
}

// 数字人站位周围留空（米）；站位到开口的镜头走廊半宽（米）。
const HOME_CLEAR = 3.0
const LANE_CLEAR = 2.0

// 颜色按显示空间直接写进着色器（不走 three 的色彩管理），亮底暗底都读得出来。
const BASE_COLOR = '#0b6e9e'
const EDGE_COLOR = '#74ecff'
const WINDOW_COLOR = '#eafdff'
// 沙漠走暖沙色，和城市区分开。
const DESERT_BASE_COLOR = '#a8651f'
const DESERT_EDGE_COLOR = '#ffd08a'
const DESERT_SUN_COLOR = '#fff3d6'
// 太阳光片边长（米）：日轮半径约为它的 0.3 倍。
const SUN_SIZE = 5.2

function rgb(hex: string): THREE.Vector3 {
  const value = parseInt(hex.slice(1), 16)
  return new THREE.Vector3(((value >> 16) & 255) / 255, ((value >> 8) & 255) / 255, (value & 255) / 255)
}

const BUILDING_VERT = `
attribute vec2 aFace;
attribute vec2 aSize;
attribute float aSeed;
attribute float aKind;
varying vec3 vWorld;
varying vec3 vNormal;
varying vec2 vFace;
varying vec2 vSize;
varying float vSeed;
varying float vKind;
void main() {
  vec4 world = modelMatrix * vec4(position, 1.0);
  vWorld = world.xyz;
  vNormal = normalize(mat3(modelMatrix) * normal);
  vFace = aFace;
  vSize = aSize;
  vSeed = aSeed;
  vKind = aKind;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}
`

const BUILDING_FRAG = `
uniform float uTime;
uniform float uOpacity;
uniform float uReveal;
uniform float uRevealTop;
uniform float uRadius;
uniform float uFloorY;
uniform float uCeilY;
uniform vec2 uCenter;
uniform vec3 uBase;
uniform vec3 uEdge;
uniform vec3 uWindow;
varying vec3 vWorld;
varying vec3 vNormal;
varying vec2 vFace;
varying vec2 vSize;
varying float vSeed;
varying float vKind;

float hash(vec2 p) {
  return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}

void main() {
  vec3 n = normalize(vNormal);
  vec3 view = normalize(cameraPosition - vWorld);
  float rim = pow(1.0 - abs(dot(n, view)), 2.2);

  // 轮廓线：楼体棱边（底边贴地，不画）。
  float ex = min(vFace.x, vSize.x - vFace.x);
  float ey = vKind > 0.5 ? min(vFace.y, vSize.y - vFace.y) : vSize.y - vFace.y;
  float edgeDist = min(ex, ey);
  float aa = fwidth(edgeDist) + 0.004;
  float outline = 1.0 - smoothstep(0.022 - aa, 0.022 + aa, edgeDist);

  // 窗格：按米分格，随机点亮并缓慢闪烁；屋顶不画窗。
  vec2 cell = vFace / vec2(0.14, 0.18);
  vec2 id = floor(cell);
  vec2 f = fract(cell);
  float hole = step(0.16, f.x) * step(f.x, 0.84) * step(0.24, f.y) * step(f.y, 0.80);
  float r = hash(id + vSeed * 31.7);
  float lit = step(0.62, r);
  float twinkle = 0.72 + 0.28 * sin(uTime * (0.4 + r * 1.3) + r * 40.0);
  float windows = hole * lit * twinkle * (1.0 - vKind);

  // 扫描带：自下而上慢慢推。
  float sweep = smoothstep(0.95, 1.0, sin((vWorld.y - uFloorY) * 2.2 - uTime * 1.1) * 0.5 + 0.5);

  // 边界：圆圈边缘与天花板下沿渐隐，墙和地面不被遮死。
  float radial = length(vWorld.xz - uCenter);
  float edgeFade = 1.0 - smoothstep(uRadius * 0.80, uRadius, radial);
  float topFade = 1.0 - smoothstep(uCeilY - 1.6, uCeilY, vWorld.y);
  // 显形：自下而上「打印」出来。
  float revealY = uReveal * uRevealTop;
  float reveal = 1.0 - smoothstep(revealY, revealY + 0.35, vWorld.y - uFloorY);
  // 越高越淡：像从地面投出来的影像。
  float tall = clamp((vWorld.y - uFloorY) / 3.6, 0.0, 1.0);
  float heightFade = mix(1.0, 0.6, tall);

  float alpha = (0.12 + rim * 0.30 + outline * 0.5 + windows * 0.42 + sweep * 0.14)
    * edgeFade * topFade * reveal * heightFade;
  vec3 color = mix(uBase, uEdge, clamp(outline * 0.9 + rim * 0.6 + sweep * 0.6, 0.0, 1.0));
  color = mix(color, uWindow, windows * 0.8);
  gl_FragColor = vec4(color, alpha * uOpacity);
}
`

const GROUND_VERT = `
varying vec3 vWorld;
void main() {
  vec4 world = modelMatrix * vec4(position, 1.0);
  vWorld = world.xyz;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}
`

const GROUND_FRAG = `
uniform float uTime;
uniform float uOpacity;
uniform float uRadius;
uniform float uPitch;
uniform float uStreet;
uniform vec2 uCenter;
uniform vec3 uBase;
uniform vec3 uEdge;
varying vec3 vWorld;

void main() {
  vec2 p = vWorld.xz - uCenter;
  float radial = length(p);
  float fade = 1.0 - smoothstep(uRadius * 0.70, uRadius, radial);
  // 到最近街道中线的距离（街区中心落在 pitch 的整数倍上）。
  vec2 g = abs(fract(p / uPitch) - 0.5) * uPitch;
  float laneDist = min(g.x, g.y);
  float aa = fwidth(laneDist) + 0.003;
  float road = 1.0 - smoothstep(uStreet * 0.5 - aa, uStreet * 0.5 + aa, laneDist);
  float center = 1.0 - smoothstep(0.012 - aa, 0.012 + aa, laneDist);
  // 车流：沿街道中线移动的短划，逐条街道换向。
  bool alongZ = g.x < g.y;
  float along = alongZ ? p.y : p.x;
  float laneIndex = alongZ ? floor(p.x / uPitch + 0.5) : floor(p.y / uPitch + 0.5);
  float dir = mod(laneIndex, 2.0) < 0.5 ? 1.0 : -1.0;
  float dash = step(0.74, fract(along * 1.6 - uTime * 0.5 * dir));
  float traffic = center * dash;
  float alpha = (road * 0.05 + center * 0.20 + traffic * 0.5) * fade * uOpacity;
  gl_FragColor = vec4(mix(uBase, uEdge, clamp(traffic + center * 0.4, 0.0, 1.0)), alpha);
}
`

/** 楼体合并成一个几何：每栋四面墙 + 屋顶，带面内米制坐标（窗格与轮廓线用）。 */
function cityGeometry(lots: readonly CityLot[], floorY: number): THREE.BufferGeometry {
  const faces = 5
  const count = lots.length * faces * 4
  const position = new Float32Array(count * 3)
  const normal = new Float32Array(count * 3)
  const face = new Float32Array(count * 2)
  const size = new Float32Array(count * 2)
  const seed = new Float32Array(count)
  const kind = new Float32Array(count)
  const index = new Uint32Array(lots.length * faces * 6)
  let vertex = 0
  let cursor = 0
  // 四角按「从外面看逆时针」给，顶点顺序错了面会朝里。
  const quad = (
    corners: number[][],
    n: [number, number, number],
    w: number,
    h: number,
    seedValue: number,
    kindValue: number,
  ) => {
    const base = vertex
    const uv = [[0, 0], [w, 0], [w, h], [0, h]]
    for (let i = 0; i < 4; i += 1) {
      position.set(corners[i], vertex * 3)
      normal.set(n, vertex * 3)
      face.set(uv[i], vertex * 2)
      size.set([w, h], vertex * 2)
      seed[vertex] = seedValue
      kind[vertex] = kindValue
      vertex += 1
    }
    index.set([base, base + 1, base + 2, base, base + 2, base + 3], cursor)
    cursor += 6
  }
  for (const lot of lots) {
    const x0 = lot.x - lot.w / 2
    const x1 = lot.x + lot.w / 2
    const z0 = lot.z - lot.d / 2
    const z1 = lot.z + lot.d / 2
    const y0 = floorY
    const y1 = floorY + lot.h
    quad([[x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], [0, 0, 1], lot.w, lot.h, lot.seed, 0)
    quad([[x1, y0, z0], [x0, y0, z0], [x0, y1, z0], [x1, y1, z0]], [0, 0, -1], lot.w, lot.h, lot.seed, 0)
    quad([[x1, y0, z1], [x1, y0, z0], [x1, y1, z0], [x1, y1, z1]], [1, 0, 0], lot.d, lot.h, lot.seed, 0)
    quad([[x0, y0, z0], [x0, y0, z1], [x0, y1, z1], [x0, y1, z0]], [-1, 0, 0], lot.d, lot.h, lot.seed, 0)
    quad([[x0, y1, z1], [x1, y1, z1], [x1, y1, z0], [x0, y1, z0]], [0, 1, 0], lot.w, lot.d, lot.seed, 1)
  }
  const geometry = new THREE.BufferGeometry()
  geometry.setAttribute('position', new THREE.BufferAttribute(position, 3))
  geometry.setAttribute('normal', new THREE.BufferAttribute(normal, 3))
  geometry.setAttribute('aFace', new THREE.BufferAttribute(face, 2))
  geometry.setAttribute('aSize', new THREE.BufferAttribute(size, 2))
  geometry.setAttribute('aSeed', new THREE.BufferAttribute(seed, 1))
  geometry.setAttribute('aKind', new THREE.BufferAttribute(kind, 1))
  geometry.setIndex(new THREE.BufferAttribute(index, 1))
  geometry.computeBoundingSphere()
  return geometry
}

const TERRAIN_VERT = `
attribute float aCrest;
varying vec3 vWorld;
varying vec3 vNormal;
varying float vCrest;
void main() {
  vec4 world = modelMatrix * vec4(position, 1.0);
  vWorld = world.xyz;
  vNormal = normalize(mat3(modelMatrix) * normal);
  vCrest = aCrest;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}
`

const TERRAIN_FRAG = `
uniform float uTime;
uniform float uOpacity;
uniform float uReveal;
uniform float uRevealTop;
uniform float uRadius;
uniform float uFloorY;
uniform float uCeilY;
uniform float uContour;
uniform vec2 uCenter;
uniform vec2 uWind;
uniform vec3 uBase;
uniform vec3 uEdge;
varying vec3 vWorld;
varying vec3 vNormal;
varying float vCrest;

void main() {
  vec3 n = normalize(vNormal);
  vec3 view = normalize(cameraPosition - vWorld);
  float rim = pow(1.0 - abs(dot(n, view)), 2.0);

  // 等高线：每 uContour 米一条；平地（h=0）不画线。
  float c = (vWorld.y - uFloorY) / uContour;
  float contour = 1.0 - smoothstep(0.0, 1.4, abs(fract(c) - 0.5) / max(fwidth(c), 1e-4));
  // 沙脊与山体边缘。
  float crest = smoothstep(0.82, 1.0, vCrest);
  // 风沙：顺着风向流动的细线。
  float along = dot(vWorld.xz, uWind);
  float across = dot(vWorld.xz, vec2(-uWind.y, uWind.x));
  float streak = smoothstep(0.94, 1.0, sin(across * 2.6 + sin(along * 0.5) * 1.8) * 0.5 + 0.5)
    * smoothstep(0.5, 1.0, fract(along * 0.2 - uTime * 0.22));

  // 边界：圆圈边缘与天花板下沿渐隐，墙和地面不被遮死。
  float radial = length(vWorld.xz - uCenter);
  float edgeFade = 1.0 - smoothstep(uRadius * 0.80, uRadius, radial);
  float topFade = 1.0 - smoothstep(uCeilY - 1.6, uCeilY, vWorld.y);
  // 显形：自下而上「打印」出来。
  float revealY = uReveal * uRevealTop;
  float reveal = 1.0 - smoothstep(revealY, revealY + 0.35, vWorld.y - uFloorY);

  float alpha = (0.10 + rim * 0.26 + contour * 0.34 + crest * 0.34 + streak * 0.18)
    * edgeFade * topFade * reveal;
  vec3 color = mix(uBase, uEdge, clamp(contour * 0.7 + crest * 0.8 + rim * 0.5 + streak * 0.5, 0.0, 1.0));
  gl_FragColor = vec4(color, alpha * uOpacity);
}
`

const SUN_VERT = `
varying vec2 vUv;
void main() {
  vUv = uv;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}
`

const SUN_FRAG = `
uniform float uTime;
uniform float uOpacity;
uniform float uReveal;
uniform vec3 uEdge;
uniform vec3 uSun;
varying vec2 vUv;

void main() {
  vec2 p = vUv * 2.0 - 1.0;
  float r = length(p);
  float disc = 1.0 - smoothstep(0.28, 0.31, r);
  float halo = pow(max(0.0, 1.0 - r), 2.4) * 0.5;
  // 日落条纹：横向明暗相间，缓慢流动。
  float bands = 0.72 + 0.28 * sin(p.y * 30.0 + uTime * 0.5);
  // 地形显形到后半段太阳才出来。
  float appear = smoothstep(0.6, 1.0, uReveal);
  float alpha = (disc * 0.8 * (0.8 + 0.2 * bands) + halo * bands) * uOpacity * appear;
  gl_FragColor = vec4(mix(uEdge, uSun, disc), alpha);
}
`

/** 禁建区：数字人站位周围 + 站位到开口的镜头走廊（城市与沙漠共用）。 */
function clearZones(spec: HoloWorldSpec) {
  return [
    // 数字人站位周围留空：影像不盖住人。
    { ax: spec.home.x, az: spec.home.z, bx: spec.home.x, bz: spec.home.z, radius: HOME_CLEAR },
    // 站位到开口的镜头走廊留空：全景 / 特写 / 环视机位都沿这条轴线看人。
    { ax: spec.home.x, az: spec.home.z, bx: spec.center.x, bz: spec.center.z + spec.radius, radius: LANE_CLEAR },
  ]
}

/** 城市与沙漠共用的一组 uniform（同一个对象引用，同一层的几个材质一起变）。 */
function sharedUniforms(spec: HoloWorldSpec, baseColor: string, edgeColor: string) {
  return {
    uTime: { value: 0 },
    uOpacity: { value: 0 },
    uReveal: { value: 0 },
    uRadius: { value: spec.radius },
    uFloorY: { value: spec.floorY },
    uCeilY: { value: spec.ceilingY },
    uCenter: { value: new THREE.Vector2(spec.center.x, spec.center.z) },
    uBase: { value: rgb(baseColor) },
    uEdge: { value: rgb(edgeColor) },
  }
}

function buildCity(spec: HoloWorldSpec): HoloWorldLayer {
  const params: CityParams = {
    ...DEFAULT_CITY_PARAMS,
    radius: spec.radius,
    seed: spec.seed,
    ...(spec.params as Partial<CityParams> | undefined),
    // 清空区永远按几何算：站位和镜头走廊不能被"楼再密一点"埋掉。
    clear: clearZones(spec),
  }
  const lots = cityLayout(params)
  const palette = spec.palette || {}
  const shared = sharedUniforms(spec, palette.base || BASE_COLOR, palette.edge || EDGE_COLOR)
  const buildingUniforms = {
    ...shared,
    uRevealTop: { value: params.maxHeight + 0.4 },
    uWindow: { value: rgb(palette.window || WINDOW_COLOR) },
  }
  const groundUniforms = {
    ...shared,
    uPitch: { value: params.pitch },
    uStreet: { value: params.street },
  }

  const buildingMaterial = new THREE.ShaderMaterial({
    uniforms: buildingUniforms,
    vertexShader: BUILDING_VERT,
    fragmentShader: BUILDING_FRAG,
    transparent: true,
    depthWrite: false,
    toneMapped: false,
  })
  // 深度预写：只写深度不上色（略往后推一点，给上色那一遍留余量）。
  // 上色那一遍每个像素只通过最近的那一层，墙和地面始终透得出来。
  const depthMaterial = new THREE.MeshBasicMaterial({
    colorWrite: false,
    transparent: true,
    depthWrite: true,
    polygonOffset: true,
    polygonOffsetFactor: 1,
    polygonOffsetUnits: 1,
  })
  const groundMaterial = new THREE.ShaderMaterial({
    uniforms: groundUniforms,
    vertexShader: GROUND_VERT,
    fragmentShader: GROUND_FRAG,
    transparent: true,
    depthWrite: false,
    toneMapped: false,
  })

  const buildingGeometry = cityGeometry(lots, spec.floorY)
  const groundGeometry = new THREE.CircleGeometry(spec.radius, 96)
  const ground = new THREE.Mesh(groundGeometry, groundMaterial)
  ground.rotation.x = -Math.PI / 2
  ground.position.set(spec.center.x, spec.floorY + 0.02, spec.center.z)
  // 画在玻璃屏（10）与聚焦红点（20）之后：影像不会把它们挡掉。
  ground.renderOrder = 29
  const depth = new THREE.Mesh(buildingGeometry, depthMaterial)
  depth.renderOrder = 30
  const color = new THREE.Mesh(buildingGeometry, buildingMaterial)
  color.renderOrder = 31

  const group = new THREE.Group()
  for (const mesh of [ground, depth, color]) {
    mesh.castShadow = false
    mesh.receiveShadow = false
    // 影像不参与点击拾取：pickFocus 对 world 做射线，这里直接让它打不中。
    mesh.raycast = () => {}
    group.add(mesh)
  }

  return {
    group,
    uniforms: shared,
    dispose() {
      group.removeFromParent()
      buildingGeometry.dispose()
      groundGeometry.dispose()
      buildingMaterial.dispose()
      depthMaterial.dispose()
      groundMaterial.dispose()
    },
  }
}

/** 沙漠地形网格：一张覆盖圆圈的高度场，顶点高度来自 duneSample。 */
function terrainGeometry(spec: HoloWorldSpec, params: DesertParams): THREE.BufferGeometry {
  const segments = 128
  const geometry = new THREE.PlaneGeometry(spec.radius * 2, spec.radius * 2, segments, segments)
  geometry.rotateX(-Math.PI / 2)
  const position = geometry.attributes.position as THREE.BufferAttribute
  const crest = new Float32Array(position.count)
  for (let i = 0; i < position.count; i += 1) {
    const x = position.getX(i) + spec.center.x
    const z = position.getZ(i) + spec.center.z
    const sample = duneSample(x, z, params)
    position.setXYZ(i, x, spec.floorY + sample.h, z)
    crest[i] = sample.crest
  }
  geometry.setAttribute('aCrest', new THREE.BufferAttribute(crest, 1))
  geometry.computeVertexNormals()
  geometry.computeBoundingSphere()
  return geometry
}

function buildDesert(spec: HoloWorldSpec, camera: THREE.PerspectiveCamera): HoloWorldLayer {
  const params: DesertParams = {
    ...DEFAULT_DESERT_PARAMS,
    radius: spec.radius,
    seed: spec.seed,
    ...(spec.params as Partial<DesertParams> | undefined),
    clear: clearZones(spec),
  }
  const top = Math.max(params.maxHeight, ...params.mesas.map((mesa) => mesa.height))
  const palette = spec.palette || {}
  const shared = sharedUniforms(spec, palette.base || DESERT_BASE_COLOR,
    palette.edge || DESERT_EDGE_COLOR)
  const terrainUniforms = {
    ...shared,
    uRevealTop: { value: top + 0.4 },
    uContour: { value: 0.15 },
    uWind: { value: new THREE.Vector2(Math.cos(params.windAngle), Math.sin(params.windAngle)) },
  }
  const sunUniforms = { ...shared, uSun: { value: rgb(palette.sun || DESERT_SUN_COLOR) } }

  const terrainMaterial = new THREE.ShaderMaterial({
    uniforms: terrainUniforms,
    vertexShader: TERRAIN_VERT,
    fragmentShader: TERRAIN_FRAG,
    transparent: true,
    depthWrite: false,
    toneMapped: false,
  })
  // 与城市同一套深度预写：每个像素只叠最近的一层地表。
  const depthMaterial = new THREE.MeshBasicMaterial({
    colorWrite: false,
    transparent: true,
    depthWrite: true,
    polygonOffset: true,
    polygonOffsetFactor: 1,
    polygonOffsetUnits: 1,
  })
  const sunMaterial = new THREE.ShaderMaterial({
    uniforms: sunUniforms,
    vertexShader: SUN_VERT,
    fragmentShader: SUN_FRAG,
    transparent: true,
    depthWrite: false,
    toneMapped: false,
  })

  const geometry = terrainGeometry(spec, params)
  const depth = new THREE.Mesh(geometry, depthMaterial)
  depth.renderOrder = 30
  const color = new THREE.Mesh(geometry, terrainMaterial)
  color.renderOrder = 31
  // 太阳：悬在左后方高处（主大屏上沿之上、挂画之上），始终面向镜头。
  const sunGeometry = new THREE.PlaneGeometry(SUN_SIZE, SUN_SIZE)
  const sun = new THREE.Mesh(sunGeometry, sunMaterial)
  sun.position.set(spec.center.x - 7.0, spec.floorY + 5.8, spec.center.z - 7.6)
  // 画在地表之后：被沙丘挡住的部分由深度预写剔掉。
  sun.renderOrder = 32

  const group = new THREE.Group()
  for (const mesh of [depth, color, sun]) {
    mesh.castShadow = false
    mesh.receiveShadow = false
    // 影像不参与点击拾取：pickFocus 对 world 做射线，这里直接让它打不中。
    mesh.raycast = () => {}
    group.add(mesh)
  }

  return {
    group,
    uniforms: shared,
    tick() {
      sun.quaternion.copy(camera.quaternion)
    },
    dispose() {
      group.removeFromParent()
      geometry.dispose()
      sunGeometry.dispose()
      terrainMaterial.dispose()
      depthMaterial.dispose()
      sunMaterial.dispose()
    },
  }
}

// ===== GLB 模型：自带网格 / 骨骼 / 动画，材质一律换成全息着色器 =====

// GLB 世界默认走全息青；清单项可以指定自己的轮廓色。
const GLB_BASE_COLOR = '#0f6f96'
const GLB_EDGE_COLOR = '#8ef0ff'
// 水平层线间距（米）。
const GLB_CONTOUR = 0.25
// 站位与镜头走廊的淡出过渡宽度（米）：和沙漠地形的压平过渡同一口径。
const ZONE_FALLOFF = 2.2

const GLB_VERT = `
#include <common>
#include <skinning_pars_vertex>
varying vec3 vWorld;
varying vec3 vNormal;
void main() {
  #include <beginnormal_vertex>
  #include <skinbase_vertex>
  #include <skinnormal_vertex>
  #include <begin_vertex>
  #include <skinning_vertex>
  vec4 world = modelMatrix * vec4(transformed, 1.0);
  vWorld = world.xyz;
  vNormal = normalize(mat3(modelMatrix) * objectNormal);
  gl_Position = projectionMatrix * viewMatrix * world;
}
`

const GLB_FRAG = `
uniform float uTime;
uniform float uOpacity;
uniform float uReveal;
uniform float uRevealTop;
uniform float uRadius;
uniform float uFloorY;
uniform float uCeilY;
uniform float uContour;
uniform float uZoneFalloff;
uniform vec2 uCenter;
uniform vec4 uZoneSeg[2];
uniform vec2 uZoneRadius;
uniform vec3 uBase;
uniform vec3 uEdge;
varying vec3 vWorld;
varying vec3 vNormal;

float zoneDistance(vec2 p, vec4 seg) {
  vec2 a = seg.xy;
  vec2 ab = seg.zw - a;
  float len2 = dot(ab, ab);
  float t = len2 > 1e-6 ? clamp(dot(p - a, ab) / len2, 0.0, 1.0) : 0.0;
  return distance(p, a + ab * t);
}

void main() {
  vec3 n = normalize(vNormal);
  vec3 view = normalize(cameraPosition - vWorld);
  float rim = pow(1.0 - abs(dot(n, view)), 2.0);

  // 水平层线：每 uContour 米一条，像逐层打印出来的影像。
  float c = (vWorld.y - uFloorY) / uContour;
  float layer = 1.0 - smoothstep(0.0, 1.4, abs(fract(c) - 0.5) / max(fwidth(c), 1e-4));
  // 扫描带：自下而上慢慢推。
  float sweep = smoothstep(0.95, 1.0, sin((vWorld.y - uFloorY) * 2.2 - uTime * 1.1) * 0.5 + 0.5);

  // 边界：圆圈边缘与天花板下沿渐隐，墙和地面不被遮死。
  float radial = length(vWorld.xz - uCenter);
  float edgeFade = 1.0 - smoothstep(uRadius * 0.80, uRadius, radial);
  float topFade = 1.0 - smoothstep(uCeilY - 1.6, uCeilY, vWorld.y);
  // 数字人站位与镜头走廊：影像在这里淡掉，不盖住人。
  float zone = min(
    smoothstep(uZoneRadius.x, uZoneRadius.x + uZoneFalloff, zoneDistance(vWorld.xz, uZoneSeg[0])),
    smoothstep(uZoneRadius.y, uZoneRadius.y + uZoneFalloff, zoneDistance(vWorld.xz, uZoneSeg[1]))
  );
  // 显形：自下而上「打印」出来。
  float revealY = uReveal * uRevealTop;
  float reveal = 1.0 - smoothstep(revealY, revealY + 0.35, vWorld.y - uFloorY);
  // 越高越淡：像从地面投出来的影像。
  float tall = clamp((vWorld.y - uFloorY) / max(uRevealTop, 0.1), 0.0, 1.0);
  float heightFade = mix(1.0, 0.6, tall);

  float alpha = (0.12 + rim * 0.32 + layer * 0.22 + sweep * 0.14)
    * edgeFade * topFade * zone * reveal * heightFade;
  vec3 color = mix(uBase, uEdge, clamp(rim * 0.8 + layer * 0.5 + sweep * 0.6, 0.0, 1.0));
  gl_FragColor = vec4(color, alpha * uOpacity);
}
`

/** 站位与镜头走廊：着色器在这两块里把影像淡掉。 */
function zoneUniforms(spec: HoloWorldSpec) {
  const zones = clearZones(spec)
  return {
    uZoneSeg: { value: zones.map((zone) => new THREE.Vector4(zone.ax, zone.az, zone.bx, zone.bz)) },
    uZoneRadius: { value: new THREE.Vector2(zones[0].radius, zones[1].radius) },
    uZoneFalloff: { value: ZONE_FALLOFF },
  }
}

/** 加载一个 GLB 并装成全息层：等比摆进圆圈、材质换成全息着色器、播放自带动画。 */
async function buildGlbLayer(spec: HoloWorldSpec, entry: HoloGlbEntry): Promise<HoloWorldLayer> {
  const loader = new GLTFLoader()
  // meshopt 压缩的 GLB 不解码会报错；这个解码器对普通 GLB 无副作用。
  loader.setMeshoptDecoder(MeshoptDecoder)
  const gltf = await loader.loadAsync(entry.url)
  const model = gltf.scene
  model.updateMatrixWorld(true)
  const box = new THREE.Box3().setFromObject(model, true)
  if (box.isEmpty()) throw new Error('模型里没有可显示的网格')

  // 摆在哪：居中填满圆圈，或摆到走廊一侧的空地上（清单项指定）。
  const spot = glbSpot(spec, clearZones(spec), ZONE_FALLOFF, entry.place ?? 'center')
  if (spot.radius <= 0) throw new Error('这一侧没有能放下模型的空间')
  // 显式 x/z 时，可用半径按离圆心多远自己收：摆到边缘就不能再按中心的大半径撑满。
  const hasPos = typeof entry.x === 'number' || typeof entry.z === 'number'
  const targetX = typeof entry.x === 'number' ? entry.x : spot.x
  const targetZ = typeof entry.z === 'number' ? entry.z : spot.z
  const spotRadius = hasPos
    ? Math.max(1.2, spec.radius * GLB_FIT_RATIO
      - Math.hypot(targetX - spec.center.x, targetZ - spec.center.z))
    : spot.radius
  // 显式 x/z 覆盖默认落点（仍沿用这个落点的可用半径来算贴合大小）。
  const fit = fitGlb(
    {
      min: { x: box.min.x, y: box.min.y, z: box.min.z },
      max: { x: box.max.x, y: box.max.y, z: box.max.z },
    },
    { x: targetX, z: targetZ, radius: spotRadius, floorY: spec.floorY },
    entry.maxHeight ?? DEFAULT_GLB_MAX_HEIGHT,
  )
  const shared = sharedUniforms(spec, GLB_BASE_COLOR, entry.edge ?? GLB_EDGE_COLOR)
  const uniforms = {
    ...shared,
    ...zoneUniforms(spec),
    uRevealTop: { value: fit.height + 0.4 },
    uContour: { value: GLB_CONTOUR },
  }
  const depthMaterial = new THREE.MeshBasicMaterial({
    colorWrite: false,
    transparent: true,
    depthWrite: true,
    polygonOffset: true,
    polygonOffsetFactor: 1,
    polygonOffsetUnits: 1,
    side: THREE.DoubleSide,
  })

  // 先收集再改：遍历途中往网格上挂子节点，会把新节点也遍历进去。
  const meshes: THREE.Mesh[] = []
  model.traverse((item) => {
    if (item instanceof THREE.Mesh) meshes.push(item)
  })
  const materials: THREE.ShaderMaterial[] = []
  for (const mesh of meshes) {
    // STL 转出来的 GLB 只有位置没有法线；没有法线边缘光会算成 NaN。
    if (!mesh.geometry.attributes.normal) mesh.geometry.computeVertexNormals()
    const source = Array.isArray(mesh.material) ? mesh.material[0] : mesh.material
    const material = new THREE.ShaderMaterial({
      uniforms: { ...uniforms, uBase: { value: glbTint((source as { color?: THREE.Color } | null)?.color, shared.uBase.value) } },
      vertexShader: GLB_VERT,
      fragmentShader: GLB_FRAG,
      transparent: true,
      depthWrite: false,
      toneMapped: false,
      side: THREE.DoubleSide,
    })
    materials.push(material)
    mesh.material = material
    mesh.castShadow = false
    mesh.receiveShadow = false
    mesh.frustumCulled = false
    // 影像不参与点击拾取：pickFocus 对 world 做射线，这里直接让它打不中。
    mesh.raycast = () => {}
    mesh.renderOrder = 31
    // 深度预写挂在原网格下面：骨骼与节点动画怎么动，它就怎么跟着动。
    const depth = mesh instanceof THREE.SkinnedMesh
      ? new THREE.SkinnedMesh(mesh.geometry, depthMaterial)
      : new THREE.Mesh(mesh.geometry, depthMaterial)
    if (mesh instanceof THREE.SkinnedMesh && depth instanceof THREE.SkinnedMesh) {
      depth.bindMode = mesh.bindMode
      depth.bind(mesh.skeleton, mesh.bindMatrix)
    }
    depth.castShadow = false
    depth.receiveShadow = false
    depth.frustumCulled = false
    depth.raycast = () => {}
    depth.renderOrder = 30
    mesh.add(depth)
  }

  const clips = pickGlbClips(gltf.animations.map((clip) => clip.name), entry.clips)
  const mixer = clips.length ? new THREE.AnimationMixer(model) : null
  if (mixer) {
    for (const name of clips) {
      const clip = gltf.animations.find((item) => item.name === name)
      if (clip) mixer.clipAction(clip).play()
    }
  }

  const holder = new THREE.Group()
  holder.add(model)
  holder.scale.setScalar(fit.scale * (entry.scale ?? 1))
  holder.position.set(fit.offset.x, fit.offset.y + (entry.lift ?? 0), fit.offset.z)
  if (typeof entry.yaw === 'number') holder.rotation.y = entry.yaw * Math.PI / 180
  const group = new THREE.Group()
  group.add(holder)

  return {
    group,
    uniforms: shared,
    tick(_elapsed: number, delta: number) {
      mixer?.update(delta)
    },
    dispose() {
      group.removeFromParent()
      mixer?.stopAllAction()
      mixer?.uncacheRoot(model)
      for (const material of materials) material.dispose()
      depthMaterial.dispose()
      for (const mesh of meshes) mesh.geometry.dispose()
    },
  }
}

export function mountHoloWorld(deps: HoloWorldDeps, spec: HoloWorldSpec): HoloWorldHandle {
  const root = new THREE.Group()
  root.name = 'holo-world'
  root.visible = false
  deps.world.add(root)

  // 调试用的临时世界：地址由 setGlbUrl 给，不在清单里。
  const CUSTOM_ID = 'glb:custom'
  type LayerId = HoloWorldId | typeof CUSTOM_ID

  const layers = new Map<string, HoloWorldLayer>()
  const loading = new Map<string, Promise<void>>()
  let disposed = false
  let desired: LayerId | null = null
  let shown: HoloWorldLayer | null = null
  let shownId: LayerId | null = null
  let customUrl: string | null = null
  let target = 0
  let fade = 0

  function ensureLayer(id: LayerId, entry: HoloGlbEntry | null) {
    if (layers.has(id) || loading.has(id)) return
    if (!entry) {
      // 只有世界库这一套：kind 决定用哪个引擎，参数和配色都在库里那条记录上。
      const world = customWorldOf(id)
      if (!world) {
        deps.onError?.(id, '世界库里没有这个世界')
        return
      }
      if (world.kind === 'glb') {
        entry = {
          id: world.id, name: world.name, hint: world.hint,
          url: String(world.params?.url || ''),
          place: world.params?.place as GlbPlace | undefined,
          maxHeight: typeof world.params?.maxHeight === 'number' ? world.params.maxHeight as number : undefined,
          clips: Array.isArray(world.params?.clips) ? world.params.clips as string[] : undefined,
          scale: typeof world.params?.scale === 'number' ? world.params.scale as number : undefined,
          x: typeof world.params?.x === 'number' ? world.params.x as number : undefined,
          z: typeof world.params?.z === 'number' ? world.params.z as number : undefined,
          lift: typeof world.params?.lift === 'number' ? world.params.lift as number : undefined,
          yaw: typeof world.params?.yaw === 'number' ? world.params.yaw as number : undefined,
          edge: world.palette?.edge,
        }
      } else {
        const built = { ...spec, params: world.params, palette: world.palette }
        layers.set(id, world.kind === 'desert' ? buildDesert(built, deps.camera) : buildCity(built))
        return
      }
    }
    const pending = buildGlbLayer(spec, entry).then(
      (layer) => {
        loading.delete(id)
        // 期间已经销毁、或者调试地址又换了：这个结果直接扔掉。
        if (disposed || (id === CUSTOM_ID && entry.url !== customUrl)) {
          layer.dispose()
          return
        }
        layers.set(id, layer)
      },
      (error: unknown) => {
        loading.delete(id)
        if (disposed) return
        if (id === CUSTOM_ID && entry.url !== customUrl) return
        deps.onError?.(id, error instanceof Error ? error.message : String(error))
      },
    )
    loading.set(id, pending)
  }

  function setWorld(id: HoloWorldId | null) {
    if (id === desired) return
    desired = id
    if (id !== null) ensureLayer(id, null)
  }

  function invalidate(id?: string) {
    const target = id ?? desired
    if (!target || target === CUSTOM_ID) return
    const layer = layers.get(target)
    if (!layer) return
    // 正在展示的那个：先摘下来，重建之后由 update() 重新挂上，避免闪一帧旧几何。
    if (shown === layer) {
      layer.group.removeFromParent()
      shown = null
      shownId = null
      root.visible = false
      fade = 0
    }
    layer.dispose()
    layers.delete(target)
    if (desired === target) ensureLayer(target, null)
  }

  function getWorld(): HoloWorldId | null {
    return desired === CUSTOM_ID ? null : desired
  }

  function setGlbUrl(url: string | null, options?: HoloGlbDebugOptions) {
    if (!url) {
      if (desired === CUSTOM_ID) desired = null
      return
    }
    const cached = layers.get(CUSTOM_ID)
    if (cached) {
      if (shown === cached) {
        shown.group.removeFromParent()
        shown = null
        shownId = null
        root.visible = false
        fade = 0
      }
      cached.dispose()
      layers.delete(CUSTOM_ID)
    }
    // 上一地址还在加载：它的结果会被上面的地址比对丢掉，这里重新发一次。
    loading.delete(CUSTOM_ID)
    customUrl = url
    desired = CUSTOM_ID
    ensureLayer(CUSTOM_ID, { id: CUSTOM_ID, name: '调试模型', hint: '', url, clips: options?.clips, place: options?.place })
  }

  function update(elapsed: number, delta: number) {
    // 换世界：先把旧的淡出，淡完再换；GLB 还没加载完就先空着。
    if (shown && shownId !== desired && fade < 0.02) {
      shown.group.removeFromParent()
      shown = null
      shownId = null
      root.visible = false
      fade = 0
    }
    if (!shown) {
      if (desired === null) return
      const next = layers.get(desired)
      if (!next) return
      shown = next
      shownId = desired
      root.add(next.group)
      root.visible = true
      fade = 0
    }
    target = shownId === desired ? 1 : 0
    const next = THREE.MathUtils.damp(fade, target, 5, delta)
    fade = Math.abs(next - target) < 0.002 ? target : next
    shown.uniforms.uTime.value = elapsed
    shown.uniforms.uOpacity.value = fade
    shown.uniforms.uReveal.value = fade
    shown.tick?.(elapsed, delta)
  }

  function dispose() {
    disposed = true
    root.removeFromParent()
    for (const layer of layers.values()) layer.dispose()
    layers.clear()
    loading.clear()
    shown = null
    shownId = null
    desired = null
  }

  return { setWorld, getWorld, setGlbUrl, invalidate, update, dispose }
}
