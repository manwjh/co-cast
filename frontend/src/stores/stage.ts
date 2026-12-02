// 场次状态 store：对齐 /__state 的 StageState，SSE 订阅 + HTTP 兜底刷新。

import { defineStore } from 'pinia'
import { ref } from 'vue'
import { api } from '@/api/http'
import { connectSse } from '@/api/sse'
import type { StageState } from '@/api/types'

export const useStageStore = defineStore('stage', () => {
  const state = ref<StageState | null>(null)
  const lastError = ref<string | null>(null)
  const live = ref(false)

  async function refresh(): Promise<StageState | null> {
    try {
      state.value = await api.getState()
      lastError.value = null
      return state.value
    } catch (e) {
      lastError.value = (e as Error).message
      return null
    }
  }

  /** 订阅 SSE（state 事件直接覆盖本地快照）。返回清理函数。 */
  function startSync(): () => void {
    const offSse = connectSse({
      state: (s) => {
        live.value = true
        state.value = s
      },
    })
    return offSse
  }

  return { state, lastError, live, refresh, startSync }
})
