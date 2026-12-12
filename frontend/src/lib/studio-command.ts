// 命令边界：所有"让数字人做点什么"的指令都从这里进。
//
// 为什么需要它：数字人的动作有三个来源——DSH 的 SSE、外部 MCP 调用、排练面板。
// 以前每个来源各自写一遍"现在能不能动"的判断，散在组件的事件处理器里；
// 结果就是 MCP 拿到了 ok:true、而前端悄悄丢掉了指令（排练中 / 未开播）。
//
// 这里把"能不能动"收成一个纯函数：来源只说明自己是谁，策略只有一份。
// 不引 three、不引 Vue —— 它可以被 node 直接测，也可以在浏览器里用。

export type CommandSource = 'sse' | 'mcp' | 'cli' | 'rehearsal' | 'debug'

export type RejectReason = 'rehearsal' | 'not-live' | 'not-ready'

export interface GateContext {
  /** 舞台阶段：prep / live / paused / ended …（与 store 的 phase 一致）。 */
  phase: string
  /** 排练是否正在占用数字人。 */
  rehearsal: boolean
  /** 场景与数字人是否已就绪。 */
  ready: boolean
}

export interface GateDecision {
  ok: boolean
  reason: RejectReason | null
}

export function createGateContext(init: Partial<GateContext> = {}): GateContext {
  return {
    phase: init.phase ?? 'prep',
    rehearsal: init.rehearsal ?? false,
    ready: init.ready ?? true,
  }
}

/**
 * 策略（唯一一份）：
 *
 *   debug     永远放行——验收与标定需要绕过门禁，且只在 ?debug 下存在；
 *   rehearsal 排练面板自己就是占用者，只要场景就绪就放行；
 *   其余      （sse / mcp / cli）必须"已开播、没在排练、场景就绪"。
 *
 * 注意 sse 与 mcp 走同一套规则：外部调用不是特权通道，
 * 否则排练中一条 MCP 指令就能把数字人拽走。
 */
export function decide(source: CommandSource, ctx: GateContext): GateDecision {
  if (source === 'debug') return { ok: true, reason: null }
  if (!ctx.ready) return { ok: false, reason: 'not-ready' }
  if (source === 'rehearsal') return { ok: true, reason: null }
  if (ctx.rehearsal) return { ok: false, reason: 'rehearsal' }
  if (ctx.phase !== 'live') return { ok: false, reason: 'not-live' }
  return { ok: true, reason: null }
}

/** 拒绝原因给人看的一句话（回执与状态上报都用它，避免各处自造措辞）。 */
export function describeReject(reason: RejectReason | null): string {
  switch (reason) {
    case 'rehearsal': return '排练正在进行，动作指令被挡下'
    case 'not-live': return '当前不在直播阶段，动作指令被挡下'
    case 'not-ready': return '数字人还没就绪'
    default: return ''
  }
}

export interface CommandGate {
  readonly context: GateContext
  update(next: Partial<GateContext>): GateContext
  /** 只判断，不执行。 */
  check(source: CommandSource): GateDecision
  /**
   * 判断并执行：放行时执行 action 并返回它的返回值；拒绝时不执行。
   * 调用方拿 reason 决定是回报错误还是静默（UI 事件可以静默，MCP 必须回报）。
   */
  run<T>(source: CommandSource, action: () => T): { ok: boolean; reason: RejectReason | null; value?: T }
}

export function createCommandGate(init: Partial<GateContext> = {}): CommandGate {
  const context = createGateContext(init)
  return {
    context,
    update(next) {
      Object.assign(context, next)
      return context
    },
    check(source) {
      return decide(source, context)
    },
    run(source, action) {
      const verdict = decide(source, context)
      if (!verdict.ok) return { ok: false, reason: verdict.reason }
      return { ok: true, reason: null, value: action() }
    },
  }
}
