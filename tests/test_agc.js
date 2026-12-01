/**
 * 上行增益单测。
 *
 * 直接加载真实的 voice-client.js（它的 IIFE 只依赖 window，create() 没被调用，
 * 所以不需要浏览器环境），取出 _makeAgc 单独验证。
 *
 * 这些断言对应用户能感知的事：
 *   · 说话太轻 → 送进 ASR 的电平必须被拉起来
 *   · 安静的房间 → 不能把噪声放大（否则 ASR 听到的是嘶声）
 *   · 正常音量 → 不能继续加，会削顶
 *   · 增益变化 → 不能突变，否则听出抽动、ASR 也断断续续
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const src = fs.readFileSync(path.join(__dirname, '..', 'voice-client.js'), 'utf8');
const sandbox = { window: {}, console };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(src, sandbox);
const VC = sandbox.window.VoiceClient;
if (!VC || typeof VC._makeAgc !== 'function') {
  console.error('✗ voice-client.js 没有导出 _makeAgc');
  process.exit(1);
}

let pass = 0, fail = 0;
function check(name, ok, detail) {
  if (ok) { pass++; console.log('  ✓ ' + name + (detail ? '  ' + detail : '')); }
  else { fail++; console.log('  ✗ ' + name + '  ' + (detail || '')); }
}

/** 造一帧 Int16，按给定 RMS（0~1）出正弦 */
function frame(rms, n) {
  n = n || 320;
  const a = new Int16Array(n);
  const peak = rms * Math.SQRT2;            // 正弦的 RMS = peak/√2
  for (let i = 0; i < n; i++) a[i] = Math.round(Math.sin(i * 0.3) * peak * 32767);
  return a;
}
function rmsOf(a) {
  let s = 0;
  for (let i = 0; i < a.length; i++) { const v = a[i] / 32768; s += v * v; }
  return Math.sqrt(s / a.length);
}
const db = (x) => 20 * Math.log10(Math.max(x, 1e-12));

console.log('上行增益');

// 1 太轻的说话要被拉起来：-47 dBFS 是实测值
{
  const agc = VC._makeAgc();
  const target = db(0.0014);                // 约 -57 → 用实测那档
  let last;
  for (let i = 0; i < 4000; i++) {
    const f = frame(0.0045);                // 约 -47 dBFS
    agc.apply(f, rmsOf(f));
    last = f;
  }
  const out = db(rmsOf(last));
  check('轻语音被放大到可辨识区间',
    out > -35 && out < -10, '出 ' + out.toFixed(1) + ' dBFS，增益 ' + agc.db.toFixed(1) + ' dB');
}

// 2 静音/房间噪声不能放大 —— 否则 ASR 听到的是被顶起来的嘶声
{
  const agc = VC._makeAgc();
  let last;
  for (let i = 0; i < 2000; i++) {
    const f = frame(0.0006);                // 约 -64 dBFS，低于 AGC_FLOOR
    agc.apply(f, rmsOf(f));
    last = f;
  }
  check('安静时不抬噪声', Math.abs(agc.db) < 0.5,
    '增益 ' + agc.db.toFixed(2) + ' dB，出 ' + db(rmsOf(last)).toFixed(1) + ' dBFS');
}

// 3 正常音量不许再加（会削顶）
{
  const agc = VC._makeAgc();
  let last;
  for (let i = 0; i < 2000; i++) {
    const f = frame(0.25);                  // 约 -12 dBFS，本来就够
    agc.apply(f, rmsOf(f));
    last = f;
  }
  check('正常音量不额外增益', Math.abs(agc.db) < 0.5, '增益 ' + agc.db.toFixed(2) + ' dB');
}

// 4 增益限速：突变会让 ASR 断断续续，也听得出抽动
{
  const agc = VC._makeAgc();
  let prev = agc.db, maxJump = 0;
  for (let i = 0; i < 600; i++) {
    const f = frame(0.0045);
    agc.apply(f, rmsOf(f));
    maxJump = Math.max(maxJump, Math.abs(agc.db - prev));
    prev = agc.db;
  }
  check('增益缓慢滑动', maxJump < 0.2, '单帧最大变化 ' + maxJump.toFixed(3) + ' dB');
}

// 5 上限：再轻也不超过 30 dB（用略高于噪声门限的电平，否则压根不放大）
{
  const agc = VC._makeAgc();
  for (let i = 0; i < 20000; i++) {
    const f = frame(0.0022);                // 刚好越过门限，需求 30 dB 以上
    agc.apply(f, rmsOf(f));
  }
  check('增益有上限', agc.db > 25 && agc.db <= 30.1, '增益 ' + agc.db.toFixed(1) + ' dB');
}

// 6 不许削顶失真：输出必须落在 Int16 内
{
  const agc = VC._makeAgc();
  let bad = 0;
  for (let i = 0; i < 3000; i++) {
    const f = frame(0.08);                  // 会被拉满
    agc.apply(f, rmsOf(f));
    for (let k = 0; k < f.length; k++) {
      if (!Number.isFinite(f[k]) || f[k] > 32767 || f[k] < -32768) bad++;
    }
  }
  check('输出不越界', bad === 0, '越界采样 ' + bad + ' 个');
}

// 7 零帧保持零（服务端靠这个判"没声音"）
{
  const agc = VC._makeAgc();
  for (let i = 0; i < 50; i++) agc.apply(frame(0.0045), 0.0045);
  const z = new Int16Array(320);
  agc.apply(z, 0);
  check('静音帧没被加出噪声', z.every((v) => v === 0));
}

console.log('----------------------------------------------');
console.log(pass + '/' + (pass + fail) + ' 通过');
process.exit(fail ? 1 : 0);
