// 环形墙氛围贴图：预设表 + 贴图 UV 参数。
//
// 墙是 CylinderGeometry：横向 u 绕一圈 0..1（u=0.5 正好在正后方大屏之后），
// 纵向 v 从地 0 到顶 1。等距圆柱全景的 v=0.5 是地平线、横向正好一整圈，
// 所以能直接对齐；但墙在垂直方向只占全景的一小条（约 21%），
// 必须裁切，否则整张图压到 8.6 米高，画面会被拉扁、地平线也会跑到墙中间。
//
// 这里只做纯计算，不碰 three：测试可以直接跑。

export type WallBackdropMode = 'equirect' | 'cylindrical' | 'tile'

export interface WallBackdropPreset {
  id: string
  name: string
  hint: string
  url: string
  thumb: string
}

/** 视线高度（米）：全景的地平线落在墙上这个高度，与房间尺度无关。 */
export const WALL_EYE_HEIGHT = 1.6

export const WALL_BACKDROPS: WallBackdropPreset[] = [
  {
    id: 'dusk',
    name: '暮光',
    hint: '暖橙地平线',
    url: '/studio/backdrops/dusk.webp',
    thumb: '/studio/backdrops/dusk-thumb.webp',
  },
  {
    id: 'night',
    name: '星野',
    hint: '深蓝夜空',
    url: '/studio/backdrops/night.webp',
    thumb: '/studio/backdrops/night-thumb.webp',
  },
  {
    id: 'ridge',
    name: '远山',
    hint: '雾色山脊',
    url: '/studio/backdrops/ridge.webp',
    thumb: '/studio/backdrops/ridge-thumb.webp',
  },
  {
    id: 'wave',
    name: '驻波',
    hint: '函数生成的节点线',
    url: '/studio/backdrops/wave.webp',
    thumb: '/studio/backdrops/wave-thumb.webp',
  },
]

export interface WallUv {
  repeatX: number
  repeatY: number
  offsetX: number
  offsetY: number
}

/** 0..1 循环：yaw 允许负数、超过一圈，别把 offset 留给 GPU 去猜。 */
export function wrap01(value: number): number {
  const wrapped = value % 1
  return wrapped < 0 ? wrapped + 1 : wrapped
}

// 按图片比例选贴法：
//   2:1 前后    → 等距圆柱全景，裁地平线附近一条铺满墙（真全景照片）
//   2.6:1 以上  → 手机全景（横向 360°、纵向只有几十度），整幅纵向铺开
//   其余        → 当墙纸平铺（普通照片/纹理）
export function backdropModeFor(width: number, height: number): WallBackdropMode {
  if (!width || !height) return 'tile'
  const aspect = width / height
  if (aspect >= 2.6) return 'cylindrical'
  if (aspect >= 1.85) return 'equirect'
  return 'tile'
}

// 等距圆柱：墙顶/墙底各对应一个仰角，把这几个角度换算成全景的 v 区间。
// 地平线对齐眼高（offset 反解），上下角度用 atan 算，不用线性近似。
export function equirectWallUv(
  radius: number,
  wallHeight: number,
  wallBottom = 0,
  eyeHeight = WALL_EYE_HEIGHT,
  yaw = 0,
): WallUv {
  const bottomAngle = Math.atan2(wallBottom - eyeHeight, radius)
  const topAngle = Math.atan2(wallBottom + wallHeight - eyeHeight, radius)
  const repeatY = (topAngle - bottomAngle) / Math.PI
  const eyeV = (eyeHeight - wallBottom) / wallHeight
  return {
    // 圆柱的 u 从 +z 起、朝 +x 增，等于从屋里看是“往左增”；
    // 全景/球面查看器是往右增的。取负重复把横向翻回来，否则全景左右镜像。
    repeatX: -1,
    repeatY,
    offsetX: wrap01(yaw),
    // 让 v=0.5（地平线）正好落在墙上眼高那一点。
    offsetY: 0.5 - repeatY * eyeV,
  }
}

// 手机全景：垂直视角窄（约 40–60°），整幅铺满整面墙就接近 1:1，不用裁。
// 锚定地平线和图片顶边，底部裁掉——墙脚下面本来就有地板。
export function cylindricalWallUv(
  wallHeight: number,
  wallBottom = 0,
  eyeHeight = WALL_EYE_HEIGHT,
  yaw = 0,
): WallUv {
  const eyeV = (eyeHeight - wallBottom) / wallHeight
  const repeatY = 0.5 / Math.max(0.05, 1 - eyeV)
  return {
    repeatX: -1,
    repeatY,
    offsetX: wrap01(yaw),
    offsetY: 0.5 - repeatY * eyeV,
  }
}

// 墙纸：按图片比例取一跨（高度铺满），横向取整数次重复，避免 u=0 接缝错位。
// offsetY 固定 0，保证采样不超出图片（超出会露边或跳图）。
export function tileWallUv(circumference: number, wallHeight: number, aspect: number, yaw = 0): WallUv {
  const tileWidth = Math.max(0.1, wallHeight * Math.max(0.1, aspect))
  return {
    repeatX: Math.max(1, Math.round(circumference / tileWidth)),
    repeatY: 1,
    offsetX: wrap01(yaw),
    offsetY: 0,
  }
}
