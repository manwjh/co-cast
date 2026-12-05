/**
 * 舞台页语音客户端的**探针版**（仅 tools/probe_mic.py 使用）。
 *
 * 生产客户端是 frontend/src/lib/voice-client.ts。这里保留一份可直接注入
 * 无头 Chrome 的独立脚本，只为「量客户端到底发出了什么」服务。
 *
 * 音频路径必须和生产保持一致：AEC/NS 开、AGC 关（增益在服务端），
 * 否则探针量到的是另一条链，结论会误导。改动这里时同步看 TS 版本。
 *
 * 三件事，都在这一页里完成：
 *   1. 采集（浏览器 AEC，参考信号天然成立）
 *   2. 播放（同一页放音，AEC3 才拿得到参考）
 *   3. 上报播放状态（服务端据此关/开 VAD 的门）
 *
 * 为什么播放必须在这一页：AEC 只能消掉"自己放出来的声音"。
 * 一旦 TTS 从别的进程出声，参考信号就断了，回声必炸。
 */
window.VoiceClient = (function () {
  'use strict';

  const SR = 48000;
  const N_DOWN = 3;
  // 帧头常量必须和服务端 app/audio/mic.py 一致：magic / seq / flags。
  const MIC_MAGIC = 0xA7;
  const MIC_FLAG_ZERO = 0x01;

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
  registerProcessor('cap', Cap);`;

  const rmsF = (a) => {
    let s = 0;
    for (let i = 0; i < a.length; i++) s += a[i] * a[i];
    return Math.sqrt(s / a.length);
  };

  /* ---------------------------------------------------------------- 上行增益
     客户端不做 AGC：增益统一在服务端 app/audio/enhance.py 里，且放在 VAD 之后 ——
     浏览器这边只保留 AEC/NS。探针必须走同一条链，否则量到的电平没有可比性。 */

  return create;

  function create(opts) {
    const o = Object.assign({
      wsUrl: (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws?role=stage',
      onSay: null, onHeard: null, onVad: null, onLog: null,
      onAiText: null, onAiDone: null, onAsr: null, onTurn: null
    }, opts || {});

    let ctx = null, stream = null, ws = null, running = false, node = null, rate = 1;
    let nextPlay = 0, playUntil = 0;
    let sources = [], lastReport = false, bytes = 0, playedBytes = 0;
    /* 已排程未播完的字节。played 只在 onended / stop 时累加，
       这样 player 报的才是真实的下行积压。 */
    const pending = new Map();
    let workletP = null;
    let reconnectTimer = null;
    const timers = [];
    /* 上行音频的电平（真正发到 ASR 侧的那些帧）。
       波形直接读它 —— 调试时一眼看出"有没有在传"。 */
    const upLevels = new Array(64).fill(0);
    let upIndex = 0;
    /* 环境声电平：16k 语音带，**不受连接状态影响**。
       它和 upLevels 是两件事：upLevels 断线时清零，环境声不该因为 WS 断了
       就假装安静。客户端不做 AGC，两者数值上同为增益前的信号。 */
    const ambLevels = new Array(64).fill(0);
    let ambIndex = 0;
    /* 下行音频的电平（真正放出来的 TTS 帧）。光环用它——"说"要有真实包络。 */
    const downLevels = new Array(64).fill(0);
    let downIndex = 0;
    let micOn = true;          // 控制台可以关掉上行
    let micRms = 0, frames = 0;
    /* 发送侧自证：探针开着时每 2 秒报一次。
       和服务端的计数一对比，就能定位"零"是在哪一段产生的。 */
    let micSeq = 0, micPosts = 0, micRawZero = 0, micUpZero = 0;
    let micProbe = false, micUpRms = 0, micRawRms = 0, micPreRms = 0;

    const log = (m) => { if (o.onLog) o.onLog(m); };

    function downsample(f) {
      const out = new Int16Array(f.length / N_DOWN);
      for (let i = 0; i < out.length; i++) {
        const j = i * N_DOWN;
        let s = (f[j] + f[j + 1] + f[j + 2]) / N_DOWN;
        if (s > 1) s = 1; else if (s < -1) s = -1;
        out[i] = s * 32767;
      }
      return out;
    }

    /* 选麦克风：**绝不能拿虚拟声卡当输入**。
       系统默认输入可能被设成 TFFAudio / tranScreen / BlackHole 这类虚拟设备：
       没人喂数据时它是纯静音；有人喂时是 20ms 一段的脉冲 —— 两种都会把 ASR
       毁掉，而现象看起来像"降噪过度"或"电平太低"。
       这里按标签排掉已知虚拟设备，优先内置麦克风。 */
    const VIRTUAL_RE = /virtual|虚拟|TFFAudio|tranScreen|BlackHole|Soundflower|Loopback|Parrot|MAXHUB|VB-?Cable|Aggregate|聚合/i;
    const BUILTIN_RE = /内置|Built-?in/i;
    let deviceLabel = '';

    async function openMic(base) {
      let list = [];
      try {
        list = (await navigator.mediaDevices.enumerateDevices())
          .filter((d) => d.kind === 'audioinput');
      } catch (e) { /* 拿不到列表就按默认开，下面还有一道兜底 */ }
      const real = list.filter((d) => d.label && !VIRTUAL_RE.test(d.label));
      const want = real.find((d) => BUILTIN_RE.test(d.label)) || real[0] || null;
      const audio = want
        ? Object.assign({}, base, { deviceId: { exact: want.deviceId } })
        : base;
      const st = await navigator.mediaDevices.getUserMedia({ audio });
      deviceLabel = (st.getAudioTracks()[0].label || '');

      if (VIRTUAL_RE.test(deviceLabel)) {
        // 默认给的是虚拟设备：此刻权限已经拿到，标签可见，换一块真的
        let alt = [];
        try {
          alt = (await navigator.mediaDevices.enumerateDevices())
            .filter((d) => d.kind === 'audioinput' && d.label && !VIRTUAL_RE.test(d.label));
        } catch (e) {}
        const b = alt.find((d) => BUILTIN_RE.test(d.label)) || alt[0];
        if (b) {
          log('默认输入是虚拟设备（' + deviceLabel + '），改用 ' + b.label);
          try { st.getTracks().forEach((t) => t.stop()); } catch (e) {}
          const s2 = await navigator.mediaDevices.getUserMedia({
            audio: Object.assign({}, base, { deviceId: { exact: b.deviceId } })
          });
          deviceLabel = (s2.getAudioTracks()[0].label || b.label);
          return s2;
        }
        log('警告：只有虚拟输入设备（' + deviceLabel + '），可能整段静音');
      }
      return st;
    }

    // AudioContext / worklet 只建一次：关麦再开麦时复用，既不泄漏上下文，
    // 也不会因为重复 addModule 触发「processor 已注册」而整条采集起不来。
    async function ensureCtx() {
      if (!ctx || ctx.state === 'closed') {
        ctx = new AudioContext({ sampleRate: SR });
        workletP = null;
      }
      if (ctx.state === 'suspended') { try { await ctx.resume(); } catch (e) {} }
      if (!workletP) {
        const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }));
        workletP = ctx.audioWorklet.addModule(url).then(
          () => { URL.revokeObjectURL(url); },
          (e) => { URL.revokeObjectURL(url); workletP = null; throw e; }
        );
      }
      await workletP;
      return ctx;
    }

    async function start() {
      if (running) return true;
      try {
        stream = await openMic({
          echoCancellation: true, noiseSuppression: true, autoGainControl: false,
          channelCount: 1, sampleRate: SR
        });
      } catch (e) {
        log('麦克风打不开：' + e.message);
        return false;
      }

      const track = stream.getAudioTracks()[0];
      const st = (track.getSettings && track.getSettings()) || {};
      // 浏览器**实际授予**的约束：请求 AGC=true 不等于真开了，归因时必须看这里。
      log('麦克风：' + (deviceLabel || '（未知）')
        + ' | AEC=' + (st.echoCancellation ? 'on' : 'off')
        + ' NS=' + (st.noiseSuppression ? 'on' : 'off')
        + ' AGC=' + (st.autoGainControl ? 'on' : 'off')
        + ' ' + (st.sampleRate || '?') + 'Hz');
      if (st.echoCancellation === false) log('警告：浏览器没开 AEC');

      try {
        await ensureCtx();
      } catch (e) {
        log('音频上下文起不来：' + e.message);
        if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
        return false;
      }
      node = new AudioWorkletNode(ctx, 'cap');

      node.port.onmessage = (ev) => {
        const f = ev.data;
        frames++;
        micRms = rmsF(f);
        const up = downsample(f);
        // 发送侧自证：rawRms 是 worklet 收到就这个值（float，0~1），
        // upRms 是降采样之后（Int16，要除以 32768 才能和 rawRms 同量纲）。
        // 两者一对比，"零"是在 worklet 之前就有的、还是降采样造出来的就分开了。
        let sum = 0, rawSum = 0;
        for (let i = 0; i < up.length; i++) { const v = up[i] / 32768; sum += v * v; }
        for (let i = 0; i < f.length; i++) rawSum += f[i] * f[i];
        const upRms = Math.sqrt(sum / up.length);
        const rawRms = Math.sqrt(rawSum / f.length);
        // 客户端不做 AGC：pre 与 up 同值，AGC 前后的对照看服务端 enhance.stats。
        micPreRms = upRms;
        micUpRms = upRms;
        micRawRms = rawRms;

        // 环境声：语音带。**不看 ws / micOn** —— 它描述的是房间，
        // 不是"有没有在传"。断线时房间照样有声音。
        ambLevels[ambIndex] = Math.min(1, micPreRms * 8);
        ambIndex = (ambIndex + 1) % ambLevels.length;
        if (micOn) {
          micPosts++;
          if (rawRms === 0) micRawZero++;
          if (upRms === 0) micUpZero++;
        }
        if (ws && ws.readyState === 1 && micOn) {
          // 帧头 4 字节：magic + seq(2) + flags。服务端据此发现丢帧；
          // 客户端先用 config 协商帧头（见 connectWS）。
          const buf = new Uint8Array(4 + up.byteLength);
          buf[0] = MIC_MAGIC;
          buf[1] = micSeq & 0xff;
          buf[2] = (micSeq >> 8) & 0xff;
          buf[3] = upRms === 0 ? MIC_FLAG_ZERO : 0;
          buf.set(new Uint8Array(up.buffer), 4);
          micSeq = (micSeq + 1) & 0xffff;
          ws.send(buf.buffer);
          upLevels[upIndex] = Math.min(1, upRms * 8);
          upIndex = (upIndex + 1) % upLevels.length;
        } else {
          upLevels[upIndex] = 0;
          upIndex = (upIndex + 1) % upLevels.length;
        }
      };

      // 0 增益接到 destination：Chrome 才会拉这条图
      const sink = ctx.createGain();
      sink.gain.value = 0;
      ctx.createMediaStreamSource(stream).connect(node).connect(sink).connect(ctx.destination);

      // 关麦再开麦复用同一条 WS：它同时是音频通道和控制通道，
      // 新建会被服务端当成第二页回 role:false，客户端随即自锁静音。
      ensureWS();
      running = true;
      return true;
    }

    function ensureWS() {
      if (ws && (ws.readyState === WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN)) return;
      connectWS();
    }

    function connectWS() {
      // 立刻重连时取消还在等的那次重试，避免同时开出两条连接
      if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null; }
      const sock = new WebSocket(o.wsUrl);
      ws = sock;
      sock.binaryType = 'arraybuffer';

      sock.onopen = () => {
        log('语音通道已连接');
        // mic:1 = 这一端会发带帧头的上行帧。不带这个字段的客户端按裸 PCM 处理。
        sock.send(JSON.stringify({ type: 'config', echo: true, mic: 1,
                                   device: deviceLabel || '' }));
      };
      // 服务端会重启，公网也不稳。断线必须自己回来，不能等刷新。
      sock.onclose = () => {
        if (ws !== sock) return;   // 旧连接的回调，别去重连新连接
        log('语音通道断开，2 秒后重连');
        if (!running) return;
        if (reconnectTimer) clearTimeout(reconnectTimer);
        // 定时器里再查一次 running：这 2 秒内 stop() 可能已经执行
        reconnectTimer = setTimeout(() => {
          reconnectTimer = null;
          if (running) connectWS();
        }, 2000);
      };
      sock.onerror = () => log('语音通道出错');

      sock.onmessage = (ev) => {
        if (typeof ev.data === 'string') {
          let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
          if (m.type === 'vad' && o.onVad) o.onVad(m);
          else if (m.type === 'config_ack') { micProbe = !!m.micProbe; }
          else if (m.type === 'role') {
            // 服务端说这一页是不是 leader。非 leader 只同步画面，
            // **必须停麦**：macOS 上两个标签页同抢一个输入时，后拿到的
            // 那一路常常只收到静音，一路安静一路有声，诊断直接被搅乱。
            if (!m.leader && running && micOn) {
              log('这一页只同步画面（另一页在跑），麦克风已关');
              setMic(false);
            }
          }
          else if (m.type === 'heard' && o.onHeard) o.onHeard(m);
          else if (m.type === 'say' && o.onSay) o.onSay(m);
          else if (m.type === 'ai_text' && o.onAiText) o.onAiText(m);
          else if (m.type === 'ai_done' && o.onAiDone) o.onAiDone(m);
          else if (m.type === 'asr' && o.onAsr) o.onAsr(m);
          else if (m.type === 'translation' && o.onTranslation) o.onTranslation(m);
          else if (m.type === 'directive' && o.onDirective) o.onDirective(m);
          else if (m.type === 'subtitle' && o.onSubtitle) o.onSubtitle(m);
          else if (m.type === 'busy' && o.onBusy) o.onBusy(m);
          else if (m.type === 'stop_play') { stopPlayback(); }
          else if (m.type === 'mic') { setMic(m.on); }
          else if (m.type === 'turn' && o.onTurn) o.onTurn(m);
          else if (m.type === 'log') log(m.msg);
          return;
        }
        playPCM(ev.data);
      };
    }

    function playPCM(ab) {
      if (!ctx) return;
      if (ctx.state === 'suspended') {
        // 浏览器自动播放策略：没有手势就不让出声。
        // 这里一直尝试，同时页面会提示"点一下屏幕"。
        ctx.resume().catch(() => {});
      }
      const i16 = new Int16Array(ab);
      if (!i16.length) return;
      bytes += ab.byteLength;

      const buf = ctx.createBuffer(1, i16.length, SR);
      const ch = buf.getChannelData(0);
      for (let i = 0; i < i16.length; i++) ch[i] = i16[i] / 32768;

      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.playbackRate.value = rate;
      src.connect(ctx.destination);
      sources.push(src);
      pending.set(src, ab.byteLength);
      src.onended = () => {
        const n = pending.get(src);
        if (n != null) { playedBytes += n; pending.delete(src); }
        sources = sources.filter((x) => x !== src);
      };

      const t = Math.max(ctx.currentTime + 0.06, nextPlay);
      src.start(t);
      nextPlay = t + buf.duration / rate;
      playUntil = Math.max(playUntil, performance.now() + (t - ctx.currentTime + buf.duration / rate) * 1000);
      const rms = rmsF(ch);
      downLevels[downIndex] = Math.min(1, rms);
      downIndex = (downIndex + 1) % downLevels.length;
    }

    // 停播也要把已排程的字节记成"已消费"，否则 player 会留一段永远播不出来的积压。
    // 先删 pending 再 stop，onended 不会重复计数。
    function stopSources() {
      for (const s of sources) {
        const n = pending.get(s);
        if (n != null) { playedBytes += n; pending.delete(s); }
        try { s.stop(); } catch (e) {}
      }
      sources = [];
    }

    /* 停播：把正在放的立刻掐掉（服务端 stop_play 下发时）。 */
    function stopPlayback() {
      stopSources();
      nextPlay = 0; playUntil = 0; lastReport = false; idleSince = 0;
      downLevels.fill(0);          // 光环立刻压暗，别让人误以为还在说
      log('已停止播放');
    }

    /* 真正开/关麦克风。
       准备阶段不该占用麦克风 —— 那时候只有导演在打字，
       开着采集既没用，也会让人以为"它在听"。 */
    async function setMic(on) {
      micOn = !!on;
      if (o.onMic) o.onMic(micOn);
      if (!micOn) {
        upLevels.fill(0);          // 波形立刻压平，别让人误以为在传
        ambLevels.fill(0);         // 麦克风关了就别再报房间声 —— 已经听不到了
        if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
        if (node) { try { node.disconnect(); } catch (e) {} node = null; }
        running = false;
        log('麦克风已关（不采集）');
      } else {
        const ok = await start();
        if (!ok) {
          micOn = false;
          if (o.onMic) o.onMic(false);
          log('麦克风没开起来');
          return;
        }
        log('麦克风已开');
      }
    }

    function speak(text) {
      if (!ws || ws.readyState !== 1) { log('语音通道没连上，这句话没有声音'); return false; }
      ws.send(JSON.stringify({ type: 'speak', text }));
      return true;
    }

    /* 播放状态回报：开始放 / 放完了，各发一次。服务端据此关开门。
       分块到达会让 playUntil 短暂落后于当前时刻 —— 不加迟滞就会
       在播放中途反复简报「放完了」，门跟着一开一合，漏进回声。 */
    let idleSince = 0, hbAt = 0;
    timers.push(setInterval(() => {
      if (!ws || ws.readyState !== 1) return;
      const playing = performance.now() < playUntil;

      if (playing) {
        idleSince = 0;
        // playUntil 只到「已缓冲的最后一块」，不是整句。加 400ms 余量，
        // 让门的窗口永远比心跳间隔宽，掉一拍也不至于中途开门。
        const remain = Math.max(0, Math.round(playUntil - performance.now())) + 400;
        // 只报一次不够：后面来的音频块会把 playUntil 继续往后推，
        // 不心跳延长，服务端会在话说到一半时开门。每 300ms 续一次。
        if (!lastReport || performance.now() - hbAt > 300) {
          lastReport = true;
          hbAt = performance.now();
          ws.send(JSON.stringify({ type: 'play', state: 'start', ms: remain }));
        }
        return;
      }

      if (!lastReport) return;
      if (!idleSince) idleSince = performance.now();
      if (performance.now() - idleSince < 250) return;   // 迟滞 250ms
      lastReport = false;
      idleSince = 0;
      ws.send(JSON.stringify({ type: 'play', state: 'end' }));
    }, 100));

    /* 发送侧探针：只在服务端要的时候发（AUDIO_DEBUG=1）。
        每 2 秒一条小文本消息，不碰音频节奏。 */
    timers.push(setInterval(() => {
      if (!micProbe || !ws || ws.readyState !== 1) return;
      ws.send(JSON.stringify({
        type: 'mic_stat',
        posts: micPosts,
        zero: micUpZero,          // 发出去的帧里有多少整帧为零
        rawZero: micRawZero,      // worklet 拿到的原始块里有多少整块为零
        rawRms: Math.round(micRawRms * 10000) / 10000,
        upRms: Math.round(micUpRms * 10000) / 10000,
        preRms: Math.round(micPreRms * 10000) / 10000,
        seq: micSeq,
        device: deviceLabel || '',
      }));
    }, 2000));

    /* 播放器状态上报：没声音的时候，"是不是浏览器把声音掐了"一眼能看出来 */
    timers.push(setInterval(() => {
      if (!ws || ws.readyState !== 1) return;
      ws.send(JSON.stringify({
        type: 'player',
        ctx: ctx ? ctx.state : 'none',      // running / suspended / none
        bytes: bytes,                        // 收到多少音频
        played: playedBytes,                 // 已排程播完多少
        playing: performance.now() < playUntil,
      }));
    }, 3000));

    /* 自动播放策略：有手势就恢复一次 */
    const resume = () => { if (ctx && ctx.state === 'suspended') ctx.resume().catch(() => {}); };
    window.addEventListener('pointerdown', resume, { once: false });

    return {
      /* 调试用：?debug 时可以从控制台注入电平，验证波形不溢出 */
      __setUpLevels: (arr) => {
        for (let i = 0; i < upLevels.length; i++) upLevels[i] = (arr[i % arr.length] || 0);
      },
      /* 上行电平快照：按时间顺序（旧 → 新）。用于「传出去没有」。 */
      upLevels: () => {
        const out = new Array(upLevels.length);
        for (let i = 0; i < upLevels.length; i++) {
          out[i] = upLevels[(upIndex + i) % upLevels.length];
        }
        return out;
      },
      /* 环境声电平快照（语音带）。用于「房间有多吵」。
         和 upLevels 分开，是因为它不该受连接状态影响。 */
      ambientLevels: () => {
        const out = new Array(ambLevels.length);
        for (let i = 0; i < ambLevels.length; i++) {
          out[i] = ambLevels[(ambIndex + i) % ambLevels.length];
        }
        return out;
      },
      /* 下行电平快照：按时间顺序（旧 → 新） */
      downLevels: () => {
        const out = new Array(downLevels.length);
        for (let i = 0; i < downLevels.length; i++) {
          out[i] = downLevels[(downIndex + i) % downLevels.length];
        }
        return out;
      },
      connected: () => !!(ws && ws.readyState === 1),
      setMic: (on) => setMic(on),

      /** 播放速度（0.75–1.4）。只影响舞台本地播放，不改服务端合成。 */
      setRate: (r) => {
        rate = Math.max(0.75, Math.min(1.4, Number(r) || 1));
      },

      start, speak,
      /** 当前采集用的设备名。虚拟声卡会整段静音，这个值必须能看见。 */
      device: () => deviceLabel,
      get micRms() { return micRms; },
      /** 当前环境声电平。和波形 / 连接状态都无关。 */
      get ambient() { return micPreRms; },
      /** 上行是不是真在传。单独一件事，别和环境声混起来。 */
      get uplink() { return !!(running && ws && ws.readyState === 1 && micOn); },
      get playing() { return performance.now() < playUntil; },
      get ready() { return running && ws && ws.readyState === 1; },

      /** 打字代替说话：绕开 ASR，直接进模型。 */
      sayText(text) {
        if (!ws || ws.readyState !== 1 || !text) return false;
        ws.send(JSON.stringify({ type: 'user_text', text }));
        return true;
      },

      get frames() { return frames; },
      get state() { return ctx ? ctx.state : 'none'; },
      resume: () => { if (ctx && ctx.state === 'suspended') ctx.resume().catch(() => {}); },
      bytes: () => ({ got: bytes, played: playedBytes }),
      stop() {
        running = false;
        if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null; }
        for (const t of timers.splice(0)) clearInterval(t);
        window.removeEventListener('pointerdown', resume);
        stopSources();
        playUntil = 0; nextPlay = 0;
        if (ws) { try { ws.close(); } catch (e) {} ws = null; }
        if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
        if (ctx) { ctx.close(); ctx = null; workletP = null; }
      }
    };
  };
})();
