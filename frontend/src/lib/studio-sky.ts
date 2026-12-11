import * as THREE from 'three'
import { Sky } from 'three/addons/objects/Sky.js'

// 修正 three 自带 Sky shader 的一个问题：云的太阳直射项 `sunColor` 直接乘
// vSunE（太阳强度），没有考虑「云层遮蔽太阳」。阴天 cloudCoverage→1 时太阳
// 其实被云挡住，但 shader 仍把云照成过曝的白色，和地板/墙混成一片、没有层次。
// 这里给 sunColor 乘一个随云量衰减的因子：晴(0)≈1、阴(1)≈0.18，让阴云变灰暗。
const _SKY_SUN_COLOR = 'vec3 sunColor = vSunE * Fex * 0.22 * 0.04;'
const _skyShader = Sky.SkyShader as unknown as { fragmentShader: string }
if (!_skyShader.fragmentShader.includes('sunOcclusion')) {
  _skyShader.fragmentShader = _skyShader.fragmentShader.replace(
    _SKY_SUN_COLOR,
    'float sunOcclusion = mix( 1.0, 0.18, cloudCoverage );\n\t\t\t\tvec3 sunColor = vSunE * Fex * 0.22 * 0.04 * sunOcclusion;',
  )
}

/**
 * 演播室开口处的天空：按「当前位置 + 当前时间 + 天气」渲染。
 *
 * 后端 /__sky 已经算好太阳仰角/方位角、天气码、云量；这里只负责把这三样
 * 映射到 three 的 Sky（Preetham 大气散射 + 程序化云）uniform 上，并每帧
 * 推进云的 time，让云有缓慢的翻涌而不是一张贴死的贴图。
 *
 * 坐标约定（与 studio-scene 一致）：-z = 大屏后方（北）、+z = 开口/观众（南）、
 * +x = 东、+y = 天顶。太阳方向由仰角 + 罗盘方位角直接解出单位向量。
 */

export interface SkyWeather {
  code: number
  label: string
  cloudCover: number   // 0..100
  tempC: number | null
}

export interface SkyTime {
  elevation: number    // 度，负值 = 在地平线下（夜晚）
  azimuth: number      // 度，罗盘方位角（0=北 90=东 180=南）
  daylight: boolean
  iso: string
  source: string
}

export interface SkyData {
  ok: boolean
  location: { lat: number; lon: number; name: string; timezone: string }
  time: SkyTime
  weather: SkyWeather
}

export interface SkyHandle {
  setSky: (data: SkyData) => void
  getSky: () => SkyData | null
  /** 每帧推进云的 time + 平滑过渡太阳/天气参数。 */
  update: (elapsed: number, delta: number) => void
  dispose: () => void
}

const SKY_SCALE = 600

// 太阳方向：仰角 elevation（度）+ 罗盘方位角 azimuth（度）→ 场景单位向量。
function sunVector(elevationDeg: number, azimuthDeg: number): THREE.Vector3 {
  const el = THREE.MathUtils.degToRad(elevationDeg)
  const az = THREE.MathUtils.degToRad(azimuthDeg)
  const x = Math.cos(el) * Math.sin(az)   // 北=-z、东=+x、南=+z（罗盘方位角）
  const y = Math.sin(el)                  // 天顶
  const z = -Math.cos(el) * Math.cos(az)  // 南（开口/观众侧）=+z
  return new THREE.Vector3(x, y, z)
}

interface SkyParams {
  turbidity: number
  rayleigh: number
  mieCoefficient: number
  mieDirectionalG: number
  cloudCoverage: number   // 0..1
  cloudDensity: number
  cloudElevation: number
}

