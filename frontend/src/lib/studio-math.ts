// 纯数学：角度差、夹取、阻尼、缓动。零依赖，供焦点/转身/单测共用。

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

/** 方位角差，归一到 [-π, π]。 */
export function angleDelta(target: number, current: number): number {
  return Math.atan2(Math.sin(target - current), Math.cos(target - current))
}

/**
 * easeOutBack：起步快、末端轻微过冲再回正（t=1 精确等于 1）。
 * overshoot 越大过冲越多；1.15 大约是 3% 的过冲，用在转身的「收势」上。
 */
export function easeOutBack(t: number, overshoot = 1.15): number {
  const x = clamp(t, 0, 1) - 1
  const c1 = overshoot
  const c3 = c1 + 1
  return 1 + c3 * x * x * x + c1 * x * x
}
