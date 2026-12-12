import * as THREE from 'three'

/**
 * 全息激光展示台：虚拟演播室里的一座"光做的展示台"。
 *
 * 没有底座、没有立柱、没有实体：台面是一块纯光学平面，模型悬在台面上方，
 * 台面向下只有一段渐隐的光柱。人物走位可以直接穿过，不参与碰撞。
 *
 * 组件依赖场景注入 world / makeTexture，自己不建渲染器；
 * 与 studio-glass-screen 一样用 handle 方式挂载、每帧 update、卸载 dispose。
 */

export interface HoloStageSpec {
  /** 展台在世界里的落点（地面中心）。 */
  x: number
  z: number
  /** 演播室地面 y。 */
  floorY: number
  /** 台面离地高度（米）。 */
  deckHeight: number
  /** 台面半径（米）。 */
  deckRadius: number
  /** 模型包围盒高度（米）；模型会按这个高度悬浮在台面上方。 */
  modelHeight: number
}

export interface HoloStageDeps {
  world: THREE.Group
  makeTexture: (width: number, height: number, paint: (ctx: CanvasRenderingContext2D) => void) => THREE.Texture
}

export interface HoloStageHandle {
  /** 每帧推进：模型自转、扫描环上升、粒子漂浮、台面呼吸。 */
  update: (elapsed: number, delta: number) => void
  setVisible: (visible: boolean) => void
  dispose: () => void
}

