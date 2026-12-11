import type { StudioShot } from '@/lib/studio-types'

/**
 * 机位导演：只保留手动切换 + 动作序列持锁。
 *
 * 自动导播（按语音/内容自己切 human / content / ai）已经删除：现在机位只有
 * wide / ai / orbit 三档，切不切由操作员、cue 或排练序列决定。这里不再有
 * 候选机位、优先级和最小保持时间。
 */
export function createStudioDirector(onChange: (shot: StudioShot) => void) {
  let focus: StudioShot = 'wide'
  let held = false

  return {
    get focus() {
      return focus
    },
    get held() {
      return held
    },
    /** 操作员/序列主动切机位：解除持锁并立即生效。 */
    manual(shot: StudioShot) {
      held = false
      focus = shot
      onChange(shot)
    },
    /**
     * 动作序列接管机位：只记账、不回调 onChange——调用方已经切过镜头，
     * 再回调一次会让相机抖两下；release() 之前手动切换仍可打断。
     */
    hold(shot: StudioShot) {
      held = true
      focus = shot
    },
    release() {
      held = false
    },
  }
}

export type StudioDirector = ReturnType<typeof createStudioDirector>
