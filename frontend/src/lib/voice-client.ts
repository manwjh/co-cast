// 舞台页语音客户端：采集 / 播放 / AEC，浏览器原生能力。
// 从 voice-client.js 一比一迁移（语义不变，只加 TS 类型）。
//
// 三件事都在这一页完成：
//   1. 采集（浏览器 AEC，参考信号天然成立）
//   2. 播放（同一页放音，AEC3 才拿得到参考）
//   3. 上报播放状态（服务端据此关/开 VAD 的门）
//
// 播放必须在这一页：AEC 只能消掉「自己放出来的声音」，
// 一旦 TTS 从别的进程出声，参考信号就断了，回声必炸。

import type {
  AiDoneEvent,
  AiTextEvent,
  AsrEvent,
  BusyEvent,
  DirectiveEvent,
  MutedEvent,
  SubtitleEvent,
  TranslationEvent,
  TurnEvent,
} from '@/api/types'

const SR = 48000
const N_DOWN = 3
// 帧头常量必须和服务端 voice/mic.py 一致：magic / seq / flags。
const MIC_MAGIC = 0xa7
const MIC_FLAG_ZERO = 0x01

const WORKLET = `
  class Cap extends AudioWorkletProcessor {
    constructor(){ super(); this.n = 960; this.buf = new Float32Array(this.n); this.i = 0; }
    process(inputs){
      const ch = inputs[0] && inputs[0][0];
      if (!ch) return true;
      for (let k = 0; k < ch.length; k++){
        this.buf[this.i++] = ch[k];
        if (this.i === this.n){ this.port.postMessage(this.buf); this.buf = new Float32Array(this.n); this.i = 0; }
      }
      return true;
    }
  }
  registerProcessor('cap', Cap);`

const rmsF = (a: Float32Array | Int16Array): number => {
  let s = 0
  for (let i = 0; i < a.length; i++) s += a[i] * a[i]
  return Math.sqrt(s / a.length)
}

// ---------------------------------------------------------------- 上行增益
// 本机实测：内置麦克风 + 浏览器请求 AGC=true，送进 ASR 的中位电平仍只有
// -47 dBFS（正常说话应在 -20 左右）。差 25 dB 以上，云端 VAD 判不出人声。
// 这条链路是自己的，所以在这里补增益（做法刻意保守，详见 voice-client.js 原注释）。
const AGC_TARGET = 0.1 // -20 dBFS
const AGC_MAX = 31.6 // 30 dB
const AGC_FLOOR = 0.0018 // 约 -55 dBFS
const AGC_STEP = 0.008 // 每帧最多 0.07 dB

export interface Agc {
  apply(up: Int16Array, frameRms: number): number
  readonly gain: number
  readonly db: number
  readonly env: number
  reset(): void
}

export function makeAgc(): Agc {
  let env = 0
  let gain = 1
  return {
    apply(up, frameRms) {
      env = frameRms > env ? frameRms : env * 0.995 + frameRms * 0.005
      if (env > AGC_FLOOR) {
        const want = Math.min(AGC_MAX, Math.max(1, AGC_TARGET / env))
        const d = want - gain
        gain += d > 0 ? Math.min(d, AGC_STEP) : Math.max(d, -AGC_STEP)
        if (gain < 1) gain = 1
        else if (gain > AGC_MAX) gain = AGC_MAX
      }
      if (gain <= 1) return gain
      for (let i = 0; i < up.length; i++) {
        const v = up[i] * gain
        up[i] = v > 32767 ? 32767 : v < -32768 ? -32768 : v | 0
      }
      return gain
    },
    get gain() {
      return gain
    },
    get db() {
      return 20 * Math.log10(gain)
    },
    get env() {
      return env
    },
    reset() {
      env = 0
      gain = 1
    },
  }
}

// ---------------------------------------------------------------- 选项 / 返回

