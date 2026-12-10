// 头部跟随：所有头部输入（DSH 动作、自主情绪、阶段姿态、视线、转身侧倾）先在
// studio-avatar 里合成一个「目标角」，再由这里的一阶跟随器把实际头角带过去。
//
// 为什么要这一层：目标角是阶跃的——动作导演下发 motion 的那一帧，摇头/歪头/情绪
// 倾角是瞬间出现的；motion 退出、阶段切换、自主情绪被动作接管时，原来的偏置又是
// 瞬间消失的。头如果直接吃目标角，就会在单帧里甩出去（实测最大 8.6°/帧），看起来
// 就是「头猛抖一下」。真人头有质量：同样的目标变化，会花 0.2~0.4s 转过去。
//
// 时间常数取 1/14 s（约 71ms）：0.7Hz 的点头/摇头仍有 0.95 增益，文字上的「急」
// 动作还在；但 8.6° 的阶跃单帧最多只走 1.8°，不再是一帧甩到位。
//
// 纯逻辑、零运行时依赖（单测编译后直接跑）。

/** 一阶跟随的收敛速度（1/s）。越大越紧跟，越小越「重」。 */
export const HEAD_FOLLOW_LAMBDA = 14

/** 头部三轴偏移（弧度）：nod 低头/抬头，turn 转头，tilt 歪头。 */
export interface HeadAngles {
  nod: number
  turn: number
  tilt: number
}

export interface HeadFollow {
  /** 推进 delta 秒，返回这一帧的实际头角（新对象，调用方可直接拿去算欧拉角）。 */
  update: (delta: number, target: HeadAngles) => HeadAngles
  /** 当前实际头角（不推进）。 */
  get: () => HeadAngles
  /** 立即归零（换模型/重挂载时用）。 */
  reset: () => void
}

export function createHeadFollow(lambda: number = HEAD_FOLLOW_LAMBDA): HeadFollow {
  const rate = Number.isFinite(lambda) && lambda > 0 ? lambda : HEAD_FOLLOW_LAMBDA
  let shown: HeadAngles = { nod: 0, turn: 0, tilt: 0 }

  function update(delta: number, target: HeadAngles): HeadAngles {
    // 指数跟随：delta 再大也不会过冲；卡帧后补一帧也不会瞬移到位。
    const k = 1 - Math.exp(-rate * Math.max(0, delta))
    shown = {
      nod: shown.nod + (target.nod - shown.nod) * k,
      turn: shown.turn + (target.turn - shown.turn) * k,
      tilt: shown.tilt + (target.tilt - shown.tilt) * k,
    }
    return { ...shown }
  }

  return {
    update,
    get: () => ({ ...shown }),
    reset: () => { shown = { nod: 0, turn: 0, tilt: 0 } },
  }
}
