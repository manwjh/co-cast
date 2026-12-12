// 走路：位移 → 步态相位、转身垫步。
//
// 这是 avatar/locomotion 的纯计算层——不引 three、不碰骨骼，node 可直测。
// 它只回答两个问题：
//   1. 走过了多少米，步态相位该走到哪；
//   2. 转身时哪只脚该抬起、抬多少。
//
// 为什么独立出来：走路以前散在三个文件里（位移在 performance、相位在
// updateBaseLayer、垫步在 fillBodyDeltas），改一个点要同时想到三处。这个模块
// 是"走路"的唯一计算主人，位移与足锁随后并入（见 docs/studio-3d-architecture.md P1）。

/** 一帧位移超过这个值只可能是瞬移，不推进相位。 */
export const TELEPORT_GUARD_M = 0.5

/** 转身垫步的左右脚幅度（0..1，乘在骨骼偏移上）。 */
export interface TurnSteps {
  left: number
  right: number
}

/**
 * 里程驱动：`phase + 前进米数 / 每周期步幅`，折回 [0,1)。
 *
 * 相位按走过的米数走、不按时间走：走完一个步幅，步态正好走完一个周期，
 * 脚就必然落在该落的位置。倒退时 advance 为负，相位自然倒放。
 */
export function advancePhase(
  phase: number,
  advance: number,
  stride: number,
  maxAdvance = TELEPORT_GUARD_M,
): number {
  if (!Number.isFinite(phase) || !Number.isFinite(advance)) return 0
  if (!Number.isFinite(stride) || stride <= 0) return phase
  // 瞬移守卫：换机位/重置走位是一帧几米的位移，不是走路；
  // 拿它推进相位会让步态随机跳到半途，看着像抽一下。
  if (Math.abs(advance) > maxAdvance) return phase
  return (((phase + advance / stride) % 1) + 1) % 1
}

/**
 * 转身垫步：转速越高、朝转身方向外侧的那只脚抬得越高；转速归零脚落回。
 * 乘以 standFactor（1=站 / 0=走）——走路时腿全权交给片段，不再叠这份垫步，
 * 否则沿弧道走时每帧都往大腿上叠 0.22 rad，脚步被带偏、脚就滑。
 */
export function turnSteps(turnRate: number, standFactor: number): TurnSteps {
  if (!Number.isFinite(turnRate)) return { left: 0, right: 0 }
  const gate = Math.max(0, Math.min(1, Number.isFinite(standFactor) ? standFactor : 1))
  const amount = Math.min(1, Math.abs(turnRate) / 2.2) * gate
  return {
    left: turnRate < 0 ? amount : 0,
    right: turnRate > 0 ? amount : 0,
  }
}
