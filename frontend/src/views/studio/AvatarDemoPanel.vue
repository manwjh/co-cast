<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { DRILL_GROUPS, type Drill, type DrillGroupId } from '@/lib/studio-rehearsal'
import type { PerformanceAction } from '@/lib/studio-capabilities'

/**
 * 全动作演练：把数字人会的动作按组走一遍，方便坐着看完。
 *
 * 这个面板只负责「选哪一项、走多久」，真正驱动人物的是父组件的 onApply：
 * 表情/视线/体态直接写场景，走位/姿态/手势/机位进动作队列。
 */
const props = defineProps<{ drills: Drill[]; onApply: (drill: Drill) => void }>()
const emit = defineEmits<{ close: [] }>()

const index = ref(0)
const playing = ref(true)
const elapsed = ref(0)
let timer: ReturnType<typeof setInterval> | null = null

const current = computed<Drill>(() => props.drills[index.value] || props.drills[0])
const progress = computed(() => Math.min(100, (elapsed.value / Math.max(0.1, current.value.seconds)) * 100))

/** 只列当前目录里真有的组，避免空标签。 */
const tabs = computed(() => DRILL_GROUPS.filter((g) => props.drills.some((d) => d.group === g.id)))
const groupName = (id: DrillGroupId) => DRILL_GROUPS.find((g) => g.id === id)?.name || id
const groupItems = computed(() => props.drills
  .map((drill, i) => ({ drill, i }))
  .filter((item) => item.drill.group === current.value.group))

function describeAction(action: PerformanceAction): string {
  if (action.action === 'arc_walk') {
    return action.mode === 'along' ? `${action.delta ?? 0} m` : `s ${action.s ?? 0}`
  }
  if (action.action === 'gesture') return action.name || 'open'
  if (action.action === 'semantic') return action.semantic || 'stand'
  if (action.action === 'camera' || action.action === 'face') return action.target || ''
  if (action.action === 'wait') return `${action.duration ?? 1}s`
  return ''
}

/** 当前项参数：直接看这一帧到底给了人物什么值。 */
const fields = computed<[string, string][]>(() => {
  const drill = current.value
  if (drill.look) {
    const look = drill.look
    const out: [string, string][] = []
    if (look.mood) out.push(['MOOD', look.mood])
    if (look.head) out.push(['HEAD', look.head])
    if (look.arms !== undefined) out.push(['ARMS', look.arms.toFixed(2)])
    if (look.smile !== undefined) out.push(['SMILE', look.smile.toFixed(2)])
    if (look.brows !== undefined) out.push(['BROWS', look.brows.toFixed(2)])
    if (look.phase) out.push(['PHASE', look.phase])
    if (look.level !== undefined) out.push(['LEVEL', look.level.toFixed(2)])
    return out
  }
  return (drill.cue || []).map((action) => [action.action.toUpperCase(), describeAction(action)] as [string, string])
})

function apply() {
  const drill = current.value
  elapsed.value = 0
  if (drill) props.onApply(drill)
}

function next() {
  index.value = (index.value + 1) % props.drills.length
}

function previous() {
  index.value = (index.value - 1 + props.drills.length) % props.drills.length
}

function select(value: number) {
  index.value = value
}

function selectGroup(id: DrillGroupId) {
  const first = props.drills.findIndex((drill) => drill.group === id)
  if (first >= 0) index.value = first
}

watch(index, apply)

onMounted(() => {
  apply()
  timer = setInterval(() => {
    if (!playing.value) return
    elapsed.value += 0.1
    if (elapsed.value >= current.value.seconds) next()
  }, 100)
})

onUnmounted(() => {
  if (timer) clearInterval(timer)
})

defineExpose({ next, previous })
</script>

<template>
  <aside class="avatar-demo-panel interface-layer" aria-label="全动作演练">
    <header class="demo-head">
      <div><span>全动作演练</span><em>FULL ACTION DRILL</em></div>
      <button type="button" aria-label="关闭全动作演练" @click="emit('close')">×</button>
    </header>

    <nav class="demo-tabs" aria-label="动作分组">
      <button
        v-for="tab in tabs"
        :key="tab.id"
        type="button"
        :class="{ active: current.group === tab.id }"
        @click="selectGroup(tab.id)"
      >{{ tab.name }}</button>
    </nav>

    <section class="demo-current">
      <div class="demo-step-count">{{ String(index + 1).padStart(2, '0') }} / {{ String(drills.length).padStart(2, '0') }} · {{ groupName(current.group) }}</div>
      <h2>{{ current.name }}</h2>
      <p>{{ current.hint }}</p>
      <div class="demo-progress"><i :style="{ width: `${progress}%` }"></i></div>
      <div class="demo-fields">
        <span v-for="field in fields" :key="field[0]">{{ field[0] }} <b>{{ field[1] }}</b></span>
      </div>
    </section>

    <div class="demo-transport">
      <button type="button" @click="previous">← 上一项</button>
      <button class="play" type="button" @click="playing = !playing">{{ playing ? '暂停' : '继续' }}</button>
      <button type="button" @click="next">下一项 →</button>
    </div>

    <nav class="demo-step-list" aria-label="选择演示项目">
      <button v-for="item in groupItems" :key="item.drill.id" type="button" :class="{ active: item.i === index }" @click="select(item.i)">
        <span>{{ String(item.i + 1).padStart(2, '0') }}</span>{{ item.drill.name }}
      </button>
    </nav>
    <p class="demo-note">只在本机驱动人物，不调用 DSH，不影响真实直播状态。舞蹈在下面的暖场区单独跑。</p>
  </aside>
</template>
