// 语音状态 composable：把 voice-client 的命令式回调转成响应式状态。
// 只承接「低频事件」（文字 / 转录 / 遮罩 / 字幕 / 提示），
// 高频电平仍由 audio-display 直接读 client 的电平表，不进这里。
//
// 路由：聆听转录、主播字幕（talk）、准备阶段导演流式回复、
// 思考/说话在场感模式切换。

import { onScopeDispose, ref, watch, type Ref } from 'vue'
import { createVoiceClient, type VoiceClient } from '@/lib/voice-client'
import type { PresenceMode } from '@/lib/presence'
import { useStageStore } from '@/stores/stage'

export interface TranscriptLine {
  text: string
  tr: string
  trPending: boolean
  dir: 'en2zh' | 'zh2en'
  who: string | null
  label: string
  known: boolean
}

export interface VoiceState {
  client: VoiceClient
  aiText: Ref<string>
  thinking: Ref<boolean>
  transcript: Ref<TranscriptLine[]>
  transcriptLive: Ref<string>
  transcriptLiveLabel: Ref<string>
  busy: Ref<boolean>
  busyText: Ref<string>
  /** 过程卡：步骤、当前步、脚注、起始时刻（做计时用）。mode=open 走开播过渡页。 */
  busyMode: Ref<string>
  busySteps: Ref<string[]>
  busyStep: Ref<number>
  busyNote: Ref<string>
  busySince: Ref<number>
  subtitle: Ref<string>
  micOn: Ref<boolean>
  linkOk: Ref<boolean>
  micError: Ref<string>
  leader: Ref<boolean | null>
  muted: Ref<boolean>
  sysChip: Ref<{ label: string; state: string; transient?: boolean } | null>
  /** 拾音电平过低（服务端判定）：只驱动名签旁那颗点的颜色，不生成文案。 */
  micLow: Ref<boolean>
  /** 控制台窗口吃一条系统文案（SSE）；直播前台不调。 */
  applyDirective: (m: { label?: string; state?: string; name?: string }) => void
  waveMode: Ref<PresenceMode>
  // talk 模式：主播说话的字幕
  hostCaption: Ref<string>
  hostCaptionOn: Ref<boolean>
  // 字幕是否处于「识别中」（ASR partial 草稿，还没定稿）
  hostCaptionPending: Ref<boolean>
  // prep 阶段：导演流式回复（对词窗里逐字长出来）
  prepStream: Ref<string>
  prepStreamOn: Ref<boolean>
  start: () => Promise<boolean>
}

