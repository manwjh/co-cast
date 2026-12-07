// 场次状态 store：对齐 /__state 的 StageState，SSE 订阅 + HTTP 兜底刷新。
// 两路都写 state，但 HTTP 只补空、不覆盖更新的 SSE 快照（见 refresh 的 rev 判断）。

import { defineStore } from 'pinia'
import { ref } from 'vue'
import { api } from '@/api/http'
import { connectSse } from '@/api/sse'
import type { StageState, DirectorEvent } from '@/api/types'

export const useStageStore = defineStore('stage', () => {
  const state = ref<StageState | null>(null)
  const lastError = ref<string | null>(null)
  const director = ref<DirectorEvent | null>(null)

  async function refresh(): Promise<StageState | null> {
    try {
      const env = await api.getState()
      if (!env) return state.value
      // SSE 已经推到更新的 rev 时，HTTP 兜底的旧快照不许回退页面
      if (state.value && env.rev < (state.value.rev ?? 0)) return state.value
      state.value = { ...(state.value ?? {}), ...env.state, rev: env.rev } as StageState
      lastError.value = null
      return state.value
    } catch (e) {
      lastError.value = (e as Error).message
      return null
    }
  }

  /** 订阅 SSE（state 事件直接覆盖本地快照）。返回清理函数。 */
  function startSync(): () => void {
    return connectSse({
      state: (s) => {
        state.value = s
      },
      director: (e) => {
        director.value = e
      },
    })
  }

  return { state, lastError, director, refresh, startSync }
})