export interface VoiceClientOptions {
  wsUrl?: string
  bargeRatio?: number
  bargeEnabled?: boolean
  onSay?: (m: { text: string; [k: string]: unknown }) => void
  onHeard?: (m: unknown) => void
  onVad?: (m: unknown) => void
  onLog?: (m: string) => void
  onAiText?: (m: AiTextEvent) => void
  onAiDone?: (m: AiDoneEvent) => void
  onAsr?: (m: AsrEvent) => void
  onTurn?: (m: TurnEvent) => void
  onTranslation?: (m: TranslationEvent) => void
  onDirective?: (m: DirectiveEvent) => void
  onSubtitle?: (m: SubtitleEvent) => void
  onBusy?: (m: BusyEvent) => void
  onMic?: (on: boolean) => void
  onMuted?: (m: MutedEvent) => void
}

export interface VoiceClient {
  __setUpLevels: (arr: number[]) => void
  upLevels: () => number[]
  ambientLevels: () => number[]
  downLevels: () => number[]
  connected: () => boolean
  setMic: (on: boolean) => Promise<void>
  setAgc: (on: boolean) => void
  setRate: (r: number) => void
  start: () => Promise<boolean>
  stop: () => void
  speak: (text: string) => boolean
  interrupt: () => void
  device: () => string
  sayText: (text: string) => boolean
  frame: (blob: Blob) => void
  resume: () => void
  bytes: () => { got: number; played: number }
  readonly micRms: number
  readonly ambient: number
  readonly uplink: boolean
  readonly playing: boolean
  readonly ready: boolean
  readonly frames: number
  readonly state: string
}

