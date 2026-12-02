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
 * 守的是四个已经踩过的坑：
 *   1 start() 重复建 AudioContext/worklet → 第二次 addModule 报错
 *   2 关麦再开麦新开一条 WS → 旧连接还是 leader，新连接被回 role:false
 *   3 播放字节不计 played → 观测台「下行缓冲」永远标红
 *   4 关麦后还在上报上一次的电平 → 图上有声、实际没人说话
 */
const path = require('path')

const store = {}
let addModuleCount = 0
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
    stop() {},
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
def('navigator', {
  mediaDevices: {
    enumerateDevices: async () => [
      { kind: 'audioinput', label: 'Built-in Mic', deviceId: 'm1' },
    ],
    getUserMedia: async () => stream,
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
  const c = createVoiceClient({ wsUrl: 'ws://x/ws?role=stage' })

  check('start 成功', await c.start())
  await sleep(10)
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

  // 打断：已排程但没播完的字节也要记成已消费，不能永久留在积压里
  const beforeCut = c.bytes().played
  wsInstances[0].onmessage({ data: new Int16Array(320).fill(1000).buffer })
  c.interrupt()
  const afterCut = c.bytes().played
  check('打断也计已消费', afterCut > beforeCut, beforeCut + ' → ' + afterCut)
  const cutMsg = JSON.parse(
    wsInstances[0].sent.filter((x) => x.includes('"interrupt"')).pop() || '{}')
  check('interrupt 带 played_ms', typeof cutMsg.played_ms === 'number',
    String(cutMsg.played_ms))

  c.stop()
  check('stop 关闭 WS', wsInstances[0].readyState === 3, String(wsInstances[0].readyState))
  check('stop 清掉定时器', timers.size === 0, String(timers.size))

  console.log('----------------------------------------------')
  console.log(pass + '/' + (pass + fail) + ' 通过')
  process.exit(fail ? 1 : 0)
})().catch((e) => {
  console.error('  ✗ 异常：' + e.message)
  process.exit(1)
})
