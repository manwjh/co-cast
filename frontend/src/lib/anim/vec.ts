// 极小的三维向量工具：只放动画层真正用到的两个。
//
// 用对象字面量而不是类：每帧只创建几个（脚的锚点、目标），分配成本远小于可读性收益。
// 真正的热路径数据仍然是 Float32Array。

import type { Vec3 } from '../studio-rig'

export function vec(x = 0, y = 0, z = 0): Vec3 {
  return { x, y, z }
}

export function copyVec(out: Vec3, a: Vec3): Vec3 {
  out.x = a.x
  out.y = a.y
  out.z = a.z
  return out
}
