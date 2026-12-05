/**
 * 环境声电平（波形条数据源）的接线测试。
 *
 * 为什么单独测这条：波形如果读 `upLevels`，会有两个用户直接看到的问题：
 *
 *   1 安静房间被客户端增益拉高 → 没人说话，波形照样在动
 *   2 WS 重连的 0.6 秒里你在说话 → 波形全平，看着像麦克风坏了
 *
 * 所以环境声必须是独立一条：增益前算、不因连接状态清零。
 * AGC 在服务端，这里验证探针版不加增益
 * （环境声和上行同口径），并钉住断线/关麦时的行为。
 * 这里用真实的 voice-client.js 起一个假环境。
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const src = fs.readFileSync(path.join(__dirname, '..', 'voice-client.js'), 'utf8');

/** 起一个够用的浏览器替身：只要能跑起 create()、能推帧进来。 */
function boot() {
  const actx = {
    sampleRate: 48000,
    state: 'running',
    resume: () => Promise.resolve(),
    close: () => Promise.resolve(),
    audioWorklet: { addModule: () => Promise.resolve() },
    createGain: () => ({ gain: { value: 0 }, connect: (n) => n }),
    createMediaStreamSource: () => ({ connect: (n) => n }),
    destination: {},
  };

  class FakeNode {
    constructor() {
      this.port = {};
      FakeNode.last = this;
    }
    connect(n) { return n; }
    disconnect() {}
  }

  const track = {
    label: 'MacBook Pro麦克风 (Built-in)',
    stop() {},
    getSettings: () => ({ echoCancellation: true, noiseSuppression: true,
                          autoGainControl: true, sampleRate: 48000 }),
  };
  const stream = { getAudioTracks: () => [track], getTracks: () => [track] };

  class FakeWS {
    constructor() { this.readyState = 1; FakeWS.last = this; }
    send() {}
    close() { this.readyState = 3; }
  }

  const sandbox = {
    console,
    window: { addEventListener: () => {} },
    location: { protocol: 'http:', host: 'localhost:8765' },
    navigator: {
      mediaDevices: {
        getUserMedia: () => Promise.resolve(stream),
        enumerateDevices: () => Promise.resolve([
          { kind: 'audioinput', label: 'MacBook Pro麦克风 (Built-in)', deviceId: 'mic1' },
        ]),
      },
    },
    AudioContext: function () { return actx; },
    AudioWorkletNode: FakeNode,
    WebSocket: FakeWS,
    Blob: function () {},
    URL: { createObjectURL: () => 'blob:x', revokeObjectURL: () => {} },
    performance: { now: () => Date.now() },
    setInterval: () => 0,
    clearTimeout: () => {},
    setTimeout: () => 0,
    btoa: (s) => Buffer.from(s, 'binary').toString('base64'),
  };
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(src, sandbox);

  const vc = sandbox.window.VoiceClient({ wsUrl: 'ws://x/ws' });
  return { vc, sandbox, FakeNode, FakeWS };
}

/** 推真实的一帧 48k Float32（960 样本）进去，模拟 worklet 回调 */
function feed(FakeNode, amplitude, frames) {
  const node = FakeNode.last;
  for (let n = 0; n < (frames || 1); n++) {
    const f = new Float32Array(960);
    for (let i = 0; i < 960; i++) f[i] = Math.sin(i * 0.3) * amplitude;
    node.port.onmessage({ data: f });
  }
}

function peak(arr) { return arr.reduce((m, v) => (v > m ? v : m), 0); }

let pass = 0, fail = 0;
function check(name, ok, detail) {
  if (ok) { pass++; console.log('  ✓ ' + name + (detail ? '  ' + detail : '')); }
  else { fail++; console.log('  ✗ ' + name + '  ' + (detail || '')); }
}

(async () => {
  console.log('环境声电平');

  // 1 安静房间：客户端不再做 AGC，环境声和上行必须是同一个增益前口径
  {
    const { vc, FakeNode } = boot();
    await vc.start();
    feed(FakeNode, 0.006, 600);
    const amb = peak(vc.ambientLevels());
    const up = peak(vc.upLevels());
    check('安静房间的环境声仍是原值', amb < 0.05, '环境声 ' + amb.toFixed(4));
    check('上行与环境声同口径（客户端不加增益）', Math.abs(up - amb) < 1e-9,
      '上行 ' + up.toFixed(4) + ' vs 环境 ' + amb.toFixed(4));
  }

  // 2 大声房间：环境声要能反映出来
  {
    const { vc, FakeNode } = boot();
    await vc.start();
    feed(FakeNode, 0.25, 200);
    check('大声时环境声明显上升', peak(vc.ambientLevels()) > 0.3,
      peak(vc.ambientLevels()).toFixed(3));
  }

  // 3 断线：上行归零，环境声必须还在
  {
    const { vc, FakeNode, FakeWS } = boot();
    await vc.start();
    feed(FakeNode, 0.25, 100);
    const before = peak(vc.ambientLevels());
    FakeWS.last.readyState = 3;                  // 模拟断线
    feed(FakeNode, 0.25, 5);
    const after = peak(vc.ambientLevels());
    check('断线后环境声不归零', after > before * 0.5,
      before.toFixed(3) + ' → ' + after.toFixed(3));
    // upLevels() 是「旧 → 新」顺序，最新的在尾部
    const newest = vc.upLevels().slice(-4);
    check('断线后新进的帧不进 upLevels（这是它的正确行为）',
      newest.every((v) => v === 0), JSON.stringify(newest));
  }

  // 4 关麦：听不到了，环境声也该停
  {
    const { vc, FakeNode } = boot();
    await vc.start();
    feed(FakeNode, 0.25, 100);
    vc.setMic(false);
    check('关麦后环境声清零', peak(vc.ambientLevels()) === 0);
  }

  // 5 对外暴露的口径
  {
    const { vc, FakeNode } = boot();
    await vc.start();
    feed(FakeNode, 0.1, 10);
    check('ambient 访问器可用', typeof vc.ambient === 'number' && vc.ambient > 0,
      String(vc.ambient.toFixed(4)));
    check('uplink 表明在传', vc.uplink === true);
    check('ambientLevels 快照长度正确', vc.ambientLevels().length === 64);
  }

  console.log('----------------------------------------------');
  console.log(pass + '/' + (pass + fail) + ' 通过');
  process.exit(fail ? 1 : 0);
})();
