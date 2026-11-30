/**
 * 舞台页的语音客户端。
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

  return function create(opts) {
    const o = Object.assign({
      wsUrl: (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws?role=stage',
      bargeRatio: 0.25,        // 0.08 太敏感（空调都能触发），0.25 约等于「你盖过它」
      bargeEnabled: false,     // 关掉：改用控制台的「打断」按钮，不再猜谁能盖过谁
                               // 判据是「麦克风 ÷ 预期回声」的比值，不是绝对音量
      onSay: null, onHeard: null, onVad: null, onLog: null,
      onAiText: null, onAiDone: null, onAsr: null, onTurn: null
    }, opts || {});

    let ctx = null, stream = null, ws = null, running = false, node = null, rate = 1;
    let nextPlay = 0, playUntil = 0, spkLevel = 0;
    let sources = [], lastReport = false, bargeHits = 0, bytes = 0;
    /* 上行音频的电平（真正发到 ASR 侧的那些帧）。
       波形直接读它 —— 调试时一眼看出"有没有在传"。 */
    const upLevels = new Array(64).fill(0);
    let upIndex = 0;
    /* 下行音频的电平（真正放出来的 TTS 帧）。光环用它——"说"要有真实包络。 */
    const downLevels = new Array(64).fill(0);
    let downIndex = 0;
    let micOn = true;          // 控制台可以关掉上行
    let micRms = 0, frames = 0;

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

    async function start() {
      if (running) return true;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true, noiseSuppression: true, autoGainControl: true,
            channelCount: 1, sampleRate: SR
          }
        });
      } catch (e) {
        log('麦克风打不开：' + e.message);
        return false;
      }

      const track = stream.getAudioTracks()[0];
      const st = (track.getSettings && track.getSettings()) || {};
      if (st.echoCancellation === false) log('警告：浏览器没开 AEC');

      ctx = new AudioContext({ sampleRate: SR });
      if (ctx.state === 'suspended') { try { await ctx.resume(); } catch (e) {} }

      const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }));
      await ctx.audioWorklet.addModule(url);
      node = new AudioWorkletNode(ctx, 'cap');

      node.port.onmessage = (ev) => {
        const f = ev.data;
        frames++;
        micRms = rmsF(f);
        const up = downsample(f);
        if (ws && ws.readyState === 1 && micOn) {
          ws.send(up.buffer);
          // 记下这一帧的电平（发出去的那个，不是麦克风原始的）
          let sum = 0;
          for (let i = 0; i < up.length; i++) sum += up[i] * up[i];
          upLevels[upIndex] = Math.min(1, Math.sqrt(sum / up.length) / 4000);
          upIndex = (upIndex + 1) % upLevels.length;
        } else {
          upLevels[upIndex] = 0;
          upIndex = (upIndex + 1) % upLevels.length;
        }

        // 打断：播放中，麦克风电平远超「预期的残余」
        const playing = performance.now() < playUntil;
        if (o.bargeEnabled && playing && spkLevel > 0.02) {
          bargeHits = (micRms / spkLevel) > o.bargeRatio ? bargeHits + 1 : 0;
          if (bargeHits >= 6) { bargeHits = 0; interrupt(); }
        } else {
          bargeHits = 0;
        }
      };

      // 0 增益接到 destination：Chrome 才会拉这条图
      const sink = ctx.createGain();
      sink.gain.value = 0;
      ctx.createMediaStreamSource(stream).connect(node).connect(sink).connect(ctx.destination);

      connectWS();
      running = true;
      return true;
    }

    function connectWS() {
      ws = new WebSocket(o.wsUrl);
      ws.binaryType = 'arraybuffer';

      ws.onopen = () => {
        log('语音通道已连接');
        ws.send(JSON.stringify({ type: 'config', echo: true }));
      };
      // 服务端会重启，公网也不稳。断线必须自己回来，不能等刷新。
      ws.onclose = () => {
        log('语音通道断开，2 秒后重连');
        if (running) setTimeout(connectWS, 2000);
      };
      ws.onerror = () => log('语音通道出错');

      ws.onmessage = (ev) => {
        if (typeof ev.data === 'string') {
          let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
          if (m.type === 'vad' && o.onVad) o.onVad(m);
          else if (m.type === 'heard' && o.onHeard) o.onHeard(m);
          else if (m.type === 'say' && o.onSay) o.onSay(m);
          else if (m.type === 'ai_text' && o.onAiText) o.onAiText(m);
          else if (m.type === 'ai_done' && o.onAiDone) o.onAiDone(m);
          else if (m.type === 'asr' && o.onAsr) o.onAsr(m);
          else if (m.type === 'translation' && o.onTranslation) o.onTranslation(m);
          else if (m.type === 'directive' && o.onDirective) o.onDirective(m);
          else if (m.type === 'subtitle' && o.onSubtitle) o.onSubtitle(m);
          else if (m.type === 'busy' && o.onBusy) o.onBusy(m);
          else if (m.type === 'stop_play') { stopPlayback(false); }
          else if (m.type === 'mic') { setMic(m.on); }
          else if (m.type === 'muted' && o.onMuted) o.onMuted(m);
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
      playedBytes += ab.byteLength;

      const buf = ctx.createBuffer(1, i16.length, SR);
      const ch = buf.getChannelData(0);
      for (let i = 0; i < i16.length; i++) ch[i] = i16[i] / 32768;

      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.playbackRate.value = rate;
      src.connect(ctx.destination);
      sources.push(src);
      src.onended = () => { sources = sources.filter((x) => x !== src); };

      const t = Math.max(ctx.currentTime + 0.06, nextPlay);
      src.start(t);
      nextPlay = t + buf.duration / rate;
      playUntil = Math.max(playUntil, performance.now() + (t - ctx.currentTime + buf.duration / rate) * 1000);
      const rms = rmsF(ch);
      spkLevel = Math.max(spkLevel, rms);
      downLevels[downIndex] = Math.min(1, rms);
      downIndex = (downIndex + 1) % downLevels.length;
    }

    /* 打断：把正在放的立刻掐掉，并告诉服务端。
       这是主播按的那个红色按钮，也是页面上"盖过她"时的行为。 */
    function stopPlayback(notify) {
      sources.forEach((s) => { try { s.stop(); } catch (e) {} });
      sources = []; nextPlay = 0; playUntil = 0; spkLevel = 0; lastReport = false;
      downLevels.fill(0);          // 光环立刻压暗，别让人误以为还在说
      if (notify !== false && ws && ws.readyState === 1) {
        ws.send(JSON.stringify({ type: 'play', state: 'end' }));
        ws.send(JSON.stringify({ type: 'interrupt', why: 'console' }));
      }
      log('已停止播放');
    }

    function interrupt() {
      sources.forEach((s) => { try { s.stop(); } catch (e) {} });
      sources = []; nextPlay = 0; playUntil = 0; spkLevel = 0; lastReport = false;
      downLevels.fill(0);          // 光环立刻压暗，别让人误以为还在说
      if (ws && ws.readyState === 1) {
        ws.send(JSON.stringify({ type: 'play', state: 'end' }));
        ws.send(JSON.stringify({ type: 'interrupt', why: 'barge' }));
      }
      log('被打断');
    }

    /* 真正开/关麦克风。
       准备阶段不该占用麦克风 —— 那时候只有导演在打字，
       开着采集既没用，也会让人以为"它在听"。 */
    async function setMic(on) {
      micOn = !!on;
      if (o.onMic) o.onMic(micOn);
      if (!micOn) {
        upLevels.fill(0);          // 波形立刻压平，别让人误以为在传
        if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
        if (node) { try { node.disconnect(); } catch (e) {} node = null; }
        running = false;
        log('麦克风已关（不采集）');
      } else {
        await start();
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
    setInterval(() => {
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
    }, 100);

    /* 播放器状态上报：没声音的时候，"是不是浏览器把声音掐了"一眼能看出来 */
    let playedBytes = 0;
    setInterval(() => {
      if (!ws || ws.readyState !== 1) return;
      ws.send(JSON.stringify({
        type: 'player',
        ctx: ctx ? ctx.state : 'none',      // running / suspended / none
        bytes: bytes,                        // 收到多少音频
        played: playedBytes,                 // 播放了多少
        playing: performance.now() < playUntil,
      }));
    }, 3000);

    /* 自动播放策略：有手势就恢复一次 */
    const resume = () => { if (ctx && ctx.state === 'suspended') ctx.resume().catch(() => {}); };
    window.addEventListener('pointerdown', resume, { once: false });

    return {
      /* 调试用：?debug 时可以从控制台注入电平，验证波形不溢出 */
      __setUpLevels: (arr) => {
        for (let i = 0; i < upLevels.length; i++) upLevels[i] = (arr[i % arr.length] || 0);
      },
      /* 上行电平快照：按时间顺序（旧 → 新） */
      upLevels: () => {
        const out = new Array(upLevels.length);
        for (let i = 0; i < upLevels.length; i++) {
          out[i] = upLevels[(upIndex + i) % upLevels.length];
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

      start, speak, interrupt,
      get micRms() { return micRms; },
      get playing() { return performance.now() < playUntil; },
      get ready() { return running && ws && ws.readyState === 1; },
      get bytes() { return bytes; },

      /** 打字代替说话：绕开 ASR，直接进模型。 */
      sayText(text) {
        if (!ws || ws.readyState !== 1 || !text) return false;
        ws.send(JSON.stringify({ type: 'user_text', text }));
        return true;
      },

      /** 送一帧给本地视觉。画面不出这台机器。 */
      frame(blob) {
        if (!ws || ws.readyState !== 1) return;
        blob.arrayBuffer().then((buf) => {
          const u8 = new Uint8Array(buf);
          let bin = '';
          for (let i = 0; i < u8.length; i++) bin += String.fromCharCode(u8[i]);
          ws.send(JSON.stringify({ type: 'frame', data: btoa(bin) }));
        }).catch(() => {});
      },

      get frames() { return frames; },
      get state() { return ctx ? ctx.state : 'none'; },
      resume: () => { if (ctx && ctx.state === 'suspended') ctx.resume().catch(() => {}); },
      bytes: () => ({ got: bytes, played: playedBytes }),
      stop() {
        running = false;
        if (ws) { try { ws.close(); } catch (e) {} ws = null; }
        if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
        if (ctx) { ctx.close(); ctx = null; }
      }
    };
  };
})();
