/**
 * 舞台页语音客户端（TS）的生命周期单测。
 *
 * 生产客户端在 frontend/src/lib/voice-client.ts。它依赖浏览器 API，
 * 所以这里先把 TS 编译成 CommonJS，再用一组最小替身跑真实代码。
 *
 * 跑之前先编译（CI 里由 `npm run test:client` 代劳）：
 *
 *   cd frontend
 *   npx tsc -p tsconfig.client.json
 *   node ../tests/test_client.cjs
 *
 * 守四条生命周期不变量：
 *   1 start() 重复建 AudioContext/worklet → 第二次 addModule 报错
 *   2 关麦再开麦新开一条 WS → 旧连接还是 leader，新连接被回 role:false
 *   3 播放字节不计 played → 观测台「下行缓冲」永远标红
 *   4 关麦后还在上报上一次的电平 → 图上有声、实际没人说话
 */
const path = require('path')

const store = {}
let addModuleCount = 0
let stoppedSources = 0
const wsInstances = []
const timers = new Set()

const track = {
  label: 'Built-in Mic',
  stop() {},
  getSettings: () => ({
    echoCancellation: true,
    noiseSuppression: true,
    autoGainControl: false,
    sampleRate: 48000,
  }),
}
const stream = { getAudioTracks: () => [track], getTracks: () => [track] }

function fakeStream(label) {
  const t = {
    label,
    stopped: 0,
    stop() { this.stopped++ },
    addEventListener() {},
    getSettings: () => ({
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: false,
      sampleRate: 48000,
    }),
  }
  return { track: t, getAudioTracks: () => [t], getTracks: () => [t] }
}

class FakeWS {
  constructor(url) {
    this.url = url
    this.readyState = 0
    this.sent = []
    wsInstances.push(this)
    setTimeout(() => {
      this.readyState = 1
      if (this.onopen) this.onopen()
    }, 0)
  }
  send(x) {
    this.sent.push(x)
  }
  close() {
    this.readyState = 3
    if (this.onclose) this.onclose()
  }
}
FakeWS.CONNECTING = 0
FakeWS.OPEN = 1

class FakeNode {
  constructor() {
    this.port = {}
    FakeNode.last = this
  }
  connect(n) {
    return n
  }
  disconnect() {}
}

const actx = {
  sampleRate: 48000,
  state: 'running',
  currentTime: 0,
  resume: async () => {},
  close: async () => {
    actx.state = 'closed'
  },
  audioWorklet: {
    addModule: async () => {
      addModuleCount++
    },
  },
  createGain: () => ({ gain: { value: 0 }, connect: (n) => n }),
  createMediaStreamSource: () => ({ connect: (n) => n }),
  destination: {},
  createBuffer: (ch, len, sr) => ({
    getChannelData: () => new Float32Array(len),
    duration: len / sr,
  }),
  createBufferSource: () => ({
    buffer: null,
    playbackRate: { value: 1 },
    onended: null,
    connect() {},
    start() {
      // 模拟真实播放结束：onended 异步触发，played 才累加
      setTimeout(() => {
        if (this.onended) this.onended()
      }, 0)
    },
    stop() {
      stoppedSources++
    },
  }),
}

function def(k, v) {
  Object.defineProperty(globalThis, k, { value: v, configurable: true, writable: true })
}

def('sessionStorage', {
  getItem: (k) => (k in store ? store[k] : null),
  setItem: (k, v) => {
    store[k] = v
  },
})
def('crypto', { randomUUID: () => 'uuid-1' })
def('location', { protocol: 'http:', host: 'localhost:8765', search: '' })
let lastAudioConstraints = null
def('navigator', {
  mediaDevices: {
    enumerateDevices: async () => [
      { kind: 'audioinput', label: 'Built-in Mic', deviceId: 'm1' },
    ],
    getUserMedia: async (c) => {
      lastAudioConstraints = c.audio
      return stream
    },
  },
})
global.AudioContext = function () {
  return actx
}
global.AudioWorkletNode = FakeNode
global.WebSocket = FakeWS
global.Blob = function () {}
global.URL.createObjectURL = () => 'blob:x'
global.performance = { now: () => Date.now() }
global.setInterval = (fn, ms) => {
  const id = { fn, ms }
  timers.add(id)
  return id
}
global.clearInterval = (id) => timers.delete(id)
global.window = { addEventListener() {}, removeEventListener() {} }
global.btoa = (s) => Buffer.from(s, 'binary').toString('base64')

