/**
 * 波形条的时间常数对比（一次性分析脚本，不进生产链路）。
 *
 * 现状：ambLevels 每 20ms 写一格，64 格 = 1.28 秒；
 *       app.js 的 renderFrom 取 levelOf(arr) = 这 64 格里的**最大值**。
 *       于是显示的不是"现在多大声"，而是"最近 1.28 秒里最响的那一下"。
 *
 * 要回答两个问题：
 *   1 说完话以后条形多久落下来（窗口宽度直接决定它）
 *   2 33ms 采样 50Hz 数据源，每帧拿到的新数据量是不是在抖（拍频）
 */
const BLOCK_MS = 20;     // worklet 一块 960 样本 @48k
const WIN = 64;          // ambLevels 长度
const TICK_MS = 33;      // 现状：setInterval(33)
const SPEECH_END = 1500; // 说 1.5 秒

/** 音节起伏约 4Hz；峰值约 -32 dBFS，乘 8 后 0.2 上下（和真实说话同量级） */
function speechLevel(t) {
  if (t >= SPEECH_END) return 0;
  const syll = 0.55 + 0.45 * Math.abs(Math.sin((t / 1000) * 4 * Math.PI));
  return 0.2 * syll;
}
const shaped = (lvl) => Math.min(1, Math.pow(lvl, 0.7) * 1.25);

function simCurrent() {
  const buf = new Array(WIN).fill(0);
  let idx = 0, prev = 0;
  const out = [];
  for (let t = 0; t < 4200; t += TICK_MS) {
    const want = Math.floor(t / BLOCK_MS);
    while (prev < want) {
      buf[idx] = speechLevel(prev * BLOCK_MS);
      idx = (idx + 1) % WIN;
      prev++;
    }
    let m = 0;
    for (let i = 0; i < WIN; i++) if (buf[i] > m) m = buf[i];
    out.push({ t, sh: shaped(m) });
  }
  return out;
}

/** 建议方案：短窗 RMS + 攻击/释放包络，刷新用 rAF(60fps)，时间常数按秒算 */
function simProposed(tauA, tauR, winBlocks, fps) {
  const blocks = [];
  let prev = 0, env = 0, lastT = 0;
  const out = [];
  const step = 1000 / fps;
  for (let t = 0; t < 4200; t += step) {
    const want = Math.floor(t / BLOCK_MS);
    while (prev < want) {
      blocks.push(speechLevel(prev * BLOCK_MS));
      if (blocks.length > winBlocks) blocks.shift();
      prev++;
    }
    let s = 0;
    for (const v of blocks) s += v * v;
    const rms = blocks.length ? Math.sqrt(s / blocks.length) : 0;
    const dt = (t - lastT) / 1000;
    lastT = t;
    const a = 1 - Math.exp(-dt / (rms > env ? tauA : tauR));
    env += (rms - env) * a;
    out.push({ t, sh: shaped(env) });
  }
  return out;
}

/** 说完话之后，从第 SPEECH_END 毫秒起，落到当时高度的 frac 需要多久 */
function fall(series, frac) {
  const at = series.find((p) => p.t >= SPEECH_END);
  const target = at.sh * frac;
  for (let k = series.indexOf(at); k < series.length; k++) {
    if (series[k].sh <= target) return series[k].t - SPEECH_END;
  }
  return Infinity;
}
const peak = (s) => Math.max(...s.map((p) => p.sh));

/** 说话期间的起伏（标准差）：0 就是"整条冻住不动" */
function dyn(series) {
  const v = series.filter((p) => p.t > 400 && p.t < SPEECH_END).map((p) => p.sh);
  const m = v.reduce((a, b) => a + b, 0) / v.length;
  return Math.sqrt(v.reduce((a, b) => a + (b - m) ** 2, 0) / v.length);
}

const cur = simCurrent();
console.log('说完话 → 落到 10% / 1% 所需时间（从静音开始算）');
console.log('  现状：64 格取最大值 + 30fps       '
  + fall(cur, 0.10).toFixed(0) + ' ms / ' + fall(cur, 0.01).toFixed(0) + ' ms'
  + '   起伏 σ=' + dyn(cur).toFixed(3));

const cands = [
  [0.015, 0.120, 4, 60],   // 跟得上音节
  [0.020, 0.180, 4, 60],   // 折中
  [0.040, 0.300, 5, 60],   // 更稳（会抹掉音节）
];
for (const [a, r, w, fps] of cands) {
  const s = simProposed(a, r, w, fps);
  console.log('  建议 τa=' + (a * 1000) + 'ms τr=' + (r * 1000)
    + 'ms 窗=' + (w * BLOCK_MS) + 'ms        '
    + fall(s, 0.10).toFixed(0) + ' ms / ' + fall(s, 0.01).toFixed(0) + ' ms'
    + '   起伏 σ=' + dyn(s).toFixed(3));
}

console.log('');
const seen = {};
for (let k = 0; k < 60; k++) {
  const d = Math.floor(((k + 1) * TICK_MS) / BLOCK_MS) - Math.floor((k * TICK_MS) / BLOCK_MS);
  seen[d] = (seen[d] || 0) + 1;
}
console.log('33ms 采样 20ms 数据源：每帧新增块数 ' + JSON.stringify(seen)
  + '  ← 1/2 交替，条形一顿一顿');
console.log('');
console.log('峰值高度：现状 ' + peak(cur).toFixed(3)
  + '  建议(折中) ' + peak(simProposed(0.040, 0.300, 5, 60)).toFixed(3) + '（上限 1.0）');

// 语音内部的跟随：音节起伏还在不在（相邻帧高度差）
function jitter(s) {
  let d = 0, n = 0;
  for (let i = 1; i < s.length; i++) {
    if (s[i].t > SPEECH_END) break;
    if (s[i].t < 300) continue;
    d += Math.abs(s[i].sh - s[i - 1].sh); n++;
  }
  return d / Math.max(1, n);
}
console.log('说话期间相邻帧高度变化（越大越活）：现状 '
  + jitter(cur).toFixed(4) + '  建议 '
  + jitter(simProposed(0.040, 0.300, 5, 60)).toFixed(4));