const CYAN = '#8ff8ff'
const CYAN_DIM = '#3fd4ea'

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
  function keepTexture<T extends THREE.Texture>(texture: T): T {
    disposableTextures.push(texture)
    return texture
  }

  // ---------------------------------------------------------------------
  // 台面：一块只有光的面，没有厚度。纹理画同心圆 + 扫描线，缓慢旋转。
  // ---------------------------------------------------------------------
  const deckTexture = keepTexture(makeTexture(512, 512, (ctx) => {
    const c = 256
    ctx.clearRect(0, 0, 512, 512)
    const g = ctx.createRadialGradient(c, c, 8, c, c, 250)
    g.addColorStop(0, 'rgba(150,250,255,0.55)')
    g.addColorStop(0.35, 'rgba(90,230,255,0.22)')
    g.addColorStop(0.72, 'rgba(60,210,240,0.10)')
    g.addColorStop(1, 'rgba(60,210,240,0)')
    ctx.fillStyle = g
    ctx.fillRect(0, 0, 512, 512)
    ctx.save()
    ctx.beginPath()
    ctx.arc(c, c, 250, 0, Math.PI * 2)
    ctx.clip()
    for (let y = 0; y < 512; y += 6) {
      ctx.fillStyle = y % 12 === 0 ? 'rgba(190,252,255,0.16)' : 'rgba(120,240,255,0.07)'
      ctx.fillRect(0, y, 512, 1)
    }
    ctx.restore()
    ctx.lineWidth = 2
    for (const [r, a] of [[244, 0.85], [214, 0.35], [150, 0.22], [96, 0.30]] as const) {
      ctx.beginPath()
      ctx.arc(c, c, r, 0, Math.PI * 2)
      ctx.strokeStyle = `rgba(160,250,255,${a})`
      ctx.stroke()
    }
    // 外圈刻度：像投影孔径，不是硬件。
    ctx.lineWidth = 2
    for (let i = 0; i < 48; i += 1) {
      const angle = (i / 48) * Math.PI * 2
      const inner = 246
      const outer = i % 4 === 0 ? 258 : 252
      ctx.beginPath()
      ctx.moveTo(c + Math.cos(angle) * inner, c + Math.sin(angle) * inner)
      ctx.lineTo(c + Math.cos(angle) * outer, c + Math.sin(angle) * outer)
      ctx.strokeStyle = `rgba(160,250,255,${i % 4 === 0 ? 0.55 : 0.22})`
      ctx.stroke()
    }
  }))
  deckTexture.center.set(0.5, 0.5)

  const deckMaterial = keepMaterial(new THREE.MeshBasicMaterial({
    map: deckTexture,
    transparent: true,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
    side: THREE.DoubleSide,
    toneMapped: false,
  }))
  const deck = new THREE.Mesh(keepGeometry(new THREE.CircleGeometry(spec.deckRadius, 96)), deckMaterial)
  deck.rotation.x = -Math.PI / 2
  deck.position.y = spec.deckHeight
  deck.renderOrder = 12
  group.add(deck)

  // 台面外沿：一圈更亮的实线，让"面"有边界。
  const rim = new THREE.Mesh(
    keepGeometry(new THREE.TorusGeometry(spec.deckRadius, 0.008, 8, 128)),
    keepMaterial(new THREE.MeshBasicMaterial({
      color: CYAN,
      transparent: true,
      opacity: 0.9,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      toneMapped: false,
    })),
  )
  rim.rotation.x = -Math.PI / 2
  rim.position.y = spec.deckHeight
  group.add(rim)

  const spotTexture = keepTexture(makeTexture(256, 256, (ctx) => {
    const g = ctx.createRadialGradient(128, 128, 4, 128, 128, 124)
    g.addColorStop(0, 'rgba(150,250,255,0.65)')
    g.addColorStop(0.45, 'rgba(90,230,255,0.20)')
    g.addColorStop(1, 'rgba(90,230,255,0)')
    ctx.fillStyle = g
    ctx.fillRect(0, 0, 256, 256)
  }))

  // 台面外溢的光晕：不落在地面，只在台面附近。
  const deckGlow = new THREE.Mesh(
    keepGeometry(new THREE.PlaneGeometry(spec.deckRadius * 2.9, spec.deckRadius * 2.9)),
    keepMaterial(new THREE.MeshBasicMaterial({
      map: spotTexture,
      transparent: true,
      opacity: 0.55,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      toneMapped: false,
    })),
  )
  deckGlow.rotation.x = -Math.PI / 2
  deckGlow.position.y = spec.deckHeight - 0.004
  deckGlow.renderOrder = 11
  group.add(deckGlow)

  // 地面的光斑：只是光溢到地上，不是发射器。
  const floorGlow = new THREE.Mesh(
    keepGeometry(new THREE.PlaneGeometry(spec.deckRadius * 4.4, spec.deckRadius * 4.4)),
    keepMaterial(new THREE.MeshBasicMaterial({
      map: spotTexture,
      transparent: true,
      opacity: 0.22,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      toneMapped: false,
    })),
  )
  floorGlow.rotation.x = -Math.PI / 2
  floorGlow.position.y = 0.014
  floorGlow.renderOrder = 2
  group.add(floorGlow)

  // ---------------------------------------------------------------------
  // 台面下方：一段渐隐的光柱，不落地。证明"台面是浮着的"。
  // ---------------------------------------------------------------------
  const columnMaterial = keepMaterial(new THREE.ShaderMaterial({
    uniforms: {
      uColor: { value: new THREE.Color(CYAN_DIM) },
      uOpacity: { value: 0.14 },
      uTime: { value: 0 },
    },
    vertexShader: `
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }`,
    fragmentShader: `
      uniform vec3 uColor;
      uniform float uOpacity;
      uniform float uTime;
      varying vec2 vUv;
      void main() {
        float fade = smoothstep(0.0, 0.18, vUv.y) * (1.0 - smoothstep(0.72, 1.0, vUv.y));
        float scan = 0.78 + 0.22 * sin(vUv.y * 70.0 - uTime * 2.4);
        gl_FragColor = vec4(uColor, uOpacity * fade * scan);
      }`,
    transparent: true,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
    side: THREE.DoubleSide,
    toneMapped: false,
  }))
  const column = new THREE.Mesh(
    keepGeometry(new THREE.CylinderGeometry(
      spec.deckRadius * 0.9,
      spec.deckRadius * 0.78,
      spec.deckHeight,
      64,
      1,
      true,
    )),
    columnMaterial,
  )
  column.position.y = spec.deckHeight / 2
  group.add(column)

  // ---------------------------------------------------------------------
  // 台面上方：展示体积，淡淡的锥形光，把模型和台面连起来。
  // ---------------------------------------------------------------------
  const coneHeight = spec.modelHeight + 0.52
  const coneMaterial = keepMaterial(new THREE.ShaderMaterial({
    uniforms: {
      uColor: { value: new THREE.Color(CYAN_DIM) },
      uOpacity: { value: 0.10 },
      uTime: { value: 0 },
    },
    vertexShader: `
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }`,
    fragmentShader: `
      uniform vec3 uColor;
      uniform float uOpacity;
      uniform float uTime;
      varying vec2 vUv;
      void main() {
        float fade = smoothstep(0.0, 0.12, vUv.y) * (1.0 - smoothstep(0.78, 1.0, vUv.y));
        float sweep = 0.85 + 0.15 * sin(vUv.y * 34.0 - uTime * 1.6);
        gl_FragColor = vec4(uColor, uOpacity * fade * sweep);
      }`,
    transparent: true,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
    side: THREE.DoubleSide,
    toneMapped: false,
  }))
  const cone = new THREE.Mesh(
    keepGeometry(new THREE.CylinderGeometry(
      spec.deckRadius * 0.52,
      spec.deckRadius * 0.9,
      coneHeight,
      64,
      1,
      true,
    )),
    coneMaterial,
  )
  cone.position.y = spec.deckHeight + coneHeight / 2 - 0.06
  group.add(cone)

  // ---------------------------------------------------------------------
  // 模型：先用一个低多面体占位；接口留好，后面换成 GLB 等真实模型。
  // ---------------------------------------------------------------------
  const model = new THREE.Group()
  const modelCenterY = spec.deckHeight + 0.13 + spec.modelHeight / 2
  model.position.y = modelCenterY
  group.add(model)

  const modelGeometry = keepGeometry(new THREE.IcosahedronGeometry(spec.modelHeight / 2, 1))
  const modelFaces = new THREE.Mesh(
    modelGeometry,
    keepMaterial(new THREE.MeshBasicMaterial({
      color: '#2fd8ee',
      transparent: true,
      opacity: 0.05,
      side: THREE.DoubleSide,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      toneMapped: false,
    })),
  )
  model.add(modelFaces)

  const modelWire = new THREE.LineSegments(
    keepGeometry(new THREE.WireframeGeometry(modelGeometry)),
    keepMaterial(new THREE.LineBasicMaterial({
      color: '#bffcff',
      transparent: true,
      opacity: 0.52,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      toneMapped: false,
    })),
  )
  model.add(modelWire)

  // 菲涅尔边：正对镜头的地方透明，掠射角亮，像一层光壳。
  const shellMaterial = keepMaterial(new THREE.ShaderMaterial({
    uniforms: {
      uColor: { value: new THREE.Color(CYAN) },
      uOpacity: { value: 0.55 },
    },
    vertexShader: `
      varying vec3 vNormal;
      varying vec3 vView;
      void main() {
        vNormal = normalize(normalMatrix * normal);
        vec4 mv = modelViewMatrix * vec4(position, 1.0);
        vView = normalize(-mv.xyz);
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: `
      uniform vec3 uColor;
      uniform float uOpacity;
      varying vec3 vNormal;
      varying vec3 vView;
      void main() {
        float fresnel = pow(1.0 - abs(dot(normalize(vNormal), normalize(vView))), 2.2);
        gl_FragColor = vec4(uColor, fresnel * uOpacity);
      }`,
    transparent: true,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
    side: THREE.FrontSide,
    toneMapped: false,
  }))
  const shell = new THREE.Mesh(modelGeometry, shellMaterial)
  shell.scale.setScalar(1.015)
  model.add(shell)

  // 模型背后的柔光，让线框不会"浮在空中只有线"。
  const haloMaterial = keepMaterial(new THREE.SpriteMaterial({
    map: spotTexture,
    color: '#7af5ff',
    transparent: true,
    opacity: 0.32,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
    toneMapped: false,
  }))
  const halo = new THREE.Sprite(haloMaterial)
  halo.scale.setScalar(spec.modelHeight * 1.9)
  model.add(halo)

  // 两条倾斜的轨道环，缓慢转。
  const rings: THREE.Mesh[] = []
  for (const [radius, tilt, yaw, opacity] of [
    [spec.modelHeight * 0.68, 1.15, 0.4, 0.34],
    [spec.modelHeight * 0.8, 1.02, -0.6, 0.2],
  ] as const) {
    const ring = new THREE.Mesh(
      keepGeometry(new THREE.TorusGeometry(radius, 0.006, 6, 128)),
      keepMaterial(new THREE.MeshBasicMaterial({
        color: CYAN,
        transparent: true,
        opacity,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
        toneMapped: false,
      })),
    )
    ring.rotation.set(tilt, yaw, 0)
    model.add(ring)
    rings.push(ring)
  }

  // 扫描环：自下而上穿过模型，慢慢重复。
  const scanMaterial = keepMaterial(new THREE.MeshBasicMaterial({
    color: '#e8feff',
    transparent: true,
    opacity: 0.7,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
    toneMapped: false,
  }))
  const scanRing = new THREE.Mesh(
    keepGeometry(new THREE.TorusGeometry(spec.modelHeight * 0.52, 0.006, 6, 128)),
    scanMaterial,
  )
  scanRing.rotation.x = -Math.PI / 2
  group.add(scanRing)

  // 上升粒子。
  const particleCount = 72
  const particlePositions = new Float32Array(particleCount * 3)
  const particleSpeed = new Float32Array(particleCount)
  for (let i = 0; i < particleCount; i += 1) {
    const angle = Math.random() * Math.PI * 2
    const radius = Math.sqrt(Math.random()) * spec.deckRadius * 0.95
    particlePositions[i * 3] = Math.cos(angle) * radius
    particlePositions[i * 3 + 1] = spec.deckHeight + Math.random() * (spec.modelHeight + 0.5)
    particlePositions[i * 3 + 2] = Math.sin(angle) * radius
    particleSpeed[i] = 0.06 + Math.random() * 0.12
  }
  const particleGeometry = keepGeometry(new THREE.BufferGeometry())
  particleGeometry.setAttribute('position', new THREE.BufferAttribute(particlePositions, 3))
  const particles = new THREE.Points(
    particleGeometry,
    keepMaterial(new THREE.PointsMaterial({
      color: '#bffcff',
      size: 0.022,
      transparent: true,
      opacity: 0.5,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      sizeAttenuation: true,
      toneMapped: false,
    })),
  )
  group.add(particles)

  // 一点冷光，让台面附近的人和地面有反应；不投影。
  const light = new THREE.PointLight('#66eaff', 1.6, 3.4, 2)
  light.position.set(0, spec.deckHeight + 0.6, 0)
  group.add(light)

  // ---------------------------------------------------------------------
  // 每帧推进。
  // ---------------------------------------------------------------------
  let visible = true
  const modelTop = spec.deckHeight + 0.13 + spec.modelHeight

  function update(elapsed: number, delta: number) {
    if (!visible) return

    model.rotation.y = elapsed * 0.26
    model.rotation.x = Math.sin(elapsed * 0.4) * 0.06
    halo.material.opacity = 0.28 + Math.sin(elapsed * 1.7) * 0.05

    rings[0].rotation.z = elapsed * 0.18
    rings[1].rotation.z = -elapsed * 0.12
    rings[0].rotation.x = 1.15 + Math.sin(elapsed * 0.5) * 0.08

    const scanSpan = spec.modelHeight + 0.3
    const scanPhase = (elapsed * 0.32) % 1
    scanRing.position.y = spec.deckHeight + 0.06 + scanPhase * scanSpan
    scanMaterial.opacity = 0.15 + Math.sin(scanPhase * Math.PI) * 0.75

    const positions = particleGeometry.getAttribute('position') as THREE.BufferAttribute
    for (let i = 0; i < particleCount; i += 1) {
      let y = positions.getY(i) + delta * particleSpeed[i]
      if (y > modelTop + 0.3) y = spec.deckHeight + 0.02
      positions.setY(i, y)
    }
    positions.needsUpdate = true

    deckTexture.rotation = elapsed * 0.05
    deckMaterial.opacity = 0.82 + Math.sin(elapsed * 1.9) * 0.12
    deckGlow.material.opacity = 0.45 + Math.sin(elapsed * 1.6) * 0.08
    columnMaterial.uniforms.uTime.value = elapsed
    coneMaterial.uniforms.uTime.value = elapsed
  }

  function setVisible(next: boolean) {
    visible = next
    group.visible = next
  }

  function dispose() {
    world.remove(group)
    light.dispose()
    disposableGeometries.forEach((geometry) => geometry.dispose())
    disposableMaterials.forEach((material) => material.dispose())
    disposableTextures.forEach((texture) => texture.dispose())
  }

  // 这块展台暂时不参与点击拾取：它是光，别挡住后面墙上的东西。
  group.traverse((item) => {
    item.raycast = () => {}
  })

  update(0, 0)
  return { update, setVisible, dispose }
}
