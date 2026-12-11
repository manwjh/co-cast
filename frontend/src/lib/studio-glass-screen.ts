import * as THREE from 'three'

/**
 * 悬浮全息玻璃屏：演播室里凭空悬着的一块竖屏玻璃板。
 *
 * 3D 层只负责玻璃、外圈光和扫描线；文字/输入放在 DOM 层，按 getQuad 返回的
 * 四角投影矩形贴上来 —— 既有空间里的全息感，又能直接用原生 input 输入中文。
 *
 * 组件化后同一套玻璃屏可挂多个实例（准备对词屏 / 直播对话屏），
 * 每块屏的位置、尺寸、收放动画互不干扰。
 */

export interface GlassScreenPose {
  position: [number, number, number]
  scale: number
  yaw: number
  pitch: number
}

export interface GlassScreenSpec {
  /** 玻璃板宽（米）。 */
  width: number
  /** 玻璃板高（米）。 */
  height: number
  /** 演播室地面 y（地面光斑落点）。 */
  floorY: number
  /** 横屏 / 竖屏构图各一套姿态。 */
  poses: {
    landscape: GlassScreenPose
    portrait: GlassScreenPose
  }
}

/** 屏前表面四角在视口中的位置（TL / TR / BR / BL）；clip 是收放进度 0..1。 */
export interface GlassScreenQuad {
  points: Array<{ x: number; y: number }>
  clip: number
}

/** 组件依赖：场景与渲染器由挂载方注入，组件不自己建 renderer。 */
export interface GlassScreenDeps {
  scene: THREE.Scene
  world: THREE.Group
  camera: THREE.PerspectiveCamera
  renderer: THREE.WebGLRenderer
  makeTexture: (width: number, height: number, paint: (ctx: CanvasRenderingContext2D) => void) => THREE.Texture
}

export interface GlassScreenHandle {
  /** 展开 / 收起；immediate 跳过动画直接落位。 */
  setVisible: (visible: boolean, immediate?: boolean) => void
  /** 屏前表面四角投影（供 DOM 层做单应贴合）；未展开或不可见返回 null。 */
  getQuad: () => GlassScreenQuad | null
  /** 横竖屏切换后重新摆放。 */
  applyLayout: () => void
  /** 每帧推进收放动画（damp + 应用）。 */
  update: (elapsed: number, delta: number) => void
  /** 释放资源并从场景移除。 */
  dispose: () => void
}

