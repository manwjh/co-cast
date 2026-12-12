import * as THREE from 'three'
import { FontLoader } from 'three/addons/loaders/FontLoader.js'
import { TextGeometry } from 'three/addons/geometries/TextGeometry.js'
import helvetikerBold from '@/assets/fonts/helvetiker_bold.typeface.json'

/**
 * 全息激光展示台：虚拟演播室里一块悬空的全息立体字。
 *
 * 没有底座、没有台面、没有支撑——整个展台就是空气里的一行「Ai」立体字，
 * 靠发光线框、半透明字面和周围粒子显形。人物走位可以直接穿过，不参与碰撞。
 *
 * 组件依赖场景注入 world / makeTexture，自己不建渲染器；
 * 与 studio-glass-screen 一样用 handle 方式挂载、每帧 update、卸载 dispose。
 */

export interface HoloStageSpec {
  /** 悬浮字在世界里的落点（地面中心）。 */
  x: number
  z: number
  /** 演播室地面 y。 */
  floorY: number
  /** 字心离地高度（米）。 */
  centerHeight: number
  /** 字高（米）；按包围盒缩放到这个高度。 */
  textHeight: number
}

export interface HoloStageDeps {
  world: THREE.Group
  makeTexture: (width: number, height: number, paint: (ctx: CanvasRenderingContext2D) => void) => THREE.Texture
}

export interface HoloStageHandle {
  /** 每帧推进：字缓慢摆动、粒子漂浮、字面呼吸。 */
  update: (elapsed: number, delta: number) => void
  setVisible: (visible: boolean) => void
  dispose: () => void
}

const TEXT = 'Ai'
const EDGE_COLOR = '#007f9e'
const FILL_COLOR = '#0aa8c8'

