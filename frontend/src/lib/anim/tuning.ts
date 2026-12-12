// 动画层全部可调常数的唯一出处。
//
// 重构前这些数字散在 studio-avatar.ts（约 2900 行）里，共 930 个字面量、12 个手选阻尼率、25 处"实测"注释。
// "实测"本身不是错，错在**测完就把数字写死**：没有单位、没有出处、没法重测。
//
// 这里的规矩（会由 tests/test_anim_tuning.cjs 强制）：
//   - 每个数字必须有 unit（单位）和 source（出处）。
//   - source 分三类：论文/文档、本仓库实测、经验值。经验值必须写清标定方法。
//   - 数值不许在别处再次出现：要用就 import，不许复制。

export interface Tunable {
  value: number
  unit: string
  source: string
  /** 怎么重新测出来。经验值必填。 */
  calibration?: string
}

/** 足部锁定：参数来自 2026 年的公开配方，区间是通用值。 */
export const FOOT_LOCK = {
  blendTime: {
    value: 0.14,
    unit: 's',
    source: 'Orange Duck《IK and Foot Locking》2026：锁定/解锁过渡 0.1~0.2s',
  },
  lockDistance: {
    value: 0.06,
    unit: 'm',
    source: '同上：进入锁定要求输出与输入足够近，防止从远处吸到地上',
    calibration: '取 0.5 倍脚长；脚长变化时按比例调',
  },
  unlockDistance: {
    value: 0.16,
    unit: 'm',
    source: '同上：强制解锁阈值，必须大于 lockDistance 形成迟滞',
  },
  maxReleaseSpeed: {
    value: 2.5,
    unit: 'm/s',
    source: '释放时长自适应：blendTime = max(默认, 偏移/此值)。固定 blendTime 时偏移越大释放越快，\n走路站相结束的大偏移会在默认时长内甩完，出现几十 m/s 的甩腿',
    calibration: '走路站相结束看脚是否甩腿：甩了就把这个值调小（释放更慢）',
  },
  contactSpeed: {
    value: 0.5,
    unit: 'm/s',
    source: '同上：接触判定的趾速阈值（0.1~0.5 区间取上界，偏向"少锁"）',
    calibration: '录一段原地踏步，看趾速曲线：支撑相的谷底应在 0.1 以下',
  },
  contactHeight: {
    value: 0.1,
    unit: 'm',
    source: '同上：高度只作 sanity check，主判据是速度',
  },
  weightRate: {
    value: 12,
    unit: '1/s',
    source: '经验值：支撑权重约 80ms 到位',
    calibration: '踏步起落时看足锁权重曲线，过慢会看到脚先滑再钉住',
  },
  contactRate: {
    value: 20,
    unit: '1/s',
    source: '经验值：接触信号的抑制抖动低通',
    calibration: '静止站立时接触信号不应在 0/1 之间跳',
  },
  velocityRate: {
    value: 20,
    unit: '1/s',
    source: '本仓库实测：不滤波时 ±1cm 抖动在 60Hz 下折合 1.2m/s，会把静止脚判成在跑',
    calibration: '给静止的脚喂 ±1cm 抖动，接触信号必须稳定在 1',
  },
} as const

/** 站立转身：上身滞后与侧倾的系数（走路时按站立成分归零）。 */
export const TURN = {
  lagPerRate: {
    value: 0.05,
    unit: 'rad / (rad·s⁻¹)',
    source: '经验值：站立转身时上身比髋慢半拍的观感系数',
    calibration: '原地转身 90°，读 headDebug.turnLag 峰值；超过 0.18rad 会像被甩',
  },
  leanPerRate: {
    value: 0.035,
    unit: 'rad / (rad·s⁻¹)',
    source: '经验值：转身方向上的侧倾系数',
    calibration: '同上，读 turnLean 峰值；超过 0.14rad 会像要摔倒',
  },
  maxLag: {
    value: 0.18,
    unit: 'rad',
    source: '经验值：滞后夹取上限（约 10°）',
    calibration: '原地急转 180°，看肩线是否明显落后于髋；到 0.2rad 开始像被甩',
  },
  maxLean: {
    value: 0.14,
    unit: 'rad',
    source: '经验值：侧倾夹取上限（约 8°）',
    calibration: '同上，看身体是否像要倒；超过 0.16rad 开始失真',
  },
} as const

/** 姿态验收阈值：超过就是 bug，不是"看着还行"。 */
export const ACCEPTANCE = {
  walkSpineLeanDeg: {
    value: 8,
    unit: 'deg',
    source: '正常步态躯干前倾约 3~5°，超过 8° 属于体态异常',
  },
  walkSpineRollDeg: {
    value: 3,
    unit: 'deg',
    source: '直线行走不应有持续侧弯；3° 已能看出歪',
  },
  supportFootSlidePerSec: {
    value: 0.02,
    unit: 'm/s',
    source: 'Orange Duck 2026：脚滑本质是速度误差，支撑相应接近 0',
  },
  danceFootSlidePerBeat: {
    value: 0.03,
    unit: 'm/beat',
    source: '同上；舞蹈有意的拖步另算，默认按 3cm 收紧',
  },
  singleWriterViolations: {
    value: 0,
    unit: 'count',
    source: '架构硬约束：一根骨不允许两个满权重 owner',
  },
  weightSumTolerance: {
    value: 1e-6,
    unit: 'ratio',
    source: '浮点容差：任何骨骼上覆盖层权重和必须等于 1',
  },
} as const

/** 把一张表里的 value 抽出来，方便消费方直接用数字。 */
export function valuesOf<T extends Record<string, Tunable>>(table: T): Record<keyof T, number> {
  const out = {} as Record<keyof T, number>
  for (const key of Object.keys(table) as (keyof T)[]) out[key] = table[key].value
  return out
}