// WMO 天气码 + 云量 → 大气/云参数。数值是经验调优。
// 关键约定：rayleigh 是 Rayleigh 散射强度（蓝天/亮度），阴雨天要**压低**（0.5~0.8），
// 否则天空散射过强会过曝成白；灰雾感交给 mieCoefficient（越高越灰）。
// 云量永远驱动 cloudCoverage；cloudDensity 决定云的实心程度。
function weatherParams(code: number, cloudCover: number): SkyParams {
  const cc = THREE.MathUtils.clamp(cloudCover / 100, 0, 1)
  const p: SkyParams = {
    turbidity: 3,
    rayleigh: 1.0,
    mieCoefficient: 0.006,
    mieDirectionalG: 0.8,
    cloudCoverage: cc,
    cloudDensity: 0.3,
    cloudElevation: 0.42,
  }

  if (code === 0) {
    // 晴：通透蓝天，低浑浊
    p.turbidity = 2.2
    p.rayleigh = 0.9
    p.mieCoefficient = 0.004
    p.cloudDensity = 0.15
  } else if (code === 1) {
    // 基本晴
    p.turbidity = 3.2
    p.rayleigh = 1.0
    p.cloudDensity = 0.25
  } else if (code === 2) {
    // 多云：天色仍蓝，但云开始压上来
    p.turbidity = 5
    p.rayleigh = 0.9
    p.mieCoefficient = 0.008
    p.cloudDensity = 0.5
    p.cloudElevation = 0.38
  } else if (code === 3) {
    // 阴：灰白但不再发蓝，压暗
    p.turbidity = 9
    p.rayleigh = 0.65
    p.mieCoefficient = 0.02
    p.cloudDensity = 0.7
    p.cloudElevation = 0.34
  } else if (code === 45 || code === 48) {
    // 雾 / 雾凇：贴近地面的灰
    p.turbidity = 13
    p.rayleigh = 0.5
    p.mieCoefficient = 0.04
    p.cloudDensity = 0.8
    p.cloudElevation = 0.18
  } else if ((code >= 51 && code <= 67) || (code >= 80 && code <= 82)) {
    // 毛毛雨 / 雨 / 阵雨：厚灰云
    p.turbidity = 11
    p.rayleigh = 0.55
    p.mieCoefficient = 0.035
    p.mieDirectionalG = 0.75
    p.cloudDensity = 0.85
    p.cloudElevation = 0.32
  } else if ((code >= 71 && code <= 77) || (code >= 85 && code <= 86)) {
    // 雪 / 阵雪：亮灰但冷
    p.turbidity = 8
    p.rayleigh = 0.7
    p.mieCoefficient = 0.025
    p.cloudDensity = 0.9
    p.cloudElevation = 0.36
  } else if (code >= 95) {
    // 雷暴：最暗最厚的云
    p.turbidity = 15
    p.rayleigh = 0.5
    p.mieCoefficient = 0.05
    p.cloudDensity = 1.0
    p.cloudElevation = 0.28
  }
  return p
}

// 无数据时的默认：清爽的晴日（太阳在南偏一点、略高），别让开口露白。
const DEFAULT_DATA: SkyData = {
  ok: false,
  location: { lat: 22.54, lon: 114.06, name: '深圳', timezone: '' },
  time: { elevation: 38, azimuth: 180, daylight: true, iso: '', source: 'default' },
  weather: { code: 0, label: '晴', cloudCover: 0, tempC: null },
}

export function mountStudioSky(scene: THREE.Scene): SkyHandle {
  const sky = new Sky()
  sky.scale.setScalar(SKY_SCALE)
  sky.frustumCulled = false
  sky.renderOrder = -1
  scene.add(sky)

  const u = sky.material.uniforms as Record<string, THREE.IUniform>
  let data: SkyData | null = null
  let sun = sunVector(38, 180)
  // 平滑过渡用的目标参数 + 当前参数（太阳/大气切换别瞬跳）。
  let target = weatherParams(0, 0)
  let current = { ...target }
  let cloudTime = 0

  function applySun() {
    ;(u.sunPosition.value as THREE.Vector3).copy(sun)
  }

  function setSky(next: SkyData) {
    data = next
    sun = sunVector(next.time.elevation, next.time.azimuth)
    target = weatherParams(next.weather.code, next.weather.cloudCover)
    applySun()
  }

  function getSky() {
    return data ? { ...data } : null
  }

  // 白天展示太阳盘；夜晚（仰角 < 0）隐掉，避免地平线下冒出一个发光球。
  function update(_elapsed: number, delta: number) {
    cloudTime += delta * 0.02
    ;(u.time.value as number) = cloudTime
    ;(u.showSunDisc.value as number) = (data?.time.daylight ?? true) ? 1 : 0
    // 天气/大气参数阻尼过渡：10 分钟一次的刷新，1 秒内平滑到位即可。
    const k = Math.min(1, delta * 1.5)
    current.turbidity += (target.turbidity - current.turbidity) * k
    current.rayleigh += (target.rayleigh - current.rayleigh) * k
    current.mieCoefficient += (target.mieCoefficient - current.mieCoefficient) * k
    current.mieDirectionalG += (target.mieDirectionalG - current.mieDirectionalG) * k
    current.cloudCoverage += (target.cloudCoverage - current.cloudCoverage) * k
    current.cloudDensity += (target.cloudDensity - current.cloudDensity) * k
    current.cloudElevation += (target.cloudElevation - current.cloudElevation) * k
    ;(u.turbidity.value as number) = current.turbidity
    ;(u.rayleigh.value as number) = current.rayleigh
    ;(u.mieCoefficient.value as number) = current.mieCoefficient
    ;(u.mieDirectionalG.value as number) = current.mieDirectionalG
    ;(u.cloudCoverage.value as number) = current.cloudCoverage
    ;(u.cloudDensity.value as number) = current.cloudDensity
    ;(u.cloudElevation.value as number) = current.cloudElevation
  }

  function dispose() {
    scene.remove(sky)
    sky.geometry.dispose()
    sky.material.dispose()
  }

  // 首帧就用默认晴天，别等接口回来才不露白。
  setSky(DEFAULT_DATA)

  return { setSky, getSky, update, dispose }
}