export function mountHoloStage(deps: HoloStageDeps, spec: HoloStageSpec): HoloStageHandle {
  const { world, makeTexture } = deps

  const group = new THREE.Group()
  group.position.set(spec.x, spec.floorY, spec.z)
  world.add(group)

  const disposableGeometries: THREE.BufferGeometry[] = []
  const disposableMaterials: THREE.Material[] = []
  const disposableTextures: THREE.Texture[] = []

  function keepGeometry<T extends THREE.BufferGeometry>(geometry: T): T {
    disposableGeometries.push(geometry)
    return geometry
  }
  function keepMaterial<T extends THREE.Material>(material: T): T {
    disposableMaterials.push(material)
    return material
  }

  const textGroup = new THREE.Group()
  textGroup.position.y = spec.centerHeight
  group.add(textGroup)

  let textWidth = spec.textHeight * 1.4
  let fillMaterial: THREE.MeshBasicMaterial | null = null
  let edgeMaterial: THREE.LineBasicMaterial | null = null

  try {
    const font = new FontLoader().parse(helvetikerBold as unknown as Parameters<FontLoader['parse']>[0])
    const geometry = keepGeometry(new TextGeometry(TEXT, {
      font,
      size: 1,
      depth: 0.24,
      curveSegments: 12,
      bevelEnabled: true,
      bevelThickness: 0.018,
      bevelSize: 0.012,
      bevelSegments: 2,
    }))
    geometry.computeBoundingBox()
    const box = geometry.boundingBox
    const sourceHeight = box ? box.max.y - box.min.y : 0
    const scale = sourceHeight > 1e-4 ? spec.textHeight / sourceHeight : spec.textHeight
    geometry.scale(scale, scale, scale)
    geometry.center()
    geometry.computeBoundingBox()
    textWidth = geometry.boundingBox ? geometry.boundingBox.max.x - geometry.boundingBox.min.x : textWidth

    // 字面：半透明，让观众看见"体积"，但又不遮住后面的东西。
    fillMaterial = keepMaterial(new THREE.MeshBasicMaterial({
      color: FILL_COLOR,
      transparent: true,
      opacity: 0.18,
      side: THREE.DoubleSide,
      depthWrite: false,
      toneMapped: false,
    }))
    const fill = new THREE.Mesh(geometry, fillMaterial)
    fill.renderOrder = 12
    textGroup.add(fill)

    // 轮廓：所有折边都在这里，是"激光线框"的主要来源。
    const edgeGeometry = keepGeometry(new THREE.EdgesGeometry(geometry, 18))
    edgeMaterial = keepMaterial(new THREE.LineBasicMaterial({
      color: EDGE_COLOR,
      transparent: true,
      opacity: 1,
      depthWrite: false,
      toneMapped: false,
    }))
    const edges = new THREE.LineSegments(edgeGeometry, edgeMaterial)
    edges.renderOrder = 13
    textGroup.add(edges)
  } catch (cause) {
    console.warn('[holo] 立体字构建失败', cause)
  }

  // 字后面的柔光：让"悬空"有个落点，但不是任何实体。
  const haloTexture = makeTexture(256, 256, (ctx) => {
    const g = ctx.createRadialGradient(128, 128, 4, 128, 128, 124)
    g.addColorStop(0, 'rgba(40,210,240,0.55)')
    g.addColorStop(0.45, 'rgba(20,180,215,0.18)')
    g.addColorStop(1, 'rgba(20,180,215,0)')
    ctx.fillStyle = g
    ctx.fillRect(0, 0, 256, 256)
  })
  disposableTextures.push(haloTexture)
  const haloMaterial = keepMaterial(new THREE.SpriteMaterial({
    map: haloTexture,
    color: '#22c8e0',
    transparent: true,
    opacity: 0.16,
    depthWrite: false,
    toneMapped: false,
  }))
  const halo = new THREE.Sprite(haloMaterial)
  halo.scale.setScalar(Math.max(textWidth * 2.2, spec.textHeight * 2.6))
  halo.position.z = -0.35
  halo.renderOrder = 1
  textGroup.add(halo)

  // 周围漂浮的粒子：保持在字周围的空气里，不落地。
  const particleCount = 56
  const positions = new Float32Array(particleCount * 3)
  const speeds = new Float32Array(particleCount)
  const halfW = Math.max(textWidth * 0.62, 0.4)
  const halfH = spec.textHeight * 0.62
  for (let i = 0; i < particleCount; i += 1) {
    positions[i * 3] = (Math.random() * 2 - 1) * halfW
    positions[i * 3 + 1] = (Math.random() * 2 - 1) * halfH
    positions[i * 3 + 2] = (Math.random() * 2 - 1) * 0.35
    speeds[i] = 0.03 + Math.random() * 0.08
  }
  const particleGeometry = keepGeometry(new THREE.BufferGeometry())
  particleGeometry.setAttribute('position', new THREE.BufferAttribute(positions, 3))
  const particleMaterial = keepMaterial(new THREE.PointsMaterial({
    color: '#4fd8ee',
    size: 0.018,
    transparent: true,
    opacity: 0.75,
    depthWrite: false,
    sizeAttenuation: true,
    toneMapped: false,
  }))
  const particles = new THREE.Points(particleGeometry, particleMaterial)
  particles.renderOrder = 14
  textGroup.add(particles)

  let visible = true

  function update(elapsed: number, delta: number) {
    if (!visible) return

    // 只小幅摆动，不做整圈自转：字要一直能读。
    textGroup.position.y = spec.centerHeight + Math.sin(elapsed * 0.85) * 0.018
    textGroup.rotation.y = 0.38 + Math.sin(elapsed * 0.42) * 0.16
    textGroup.rotation.x = Math.sin(elapsed * 0.3) * 0.035
    haloMaterial.opacity = 0.14 + Math.sin(elapsed * 1.6) * 0.025
    if (fillMaterial) fillMaterial.opacity = 0.16 + Math.sin(elapsed * 2.2) * 0.025

    const attr = particleGeometry.getAttribute('position') as THREE.BufferAttribute
    for (let i = 0; i < particleCount; i += 1) {
      let y = attr.getY(i) + delta * speeds[i]
      if (y > halfH) y = -halfH
      attr.setY(i, y)
    }
    attr.needsUpdate = true
  }

  function setVisible(next: boolean) {
    visible = next
    group.visible = next
  }

  function dispose() {
    world.remove(group)
    disposableGeometries.forEach((geometry) => geometry.dispose())
    disposableMaterials.forEach((material) => material.dispose())
    disposableTextures.forEach((texture) => texture.dispose())
  }

  // 这块展台不参与点击拾取：它是光，别挡住后面墙上的东西。
  group.traverse((item) => {
    item.raycast = () => {}
  })

  update(0, 0)
  return { update, setVisible, dispose }
}
