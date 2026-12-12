import * as THREE from 'three'
import { FontLoader } from 'three/addons/loaders/FontLoader.js'
import { TextGeometry } from 'three/addons/geometries/TextGeometry.js'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import helvetikerBold from '@/assets/fonts/helvetiker_bold.typeface.json'

/**
 * 全息展示台的默认内容：悬空的 3D「Ai」立体字。
 *
 * 这里只有字本身；不参与碰撞，也不参与点击拾取，人物走位可以直接穿过。
 */

export interface HoloKinematicsGeom {
  mesh: string
  pos?: number[]
  quat?: number[]
  color?: number[]
}

export interface HoloKinematicsBody {
  name: string
  parent?: string | null
  pos?: number[]
  quat?: number[]
  geoms?: HoloKinematicsGeom[]
}

export interface HoloKinematics {
  bodies: HoloKinematicsBody[]
}

export interface HoloStageSpec {
  x: number
  z: number
  floorY: number
  /** 承载圆盘离地高度（米）。 */
  deckHeight: number
  /** 承载圆盘半径（米）。 */
  deckRadius: number
  /** 默认字高（米）。 */
  textHeight: number
  /** 有 3D 文件时优先显示模型；没有就保留默认的「Ai」。 */
  modelUrl?: string
  /** 模型归一化后的目标高度（米）。 */
  modelHeight?: number
  /** 模型水平占地直径上限（米）。 */
  modelFootprint?: number
  /** 零件装配用的运动学树；给了就按它把 STL 零件拼起来。 */
  kinematics?: HoloKinematics
}

/**
 * 一个展台实例的"位置 + 焦点"配置。场景里可以放多个：
 * 每一项独立挂载、独立登记焦点，互不影响。
 */
export interface HoloStagePlacement {
  /** 稳定 id（场景内唯一），焦点与外部编排只认它。 */
  id: string
  /** 给人看的名字。 */
  label: string
  stage: HoloStageSpec
  /** 走位站位（世界 x/z）；不填时按物件默认内退。 */
  approach?: { x: number; z: number }
  /** 焦点高度：相对盘面的偏移（米），默认 0.62。 */
  focusHeight?: number
}

export interface HoloStageDeps {
  world: THREE.Group
  makeTexture: (width: number, height: number, paint: (ctx: CanvasRenderingContext2D) => void) => THREE.Texture
}

export interface HoloStageHandle {
  /** 场景根：用于登记点击焦点。 */
  root: THREE.Object3D
  update: (elapsed: number, _delta: number) => void
  setVisible: (visible: boolean) => void
  dispose: () => void
}

const TEXT = 'Ai'

