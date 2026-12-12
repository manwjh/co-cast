// 纯数学：角度差、夹取、阻尼、缓动。零依赖，供焦点/转身/单测共用。

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

/** 方位角差，归一到 [-π, π]。 */
export function angleDelta(target: number, current: number): number {
  return Math.atan2(Math.sin(target - current), Math.cos(target - current))
}
