// 舞台页语音客户端：采集 / 播放 / AEC，全部用浏览器原生能力。
// 根目录 voice-client.js 是 tools/probe_mic.py 专用的探针版，两者互不引用；
// 音频约束必须一致（AEC 开、AGC 关，增益在服务端），否则探针量到的是另一条链。
//
// 三件事都在这一页完成：
//   1. 采集（浏览器 AEC，参考信号天然成立）
//   2. 播放（同一页放音，AEC3 才拿得到参考）
//   3. 上报播放状态（服务端据此关/开 VAD 的门）
//
// 播放必须在这一页：AEC 只能消掉「自己放出来的声音」，
// 一旦 TTS 从别的进程出声，参考信号就断了，回声必炸。

import type {
  AiCutEvent,
  AiDoneEvent,
  AiTextEvent,
  AsrEvent,
  BusyEvent,
  DecideEvent,
  DirectiveEvent,
  InterruptedEvent,
  PhaseEvent,
  SubtitleEvent,
  TranslationEvent,
  TurnEvent,
} from '@/api/types'

const SR = 48000
const N_DOWN = 3
// 帧头常量必须和服务端 app/audio/mic.py 一致：magic / seq / flags。
const MIC_MAGIC = 0xa7
const MIC_FLAG_ZERO = 0x01
// 帧头 v2：magic/seq/flags 后面加 4 字节采集时刻（页面 monotonic 毫秒）。
// 服务端首帧对齐到全场时钟，VAD 段落就能落到「第几毫秒到第几毫秒」。
const MIC_HDR = 8

// 同一个标签页内保持稳定：服务端据此区分「同一页断线重连」和「第二个标签页」。
// 重连时带同一个 cid，服务端可以直接把 leader 接过去；否则新连接会被当成
// 第二页、收到 role:false 后把自己静音 —— 那是「麦开一次关一次就失声」的根因之一。
const CLIENT_ID = (() => {
  try {
    const k = 'live.clientId'
    let v = sessionStorage.getItem(k)
    if (!v) {
      v =
        (crypto as Crypto & { randomUUID?: () => string }).randomUUID?.() ||
        'c-' + Math.random().toString(36).slice(2) + Date.now().toString(36)
      sessionStorage.setItem(k, v)
    }
    return v
  } catch {
    return 'c-' + Math.random().toString(36).slice(2)
  }
})()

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

// ---------------------------------------------------------------- 上行增益说明
// 软件 AGC 已从浏览器移到服务端 app/audio/enhance.py（Agc 类），并放在 silero
// VAD 之后、谱减之前 —— 「VAD 放 AGC 前」：silero 在原始信号上判人声，
// 再 gate 增益，底噪不会被放大成人声。
//
// 浏览器这边只保留 AEC + NS，系统 autoGainControl 关掉；服务端拿到的 PCM
// 已经是「AEC/NS 之后、任何增益之前」的信号。注意 NS 仍然是浏览器黑盒，
// 所以客户端上报的 raw 电平是**过完 NS 的**，不是麦克风裸信号 —— 归因时
// 别把服务端谱减的功劳和 NS 的功劳混在一起。

// ---------------------------------------------------------------- 选项 / 返回

export interface VoiceClientOptions {
  wsUrl?: string
  // 浏览器 NS。默认开；`?ns=0` 可关，用来 A/B「NS 对 ASR 到底有没有帮助」。
  noiseSuppression?: boolean
  onSay?: (m: { text: string; [k: string]: unknown }) => void
  onHeard?: (m: unknown) => void
  onVad?: (m: unknown) => void
  onLog?: (m: string) => void
  onAiText?: (m: AiTextEvent) => void
  onAiCut?: (m: AiCutEvent) => void
  onAiDone?: (m: AiDoneEvent) => void
  onAsr?: (m: AsrEvent) => void
  onTurn?: (m: TurnEvent) => void
  onPhase?: (m: PhaseEvent) => void
  onDecide?: (m: DecideEvent) => void
  onInterrupted?: (m: InterruptedEvent) => void
  onTranslation?: (m: TranslationEvent) => void
  onDirective?: (m: DirectiveEvent) => void
  onSubtitle?: (m: SubtitleEvent) => void
  onBusy?: (m: BusyEvent) => void
  onMic?: (on: boolean) => void
  onLink?: (on: boolean) => void
  onMicError?: (message: string) => void
  onRole?: (leader: boolean) => void
}