export function createVoiceClient(opts: VoiceClientOptions = {}): VoiceClient {
  const o: Required<Pick<VoiceClientOptions, 'wsUrl' | 'bargeRatio' | 'bargeEnabled'>> &
    VoiceClientOptions = Object.assign(
    {
      wsUrl: (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws?role=stage',
      bargeRatio: 0.25,
      bargeEnabled: false,
    },
    opts,
  )

  let ctx: AudioContext | null = null
  let stream: MediaStream | null = null
  let ws: WebSocket | null = null
  let running = false
  let node: AudioWorkletNode | null = null
  let rate = 1
  let nextPlay = 0
  let playUntil = 0
  let spkLevel = 0
  let spkRms = 0 // 最近一帧下行播放的 RMS（观测台看喇叭响没响）
  let sources: AudioBufferSourceNode[] = []
  let lastReport = false
  let bargeHits = 0
  let bytes = 0

  const upLevels = new Array<number>(64).fill(0)
  let upIndex = 0
  const ambLevels = new Array<number>(64).fill(0)
  let ambIndex = 0
  const downLevels = new Array<number>(64).fill(0)
  let downIndex = 0
  let micOn = true
  let micRms = 0
  let frames = 0
  let micSeq = 0
  let micPosts = 0
  let micRawZero = 0
  let micUpZero = 0
  let micProbe = false
  let micUpRms = 0
  let micRawRms = 0
  let micPreRms = 0
  let isLeader = true
  const agc = makeAgc()
  let agcOn = true

  const log = (m: string) => {
    if (o.onLog) o.onLog(m)
  }

  function downsample(f: Float32Array): Int16Array {
    const out = new Int16Array(f.length / N_DOWN)
    for (let i = 0; i < out.length; i++) {
      const j = i * N_DOWN
      let s = (f[j] + f[j + 1] + f[j + 2]) / N_DOWN
      if (s > 1) s = 1
      else if (s < -1) s = -1
      out[i] = s * 32767
    }
    return out
  }

  const VIRTUAL_RE =
    /virtual|虚拟|TFFAudio|tranScreen|BlackHole|Soundflower|Loopback|Parrot|MAXHUB|VB-?Cable|Aggregate|聚合/i
  const BUILTIN_RE = /内置|Built-?in/i
  let deviceLabel = ''

  async function openMic(base: MediaTrackConstraints): Promise<MediaStream> {
    let list: MediaDeviceInfo[] = []
    try {
      list = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === 'audioinput')
    } catch {
      /* 拿不到列表就按默认开，下面还有一道兜底 */
    }
    const real = list.filter((d) => d.label && !VIRTUAL_RE.test(d.label))
    const want = real.find((d) => BUILTIN_RE.test(d.label)) || real[0] || null
    const audio = want ? Object.assign({}, base, { deviceId: { exact: want.deviceId } }) : base
    const st = await navigator.mediaDevices.getUserMedia({ audio })
    deviceLabel = st.getAudioTracks()[0].label || ''

    if (VIRTUAL_RE.test(deviceLabel)) {
      let alt: MediaDeviceInfo[] = []
      try {
        alt = (await navigator.mediaDevices.enumerateDevices()).filter(
          (d) => d.kind === 'audioinput' && d.label && !VIRTUAL_RE.test(d.label),
        )
      } catch {
        /* ignore */
      }
      const b = alt.find((d) => BUILTIN_RE.test(d.label)) || alt[0]
      if (b) {
        log('默认输入是虚拟设备（' + deviceLabel + '），改用 ' + b.label)
        try {
          st.getTracks().forEach((t) => t.stop())
        } catch {
          /* ignore */
        }
        const s2 = await navigator.mediaDevices.getUserMedia({
          audio: Object.assign({}, base, { deviceId: { exact: b.deviceId } }),
        })
        deviceLabel = s2.getAudioTracks()[0].label || b.label
        return s2
      }
      log('警告：只有虚拟输入设备（' + deviceLabel + '），可能整段静音')
    }
    return st
  }

  async function start(): Promise<boolean> {
    if (running) return true
    try {
      stream = await openMic({
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
        channelCount: 1,
        sampleRate: SR,
      })
    } catch (e) {
      log('麦克风打不开：' + (e as Error).message)
      return false
    }

    const track = stream.getAudioTracks()[0]
    const st: MediaTrackSettings = (track.getSettings && track.getSettings()) || {}
    log(
      '麦克风：' +
        (deviceLabel || '（未知）') +
        ' | AEC=' +
        (st.echoCancellation ? 'on' : 'off') +
        ' NS=' +
        (st.noiseSuppression ? 'on' : 'off') +
        ' AGC=' +
        (st.autoGainControl ? 'on' : 'off') +
        ' ' +
        (st.sampleRate || '?') +
        'Hz',
    )
    if (st.echoCancellation === false) log('警告：浏览器没开 AEC')

    ctx = new AudioContext({ sampleRate: SR })
    if (ctx.state === 'suspended') {
      try {
        await ctx.resume()
      } catch {
        /* ignore */
      }
    }

    const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }))
    await ctx.audioWorklet.addModule(url)
    node = new AudioWorkletNode(ctx, 'cap')

    node.port.onmessage = (ev: MessageEvent<Float32Array>) => {
      const f = ev.data
      frames++
      micRms = rmsF(f)
      const up = downsample(f)
      let sum = 0
      let rawSum = 0
      for (let i = 0; i < up.length; i++) {
        const v = up[i] / 32768
        sum += v * v
      }
      for (let i = 0; i < f.length; i++) rawSum += f[i] * f[i]
      let upRms = Math.sqrt(sum / up.length)
      const rawRms = Math.sqrt(rawSum / f.length)
      micPreRms = upRms
      if (agcOn) agc.apply(up, upRms)
      let sum2 = 0
      for (let i = 0; i < up.length; i++) {
        const v = up[i] / 32768
        sum2 += v * v
      }
      upRms = Math.sqrt(sum2 / up.length)
      micUpRms = upRms
      micRawRms = rawRms

      ambLevels[ambIndex] = Math.min(1, micPreRms * 8)
      ambIndex = (ambIndex + 1) % ambLevels.length
      if (micOn) {
        micPosts++
        if (rawRms === 0) micRawZero++
        if (upRms === 0) micUpZero++
      }
      if (ws && ws.readyState === 1 && micOn) {
        const buf = new Uint8Array(4 + up.byteLength)
        buf[0] = MIC_MAGIC
        buf[1] = micSeq & 0xff
        buf[2] = (micSeq >> 8) & 0xff
        buf[3] = upRms === 0 ? MIC_FLAG_ZERO : 0
        buf.set(new Uint8Array(up.buffer), 4)
        micSeq = (micSeq + 1) & 0xffff
        ws.send(buf.buffer)
        upLevels[upIndex] = Math.min(1, upRms * 8)
        upIndex = (upIndex + 1) % upLevels.length
      } else {
        upLevels[upIndex] = 0
        upIndex = (upIndex + 1) % upLevels.length
      }

      const playing = performance.now() < playUntil
      if (o.bargeEnabled && playing && spkLevel > 0.02) {
        bargeHits = micRms / spkLevel > o.bargeRatio ? bargeHits + 1 : 0
        if (bargeHits >= 6) {
          bargeHits = 0
          interrupt()
        }
      } else {
        bargeHits = 0
      }
    }

    const sink = ctx.createGain()
    sink.gain.value = 0
    ctx.createMediaStreamSource(stream).connect(node).connect(sink).connect(ctx.destination)

    connectWS()
    running = true
    return true
  }

  function connectWS() {
    ws = new WebSocket(o.wsUrl)
    ws.binaryType = 'arraybuffer'

    ws.onopen = () => {
      log('语音通道已连接')
      ws?.send(
        JSON.stringify({ type: 'config', echo: true, mic: 1, device: deviceLabel || '' }),
      )
    }
    ws.onclose = () => {
      log('语音通道断开，2 秒后重连')
      if (running) setTimeout(connectWS, 2000)
    }
    ws.onerror = () => log('语音通道出错')

    ws.onmessage = (ev: MessageEvent) => {
      if (typeof ev.data === 'string') {
        let m: { type?: string; [k: string]: unknown }
        try {
          m = JSON.parse(ev.data)
        } catch {
          return
        }
        const t = m.type
        if (t === 'vad' && o.onVad) o.onVad(m)
        else if (t === 'config_ack') micProbe = !!m.micProbe
        else if (t === 'role') {
          isLeader = !!m.leader
          if (!isLeader && running && micOn) {
            log('这一页只同步画面（另一页在跑），麦克风已关')
            setMic(false)
          }
        } else if (t === 'heard' && o.onHeard) o.onHeard(m)
        else if (t === 'say' && o.onSay) o.onSay(m as { text: string; [k: string]: unknown })
        else if (t === 'ai_text' && o.onAiText) o.onAiText(m as unknown as AiTextEvent)
        else if (t === 'ai_done' && o.onAiDone) o.onAiDone(m as unknown as AiDoneEvent)
        else if (t === 'asr' && o.onAsr) o.onAsr(m as unknown as AsrEvent)
        else if (t === 'translation' && o.onTranslation)
          o.onTranslation(m as unknown as TranslationEvent)
        else if (t === 'directive' && o.onDirective) o.onDirective(m as unknown as DirectiveEvent)
        else if (t === 'subtitle' && o.onSubtitle) o.onSubtitle(m as unknown as SubtitleEvent)
        else if (t === 'busy' && o.onBusy) o.onBusy(m as unknown as BusyEvent)
        else if (t === 'stop_play') stopPlayback(false)
        else if (t === 'mic') setMic(!!m.on)
        else if (t === 'agc') setAgc(!!m.on)
        else if (t === 'muted' && o.onMuted) o.onMuted(m as unknown as MutedEvent)
        else if (t === 'turn' && o.onTurn) o.onTurn(m as unknown as TurnEvent)
        else if (t === 'log') log(String(m.msg))
        return
      }
      playPCM(ev.data as ArrayBuffer)
    }
  }

  function playPCM(ab: ArrayBuffer) {
    if (!ctx) return
    if (ctx.state === 'suspended') {
      ctx.resume().catch(() => {})
    }
    const i16 = new Int16Array(ab)
    if (!i16.length) return
    bytes += ab.byteLength

    const buf = ctx.createBuffer(1, i16.length, SR)
    const ch = buf.getChannelData(0)
    for (let i = 0; i < i16.length; i++) ch[i] = i16[i] / 32768

    const src = ctx.createBufferSource()
    src.buffer = buf
    src.playbackRate.value = rate
    src.connect(ctx.destination)
    sources.push(src)
    src.onended = () => {
      sources = sources.filter((x) => x !== src)
    }

    const t = Math.max(ctx.currentTime + 0.06, nextPlay)
    src.start(t)
    nextPlay = t + buf.duration / rate
    playUntil = Math.max(
      playUntil,
      performance.now() + (t - ctx.currentTime + buf.duration / rate) * 1000,
    )
    const rms = rmsF(ch)
    spkLevel = Math.max(spkLevel, rms)
    spkRms = rms
    downLevels[downIndex] = Math.min(1, rms)
    downIndex = (downIndex + 1) % downLevels.length
  }

  function stopPlayback(notify?: boolean) {
    sources.forEach((s) => {
      try {
        s.stop()
      } catch {
        /* ignore */
      }
    })
    sources = []
    nextPlay = 0
    playUntil = 0
    spkLevel = 0
    lastReport = false
    downLevels.fill(0)
    if (notify !== false && ws && ws.readyState === 1) {
      ws.send(JSON.stringify({ type: 'play', state: 'end' }))
      ws.send(JSON.stringify({ type: 'interrupt', why: 'console' }))
    }
    log('已停止播放')
  }

  function interrupt() {
    sources.forEach((s) => {
      try {
        s.stop()
      } catch {
        /* ignore */
      }
    })
    sources = []
    nextPlay = 0
    playUntil = 0
    spkLevel = 0
    lastReport = false
    downLevels.fill(0)
    if (ws && ws.readyState === 1) {
      ws.send(JSON.stringify({ type: 'play', state: 'end' }))
      ws.send(JSON.stringify({ type: 'interrupt', why: 'barge' }))
    }
    log('被打断')
  }

  async function setMic(on: boolean) {
    micOn = !!on
    if (o.onMic) o.onMic(micOn)
    if (!micOn) {
      upLevels.fill(0)
      ambLevels.fill(0)
      if (stream) {
        stream.getTracks().forEach((t) => t.stop())
        stream = null
      }
      if (node) {
        try {
          node.disconnect()
        } catch {
          /* ignore */
        }
        node = null
      }
      running = false
      log('麦克风已关（不采集）')
    } else {
      await start()
      log('麦克风已开')
    }
  }

  function setAgc(on: boolean) {
    agcOn = !!on
    if (!agcOn) agc.reset()
    log('自动增益：' + (agcOn ? '开' : '关'))
  }

  function speak(text: string): boolean {
    if (!ws || ws.readyState !== 1) {
      log('语音通道没连上，这句话没有声音')
      return false
    }
    ws.send(JSON.stringify({ type: 'speak', text }))
    return true
  }

  let idleSince = 0
  let hbAt = 0
  setInterval(() => {
    if (!ws || ws.readyState !== 1) return
    const playing = performance.now() < playUntil
    if (playing) {
      idleSince = 0
      const remain = Math.max(0, Math.round(playUntil - performance.now())) + 400
      if (!lastReport || performance.now() - hbAt > 300) {
        lastReport = true
        hbAt = performance.now()
        ws.send(JSON.stringify({ type: 'play', state: 'start', ms: remain }))
      }
      return
    }
    if (!lastReport) return
    if (!idleSince) idleSince = performance.now()
    if (performance.now() - idleSince < 250) return
    lastReport = false
    idleSince = 0
    ws.send(JSON.stringify({ type: 'play', state: 'end' }))
  }, 100)

  let lastGainReport = -1
  setInterval(() => {
    if (!ws || ws.readyState !== 1) return
    const d = Math.round(agc.db * 10) / 10
    if (Math.abs(d - lastGainReport) < 0.5) return
    lastGainReport = d
    ws.send(JSON.stringify({ type: 'mic_gain', db: d }))
  }, 2000)

  // 电平链路观测：始终上报（不跟 debug 探针走），观测台靠它逐环节对照。
  // raw = AGC 前原始电平，up = AGC 后，spk = 下行播放。线性 RMS → dBFS。
  const toDb = (r: number) => {
    if (!(r > 0)) return null
    const db = 20 * Math.log10(r)
    return Math.round(Math.max(-60, Math.min(0, db)) * 10) / 10
  }
  setInterval(() => {
    if (!ws || ws.readyState !== 1) return
    ws.send(
      JSON.stringify({
        type: 'levels',
        raw: toDb(micRawRms),
        up: toDb(micUpRms),
        spk: toDb(spkRms),
      }),
    )
  }, 100)

  setInterval(() => {
    if (!micProbe || !ws || ws.readyState !== 1) return
    ws.send(
      JSON.stringify({
        type: 'mic_stat',
        posts: micPosts,
        zero: micUpZero,
        rawZero: micRawZero,
        rawRms: Math.round(micRawRms * 10000) / 10000,
        upRms: Math.round(micUpRms * 10000) / 10000,
        preRms: Math.round(micPreRms * 10000) / 10000,
        gainDb: Math.round(agc.db * 10) / 10,
        seq: micSeq,
        device: deviceLabel || '',
      }),
    )
  }, 2000)

  let playedBytes = 0
  setInterval(() => {
    if (!ws || ws.readyState !== 1) return
    ws.send(
      JSON.stringify({
        type: 'player',
        ctx: ctx ? ctx.state : 'none',
        bytes,
        played: playedBytes,
        playing: performance.now() < playUntil,
      }),
    )
  }, 3000)

  const resume = () => {
    if (ctx && ctx.state === 'suspended') ctx.resume().catch(() => {})
  }
  window.addEventListener('pointerdown', resume, { once: false })

  return {
    __setUpLevels: (arr: number[]) => {
      for (let i = 0; i < upLevels.length; i++) upLevels[i] = arr[i % arr.length] || 0
    },
    upLevels: () => {
      const out = new Array<number>(upLevels.length)
      for (let i = 0; i < upLevels.length; i++) out[i] = upLevels[(upIndex + i) % upLevels.length]
      return out
    },
    ambientLevels: () => {
      const out = new Array<number>(ambLevels.length)
      for (let i = 0; i < ambLevels.length; i++)
        out[i] = ambLevels[(ambIndex + i) % ambLevels.length]
      return out
    },
    downLevels: () => {
      const out = new Array<number>(downLevels.length)
      for (let i = 0; i < downLevels.length; i++)
        out[i] = downLevels[(downIndex + i) % downLevels.length]
      return out
    },
    connected: () => !!(ws && ws.readyState === 1),
    setMic: (on: boolean) => setMic(on),
    setAgc: (on: boolean) => setAgc(on),
    setRate: (r: number) => {
      rate = Math.max(0.75, Math.min(1.4, Number(r) || 1))
    },
    start,
    stop: () => {
      running = false
      if (ws) {
        try {
          ws.close()
        } catch {
          /* ignore */
        }
        ws = null
      }
      if (stream) {
        stream.getTracks().forEach((t) => t.stop())
        stream = null
      }
      if (ctx) {
        ctx.close()
        ctx = null
      }
    },
    speak,
    interrupt,
    device: () => deviceLabel,
    sayText: (text: string) => {
      if (!ws || ws.readyState !== 1 || !text) return false
      ws.send(JSON.stringify({ type: 'user_text', text }))
      return true
    },
    frame: (blob: Blob) => {
      if (!ws || ws.readyState !== 1) return
      blob
        .arrayBuffer()
        .then((buf) => {
          const u8 = new Uint8Array(buf)
          let bin = ''
          for (let i = 0; i < u8.length; i++) bin += String.fromCharCode(u8[i])
          ws?.send(JSON.stringify({ type: 'frame', data: btoa(bin) }))
        })
        .catch(() => {})
    },
    resume,
    bytes: () => ({ got: bytes, played: playedBytes }),
    get micRms() {
      return micRms
    },
    get ambient() {
      return micPreRms
    },
    get uplink() {
      return !!(running && ws && ws.readyState === 1 && micOn)
    },
    get playing() {
      return performance.now() < playUntil
    },
    get ready() {
      return !!(running && ws && ws.readyState === 1)
    },
    get frames() {
      return frames
    },
    get state() {
      return ctx ? ctx.state : 'none'
    },
  }
}
