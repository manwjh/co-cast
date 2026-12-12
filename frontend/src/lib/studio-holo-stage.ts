import * as THREE from 'three'
import { FontLoader } from 'three/addons/loaders/FontLoader.js'
import { TextGeometry } from 'three/addons/geometries/TextGeometry.js'
import helvetikerBold from '@/assets/fonts/helvetiker_bold.typeface.json'

/**
 * 全息展示台的默认内容：悬空的 3D「Ai」立体字。
 *
 * 这里只有字本身；不参与碰撞，也不参与点击拾取，人物走位可以直接穿过。
 */

export interface HoloStageSpec {
  x: number
  z: number
  floorY: number
  /** 字心离地高度（米）。 */
  centerHeight: number
  /** 字高（米）。 */
  textHeight: number
}

export interface HoloStageDeps {
  world: THREE.Group
}

export interface HoloStageHandle {
  update: (elapsed: number, _delta: number) => void
  setVisible: (visible: boolean) => void
  dispose: () => void
}

const TEXT = 'Ai'

export function mountHoloStage(deps: HoloStageDeps, spec: HoloStageSpec): HoloStageHandle {
  const { world } = deps

  const group = new THREE.Group()
  group.position.set(spec.x, spec.floorY, spec.z)
  world.add(group)

  const geometries: THREE.BufferGeometry[] = []
  const materials: THREE.Material[] = []
  const keepGeometry = <T extends THREE.BufferGeometry>(g: T): T => (geometries.push(g), g)
  const keepMaterial = <T extends THREE.Material>(m: T): T => (materials.push(m), m)

  const textGroup = new THREE.Group()
  textGroup.position.y = spec.centerHeight
  group.add(textGroup)

  let fillMaterial: THREE.ShaderMaterial | null = null

  try {
    const font = new FontLoader().parse(helvetikerBold as unknown as Parameters<FontLoader['parse']>[0])
    const geometry = keepGeometry(new TextGeometry(TEXT, {
      font,
      size: 1,
      depth: 0.26,
      curveSegments: 12,
      bevelEnabled: true,
      bevelThickness: 0.02,
      bevelSize: 0.012,
      bevelSegments: 2,
    }))
    geometry.computeBoundingBox()
    const sourceHeight = geometry.boundingBox ? geometry.boundingBox.max.y - geometry.boundingBox.min.y : 0
    const scale = spec.textHeight / Math.max(sourceHeight, 1e-4)
    geometry.scale(scale, scale, scale)
    geometry.center()

    fillMaterial = keepMaterial(new THREE.ShaderMaterial({
      uniforms: { uTime: { value: 0 } },
      vertexShader: `
        varying vec3 vLocal;
        varying vec3 vNormal;
        varying vec3 vView;
        void main() {
          vLocal = position;
          vNormal = normalize(normalMatrix * normal);
          vec4 mv = modelViewMatrix * vec4(position, 1.0);
          vView = normalize(-mv.xyz);
          gl_Position = projectionMatrix * mv;
        }`,
      fragmentShader: `
        uniform float uTime;
        varying vec3 vLocal;
        varying vec3 vNormal;
        varying vec3 vView;
        void main() {
          float h = clamp(vLocal.y * 1.3 + 0.5, 0.0, 1.0);
          vec3 body = mix(vec3(0.03, 0.5, 0.6), vec3(0.28, 0.9, 1.0), h);
          float rim = pow(1.0 - abs(dot(normalize(vNormal), normalize(vView))), 1.4);
          vec3 color = mix(body, vec3(0.78, 1.0, 1.0), rim * 0.75);
          float bands = 0.86 + 0.14 * sin(vLocal.y * 70.0 - uTime * 2.4);
          gl_FragColor = vec4(color, (0.58 + 0.35 * rim) * bands);
        }`,
      transparent: true,
      depthWrite: false,
      side: THREE.DoubleSide,
      toneMapped: false,
    }))
    const fill = new THREE.Mesh(geometry, fillMaterial)
    fill.renderOrder = 10
    textGroup.add(fill)

    const edges = new THREE.LineSegments(
      keepGeometry(new THREE.EdgesGeometry(geometry, 18)),
      keepMaterial(new THREE.LineBasicMaterial({
        color: '#bffcff',
        transparent: true,
        opacity: 0.85,
        depthWrite: false,
        toneMapped: false,
      })),
    )
    edges.renderOrder = 11
    textGroup.add(edges)
  } catch (cause) {
    console.warn('[holo] 立体字构建失败', cause)
  }

  let visible = true

  function update(elapsed: number, _delta: number) {
    if (!visible) return
    textGroup.rotation.y = 0.28 + Math.sin(elapsed * 0.42) * 0.16
    textGroup.position.y = spec.centerHeight + Math.sin(elapsed * 0.85) * 0.012
    if (fillMaterial) fillMaterial.uniforms.uTime.value = elapsed
  }

  function setVisible(next: boolean) {
    visible = next
    group.visible = next
  }

  function dispose() {
    world.remove(group)
    geometries.forEach((geometry) => geometry.dispose())
    materials.forEach((material) => material.dispose())
  }

  group.traverse((item) => {
    item.raycast = () => {}
  })

  update(0, 0)
  return { update, setVisible, dispose }
}
