// 排练目录：设置菜单里那些「不是直播、只为观察」的编排。
//
// 几何契约（studio-capabilities）只放空间事实——走道半径、大屏分区、站位。
// 节目编排是另一回事：它是内容，会变，而且只被排练入口消费。放一起会让
// 「改房间」和「改节目」互相牵连。

import type { PerformanceAction } from './studio-capabilities'
import type { AvatarHead, AvatarMood, AvatarPhase } from './studio-types'

/** 排练只有两大类：全动作演练（可换项）与暖场舞蹈（跟音乐）。 */
export type RehearsalKind = 'drill' | 'dance'

/** 完整节目排练：回中心 → 看观众 → 挥手 → 走到大屏左区 → 环视 → 指示 → 回中心。 */
export const SHOW_REHEARSAL: PerformanceAction[] = [
  { action: 'walk_center' },
  { action: 'camera', target: 'wide' },
  { action: 'face', target: 'audience' },
  { action: 'gesture', name: 'wave', duration: 2.4 },
  { action: 'emotion', mood: 'warm', head: 'nod', arms: 0.35, smile: 0.45, brows: 0.1 },
  { action: 'wait', duration: 1.2 },
  { action: 'walk_focus', focus: 'screen.left' },
  { action: 'camera', target: 'orbit' },
  { action: 'face', target: 'audience' },
  { action: 'gesture', name: 'open', duration: 2.2 },
  { action: 'walk_center' },
  { action: 'camera', target: 'wide' },
  { action: 'face', target: 'audience' },
  { action: 'gesture', name: 'wave', duration: 2.2 },
  { action: 'wait', duration: 0.5 },
]

/** 步态专项：只走一段「主持位 → 大屏左区」，用来盯落脚、重心和转身。 */
export const GAIT_REHEARSAL: PerformanceAction[] = [
  { action: 'walk_focus', focus: 'screen.left' },
  { action: 'camera', target: 'orbit' },
  { action: 'face', target: 'audience' },
  { action: 'gesture', name: 'point', duration: 2 },
]

export interface RehearsalStart {
  /** true = 这一段已经在跑，调用方直接忽略本次启动，别重入。 */
  noop: boolean
  /** 需要先收掉的上一段；null = 本来就没在排练。 */
  previous: RehearsalKind | null
}

/**
 * 排练互斥：同一时刻只允许一段在跑。
 *
 * 启动新一段之前，先把上一段收干净——四类排练都在直接写人物的动作层，
 * 叠着跑会互相抢权重。这条规则只在这里定义一次，别在调用点各写一份。
 */
export function planRehearsalStart(
  current: RehearsalKind | null,
  next: RehearsalKind,
): RehearsalStart {
  if (current === next) return { noop: true, previous: null }
  return { noop: false, previous: current }
}

// ---------------------------------------------------------------- 全动作演练
// 一个能坐下看完的清单：数字人到底会什么。分组是给人看的，不是给机器看的；
// 每一项要么直接驱动场景（表情/体态），要么交给动作队列（走位/姿态/手势/机位）。

export type DrillGroupId =
  | 'expression' | 'head' | 'posture' | 'gesture' | 'phase' | 'walk' | 'camera'

export const DRILL_GROUPS: { id: DrillGroupId; name: string }[] = [
  { id: 'expression', name: '表情' },
  { id: 'head', name: '头部' },
  { id: 'posture', name: '姿态' },
  { id: 'gesture', name: '手势' },
  { id: 'phase', name: '阶段体态' },
  { id: 'walk', name: '走位' },
  { id: 'camera', name: '机位' },
]

/** 直接写场景的一层：不经过动作队列，用来观察表情/体态本身。 */
export interface DrillLook {
  mood?: AvatarMood
  head?: AvatarHead
  arms?: number
  smile?: number
  brows?: number
  phase?: AvatarPhase
  level?: number
}

export interface Drill {
  id: string
  group: DrillGroupId
  name: string
  hint: string
  /** 停多久再自动下一项（秒）。走位类要给足，别在半路上被下一项顶掉。 */
  seconds: number
  look?: DrillLook
  /** 交给动作队列执行：走位、姿态、手势、机位。 */
  cue?: PerformanceAction[]
}

const mood = (m: AvatarMood, head: AvatarHead, arms: number, smile: number, brows: number): DrillLook =>
  ({ mood: m, head, arms, smile, brows })

