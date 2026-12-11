// 极小的三维向量工具：只放动画层用到的那几个，不引 three。
//
// 用对象字面量而不是类：这些向量每帧只创建十几个（两只脚的锚点、目标、速度），
// 分配成本远小于可读性收益。真正的热路径数据仍然是 Float32Array（见 pose.ts）。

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

export function addVec(out: Vec3, a: Vec3, b: Vec3): Vec3 {
  out.x = a.x + b.x
  out.y = a.y + b.y
  out.z = a.z + b.z
  return out
}

export function subVec(out: Vec3, a: Vec3, b: Vec3): Vec3 {
  out.x = a.x - b.x
  out.y = a.y - b.y
  out.z = a.z - b.z
  return out
}

export function scaleVec(out: Vec3, a: Vec3, s: number): Vec3 {
  out.x = a.x * s
  out.y = a.y * s
  out.z = a.z * s
  return out
}

export function lerpVec(out: Vec3, a: Vec3, b: Vec3, t: number): Vec3 {
  out.x = a.x + (b.x - a.x) * t
  out.y = a.y + (b.y - a.y) * t
  out.z = a.z + (b.z - a.z) * t
  return out
}

export function lengthVec(a: Vec3): number {
  return Math.hypot(a.x, a.y, a.z)
}

export function distanceVec(a: Vec3, b: Vec3): number {
  return Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z)
}

/** 水平距离：脚滑只看地面上的位移，垂直起伏不算。 */
export function horizontalDistance(a: Vec3, b: Vec3): number {
  return Math.hypot(a.x - b.x, a.z - b.z)
}