export function mountGlassScreen(
  deps: GlassScreenDeps,
  spec: GlassScreenSpec,
  getPortrait: () => boolean,
): GlassScreenHandle {
  const { scene, world, camera, renderer, makeTexture } = deps

  const group = new THREE.Group()
  group.visible = false
  world.add(group)

  // 显示层只由 DOM 毛玻璃负责；3D 这边只保留玻璃板、外圈光和扫描线。
  const body = new THREE.Group()
  group.add(body)

  // 真正有厚度的一块玻璃板：厚度 0.04m，前表面仍在 z=0。
  const slabMaterial = new THREE.MeshPhysicalMaterial({
    color: '#eaf9ff',
    metalness: 0,
    roughness: 0.42,
    transmission: 0.9,
    thickness: 0.04,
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
  const slab = new THREE.Mesh(new THREE.BoxGeometry(spec.width, spec.height, 0.04), slabMaterial)
  slab.position.z = -0.02
  slab.renderOrder = 10
  slab.frustumCulled = false
  body.add(slab)

  const scanMaterial = new THREE.MeshBasicMaterial({
    color: '#9ff6ff',
    transparent: true,
    opacity: 0,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    toneMapped: false,
  })
  const scan = new THREE.Mesh(new THREE.PlaneGeometry(spec.width, 0.038), scanMaterial)
  scan.position.z = 0.01
  scan.renderOrder = 13
  scan.frustumCulled = false
  group.add(scan)

  // 地面投影光斑：不是灯，只让「悬浮」有个落点。
  const floorTexture = makeTexture(256, 256, (ctx) => {
    const g = ctx.createRadialGradient(128, 128, 8, 128, 128, 124)
    g.addColorStop(0, 'rgba(120, 242, 255, 0.36)')
    g.addColorStop(0.55, 'rgba(90, 220, 255, 0.10)')
    g.addColorStop(1, 'rgba(90, 220, 255, 0)')
    ctx.fillStyle = g
    ctx.fillRect(0, 0, 256, 256)
  })
  const floorMaterial = new THREE.MeshBasicMaterial({
    map: floorTexture,
    transparent: true,
    opacity: 0,
    depthWrite: false,
    toneMapped: false,
  })
  const floor = new THREE.Mesh(
    new THREE.PlaneGeometry(spec.width * 1.35, spec.width * 0.9),
    floorMaterial,
  )
  floor.rotation.x = -Math.PI / 2
  floor.renderOrder = 3
  world.add(floor)

  const light = new THREE.PointLight('#74eaff', 0, 7, 2)
  scene.add(light)

  let target = 0
  let anim = 0
  let lastElapsed = 0

  function applyLayout() {
    const pose = getPortrait() ? spec.poses.portrait : spec.poses.landscape
    group.position.set(...pose.position)
    group.scale.setScalar(pose.scale)
    group.rotation.set(pose.pitch, pose.yaw, 0)
    light.position.set(pose.position[0], pose.position[1], pose.position[2])
    floor.position.set(pose.position[0], spec.floorY + 0.012, pose.position[2])
  }

  function applyAnim(elapsed = 0) {
    const a = Math.max(0, Math.min(1, anim))
    body.scale.set(1, Math.max(0.001, a), 1)
    body.position.y = (spec.height / 2) * (1 - a)
    floorMaterial.opacity = a * 0.24
    light.intensity = a * 5.2
    const visible = a > 0.001 || target > 0
    group.visible = visible
    scan.visible = visible
    floor.visible = visible
    light.visible = visible
    if (scan.visible) {
      scanMaterial.opacity = a < 0.999 ? 0.9 : 0.14 + Math.sin(elapsed * 2.1) * 0.03
      scan.position.y = a < 0.999
        ? spec.height / 2 - spec.height * a
        : -spec.height / 2 + ((elapsed * 0.16) % 1) * spec.height
    }
  }

  function setVisible(visible: boolean, immediate = false) {
    target = visible ? 1 : 0
    if (visible) {
      group.visible = true
      scan.visible = true
      floor.visible = true
      light.visible = true
    }
    if (immediate) {
      anim = target
      applyAnim(lastElapsed)
      if (!visible) group.visible = false
    }
  }

  function getQuad(): GlassScreenQuad | null {
    if (!group.visible || anim < 0.001) return null
    const viewport = renderer.domElement.getBoundingClientRect()
    if (!viewport.width || !viewport.height) return null
    camera.updateMatrixWorld()
    group.updateMatrixWorld(true)
    const forward = camera.getWorldDirection(new THREE.Vector3())
    const center = new THREE.Vector3(0, 0, 0).applyMatrix4(group.matrixWorld)
    if (center.clone().sub(camera.position).dot(forward) < 0.2) return null
    const inverse = camera.matrixWorldInverse
    const points: Array<{ x: number; y: number }> = []
    const point = new THREE.Vector3()
    // 顺序固定 TL / TR / BR / BL；内容层按这四角做透视贴合。
    for (const [sx, sy] of [[-1, 1], [1, 1], [1, -1], [-1, -1]] as const) {
      point.set((sx * spec.width) / 2, (sy * spec.height) / 2, 0.002)
      point.applyMatrix4(group.matrixWorld)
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
    return { points, clip: anim }
  }

  function update(elapsed: number, delta: number) {
    lastElapsed = elapsed
    // 屏固定在空间里，不再跟着机位转；收放进度用阻尼，别让 3D 屏和 DOM 内容脱节。
    const next = THREE.MathUtils.damp(anim, target, 9, delta)
    anim = Math.abs(next - anim) < 0.0004 ? target : next
    applyAnim(elapsed)
  }

  function dispose() {
    world.remove(group)
    world.remove(floor)
    scene.remove(light)
    slabMaterial.dispose()
    scanMaterial.dispose()
    floorMaterial.dispose()
    floorTexture.dispose()
    light.dispose()
    slab.geometry.dispose()
    scan.geometry.dispose()
    floor.geometry.dispose()
  }

  applyLayout()

  return { setVisible, getQuad, applyLayout, update, dispose }
}