export const DRILLS: Drill[] = [
  // —— 表情：六个 mood 各自的默认配比 ——
  { id: 'mood.neutral', group: 'expression', name: '中性', hint: '放松、几乎不动', seconds: 4, look: mood('neutral', 'neutral', 0.2, 0.08, 0.03) },
  { id: 'mood.warm', group: 'expression', name: '亲和', hint: '微笑 + 点头', seconds: 4, look: mood('warm', 'nod', 0.45, 0.75, 0.15) },
  { id: 'mood.curious', group: 'expression', name: '好奇', hint: '挑眉 + 歪头', seconds: 4, look: mood('curious', 'tilt', 0.45, 0.2, 0.85) },
  { id: 'mood.serious', group: 'expression', name: '严肃', hint: '收笑、收手势', seconds: 4, look: mood('serious', 'neutral', 0.08, 0, 0.2) },
  { id: 'mood.excited', group: 'expression', name: '兴奋', hint: '大幅手势 + 高眉', seconds: 4, look: mood('excited', 'nod', 0.95, 0.9, 0.65) },
  { id: 'mood.empathetic', group: 'expression', name: '共情', hint: '柔和回应', seconds: 4, look: mood('empathetic', 'nod', 0.28, 0.5, 0.25) },

  // —— 头部：四个 head 单独看 ——
  { id: 'head.nod', group: 'head', name: '点头', hint: '同意、接住', seconds: 3, look: mood('warm', 'nod', 0.3, 0.4, 0.1) },
  { id: 'head.shake', group: 'head', name: '摇头', hint: '否定、不认同', seconds: 3, look: mood('serious', 'shake', 0.2, 0.1, 0.3) },
  { id: 'head.tilt', group: 'head', name: '歪头', hint: '疑问、思考', seconds: 3, look: mood('curious', 'tilt', 0.3, 0.15, 0.6) },
  { id: 'head.neutral', group: 'head', name: '正头', hint: '回到平视', seconds: 3, look: mood('neutral', 'neutral', 0.25, 0.15, 0.1) },

  // —— 姿态：语义执行器的一次性动作 ——
  { id: 'posture.stand', group: 'posture', name: '站直', hint: '交还控制权、回正', seconds: 3, cue: [{ action: 'semantic', semantic: 'stand' }] },
  { id: 'posture.bow', group: 'posture', name: '鞠躬', hint: '弯腰 + 颔首', seconds: 4, cue: [{ action: 'semantic', semantic: 'bow' }] },
  { id: 'posture.salute', group: 'posture', name: '行礼', hint: '右手抚胸', seconds: 4, cue: [{ action: 'semantic', semantic: 'salute' }] },

  // —— 手势：三个 ——
  { id: 'gesture.point', group: 'gesture', name: '指向', hint: '指向画面', seconds: 4, cue: [{ action: 'gesture', name: 'point', duration: 2.5 }] },
  { id: 'gesture.wave', group: 'gesture', name: '挥手', hint: '打招呼', seconds: 4, cue: [{ action: 'gesture', name: 'wave', duration: 2.5 }] },
  { id: 'gesture.open', group: 'gesture', name: '摊手', hint: '展开、递出', seconds: 4, cue: [{ action: 'gesture', name: 'open', duration: 2.5 }] },

  // —— 阶段体态：对话引擎给的五种状态 ——
  { id: 'phase.idle', group: 'phase', name: '待机', hint: '没人说话', seconds: 3, look: { phase: 'idle', level: 0 } },
  { id: 'phase.listening', group: 'phase', name: '聆听', hint: '在听，不出声', seconds: 3, look: { phase: 'listening', level: 0.05 } },
  { id: 'phase.thinking', group: 'phase', name: '思考', hint: '正在组织回答', seconds: 3, look: { phase: 'thinking', level: 0 } },
  { id: 'phase.speaking', group: 'phase', name: '说话', hint: '口型随电平变化', seconds: 4, look: { phase: 'speaking', level: 0.7 } },
  { id: 'phase.interrupted', group: 'phase', name: '被打断', hint: '急停', seconds: 3, look: { phase: 'interrupted', level: 0 } },

  // —— 走位：从站点到站点，包括两段现成的节目 ——
  { id: 'walk.center', group: 'walk', name: '回中心', hint: '主持位', seconds: 8, cue: [{ action: 'walk_center' }] },
  { id: 'walk.along.plus', group: 'walk', name: '向右走 3 米', hint: '沿走道，+s 方向', seconds: 8, cue: [{ action: 'arc_walk', mode: 'along', delta: 3 }] },
  { id: 'walk.along.minus', group: 'walk', name: '向左走 3 米', hint: '沿走道，-s 方向', seconds: 8, cue: [{ action: 'arc_walk', mode: 'along', delta: -3 }] },
  { id: 'walk.arc.zero', group: 'walk', name: '走到大屏正中', hint: '走道 s = 0', seconds: 8, cue: [{ action: 'arc_walk', mode: 'absolute', s: 0 }] },
  { id: 'walk.arc.right', group: 'walk', name: '走到右屏中区', hint: '走道 s ≈ +17.6', seconds: 10, cue: [{ action: 'arc_walk', mode: 'absolute', s: 17.6 }, { action: 'face', target: 'audience' }] },
  { id: 'walk.show', group: 'walk', name: '完整节目', hint: '走位 → 交流 → 指示 → 返回', seconds: 24, cue: SHOW_REHEARSAL },
  { id: 'walk.gait', group: 'walk', name: '步态专项', hint: '主持位 → 大屏左区', seconds: 10, cue: GAIT_REHEARSAL },

  // —— 机位：三档 ——
  { id: 'camera.wide', group: 'camera', name: '全景', hint: 'wide', seconds: 3, cue: [{ action: 'camera', target: 'wide' }] },
  { id: 'camera.ai', group: 'camera', name: '主播特写', hint: 'ai · 平视跟人', seconds: 3, cue: [{ action: 'camera', target: 'ai' }] },
  { id: 'camera.orbit', group: 'camera', name: '站位环视', hint: 'orbit · 走位时自动跟', seconds: 3, cue: [{ action: 'camera', target: 'orbit' }] },
]