export function useVoice(isControl: boolean): VoiceState {
  const store = useStageStore()

  const aiText = ref('')
  const thinking = ref(false)
  const transcript = ref<TranscriptLine[]>([])
  const transcriptLive = ref('')
  const transcriptLiveLabel = ref('')
  const busy = ref(false)
  const busyText = ref('正在准备')
  const busyMode = ref('')
  const busySteps = ref<string[]>([])
  const busyStep = ref(0)
  const busyNote = ref('')
  const busySince = ref(0)
  const subtitle = ref('')
  const micOn = ref(true)
  const linkOk = ref(false)
  const micError = ref('')
  const leader = ref<boolean | null>(null)
  const muted = ref(false)
  const sysChip = ref<{ label: string; state: string; transient?: boolean } | null>(null)
  // 拾音电平过低：只用来给王哥名签旁那颗点换颜色，不生成任何文案。
  const micLow = ref(false)
  const waveMode = ref<PresenceMode>('idle')
  const hostCaption = ref('')
  const hostCaptionOn = ref(false)
  const hostCaptionPending = ref(false)
  const prepStream = ref('')
  const prepStreamOn = ref(false)

  const studio = () => store.state?.studio ?? 'talk'
  const phase = () => store.state?.phase ?? 'prep'
  const scene = () => store.state?.scene ?? 'blank'
  const translateDir = () => store.state?.translateDir ?? 'en2zh'

  // 闭环：muted 唯一真源是 state.json（服务端只在 /__mute 里写它，不发 WS
  // `muted` 消息）。这里直接订阅 state。
  watch(
    () => store.state?.muted,
    (v) => {
      muted.value = !!v
    },
  )

  watch(
    () => store.state?.phase,
    (next, previous) => {
      if (next === previous) return
      if (next === 'prep' || (next === 'live' && previous === 'prep')) {
        aiText.value = ''
        thinking.value = false
        hostCaption.value = ''
        hostCaptionOn.value = false
        hostCaptionPending.value = false
        prepStream.value = ''
        prepStreamOn.value = false
      }
    },
  )

  let hostCaptionTimer: ReturnType<typeof setTimeout> | null = null
  let chipTimer: ReturnType<typeof setTimeout> | null = null
  let decideTimer: ReturnType<typeof setTimeout> | null = null
  let interruptTimer: ReturnType<typeof setTimeout> | null = null
  let proactiveTimer: ReturnType<typeof setTimeout> | null = null

  onScopeDispose(() => {
    for (const t of [
      hostCaptionTimer,
      chipTimer,
      decideTimer,
      interruptTimer,
      proactiveTimer,
    ]) {
      if (t) clearTimeout(t)
    }
  })

  // 控制台窗口的一条系统文案（设备 / 回执 / 节目状态）。
  // 直播前台不调它：那儿的「状态」是名签旁的点、画面的明暗和整屏遮罩。
  function applyChip(m: { label?: string; state?: string; name?: string }) {
    if (!m.label || m.state === 'off') {
      sysChip.value = null
      return
    }
    sysChip.value = { label: m.label, state: m.state === 'bad' ? 'bad' : 'on' }
    if (chipTimer) clearTimeout(chipTimer)
    if (m.state === 'bad' || m.name === 'note') {
      chipTimer = setTimeout(() => (sysChip.value = null), 2600)
    }
  }

  function showHostCaption(text: string, final: boolean) {
    hostCaption.value = text
    hostCaptionOn.value = true
    hostCaptionPending.value = !final
    if (hostCaptionTimer) clearTimeout(hostCaptionTimer)
    // 同台（dual）：定稿后持续显示（由 onTurn 收起），完整呈现识别过程；
    // 其他版面保持原行为——定稿 5 秒后淡出。
    if (final && scene() !== 'dual') {
      hostCaptionTimer = setTimeout(() => {
        if (hostCaption.value === text) hostCaptionOn.value = false
      }, 5000)
    }
  }

  function renderTranscript(text: string, final: boolean, m: { who?: string | null; known?: boolean; label?: string }) {
    const who = m.who ? m.who : null
    const known = !!m.known
    const label = m.label || (known ? who || '' : '现场')
    if (final) {
      if (text && text.trim()) {
        const line: TranscriptLine = {
          text: text.trim(),
          tr: '',
          trPending: false,
          dir: translateDir(),
          who,
          label,
          known,
        }
        transcript.value.push(line)
        if (transcript.value.length > 40) transcript.value.shift()
        transcriptLive.value = ''
        transcriptLiveLabel.value = ''
      }
    } else {
      transcriptLive.value = text
      transcriptLiveLabel.value = label
    }
  }

  const client = createVoiceClient({
    onAsr: (m) => {
      if (studio() === 'listen') {
        if (m.filler) return
        renderTranscript(m.text, m.final, m)
        return
      }
      if (m.filler) return
      // 感知优化：转写一被服务端定稿就进入「在想」，不等开轮。
      // 真实链路里 ASR 定稿 → 服务端开轮要 2s，这段时间先给「在想」反馈；
      // 服务端判 none 时 onDecide / onPhase(listening) 会把状态收回聆听。
      if (m.final && m.text && !muted.value) waveMode.value = 'think'
      // talk 模式：主播的话进他自己的方框（字幕），不进 AI 面板
      if (m.text) showHostCaption(m.text, m.final)
    },
    onTurn: (m) => {
      if (studio() === 'listen') return
      if (!m || m.state !== 'start') return
      aiText.value = ''
      thinking.value = true
      // 主动递话/自述：先闪一下 proactive，再进入 think。应答则直接 think。
      if (m.reason === 'proactive') {
        waveMode.value = 'proactive'
        if (proactiveTimer) clearTimeout(proactiveTimer)
        proactiveTimer = setTimeout(() => {
          if (waveMode.value === 'proactive') waveMode.value = 'think'
        }, 900)
      } else {
        waveMode.value = 'think'
      }
      // 同台：AI 开始接话，收起主播字幕（识别过程文本已完成使命）
      if (scene() === 'dual') hostCaptionOn.value = false
    },
    onInterrupted: () => {
      if (studio() === 'listen') return
      // 王哥打断了她：一记短促的「呛了一下」，再回到聆听。
      waveMode.value = 'interrupted'
      if (interruptTimer) clearTimeout(interruptTimer)
      interruptTimer = setTimeout(() => {
        if (waveMode.value === 'interrupted') waveMode.value = 'listen'
      }, 800)
    },
    onPhase: (m) => {
      if (studio() === 'listen') return
      // 引擎语义相位直接驱动头像：awaiting=求助导演查资料，
      // listening=回到聆听（同时兜底「开了轮但判 none」时 think 卡住的情况）。
      // responding 已由 turn(start)→think 覆盖，这里不重复抢。
      if (m.phase === 'awaiting') {
        waveMode.value = 'delegate'
      } else if (m.phase === 'listening') {
        waveMode.value = 'listen'
      }
    },
    onDecide: (m) => {
      if (studio() === 'listen' || m.state !== 'none') return
      // 「听了、想了、决定不接话」：闪一下 decide，再回到聆听。
      waveMode.value = 'decide'
      if (decideTimer) clearTimeout(decideTimer)
      decideTimer = setTimeout(() => {
        if (waveMode.value === 'decide') waveMode.value = 'listen'
      }, 1400)
    },
    onTranslation: (m) => {
      const line = transcript.value[transcript.value.length - 1]
      if (!line) return
      line.dir = translateDir()
      if (m.final) {
        line.tr = (line.tr || '').trim()
        line.trPending = false
      } else {
        line.tr = (line.tr || '') + (m.text || '')
      }
    },
    onAiText: (m) => {
      if (muted.value || studio() === 'listen') return
      if (phase() === 'prep') {
        // 准备阶段：边到边显示导演的回复，不能等 ai_done
        prepStream.value += m.text || ''
        prepStreamOn.value = true
        return
      }
      aiText.value += m.text
      thinking.value = false
      waveMode.value = 'speak'
    },
    onAiCut: (m) => {
      // 只保留服务端确认“已播”的前缀，避免页面上出现她没说完的字。
      if (muted.value || studio() === 'listen') return
      const text = m.text || ''
      if (phase() === 'prep') prepStream.value = text
      else aiText.value = text
      thinking.value = false
    },
    onAiDone: (m) => {
      if (studio() === 'listen') return
      if (phase() === 'prep') {
        // 导演这轮回完：流式文本收尾（正式行由 /__prep 轮询带回来，别叠两份）
        prepStream.value = ''
        prepStreamOn.value = false
      }
      if (m && m.empty) {
        aiText.value = ''
        thinking.value = false
        waveMode.value = 'listen'
        return
      }
      waveMode.value = 'listen'
      // 主播的字幕框在她答完后再留 2.5 秒收掉（同台已在 onTurn 收起，这里不再重复）
      if (scene() !== 'dual') {
        if (hostCaptionTimer) clearTimeout(hostCaptionTimer)
        hostCaptionTimer = setTimeout(() => (hostCaptionOn.value = false), 2500)
      }
    },
    onBusy: (m) => {
      busy.value = !!m.on
      if (m.on && m.text) busyText.value = m.text
      if (m.on) {
        // 有步骤就是一卡「过程」，没步骤还是老样子：一个转圈 + 一句话。
        busyMode.value = m.mode || ''
        busySteps.value = m.steps || []
        busyStep.value = Math.max(0, Number(m.step) || 0)
        busyNote.value = m.note || ''
        busySince.value = busySteps.value.length ? Date.now() : 0
      } else {
        busyNote.value = ''
      }
    },
    onSubtitle: (m) => {
      subtitle.value = m.text || ''
    },
    onLink: (on) => {
      linkOk.value = on
      if (!on) {
        // WS 断线期间不会再收到 busy:false；不清会永久锁住对词屏/开播按钮。
        busy.value = false
        busyText.value = ''
        busyMode.value = ''
        busySteps.value = []
        busyStep.value = 0
        busyNote.value = ''
        busySince.value = 0
      }
    },
    onMicError: (message) => {
      micError.value = message
    },
    onRole: (isLeader) => {
      leader.value = isLeader
    },
    onMic: (on) => {
      micOn.value = on
      if (on) micError.value = ''
      // 麦关着就没有「电平低」这回事，别让点停在琥珀色上。
      if (!on) micLow.value = false
    },
    onDirective: (m) => {
      // 电平过低是「拾音状态」，不是一句文案：它只负责把名签旁那颗点点成琥珀。
      if (m.name === 'mic') micLow.value = m.state === 'bad'
      // 系统文案只给控制台窗口：直播前台是观众看的画面，状态由人、画面和
      // 整屏遮罩表达，不在角上贴设备话（见 docs/architecture.md 的版面分工）。
      if (!isControl) return
      applyChip(m)
    },
    onLog: (m) => {
      console.info('[voice]', m)
    },
  })

  const start = () => {
    if (isControl) return Promise.resolve(false)
    return client.start()
  }

  return {
    client,
    aiText,
    thinking,
    transcript,
    transcriptLive,
    transcriptLiveLabel,
    busy,
    busyText,
    busyMode,
    busySteps,
    busyStep,
    busyNote,
    busySince,
    subtitle,
    micOn,
    linkOk,
    micError,
    leader,
    muted,
    sysChip,
    micLow,
    applyDirective: applyChip,
    waveMode,
    hostCaption,
    hostCaptionOn,
    hostCaptionPending,
    prepStream,
    prepStreamOn,
    start,
  }
}