export interface VoiceClient {
  __setUpLevels: (arr: number[]) => void
  upLevels: () => number[]
  ambientLevels: () => number[]
  downLevels: () => number[]
  connected: () => boolean
  setMic: (on: boolean) => Promise<void>
  /** 导演台点名的音源（label）：下一次开麦按它挑，刷新后由页面先喂进来。 */
  setDevice: (label: string) => void
  setRate: (r: number) => void
  start: () => Promise<boolean>
  retry: () => Promise<boolean>
  reconnect: () => void
  stop: () => void
  stopPlayback: () => void
  speak: (text: string) => boolean
  device: () => string
  sayText: (text: string) => boolean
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
  const withCid = (u: string): string =>
    /[?&]cid=/.test(u) ? u : u + (u.includes('?') ? '&' : '?') + 'cid=' + encodeURIComponent(CLIENT_ID)
  const o: Required<Pick<VoiceClientOptions, 'wsUrl'>> &
    VoiceClientOptions = Object.assign(
    {
      wsUrl: (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws?role=stage',
      noiseSuppression: new URLSearchParams(location.search).get('ns') !== '0',
    },
    opts,
  )
  o.wsUrl = withCid(o.wsUrl)

  let ctx: AudioContext | null = null
  let stream: MediaStream | null = null
  let ws: WebSocket | null = null
  let running = false
  let isLeader = true
  let micCommandOff = false
  let node: AudioWorkletNode | null = null
  let rate = 1
  let nextPlay = 0
  let playUntil = 0
  let spkRms = 0 // 最近一帧下行播放的 RMS（观测台看喇叭响没响）
  let sources: AudioBufferSourceNode[] = []
  // 已排程但还没播完的字节数。played 只有在 onended / stop 时才累加，
  // 这样 /__health 的 got-played 才是真的下行积压，而不是 0。
  const pending = new Map<AudioBufferSourceNode, number>()
  let lastReport = false
  let bytes = 0
  let playedBytes = 0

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
  let started = false
  let workletP: Promise<void> | null = null
  let startP: Promise<boolean> | null = null
  // 启动代次：stop()/关麦会让在途的 doStart() 作废，避免它结束后又把采集打开。
  let runGen = 0
  let micGen = 0
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null
  // 浏览器实际授予的音频处理能力。上报给服务端，归因时才能分清
  // 「服务端压掉了」和「浏览器 NS 已经先动过手」。
  let devCaps: { aec: boolean | null; ns: boolean | null; agc: boolean | null } = {
    aec: null,
    ns: null,
    agc: null,
  }
  const timers: ReturnType<typeof setInterval>[] = []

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
  // 导演台点名的设备：开了就压过「USB 优先」那套自动挑法。
  // 人一旦明确选过，就别再替他猜。
  let deviceWant = ''

  async function openMic(base: MediaTrackConstraints): Promise<{ stream: MediaStream; label: string }> {
    let list: MediaDeviceInfo[] = []
    try {
      list = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === 'audioinput')
    } catch {
      /* 拿不到列表就按默认开，下面还有一道兜底 */
    }
    const real = list.filter((d) => d.label && !VIRTUAL_RE.test(d.label))
    // 点名优先（虚拟设备也允许：用户知道自己要什么）。
    const picked = deviceWant ? list.find((d) => d.label === deviceWant) : undefined
    let want = picked
    if (!want) {
      // 优先 USB / 外接麦：内置麦在 macOS 里永远存在，硬选内置会让插上的 USB 麦白插。
      const usb = real.find((d) => /usb/i.test(d.label))
      const external = real.find((d) => !BUILTIN_RE.test(d.label))
      want = usb || external
        || real.find((d) => BUILTIN_RE.test(d.label)) || real[0] || null
    }
    const audio = want ? Object.assign({}, base, { deviceId: { exact: want.deviceId } }) : base
    const st = await navigator.mediaDevices.getUserMedia({ audio })
    const label = st.getAudioTracks()[0].label || ''

    // 自动挑到虚拟声卡才换内置：导演台点过名就是人做的决定，虚拟设备也照开
    // （外部音源/直播机常常就是一条虚拟线），不能再替他换成内置。
    if (!picked && VIRTUAL_RE.test(label)) {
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
        log('默认输入是虚拟设备（' + label + '），改用 ' + b.label)
        try {
          st.getTracks().forEach((t) => t.stop())
        } catch {
          /* ignore */
        }
        const s2 = await navigator.mediaDevices.getUserMedia({
          audio: Object.assign({}, base, { deviceId: { exact: b.deviceId } }),
        })
        return { stream: s2, label: s2.getAudioTracks()[0].label || b.label }
      }
      log('警告：只有虚拟输入设备（' + label + '），可能整段静音')
    }
    return { stream: st, label }
  }

  async function postDevices(): Promise<void> {
    try {
      const list = (await navigator.mediaDevices.enumerateDevices()).filter(
        (d) => d.kind === 'audioinput' && d.label,
      )
      if (!ws || ws.readyState !== 1) return
      ws.send(
        JSON.stringify({
          type: 'mic_devices',
          devices: list.map((d) => d.label),
          current: deviceLabel,
        }),
      )
    } catch {
      /* 拿不到列表不影响采集，下次开麦再报 */
    }
  }

  // 导演台点了「刷新设备」：重新枚举并上报。新插的 USB/蓝牙麦要重新
  // enumerateDevices 才会出现；label 需要麦克风权限，这一页握着权限，
  // 所以由这里扫完再 post 回服务端，导演台的下拉才能刷新。
  async function rescanDevices(): Promise<void> {
    log('重新枚举输入设备')
    await postDevices()
  }

  // 导演台换音源：关一次再开，让 openMic 按 deviceWant 重挑。
  // 只换设备、不动 WS 连接——帧头 seq 和帧流不中断，服务端那边只是
  // 「这条连接换了麦克风」，比断线重连干净。
  async function switchInput(label: string): Promise<void> {
    if (!label || label === deviceLabel) return
    deviceWant = label
    log('换音源 → ' + label)
    if (!micOn) {
      log('麦克风关着，开麦时用这个音源')
      return
    }
    await setMic(false)
    await setMic(true)
  }

  // AudioContext / worklet 只建一次：关麦再开麦时复用，既不泄漏上下文，
  // 也不会因为重复 addModule 触发「processor 已注册」而整条采集起不来。
  async function ensureCtx(): Promise<AudioContext> {
    if (!ctx || ctx.state === 'closed') {
      ctx = new AudioContext({ sampleRate: SR })
      workletP = null
    }
    if (ctx.state === 'suspended') {
      try {
        await ctx.resume()
      } catch {
        /* ignore */
      }
    }
    if (!workletP) {
      const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }))
      workletP = ctx.audioWorklet.addModule(url).then(
        () => {
          URL.revokeObjectURL(url)
        },
        (e) => {
          URL.revokeObjectURL(url)
          workletP = null
          throw e
        },
      )
    }
    await workletP
    return ctx
  }

  // 并发保护：onMounted 的 start()、phase watcher 的 setMic(true)、
  // 500ms 后的兜底可能几乎同时发生。共享同一个 Promise，避免开两路采集。
  function start(): Promise<boolean> {
    if (running) return Promise.resolve(true)
    if (startP) return startP
    const tracked = doStart().finally(() => {
      if (startP === tracked) startP = null
    })
    startP = tracked
    return tracked
  }

  async function doStart(): Promise<boolean> {
    const gen = ++runGen
    let mic: { stream: MediaStream; label: string }
    try {
      mic = await openMic({
        echoCancellation: true,
        // 默认开；?ns=0 关掉做 A/B。NS 是浏览器黑盒，归因时必须知道它开没开。
        noiseSuppression: o.noiseSuppression !== false,
        autoGainControl: false, // 关系统 AGC：增益统一交给服务端，VAD 才能判到原始信号
        channelCount: 1,
        sampleRate: SR,
      })
    } catch (e) {
      log('麦克风打不开：' + (e as Error).message)
      o.onMicError?.((e as Error).message || '麦克风打不开')
      return false
    }

    const own = mic.stream
    if (gen !== runGen) {
      // 拉流期间已经 stop()/关麦：把刚拿到的轨道还回去，别把采集又打开。
      own.getTracks().forEach((t) => t.stop())
      return false
    }
    stream = own
    deviceLabel = mic.label
    void postDevices()
    const track = own.getAudioTracks()[0]
    track.addEventListener?.('ended', () => {
      log('麦克风已断开')
      o.onMicError?.('麦克风已断开')
      void setMic(false)
    })
    const st: MediaTrackSettings = (track.getSettings && track.getSettings()) || {}
    const tri = (v: unknown): boolean | null => (typeof v === 'boolean' ? v : null)
    devCaps = {
      aec: tri(st.echoCancellation),
      ns: tri(st.noiseSuppression),
      agc: tri(st.autoGainControl),
    }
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

    let c: AudioContext
    try {
      c = await ensureCtx()
    } catch (e) {
      log('音频上下文起不来：' + (e as Error).message)
      o.onMicError?.((e as Error).message || '音频上下文起不来')
      if (stream === own) stream = null
      own.getTracks().forEach((t) => t.stop())
      return false
    }
    if (gen !== runGen) {
      if (stream === own) stream = null
      own.getTracks().forEach((t) => t.stop())
      return false
    }
    node = new AudioWorkletNode(c, 'cap')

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
      const upRms = Math.sqrt(sum / up.length)
      const rawRms = Math.sqrt(rawSum / f.length)
      micPreRms = upRms
      micUpRms = upRms // 无客户端 AGC：up = pre（原始），AGC 移到服务端做
      micRawRms = rawRms

      ambLevels[ambIndex] = Math.min(1, micPreRms * 8)
      ambIndex = (ambIndex + 1) % ambLevels.length
      if (micOn) {
        micPosts++
        if (rawRms === 0) micRawZero++
        if (upRms === 0) micUpZero++
      }
      if (ws && ws.readyState === 1 && micOn) {
        const buf = new Uint8Array(MIC_HDR + up.byteLength)
        buf[0] = MIC_MAGIC
        buf[1] = micSeq & 0xff
        buf[2] = (micSeq >> 8) & 0xff
        buf[3] = upRms === 0 ? MIC_FLAG_ZERO : 0
        // 采集时刻 = 这一块音频进回调的时刻（工作线程没有自己的时基，
        // 用主线程 monotonic 足够：误差在毫秒级，远小于 20ms 帧长）。
        const capMs = Math.round(performance.now()) >>> 0
        buf[4] = capMs & 0xff
        buf[5] = (capMs >>> 8) & 0xff
        buf[6] = (capMs >>> 16) & 0xff
        buf[7] = (capMs >>> 24) & 0xff
        buf.set(new Uint8Array(up.buffer), MIC_HDR)
        micSeq = (micSeq + 1) & 0xffff
        ws.send(buf.buffer)
        upLevels[upIndex] = Math.min(1, upRms * 8)
        upIndex = (upIndex + 1) % upLevels.length
      } else {
        upLevels[upIndex] = 0
        upIndex = (upIndex + 1) % upLevels.length
      }
    }

    const sink = c.createGain()
    sink.gain.value = 0
    c.createMediaStreamSource(stream).connect(node).connect(sink).connect(c.destination)

    started = true
    o.onMicError?.('')
    ensureWS()
    running = true
    return true
  }

  // 关麦再开麦时必须复用这条 WS：它同时是音频通道和控制通道（stop_play /
  // mic on）。每次 start() 都新建会让旧连接继续挂在服务端当 leader，新连接收到
  // role:false 后把自己静音 —— 麦就再也开不起来。
  function ensureWS() {
    if (ws && (ws.readyState === WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN)) return
    connectWS()
  }

  function connectWS() {
    // 立刻重连时取消还在等的那次重试，避免同时开出两条连接
    if (reconnectTimer) {
      clearTimeout(reconnectTimer)
      reconnectTimer = null
    }
    const sock = new WebSocket(o.wsUrl)
    ws = sock
    sock.binaryType = 'arraybuffer'

    sock.onopen = () => {
      log('语音通道已连接')
      o.onLink?.(true)
      sock.send(
        JSON.stringify({
          type: 'config',
          echo: true,
          mic: 2,
          device: deviceLabel || '',
          aec: devCaps.aec,
          ns: devCaps.ns,
          agc: devCaps.agc,
        }),
      )
      // 连上就把「本机能选哪些麦」报给服务端：导演台的下拉全靠这份名单。
      void postDevices()
      const want = deviceWant.trim()
      if (want && deviceLabel && want !== deviceLabel) {
        log('重连后切换音源 → ' + want)
        void switchInput(want)
      }
    }
    sock.onclose = () => {
      if (ws !== sock) return // 旧连接的回调，别去重连新连接
      o.onLink?.(false)
      log('语音通道断开，2 秒后重连')
      if (!started) return
      if (reconnectTimer) clearTimeout(reconnectTimer)
      // 定时器里再查一次 started：这 2 秒内 stop() 可能已经执行
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null
        if (started) connectWS()
      }, 2000)
    }
    sock.onerror = () => log('语音通道出错')

    sock.onmessage = (ev: MessageEvent) => {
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
          o.onRole?.(isLeader)
          if (!isLeader && running && micOn) {
            log('这一页只同步画面（另一页在跑），麦克风已关')
            setMic(false)
          }
        } else if (t === 'heard' && o.onHeard) o.onHeard(m)
        else if (t === 'say' && o.onSay) o.onSay(m as { text: string; [k: string]: unknown })
        else if (t === 'ai_text' && o.onAiText) o.onAiText(m as unknown as AiTextEvent)
        else if (t === 'ai_cut') {
          stopPlayback()
          o.onAiCut?.(m as unknown as AiCutEvent)
        }
        else if (t === 'ai_done' && o.onAiDone) o.onAiDone(m as unknown as AiDoneEvent)
        else if (t === 'asr' && o.onAsr) o.onAsr(m as unknown as AsrEvent)
        else if (t === 'translation' && o.onTranslation)
          o.onTranslation(m as unknown as TranslationEvent)
        else if (t === 'directive' && o.onDirective) o.onDirective(m as unknown as DirectiveEvent)
        else if (t === 'subtitle' && o.onSubtitle) o.onSubtitle(m as unknown as SubtitleEvent)
        else if (t === 'busy' && o.onBusy) o.onBusy(m as unknown as BusyEvent)
        else if (t === 'stop_play') stopPlayback()
        else if (t === 'mic') {
          micCommandOff = !m.on
          setMic(!!m.on)
        }
        else if (t === 'mic_device') void switchInput(String(m.label || ''))
        else if (t === 'mic_rescan') void rescanDevices()
        else if (t === 'turn') {
          if (m.state === 'start') stopPlayback()
          o.onTurn?.(m as unknown as TurnEvent)
        }
        else if (t === 'phase' && o.onPhase) o.onPhase(m as unknown as PhaseEvent)
        else if (t === 'decide' && o.onDecide) o.onDecide(m as unknown as DecideEvent)
        else if (t === 'interrupted') {
          stopPlayback()
          o.onInterrupted?.(m as unknown as InterruptedEvent)
        }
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
    pending.set(src, ab.byteLength)
    src.onended = () => {
      const n = pending.get(src)
      if (n != null) {
        playedBytes += n
        pending.delete(src)
      }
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
    spkRms = rms
    downLevels[downIndex] = Math.min(1, rms)
    downIndex = (downIndex + 1) % downLevels.length
  }

  // 停播也要把已排程的字节记成"已消费"，否则 got-played 会一直留着
  // 一段永远播不出来的积压。先删 pending 再 stop，onended 不会重复计数。
  function stopSources() {
    for (const s of sources) {
      const n = pending.get(s)
      if (n != null) {
        playedBytes += n
        pending.delete(s)
      }
      try {
        s.stop()
      } catch {
        /* ignore */
      }
    }
    sources = []
  }

  function stopPlayback() {
    stopSources()
    nextPlay = 0
    playUntil = 0
    lastReport = false
    idleSince = 0
    spkRms = 0
    downLevels.fill(0)
    log('已停止播放')
  }

  async function setMic(on: boolean) {
    if (on && micCommandOff) {
      log('导演台已手动关麦，等 /__mic on 再开')
      return
    }
    if (on && !isLeader) {
      log('这一页只同步画面，不能开麦')
      return
    }
    const myGen = ++micGen
    micOn = !!on
    if (o.onMic) o.onMic(micOn)
    if (!micOn) {
      runGen++          // 作废在途的 doStart()
      startP = null
      upLevels.fill(0)
      ambLevels.fill(0)
      // 关麦后不能再上报上一次的电平：否则观测台会显示「没人说话但一直有声」。
      micRms = micRawRms = micUpRms = micPreRms = 0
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
      const ok = await start()
      if (myGen !== micGen) return   // 更新的开/关麦意图已经接管
      if (!ok) {
        micOn = false
        if (o.onMic) o.onMic(false)
        log('麦克风没开起来')
        return
      }
      log('麦克风已开')
    }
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
  timers.push(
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
    }, 100),
  )

  // 电平链路观测：始终上报（不跟 debug 探针走），观测台靠它逐环节对照。
  // raw = 采集电平（48k，已过浏览器 AEC/NS），up = 降采样后的 16k 电平，
  // spk = 下行播放。客户端不做 AGC，raw/up 都不含服务端增益；
  // 「AGC 前/后」的对照在服务端 enhance.stats（agc_db / out_dbfs_now）里。
  const toDb = (r: number) => {
    if (!(r > 0)) return null
    const db = 20 * Math.log10(r)
    return Math.round(Math.max(-60, Math.min(0, db)) * 10) / 10
  }
  timers.push(
    setInterval(() => {
      if (!ws || ws.readyState !== 1) return
      const playing = performance.now() < playUntil
      ws.send(
        JSON.stringify({
          type: 'levels',
          raw: toDb(micRawRms),
          up: toDb(micUpRms),
          // 停播后不能再报最后一帧的 RMS，否则观测台一直显示「还在放」
          spk: playing ? toDb(spkRms) : null,
        }),
      )
    }, 100),
  )

  timers.push(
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
          seq: micSeq,
          device: deviceLabel || '',
        }),
      )
    }, 2000),
  )

  timers.push(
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
    }, 3000),
  )

  const resume = () => {
    if (ctx && ctx.state === 'suspended') ctx.resume().catch(() => {})
  }
  const onPointerDown = () => resume()
  window.addEventListener('pointerdown', onPointerDown, { once: false })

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
    setDevice: (label: string) => {
      deviceWant = String(label || '').trim()
    },
    setRate: (r: number) => {
      rate = Math.max(0.75, Math.min(1.4, Number(r) || 1))
    },
    start,
    retry: () => {
      if (!started) return start()
      if (!ws || (ws.readyState !== WebSocket.CONNECTING && ws.readyState !== WebSocket.OPEN)) {
        connectWS()
      }
      return Promise.resolve(true)
    },
    reconnect: () => {
      if (!started) return
      if (reconnectTimer) {
        clearTimeout(reconnectTimer)
        reconnectTimer = null
      }
      const old = ws
      ws = null
      if (old) {
        try {
          old.close()
        } catch {
          /* ignore */
        }
      }
      connectWS()
    },
    stopPlayback,
    stop: () => {
      runGen++          // 作废在途的 doStart()
      started = false
      running = false
      if (reconnectTimer) {
        clearTimeout(reconnectTimer)
        reconnectTimer = null
      }
      for (const t of timers.splice(0)) clearInterval(t)
      window.removeEventListener('pointerdown', onPointerDown)
      stopSources()
      playUntil = 0
      nextPlay = 0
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
      if (node) {
        try {
          node.disconnect()
        } catch {
          /* ignore */
        }
        node = null
      }
      if (ctx) {
        ctx.close()
        ctx = null
        workletP = null
      }
    },
    speak,
    device: () => deviceLabel,
    sayText: (text: string) => {
      if (!ws || ws.readyState !== 1 || !text) return false
      ws.send(JSON.stringify({ type: 'user_text', text }))
      return true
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