const JS =
  process.env.VC_JS ||
  path.resolve(__dirname, '..', '.vc-test', 'lib', 'voice-client.js')
const { createVoiceClient } = require(JS)

let pass = 0
let fail = 0
function check(name, ok, detail) {
  if (ok) {
    pass++
    console.log('  ✓ ' + name + (detail ? '  ' + detail : ''))
  } else {
    fail++
    console.log('  ✗ ' + name + '  ' + (detail || ''))
  }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

;(async () => {
  console.log('舞台页语音客户端（TS 编译后）')
  const links = []
  const roles = []
  const micErrors = []
  const c = createVoiceClient({
    wsUrl: 'ws://x/ws?role=stage',
    onLink: (on) => links.push(on),
    onRole: (leader) => roles.push(leader),
    onMicError: (message) => micErrors.push(message),
  })

  // 导演台点名的音源：刷新后由页面在 start() 前喂进来，开麦必须按它走
  // （exact deviceId），不能退回「USB 优先」的自动挑法。
  c.setDevice('Built-in Mic')
  check('start 成功', await c.start())
  await sleep(10)
  check('语音通道打开通知上层', links.includes(true), JSON.stringify(links))
  check('按导演台点名的音源开麦',
    lastAudioConstraints && lastAudioConstraints.deviceId
      && lastAudioConstraints.deviceId.exact === 'm1',
    JSON.stringify(lastAudioConstraints && lastAudioConstraints.deviceId))
  check('只建一条 WS', wsInstances.length === 1, String(wsInstances.length))
  check('WS 带稳定 cid', wsInstances[0].url.includes('cid=uuid-1'), wsInstances[0].url)
  check('worklet 只 addModule 一次', addModuleCount === 1, String(addModuleCount))

  const cfgMsg = wsInstances[0].sent.find((s) => s.includes('"config"'))
  const cfg = cfgMsg ? JSON.parse(cfgMsg) : {}
  check('config 上报 AEC/NS/AGC', cfg.aec === true && cfg.ns === true && cfg.agc === false,
    JSON.stringify({ aec: cfg.aec, ns: cfg.ns, agc: cfg.agc }))

  // 关麦 → 开麦：必须复用 WS / AudioContext / worklet
  await c.setMic(false)
  check('关麦后环境声归零', c.ambient === 0, String(c.ambient))
  await c.setMic(true)
  check('关麦再开麦不新建 WS', wsInstances.length === 1, String(wsInstances.length))
  check('关麦再开麦不重建 worklet', addModuleCount === 1, String(addModuleCount))

  // 播放计数：got / played 都要涨
  const before = c.bytes()
  const pcm = new Int16Array(320).fill(1000).buffer
  wsInstances[0].onmessage({ data: pcm })
  await sleep(10)
  const after = c.bytes()
  check('收到音频 got 增长', after.got > before.got, before.got + ' → ' + after.got)
  check('播完后 played 增长', after.played > before.played,
    before.played + ' → ' + after.played)

  // 打断/取消后服务端不再补发 stop_play；客户端必须自己停掉已排程的旧音频。
  const stoppedBefore = stoppedSources
  wsInstances[0].onmessage({ data: new Int16Array(320).fill(1000).buffer })
  wsInstances[0].onmessage({ data: JSON.stringify({ type: 'interrupted' }) })
  check('打断时停掉已排程音频', stoppedSources > stoppedBefore,
    stoppedBefore + ' → ' + stoppedSources)

  const stoppedBeforeTurn = stoppedSources
  wsInstances[0].onmessage({ data: new Int16Array(320).fill(1000).buffer })
  wsInstances[0].onmessage({ data: JSON.stringify({ type: 'turn', state: 'start' }) })
  check('新回合开始时停掉旧音频', stoppedSources > stoppedBeforeTurn,
    stoppedBeforeTurn + ' → ' + stoppedSources)

  // 关麦/开麦竞态：旧 start() 还在拉流时关又开，不能复用已作废的 Promise。
  await c.setMic(false)
  const originalGUM = navigator.mediaDevices.getUserMedia
  navigator.mediaDevices.getUserMedia = async () => {
    await sleep(40)
    return stream
  }
  const p1 = c.setMic(true)
  await sleep(5)
  const pOff = c.setMic(false)
  const p2 = c.setMic(true)
  await Promise.all([p1, pOff, p2])
  navigator.mediaDevices.getUserMedia = originalGUM
  check('快速关开麦后麦克风仍在采集', c.uplink === true)

  wsInstances[0].onmessage({ data: JSON.stringify({ type: 'role', leader: false }) })
  await sleep(5)
  check('跟随页收到 role:false 后停麦', c.uplink === false)
  check('role:false 通知上层', roles.includes(false), JSON.stringify(roles))
  await c.setMic(true)
  check('跟随页不能自行重新开麦', c.uplink === false)
  wsInstances[0].onmessage({ data: JSON.stringify({ type: 'role', leader: true }) })
  await c.setMic(true)
  check('重新成为 leader 后可开麦', c.uplink === true)
  check('role:true 通知上层', roles.includes(true), JSON.stringify(roles))

  // 并发开麦且乱序返回：晚到的旧流只能停自己，不能把新流清掉/停掉。
  await c.setMic(false)
  const streamA = fakeStream('Built-in Mic A')
  const streamB = fakeStream('Built-in Mic B')
  let gumCalls = 0
  navigator.mediaDevices.getUserMedia = async () => {
    gumCalls++
    if (gumCalls === 1) {
      await sleep(40)
      return streamA
    }
    await sleep(10)
    return streamB
  }
  const qa = c.setMic(true)
  for (let i = 0; i < 50 && gumCalls < 1; i++) await sleep(1)
  const qoff = c.setMic(false)
  const qb = c.setMic(true)
  await Promise.all([qa, qoff, qb])
  navigator.mediaDevices.getUserMedia = originalGUM
  check('乱序开麦时不会被旧流清掉',
    streamA.track.stopped === 1 && streamB.track.stopped === 0 && c.uplink === true,
    'A stopped=' + streamA.track.stopped + ', B stopped=' + streamB.track.stopped
      + ', uplink=' + c.uplink)
  await c.setMic(false)
  check('关麦能停掉保留的新流', streamB.track.stopped === 1,
    'B stopped=' + streamB.track.stopped)

  // 手动 /__mic off 要锁存：阶段 watcher 的自动 setMic(true) 不能把它顶开。
  wsInstances[0].onmessage({ data: JSON.stringify({ type: 'mic', on: false }) })
  await sleep(5)
  await c.setMic(true)
  check('手动关麦后阶段不能自动开麦', c.uplink === false)
  wsInstances[0].onmessage({ data: JSON.stringify({ type: 'mic', on: true }) })
  await c.setMic(true)
  check('手动开麦解除锁存', c.uplink === true)
  await c.setMic(false)

  await c.setMic(false)
  navigator.mediaDevices.getUserMedia = async () => {
    throw new Error('Permission denied')
  }
  await c.setMic(true)
  check('麦克风失败通知上层', micErrors.some((m) => m.includes('Permission denied')),
    JSON.stringify(micErrors))
  check('麦克风失败后保持关闭', c.uplink === false)
  navigator.mediaDevices.getUserMedia = originalGUM

  c.stop()
  check('stop 关闭 WS', wsInstances[0].readyState === 3, String(wsInstances[0].readyState))
  check('stop 清掉定时器', timers.size === 0, String(timers.size))
  check('语音通道关闭通知上层', links.includes(false), JSON.stringify(links))

  console.log('----------------------------------------------')
  console.log(pass + '/' + (pass + fail) + ' 通过')
  process.exit(fail ? 1 : 0)
})().catch((e) => {
  console.error('  ✗ 异常：' + e.message)
  process.exit(1)
})
