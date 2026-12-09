<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import type { StudioSceneHandle } from '@/lib/studio-scene'
import type { AvatarGaze, AvatarMotion, AvatarPhase } from '@/lib/studio-avatar'

interface DemoStep {
  title: string
  description: string
  phase: AvatarPhase
  gaze: AvatarGaze
  level: number
  motion: AvatarMotion | null
  duration: number
}

const props = defineProps<{ scene: StudioSceneHandle | null }>()
const emit = defineEmits<{ close: [] }>()

const steps: DemoStep[] = [
  {
    title: '中性基线', description: '放松站姿、自然眨眼、轻微重心变化。', phase: 'listening', gaze: 'camera', level: 0, duration: 4.5,
    motion: { mood: 'neutral', head: 'neutral', arms: 0.2, smile: 0.08, brows: 0.03, reason: '中性基线' },
  },
  {
    title: '亲和 warm', description: '微笑、点头、手臂打开，适合接住话题。', phase: 'speaking', gaze: 'camera', level: 0.25, duration: 4.5,
    motion: { mood: 'warm', head: 'nod', arms: 0.45, smile: 0.75, brows: 0.15, reason: '亲和与点头' },
  },
  {
    title: '好奇 curious', description: '挑眉、歪头、视线和手势更有探索感。', phase: 'listening', gaze: 'camera', level: 0.1, duration: 4.5,
    motion: { mood: 'curious', head: 'tilt', arms: 0.45, smile: 0.2, brows: 0.85, reason: '好奇与挑眉' },
  },
  {
    title: '严肃 serious', description: '收起微笑和手势，姿态克制、稳定。', phase: 'listening', gaze: 'camera', level: 0.15, duration: 4.5,
    motion: { mood: 'serious', head: 'neutral', arms: 0.08, smile: 0, brows: 0.2, reason: '严肃与克制' },
  },
  {
    title: '兴奋 excited', description: '更高的眉毛、更大的手势与口型能量。', phase: 'speaking', gaze: 'camera', level: 0.85, duration: 4.5,
    motion: { mood: 'excited', head: 'nod', arms: 0.95, smile: 0.9, brows: 0.65, reason: '兴奋与展开' },
  },
  {
    title: '共情 empathetic', description: '柔和微笑、轻微点头和低幅度回应。', phase: 'listening', gaze: 'camera', level: 0.2, duration: 4.5,
    motion: { mood: 'empathetic', head: 'nod', arms: 0.28, smile: 0.5, brows: 0.25, reason: '共情与回应' },
  },
  {
    title: '思考状态', description: '进入思考姿态，眉部、肘部和头部共同变化。', phase: 'thinking', gaze: 'content', level: 0, duration: 4.5,
    motion: { mood: 'curious', head: 'tilt', arms: 0.25, smile: 0.1, brows: 0.8, reason: '思考与视线' },
  },
  {
    title: '高能量发言', description: '口型随输出能量变化，手势有进入、保持和收回。', phase: 'speaking', gaze: 'camera', level: 0.95, duration: 5.5,
    motion: { mood: 'excited', head: 'neutral', arms: 0.75, smile: 0.55, brows: 0.25, reason: '发言与口型' },
  },
  {
    title: '被打断', description: '快速进入打断姿态，随后自然恢复。', phase: 'interrupted', gaze: 'human', level: 0, duration: 4.5,
    motion: { mood: 'serious', head: 'shake', arms: 0.12, smile: 0, brows: 0.65, reason: '打断与摇头' },
  },
  {
    title: '看向人类', description: '头部和眼睛平滑转向人物视频墙。', phase: 'listening', gaze: 'human', level: 0.1, duration: 4.5,
    motion: { mood: 'warm', head: 'neutral', arms: 0.3, smile: 0.35, brows: 0.1, reason: '看向人类' },
  },
  {
    title: '看向内容', description: '头部和眼睛转向 Slide 或展示台。', phase: 'listening', gaze: 'content', level: 0.1, duration: 4.5,
    motion: { mood: 'curious', head: 'tilt', arms: 0.4, smile: 0.2, brows: 0.35, reason: '看向内容' },
  },
  {
    title: '自主行为', description: '无 DSH 指令时的情绪、眨眼、单眼眨眼和间歇手势。', phase: 'listening', gaze: 'camera', level: 0, duration: 7, motion: null,
  },
]

const index = ref(0)
const playing = ref(true)
const elapsed = ref(0)
let timer: ReturnType<typeof setInterval> | null = null
const current = computed(() => steps[index.value])
const progress = computed(() => Math.min(100, elapsed.value / current.value.duration * 100))

function apply() {
  const step = current.value
  props.scene?.setAvatarPhase(step.phase)
  props.scene?.setAvatarGaze(step.gaze)
  props.scene?.setAvatarLevel(step.level)
  props.scene?.setAvatarMotion(step.motion)
}

function next() {
  index.value = (index.value + 1) % steps.length
}

function previous() {
  index.value = (index.value - 1 + steps.length) % steps.length
}

function select(value: number) {
  index.value = value
}

watch(index, () => {
  elapsed.value = 0
  apply()
})

onMounted(() => {
  apply()
  timer = setInterval(() => {
    if (!playing.value) return
    elapsed.value += 0.1
    if (elapsed.value >= current.value.duration) next()
  }, 100)
})

onUnmounted(() => {
  if (timer) clearInterval(timer)
})
</script>

<template>
  <aside class="avatar-demo-panel interface-layer" aria-label="表情与动作排练">
    <header class="demo-head">
      <div><span>表情与动作排练</span><em>LOCAL REHEARSAL</em></div>
      <button type="button" aria-label="关闭动作排练" @click="emit('close')">×</button>
    </header>

    <section class="demo-current">
      <div class="demo-step-count">{{ String(index + 1).padStart(2, '0') }} / {{ String(steps.length).padStart(2, '0') }}</div>
      <h2>{{ current.title }}</h2>
      <p>{{ current.description }}</p>
      <div class="demo-progress"><i :style="{ width: `${progress}%` }"></i></div>
      <div class="demo-fields">
        <span>PHASE <b>{{ current.phase }}</b></span>
        <span>GAZE <b>{{ current.gaze }}</b></span>
        <span>MOOD <b>{{ current.motion?.mood || 'AUTONOMOUS' }}</b></span>
        <span>HEAD <b>{{ current.motion?.head || 'FREE' }}</b></span>
        <span>ARMS <b>{{ current.motion?.arms.toFixed(2) || 'FREE' }}</b></span>
        <span>ENERGY <b>{{ current.level.toFixed(2) }}</b></span>
      </div>
    </section>

    <div class="demo-transport">
      <button type="button" @click="previous">← 上一项</button>
      <button class="play" type="button" @click="playing = !playing">{{ playing ? '暂停' : '继续' }}</button>
      <button type="button" @click="next">下一项 →</button>
    </div>

    <nav class="demo-step-list" aria-label="选择演示项目">
      <button v-for="(step, i) in steps" :key="step.title" type="button" :class="{ active: index === i }" @click="select(i)">
        <span>{{ String(i + 1).padStart(2, '0') }}</span>{{ step.title }}
      </button>
    </nav>
    <p class="demo-note">只在本机驱动人物，不调用 DSH，不影响真实直播状态。</p>
  </aside>
</template>