export function mountHoloStage(deps: HoloStageDeps, spec: HoloStageSpec): HoloStageHandle {
  const { world, makeTexture } = deps

  const group = new THREE.Group()
  group.position.set(spec.x, spec.floorY, spec.z)
  world.add(group)

  const geometries: THREE.BufferGeometry[] = []
  const materials: THREE.Material[] = []
  const textures: THREE.Texture[] = []
  const keepGeometry = <T extends THREE.BufferGeometry>(g: T): T => (geometries.push(g), g)
  const keepMaterial = <T extends THREE.Material>(m: T): T => (materials.push(m), m)

  // ---------------------------------------------------------------------
  // 承载平面：离地 1 m、直径 0.8 m 的光栅圆盘；向下是一层渐隐光雾。
  // ---------------------------------------------------------------------
  const discTexture = makeTexture(512, 512, (ctx) => {
    const c = 256
    ctx.clearRect(0, 0, 512, 512)
    const g = ctx.createRadialGradient(c, c, 8, c, c, 250)
    g.addColorStop(0, 'rgba(140,250,255,0.10)')
    g.addColorStop(0.5, 'rgba(80,225,250,0.05)')
    g.addColorStop(0.88, 'rgba(50,205,240,0.16)')
    g.addColorStop(1, 'rgba(50,205,240,0)')
    ctx.fillStyle = g
    ctx.fillRect(0, 0, 512, 512)

    // 径向光栅
    ctx.lineWidth = 2.4
    for (let i = 0; i < 36; i += 1) {
      const angle = (i / 36) * Math.PI * 2
      ctx.beginPath()
      ctx.moveTo(c + Math.cos(angle) * 78, c + Math.sin(angle) * 78)
      ctx.lineTo(c + Math.cos(angle) * 246, c + Math.sin(angle) * 246)
      ctx.strokeStyle = `rgba(20,170,205,${i % 6 === 0 ? 0.75 : 0.34})`
      ctx.stroke()
    }
    // 同心环
    for (const [r, a] of [[246, 0.9], [206, 0.45], [158, 0.28], [112, 0.2], [74, 0.3]] as const) {
      ctx.beginPath()
      ctx.arc(c, c, r, 0, Math.PI * 2)
      ctx.lineWidth = r === 246 ? 4 : 2
      ctx.strokeStyle = `rgba(15,165,200,${a})`
      ctx.stroke()
    }
    // 扫描线
    ctx.save()
    ctx.beginPath()
    ctx.arc(c, c, 250, 0, Math.PI * 2)
    ctx.clip()
    for (let y = 0; y < 512; y += 6) {
      ctx.fillStyle = y % 12 === 0 ? 'rgba(20,170,205,0.18)' : 'rgba(20,170,205,0.08)'
      ctx.fillRect(0, y, 512, 1)
    }
    ctx.restore()
  })
  textures.push(discTexture)
  discTexture.center.set(0.5, 0.5)

  const disc = new THREE.Mesh(
    keepGeometry(new THREE.CircleGeometry(spec.deckRadius, 96)),
    keepMaterial(new THREE.MeshBasicMaterial({
      map: discTexture,
      transparent: true,
      depthWrite: false,
      side: THREE.DoubleSide,
      toneMapped: false,
    })),
  )
  disc.rotation.x = -Math.PI / 2
  disc.position.y = spec.deckHeight
  disc.renderOrder = 5
  group.add(disc)

  const rim = new THREE.Mesh(
    keepGeometry(new THREE.TorusGeometry(spec.deckRadius, 0.005, 6, 128)),
    keepMaterial(new THREE.MeshBasicMaterial({
      color: '#00cfe8',
      transparent: true,
      opacity: 0.9,
      depthWrite: false,
      toneMapped: false,
    })),
  )
  rim.rotation.x = -Math.PI / 2
  rim.position.y = spec.deckHeight
  rim.renderOrder = 6
  group.add(rim)

  const rimGlow = new THREE.Mesh(
    keepGeometry(new THREE.TorusGeometry(spec.deckRadius, 0.022, 6, 128)),
    keepMaterial(new THREE.MeshBasicMaterial({
      color: '#5fe6f5',
      transparent: true,
      opacity: 0.14,
      depthWrite: false,
      toneMapped: false,
    })),
  )
  rimGlow.rotation.x = -Math.PI / 2
  rimGlow.position.y = spec.deckHeight
  rimGlow.renderOrder = 4
  group.add(rimGlow)

  // 盘面下的透明光雾：上浓下淡，边缘不可见。
  const mistMaterial = keepMaterial(new THREE.ShaderMaterial({
    uniforms: {
      uColor: { value: new THREE.Color('#0aa8c8') },
      uTip: { value: new THREE.Color('#bffcff') },
      uOpacity: { value: 0.22 },
      uTime: { value: 0 },
    },
    vertexShader: `
      varying vec2 vUv;
      varying vec3 vNormal;
      varying vec3 vView;
      void main() {
        vUv = uv;
        vNormal = normalize(normalMatrix * normal);
        vec4 mv = modelViewMatrix * vec4(position, 1.0);
        vView = normalize(-mv.xyz);
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: `
      uniform vec3 uColor;
      uniform vec3 uTip;
      uniform float uOpacity;
      uniform float uTime;
      varying vec2 vUv;
      varying vec3 vNormal;
      varying vec3 vView;
      void main() {
        float facing = abs(dot(normalize(vNormal), normalize(vView)));
        float body = pow(facing, 1.7);
        float fade = smoothstep(0.0, 0.24, vUv.y);
        float bands = 0.84 + 0.16 * sin(vUv.y * 42.0 - uTime * 1.4);
        vec3 color = mix(uColor, uTip, body * 0.5);
        gl_FragColor = vec4(color, uOpacity * body * fade * bands);
      }`,
    transparent: true,
    depthWrite: false,
    side: THREE.DoubleSide,
    toneMapped: false,
  }))
  const mist = new THREE.Mesh(
    keepGeometry(new THREE.CylinderGeometry(spec.deckRadius * 0.96, spec.deckRadius * 0.82, spec.deckHeight, 64, 1, true)),
    mistMaterial,
  )
  mist.position.y = spec.deckHeight / 2
  mist.renderOrder = 3
  group.add(mist)

  const poolTexture = makeTexture(256, 256, (ctx) => {
    const g = ctx.createRadialGradient(128, 128, 4, 128, 128, 124)
    g.addColorStop(0, 'rgba(40,210,240,0.45)')
    g.addColorStop(0.5, 'rgba(20,180,215,0.12)')
    g.addColorStop(1, 'rgba(20,180,215,0)')
    ctx.fillStyle = g
    ctx.fillRect(0, 0, 256, 256)
  })
  textures.push(poolTexture)
  const pool = new THREE.Mesh(
    keepGeometry(new THREE.PlaneGeometry(spec.deckRadius * 3.4, spec.deckRadius * 3.4)),
    keepMaterial(new THREE.MeshBasicMaterial({
      map: poolTexture,
      transparent: true,
      opacity: 0.28,
      depthWrite: false,
      toneMapped: false,
    })),
  )
  pool.rotation.x = -Math.PI / 2
  pool.position.y = 0.012
  pool.renderOrder = 2
  group.add(pool)

  const underLight = new THREE.PointLight('#5fe6f5', 0.9, 1.4, 2)
  underLight.position.set(0, spec.deckHeight + 0.12, 0)
  group.add(underLight)

  const textGroup = new THREE.Group()
  textGroup.position.y = spec.deckHeight + spec.textHeight / 2 + 0.02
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

  // ---------------------------------------------------------------------
  // 有 3D 文件时优先显示模型；加载失败或没给文件，就保留默认的「Ai」。
  // ---------------------------------------------------------------------
  const modelGroup = new THREE.Group()
  modelGroup.position.y = spec.deckHeight + 0.01
  group.add(modelGroup)
  let modelRoot: THREE.Object3D | null = null

  if (spec.modelUrl) {
    const loadModel = async () => {
      const gltf = await new GLTFLoader().loadAsync(spec.modelUrl as string)
      const root = new THREE.Group()

      if (spec.kinematics) {
        const norm = (name: string) => name.replace(/[^a-zA-Z0-9_]/g, '')
        const geometryMap = new Map<string, THREE.BufferGeometry>()
        gltf.scene.traverse((item) => {
          if (!(item instanceof THREE.Mesh)) return
          const geometry = item.geometry
          if (!geometry.attributes.normal) geometry.computeVertexNormals()
          geometryMap.set(norm(item.name), geometry)
        })

        const toQuat = (value?: number[]) => {
          if (!value || value.length < 4) return new THREE.Quaternion()
          // MuJoCo 的 quat 是 [w, x, y, z]。
          return new THREE.Quaternion(value[1], value[2], value[3], value[0])
        }
        const bodies = new Map<string, THREE.Object3D>()
        for (const body of spec.kinematics.bodies) {
          const object = new THREE.Object3D()
          object.name = body.name
          object.position.fromArray(body.pos ?? [0, 0, 0])
          object.quaternion.copy(toQuat(body.quat))
          bodies.set(body.name, object)
        }
        for (const body of spec.kinematics.bodies) {
          if (body.parent) bodies.get(body.parent)?.add(bodies.get(body.name) as THREE.Object3D)
        }

        const materialCache = new Map<string, THREE.MeshStandardMaterial>()
        const materialFor = (color?: number[]) => {
          const rgba = color ?? [0.8, 0.8, 0.8, 1]
          const key = rgba.map((v) => v.toFixed(3)).join(',')
          const cached = materialCache.get(key)
          if (cached) return cached
          const material = new THREE.MeshStandardMaterial({
            color: new THREE.Color().setRGB(rgba[0], rgba[1], rgba[2]),
            roughness: 0.52,
            metalness: 0.1,
          })
          keepMaterial(material)
          materialCache.set(key, material)
          return material
        }

        for (const body of spec.kinematics.bodies) {
          const parent = bodies.get(body.name)
          if (!parent) continue
          for (const geom of body.geoms ?? []) {
            const geometry = geometryMap.get(norm(geom.mesh))
            if (!geometry) continue
            const mesh = new THREE.Mesh(geometry, materialFor(geom.color))
            mesh.position.fromArray(geom.pos ?? [0, 0, 0])
            mesh.quaternion.copy(toQuat(geom.quat))
            mesh.castShadow = false
            mesh.receiveShadow = false
            parent.add(mesh)
          }
        }

        const trunk = bodies.get('trunk_base')
        // 先在 Z-up 空间里把正面对准观众，再整体转到 Y-up；
        // 顺序反了会变成侧躺。
        const content = new THREE.Group()
        content.rotation.z = -Math.PI / 2
        content.add(trunk ?? gltf.scene)
        root.add(content)
        root.rotation.x = -Math.PI / 2
      } else {
        root.add(gltf.scene)
      }

      root.updateMatrixWorld(true)
      const box = new THREE.Box3().setFromObject(root)
      const size = box.getSize(new THREE.Vector3())
      const scale = Math.min(
        (spec.modelHeight ?? 1.15) / Math.max(size.y, 1e-4),
        (spec.modelFootprint ?? 0.7) / Math.max(size.x, size.z, 1e-4),
      )
      root.scale.multiplyScalar(scale)
      root.updateMatrixWorld(true)
      const fitted = new THREE.Box3().setFromObject(root)
      const center = fitted.getCenter(new THREE.Vector3())
      root.position.x -= center.x
      root.position.z -= center.z
      root.position.y -= fitted.min.y
      modelGroup.add(root)
      modelRoot = root
      textGroup.visible = false
    }
    loadModel().catch((error) => {
      console.warn('[holo] 模型加载失败，保留默认字', error)
    })
  }

  let visible = true

  function update(elapsed: number, _delta: number) {
    if (!visible) return
    if (modelRoot) {
      // 面向观众做小幅摆动，不整圈自转，保证一直看得见正面。
      modelGroup.rotation.y = Math.sin(elapsed * 0.32) * 0.3
      modelGroup.position.y = spec.deckHeight + 0.01 + Math.sin(elapsed * 0.8) * 0.01
    } else {
      textGroup.rotation.y = 0.28 + Math.sin(elapsed * 0.42) * 0.16
      textGroup.position.y = spec.deckHeight + spec.textHeight / 2 + 0.02 + Math.sin(elapsed * 0.85) * 0.012
    }
    if (fillMaterial) fillMaterial.uniforms.uTime.value = elapsed
    discTexture.rotation = elapsed * 0.06
    mistMaterial.uniforms.uTime.value = elapsed
  }

  function setVisible(next: boolean) {
    visible = next
    group.visible = next
  }

  function dispose() {
    world.remove(group)
    if (modelRoot) {
      modelRoot.traverse((item) => {
        if (item instanceof THREE.Mesh) item.geometry.dispose()
      })
    }
    geometries.forEach((geometry) => geometry.dispose())
    materials.forEach((material) => material.dispose())
    textures.forEach((texture) => texture.dispose())
  }

  update(0, 0)
  return { root: group, update, setVisible, dispose }
}
