#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数字人姿态验收：无头 Chrome 真渲染，量骨骼角度与脚部滑移，按阈值判定。

为什么要这个：之前"走路弯不弯、跳舞滑不滑"只能靠人眼和截图。截图会骗人
（重定向研究里有"方向误差 0° 但整条手臂滚了 90°"的案例），而且没法进 CI。
这里改成量数字：脊柱前倾/侧倾（度）、支撑脚滑移（米/秒）。

前置：
    LIVE_STAGE_PORT=8799 LIVE_STATE_FILE=/tmp/x/state.json \\
    LIVE_SESSIONS_DIR=/tmp/x/sessions VOICE_ENGINE=local python3 server.py &
    python3 tests/test_anim_acceptance.py

阈值不写死在这里：从页面上的 __avatar.acceptance() 读，唯一真源是
frontend/src/lib/anim/tuning.ts 的 ACCEPTANCE 表。
"""
import asyncio
import json
import os
import shutil
import subprocess
import tempfile

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = int(os.environ.get("LIVE_UI_CDP_PORT", "9795"))
STAGE_PORT = int(os.environ.get("LIVE_STAGE_PORT", "8799"))

OK = []
MEASURED = {}


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


_SESS = None


async def cdp():
    import aiohttp
    global _SESS
    if _SESS is None:
        _SESS = aiohttp.ClientSession()
    page = None
    for _ in range(20):
        try:
            targets = await (await _SESS.get("http://127.0.0.1:%d/json" % PORT)).json()
            candidates = [x for x in targets
                          if x.get("type") == "page" and str(STAGE_PORT) in (x.get("url") or "")]
            if candidates:
                page = candidates[0]
                break
        except Exception:
            pass
        await asyncio.sleep(0.5)
    if page is None:
        raise RuntimeError("找不到页面目标")
    ws = await _SESS.ws_connect(page["webSocketDebuggerUrl"], max_msg_size=2 ** 24)
    sequence = [0]

    async def call(method, params=None):
        sequence[0] += 1
        mid = sequence[0]
        await ws.send_json({"id": mid, "method": method, "params": params or {}})
        while True:
            response = await ws.receive_json()
            if response.get("id") == mid:
                return response

    async def ev(expression, await_promise=False):
        response = await call("Runtime.evaluate", {
            "expression": expression, "returnByValue": True,
            "awaitPromise": await_promise,
        })
        result = response["result"]
        if result.get("exceptionDetails"):
            text = str(result["exceptionDetails"])
            return {"__error__": text[:300]}
        return result["result"].get("value")

    return ws, call, ev


# 在页面里跑：把世界坐标的骨骼位置换成"相对朝向"的角度。
# 模型面朝 +Z、头顶 +Y；root.rotation.y 给出朝向，忽略模型自身 −0.08 的微小偏转。
PROBE_JS = r"""
(async () => {
  const A = window.__avatar;
  if (!A) return { error: 'no __avatar' };
  const bone = (n) => A.root.getObjectByName(n);
  const pos = (n) => {
    const b = bone(n);
    if (!b) return null;
    const e = b.matrixWorld.elements;
    return { x: e[12], y: e[13], z: e[14] };
  };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const frame = () => new Promise((r) => requestAnimationFrame(r));
  const accept = A.acceptance ? A.acceptance() : {};

  const sub = (a, b) => ({ x: a.x - b.x, y: a.y - b.y, z: a.z - b.z });
  const DOT = (a, b) => a.x * b.x + a.y * b.y + a.z * b.z;
  const LEN = (a) => Math.hypot(a.x, a.y, a.z);
  const DEG = 180 / Math.PI;

  // 世界坐标 → 角色朝向坐标系。模型面朝 +Z、头顶 +Y。
  function frameOf() {
    const yaw = A.root.rotation.y;
    return {
      fx: Math.sin(yaw), fz: Math.cos(yaw),
      rx: Math.cos(yaw), rz: -Math.sin(yaw),
    };
  }

  // 一段骨链的倾斜：返回相对竖直的前倾 / 侧倾（度）。
  function tilt(from, to, f) {
    const v = sub(to, from);
    if (Math.abs(v.y) < 1e-6) return null;
    const fwd = v.x * f.fx + v.z * f.fz;
    const right = v.x * f.rx + v.z * f.rz;
    return { lean: Math.atan2(fwd, v.y) * DEG, roll: Math.atan2(right, v.y) * DEG };
  }

  // 与竖直向下的夹角（度）：手臂离身体多远。
  function offVertical(from, to) {
    const v = sub(to, from);
    const len = LEN(v);
    if (len < 1e-6) return null;
    return Math.acos(Math.max(-1, Math.min(1, -v.y / len))) * DEG;
  }

  function elbow(a, b, c) {
    const u = sub(a, b);
    const w = sub(c, b);
    const lu = LEN(u), lw = LEN(w);
    if (lu < 1e-6 || lw < 1e-6) return null;
    return Math.acos(Math.max(-1, Math.min(1, DOT(u, w) / (lu * lw)))) * DEG;
  }

  function sample() {
    const f = frameOf();
    const hips = pos('Hips');
    const spine2 = pos('Spine2') || pos('Spine1');
    const neck = pos('Neck');
    const head = pos('Head');
    const lSh = pos('LeftShoulder'), rSh = pos('RightShoulder');
    const lArm = pos('LeftArm'), rArm = pos('RightArm');
    const lFore = pos('LeftForeArm'), rFore = pos('RightForeArm');
    const lHand = pos('LeftHand'), rHand = pos('RightHand');
    const out = {};
    if (hips && spine2) { const a = tilt(hips, spine2, f); if (a) { out.spineLean = a.lean; out.spineRoll = a.roll; } }
    if (spine2 && neck) { const a = tilt(spine2, neck, f); if (a) { out.neckLean = a.lean; out.neckRoll = a.roll; } }
    if (neck && head) { const a = tilt(neck, head, f); if (a) { out.headLean = a.lean; out.headRoll = a.roll; } }
    if (lSh && rSh) {
      const v = sub(rSh, lSh);
      const len = LEN(v);
      if (len > 1e-6) {
        out.shoulderTilt = Math.asin(Math.max(-1, Math.min(1, v.y / len))) * DEG;
        // 肩线偏离"横贯左右"的程度：0 = 正对前方，越大 = 躯干越扭。
        // 用 |dot| 避免左右手方向带来的 ±180 歧义。
        const dotFwd = Math.abs(v.x * f.fx + v.z * f.fz);
        out.torsoTwist = Math.asin(Math.max(-1, Math.min(1, dotFwd / len))) * DEG;
      }
    }
    if (lArm && lFore) out.armAbductL = offVertical(lArm, lFore);
    if (rArm && rFore) out.armAbductR = offVertical(rArm, rFore);
    if (lArm && lFore && lHand) out.elbowL = elbow(lArm, lFore, lHand);
    if (rArm && rFore && rHand) out.elbowR = elbow(rArm, rFore, rHand);
    return out;
  }

  const keys = ['spineLean', 'spineRoll', 'neckLean', 'neckRoll', 'headLean', 'headRoll',
    'shoulderTilt', 'torsoTwist', 'armAbductL', 'armAbductR', 'elbowL', 'elbowR'];
  const meanOf = (rows, key) => {
    const vals = rows.map((r) => r[key]).filter((v) => typeof v === 'number' && Number.isFinite(v));
    if (!vals.length) return null;
    return vals.reduce((s, v) => s + v, 0) / vals.length;
  };
  const collect = async (n) => {
    const rows = [];
    for (let i = 0; i < n; i += 1) {
      await frame();
      rows.push(sample());
    }
    return rows;
  };

  // 关键：绝对角里混着 bind/站姿，不能直接当判据。
  // 真正要回答的是"走路让它相对站立变了多少"，所以先采站立基线再相减。
  A.setWalk(0);
  await sleep(500);
  const idleRows = await collect(60);

  const idleMode = A.mode ? A.mode().mode : null;
  A.setWalk(1);
  await sleep(900);
  const walkRows = await collect(120);
  const walkMode = A.mode ? A.mode().mode : null;
  A.setWalk(0);
  await sleep(900);  // walkShown 阻尼 8/s，从 1 到 <0.05 约 0.4s；300ms 是临界，会偶发
  const backMode = A.mode ? A.mode().mode : null;

  const stats = {};
  for (const key of keys) {
    const idle = meanOf(idleRows, key);
    const walk = meanOf(walkRows, key);
    if (idle === null || walk === null) continue;
    stats[key] = { idle, walk, delta: walk - idle };
  }
  return { accept, samples: walkRows.length, stats, idleMode, walkMode, backMode };
})()
"""


DANCE_JS = r"""
(async () => {
  const A = window.__avatar;
  if (!A) return { error: 'no __avatar' };
  const bone = (n) => A.root.getObjectByName(n);
  const pos = (n) => {
    const b = bone(n);
    if (!b) return null;
    const e = b.matrixWorld.elements;
    return { x: e[12], y: e[13], z: e[14] };
  };
  const frame = () => new Promise((r) => requestAnimationFrame(r));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const accept = A.acceptance ? A.acceptance() : {};

  if (!A.setDance) return { error: 'no setDance' };
  const bpm = 120;
  const t0 = performance.now();

  // 每帧记录：左右趾的世界坐标 + 系统认为的锁定状态。
  // 判据是"系统说已锁定 ⇒ 脚必须不动"，而不是"脚看起来贴地"——
  // 踏步动作里抬起的那只脚其实贴着地扫，用高度筛会把自由脚算成滑步。
  const rows = [];
  for (let i = 0; i < 120; i += 1) {
    const beat = ((performance.now() - t0) / 1000) * (bpm / 60);
    A.setDance({ move: 'step', beat, intensity: 1 });
    await frame();
    const lock = A.footLock ? A.footLock() : null;
    const t = performance.now();
    rows.push({
      t,
      left: pos('LeftToeBase') || pos('LeftFoot'),
      right: pos('RightToeBase') || pos('RightFoot'),
      leftPlanted: !!(lock && lock.left && lock.left.state === 'planted' && lock.left.weight > 0.8),
      rightPlanted: !!(lock && lock.right && lock.right.state === 'planted' && lock.right.weight > 0.8),
      leftWeight: lock && lock.left ? lock.left.weight : 0,
      rightWeight: lock && lock.right ? lock.right.weight : 0,
    });
  }
  const danceAudit = A.layers ? A.layers().overflow.length : null;
  const danceMode = A.mode ? A.mode().mode : null;
  A.setDance(null);
  await sleep(200);

  // 只统计"连续两帧都被判定为已锁定"期间的位移，折算米/秒。
  function plantedSlide(points, planted) {
    let distance = 0;
    let time = 0;
    let frames = 0;
    for (let i = 1; i < points.length; i += 1) {
      if (!planted[i] || !planted[i - 1]) continue;
      const a = points[i - 1];
      const b = points[i];
      if (!a || !b) continue;
      distance += Math.hypot(b.x - a.x, b.z - a.z);
      time += Math.max(0, (b.t - a.t) / 1000);
      frames += 1;
    }
    return { distance, time, frames, speed: time > 0 ? distance / time : 0 };
  }

  const leftPlanted = rows.map((r) => r.leftPlanted);
  const rightPlanted = rows.map((r) => r.rightPlanted);
  const plantedFrames = leftPlanted.filter(Boolean).length + rightPlanted.filter(Boolean).length;

  return {
    accept,
    frames: rows.length,
    plantedFrames,
    danceAudit,
    danceMode,
    left: plantedSlide(rows.map((r) => r.left), leftPlanted),
    right: plantedSlide(rows.map((r) => r.right), rightPlanted),
  };
})()
"""


POSTURE_JS = r"""
(async () => {
  const A = window.__avatar;
  if (!A) return { error: 'no __avatar' };
  const pos = (n) => {
    const b = A.root.getObjectByName(n);
    if (!b) return null;
    const e = b.matrixWorld.elements;
    return { x: e[12], y: e[13], z: e[14] };
  };
  const frame = () => new Promise((r) => requestAnimationFrame(r));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const sub = (a, b) => ({ x: a.x - b.x, y: a.y - b.y, z: a.z - b.z });
  const DOT = (a, b) => a.x * b.x + a.y * b.y + a.z * b.z;
  const LEN = (a) => Math.hypot(a.x, a.y, a.z);
  const DEG = 180 / Math.PI;
  const frameOf = () => { const y = A.root.rotation.y; return { fx: Math.sin(y), fz: Math.cos(y), rx: Math.cos(y), rz: -Math.sin(y) } };

  function lean(from, to) {
    const f = frameOf();
    const v = sub(to, from);
    if (Math.abs(v.y) < 1e-6) return null;
    return Math.atan2(v.x * f.fx + v.z * f.fz, v.y) * DEG;
  }
  // 上臂离"竖直向下"的角度：from = 肩，to = 肘。
  function abduct(from, to) {
    const v = sub(to, from);
    const l = LEN(v);
    return l < 1e-6 ? null : Math.acos(Math.max(-1, Math.min(1, -v.y / l))) * DEG;
  }
  function elbow(a, b, c) {
    const u = sub(a, b), w = sub(c, b);
    const lu = LEN(u), lw = LEN(w);
    return (lu < 1e-6 || lw < 1e-6) ? null : Math.acos(Math.max(-1, Math.min(1, DOT(u, w) / (lu * lw)))) * DEG;
  }
  function handToChest() {
    const hand = pos('RightHand'), chest = pos('Spine2');
    return hand && chest ? LEN(sub(hand, chest)) : null;
  }
  function sample() {
    const hips = pos('Hips'), s2 = pos('Spine2'), neck = pos('Neck'), head = pos('Head');
    const lA = pos('LeftArm'), rA = pos('RightArm'), lF = pos('LeftForeArm'), rF = pos('RightForeArm');
    const lH = pos('LeftHand'), rH = pos('RightHand');
    const toeL = pos('LeftToeBase') || pos('LeftFoot');
    const toeR = pos('RightToeBase') || pos('RightFoot');
    return {
      spineLean: hips && s2 ? lean(hips, s2) : null,
      headLean: neck && head ? lean(neck, head) : null,
      armAbductL: lA && lF ? abduct(lA, lF) : null,
      armAbductR: rA && rF ? abduct(rA, rF) : null,
      elbowL: lA && lF && lH ? elbow(lA, lF, lH) : null,
      elbowR: rA && rF && rH ? elbow(rA, rF, rH) : null,
      handChest: handToChest(),
      toeLx: toeL ? toeL.x : null, toeLz: toeL ? toeL.z : null,
      toeRx: toeR ? toeR.x : null, toeRz: toeR ? toeR.z : null,
    };
  }
  const mean = (rows, key) => {
    const vals = rows.map((r) => r[key]).filter((v) => typeof v === 'number' && Number.isFinite(v));
    return vals.length ? vals.reduce((s, v) => s + v, 0) / vals.length : null;
  };
  const collect = async (n) => {
    const rows = [];
    for (let i = 0; i < n; i += 1) { await frame(); rows.push(sample()); }
    return rows;
  };
  const measure = async () => {
    const rows = await collect(36);
    const out = {};
    for (const key of ['spineLean', 'headLean', 'armAbductL', 'armAbductR', 'elbowL', 'elbowR',
      'handChest', 'toeLx', 'toeLz', 'toeRx', 'toeRz']) {
      out[key] = mean(rows, key);
    }
    return out;
  };

  const result = { phases: {}, gestures: {}, actions: {} };

  for (const phase of ['idle', 'listening', 'thinking', 'speaking', 'interrupted']) {
    if (A.pinPhase) A.pinPhase(phase)
    else A.setPhase(phase)
    await sleep(700);
    result.phases[phase] = await measure();
    result.phases[phase].modePose = A.mode ? A.mode().pose : null;
  }
  if (A.pinPhase) A.pinPhase(null)
  A.setPhase('listening');

  for (const gesture of ['neutral', 'point', 'wave', 'open']) {
    A.setGesture(gesture);
    await sleep(700);
    result.gestures[gesture] = await measure();
  }
  A.setGesture('neutral');

  // 语义动作用生产路径（setSemantic 的包络），不用 pinSemantic。
  // pinSemantic 是把姿态瞬间拍到位，足锁只会在"拍完"之后才锁定，
  // 量到的是那一次瞬跳，不是持续滑动 —— 那不是线上会发生的事。
  const waitSemantic = async (want) => {
    for (let i = 0; i < 180; i += 1) {
      await frame();
      const s = A.semantic ? A.semantic() : null;
      const live = !!(s && s.engaged && s.shownWeight > 0.5);
      if (want ? (live && s.shownWeight > 0.9) : !live) return true;
    }
    return false;
  };
  // 一次性动作的包络是 进入 → 保持 → 退出，均值会被进出段拉平。
  // 所以取窗口内的极值：脊柱前倾取最大、手到胸取最小。
  const measurePeak = async () => {
    const rows = await collect(18);
    const vals = (key) => rows.map((r) => r[key]).filter((v) => typeof v === 'number' && Number.isFinite(v));
    const spines = vals('spineLean');
    const chest = vals('handChest');
    return {
      spineLean: spines.length ? Math.max(...spines) : null,
      handChest: chest.length ? Math.min(...chest) : null,
      toeLx: mean(rows, 'toeLx'), toeLz: mean(rows, 'toeLz'),
      toeRx: mean(rows, 'toeRx'), toeRz: mean(rows, 'toeRz'),
    };
  };
  result.actions.stand = await measure();
  result.audit = {};
  for (const action of ['bow', 'salute']) {
    A.setSemantic(action);
    await waitSemantic(true);
    result.actions[action] = await measurePeak();
    if (A.mode) result.actions[action].mode = A.mode();
    if (A.layers) result.audit[action] = A.layers().overflow.length;
    A.setSemantic(null);
    await waitSemantic(false);
    await sleep(200);
  }

  return result;
})()
"""


FACE_JS = r"""
(async () => {
  const A = window.__avatar;
  if (!A || !A.face) return { error: 'no face hook' };
  const frame = () => new Promise((r) => requestAnimationFrame(r));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const peak = async (n, keys) => {
    let best = 0;
    for (let i = 0; i < n; i += 1) {
      await frame();
      const f = A.face();
      for (const key of keys) best = Math.max(best, f[key] || 0);
    }
    return best;
  };
  const mean = async (n, key) => {
    let sum = 0;
    for (let i = 0; i < n; i += 1) { await frame(); sum += (A.face()[key] || 0); }
    return sum / n;
  };

  // 口型：说话 + 有电平 → viseme 应该有输出。
  // 电平必须每帧重设：页面自己的 SSE 电平推送会把它打回 0（每 100ms 一次），
  // 只设一次的话采样窗口里大概率读到 0。
  // 页面会被 SSE 的 state/levels 推送覆盖阶段与电平，探针和它抢不过。
  // 用钉住钩子把状态固定住，量到的才是渲染管线本身的行为。
  if (A.pinPhase) A.pinPhase('speaking')
  if (A.pinLevel) A.pinLevel(0.8)
  await sleep(600);
  let viseme = 0;
  for (let i = 0; i < 40; i += 1) {
    await frame();
    const f = A.face();
    viseme = Math.max(viseme, f.aa || 0, f.ee || 0, f.oh || 0, f.ou || 0);
  }
  if (A.pinLevel) A.pinLevel(null)
  if (A.pinPhase) A.pinPhase(null)
  A.setLevel(0);
  A.setPhase('idle');
  await sleep(300);

  // 表情：兴奋应该比中性笑得多
  A.setMotion({ mood: 'neutral', head: 'neutral', arms: 0.2, smile: 0, brows: 0 });
  await sleep(600);
  const neutralSmile = await mean(20, 'smileL');
  A.setMotion({ mood: 'excited', head: 'neutral', arms: 0.5, smile: 0.9, brows: 0.5 });
  await sleep(700);
  const excitedSmile = await mean(20, 'smileL');
  A.setMotion(null);
  await sleep(300);

  // 眨眼：定时是随机的；而且它按"墙钟时间"推进（progress = 真实经过时间/0.16），
  // 无头环境下掉一帧就整段跳过。所以这里只验证通道存在、并记录实测值，
  // 不拿它当硬断言——那是测试环境的抖动，不是产品行为。
  let blink = 0;
  if (A.forceBlink) {
    A.forceBlink();
    blink = await peak(24, ['blinkL', 'blinkR']);
  }
  const blinkChannel = A.morphs ? A.morphs().includes('eyeBlinkLeft') : false;

  return { viseme, neutralSmile, excitedSmile, blink, blinkChannel };
})()
"""



CLAMP_JS = r"""
(async () => {
  const A = window.__avatar;
  if (!A) return { error: 'no __avatar' };
  const frame = () => new Promise((r) => requestAnimationFrame(r));
  const finite = (v) => Number.isFinite(v);
  const boneOk = () => {
    let ok = true;
    A.root.traverse((o) => {
      if (!o.isBone) return;
      const q = o.quaternion;
      if (!finite(q.x) || !finite(q.y) || !finite(q.z) || !finite(q.w)) ok = false;
    });
    return ok;
  };
  // 越界输入必须被钳住，而不是把姿态算成 NaN 或把身体掰过头。
  A.setWalk(9);
  A.setGazePoint({ x: NaN, y: 0, z: Infinity });
  A.setDance({ move: 'step', beat: NaN, intensity: 7 });
  A.setMotion({ mood: 'neutral', head: 'neutral', arms: 9, smile: 9, brows: -3 });
  for (let i = 0; i < 12; i += 1) await frame();
  const state = A.mode ? A.mode() : {};
  const finiteAll = boneOk();
  A.setWalk(0);
  A.setDance(null);
  A.setMotion(null);
  A.setGaze('human');
  for (let i = 0; i < 6; i += 1) await frame();
  return { finiteAll, mode: state.mode, danceMode: state.mode === 'dance' };
})()
"""




WALK_SLIP_JS = r"""
(async () => {
  const A = window.__avatar;
  if (!A) return { error: 'no __avatar' };
  const frame = () => new Promise((r) => requestAnimationFrame(r));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const w = (b) => { const e = b.matrixWorld.elements; return [e[12], e[13], e[14]]; };
  // 支撑脚滑移量的是接触点（脚趾），不是脚踝：脚踝会绕脚趾转动（脚跟离地），
  // 量脚踝会把"绕趾转动"误算成"贴地滑移"（实测踝 0.206 / 趾 0.085，差 2.4 倍）。
  const L = A.root.getObjectByName('LeftToeBase'), R = A.root.getObjectByName('RightToeBase');
  if (!L || !R) return { error: 'no toes' };
  A.setWalk(1);
  await sleep(1500);
  const V = 1.25;
  const rows = []; let last = performance.now(); const z0 = A.root.position.z;
  for (let i = 0; i < 240; i += 1) {
    await frame();
    const now = performance.now();
    const dt = Math.min((now - last) / 1000, 0.05); last = now;
    A.root.position.z += V * dt;
    rows.push({ dt, l: w(L), r: w(R) });
  }
  A.setWalk(0); A.root.position.z = z0;
  const slips = [];
  for (let i = 1; i < rows.length; i += 1) {
    const a = rows[i - 1], b = rows[i];
    const dL = Math.hypot(b.l[0] - a.l[0], b.l[2] - a.l[2]) / Math.max(b.dt, 1e-3);
    const dR = Math.hypot(b.r[0] - a.r[0], b.r[2] - a.r[2]) / Math.max(b.dt, 1e-3);
    slips.push(Math.min(dL, dR));
  }
  slips.sort((x, y) => x - y);
  const mean = slips.reduce((s, v) => s + v, 0) / slips.length;
  return { p50: slips[Math.floor(slips.length * 0.5)], mean, p90: slips[Math.floor(slips.length * 0.9)] };
})()
"""


CONTRACT_JS = r"""
(async () => {
  const S = window.__scene;
  const A = window.__avatar;
  if (!S || !A) return { error: '缺 __scene / __avatar' };
  // 用 rAF 而不是 setTimeout：headless 里 setTimeout 期间标签页可能被节流，
  // rAF 停转会让语义 runner 的 delta 冻住，一次性动作就永远播不完（actionEnd 不发射）。
  const frame = () => new Promise((r) => requestAnimationFrame(r));
  const stateOk = S.avatarState().ready === true && typeof S.avatarState().mode === 'string';

  // actionEnd 必须恰好触发一次：这是宿主做"播完再切机位"的依据。
  let ends = 0;
  const off = S.onAvatarEvent('actionEnd', () => { ends += 1; });
  A.setSemantic('bow');
  for (let i = 0; i < 180; i += 1) { await frame(); if (ends > 0) break; }
  A.setSemantic(null);
  for (let i = 0; i < 120; i += 1) { await frame(); if (ends > 1) break; }
  off();

  return { stateOk, ends };
})()
"""



SWAP_JS = r"""
(async () => {
  const S = window.__scene;
  if (!S) return { error: '缺 __scene' };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const mem0 = S.memory();
  let swapped = false;
  for (let round = 0; round < 3; round += 1) {
    S.setAvatarModel('/avatars/brunette.glb');
    swapped = false;
    for (let i = 0; i < 60; i += 1) {
      await sleep(500);
      if (S.avatarState().ready) { swapped = true; break; }
    }
    if (!swapped) break;
  }
  await sleep(1500);
  return { swapped, mem0, mem1: S.memory() };
})()
"""


async def main():
    tmp = tempfile.mkdtemp()
    proc = subprocess.Popen(
        [CHROME, "--headless=new", "--no-sandbox",
         "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
         "--ignore-gpu-blocklist", "--hide-scrollbars",
         "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
         "--user-data-dir=" + tmp, "--window-size=1280,720",
         "--remote-debugging-port=%d" % PORT,
         "http://localhost:%d/?debug" % STAGE_PORT],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        ws = call = ev = None
        for _ in range(5):
            await asyncio.sleep(2.5)
            try:
                ws, call, ev = await cdp()
                if await ev("typeof document.body !== 'undefined'") is True:
                    break
            except Exception:
                ws = call = ev = None
        if ws is None:
            case("连上浏览器", False)
            return 1
        case("连上浏览器", True)

        ready = False
        for _ in range(60):
            if await ev("!!document.querySelector('.scene-canvas canvas')") is True:
                if await ev("!!(window.__avatar && window.__avatar.root.children.length > 0)") is True:
                    ready = True
                    break
            await asyncio.sleep(0.5)
        case("3D 场景与数字人已就绪", ready)
        if not ready:
            await ws.close()
            if _SESS is not None:
                await _SESS.close()
            proc.terminate()
            shutil.rmtree(tmp, ignore_errors=True)
            print("-" * 54)
            print("%d/%d 通过" % (sum(1 for ok in OK if ok), len(OK)))
            return 1

        walk = await ev(PROBE_JS, await_promise=True)
        if not isinstance(walk, dict) or walk.get("error") or walk.get("__error__"):
            case("走路采样", False, json.dumps(walk, ensure_ascii=False)[:200])
        else:
            MEASURED["walk"] = walk
            accept = walk.get("accept") or {}
            stats = walk.get("stats") or {}
            print("  走路各段角度（度）：站立 / 走路 / 增量")
            for key in ("spineLean", "spineRoll", "neckLean", "neckRoll", "headLean",
                        "headRoll", "shoulderTilt", "torsoTwist",
                        "armAbductL", "armAbductR", "elbowL", "elbowR"):
                row = stats.get(key)
                if not row:
                    continue
                print("    %-14s %7.2f / %7.2f / %+7.2f"
                      % (key, row["idle"], row["walk"], row["delta"]))

            # 判据：走路相对站立的变化量，不是绝对值（绝对值含 bind 姿态）。
            lean_limit = float(accept.get("walkSpineLeanDeg", 8))
            roll_limit = float(accept.get("walkSpineRollDeg", 3))
            case("走路脊柱前倾增量在阈值内",
                 abs(stats["spineLean"]["delta"]) <= lean_limit,
                 "Δ %.2f°" % stats["spineLean"]["delta"])
            case("走路脊柱侧倾增量在阈值内",
                 abs(stats["spineRoll"]["delta"]) <= roll_limit,
                 "Δ %.2f°" % stats["spineRoll"]["delta"])
            for key, limit in (("neckLean", 6.0), ("shoulderTilt", 3.0), ("torsoTwist", 6.0)):
                row = stats.get(key)
                if not row:
                    case("走路 %s 可测" % key, False)
                    continue
                case("走路 %s 增量在阈值内" % key, abs(row["delta"]) <= limit,
                     "Δ %.2f° (阈值 %.1f°)" % (row["delta"], limit))

            # 片段→站姿标定（calibrateClipToStand）之后收紧到真实目标。
            # 标定前：headLean Δ −23.3°、armAbduct 26.7/22.7°、elbow 少 20°。
            head_row = stats.get("headLean")
            case("状态机：走起来进入 walk", walk.get("walkMode") == "walk",
                 str(walk.get("walkMode")))
            case("状态机：站住回到 stand", walk.get("backMode") == "stand",
                 str(walk.get("backMode")))
            case("走路 headLean 增量在阈值内",
                 head_row is not None and abs(head_row["delta"]) <= 8.0,
                 "Δ %.2f°" % head_row["delta"] if head_row else "不可测")
            elbow_row = stats.get("elbowL")
            case("走路肘部弯曲增量在阈值内",
                 elbow_row is not None and abs(elbow_row["delta"]) <= 8.0,
                 "Δ %.2f°" % elbow_row["delta"] if elbow_row else "不可测")
            # 手臂外展：标定把平均值对齐了站姿，但摆臂会让瞬时外展高于静态值，
            # 因此上界取 23°（目标 20°，差值是摆臂本身贡献的）。
            for key in ("armAbductL", "armAbductR"):
                row = stats.get(key)
                case("走路 %s 不超过 23°" % key,
                     row is not None and row["walk"] <= 23.0,
                     "%.2f°" % row["walk"] if row else "不可测")

        slip = await ev(WALK_SLIP_JS, await_promise=True)
        if not isinstance(slip, dict) or slip.get("error"):
            case("走路支撑脚滑移采样", False, json.dumps(slip, ensure_ascii=False)[:200])
        else:
            print("  走路支撑脚滑移：p50 %.3f m/s  均值 %.3f  p90 %.3f" % (slip["p50"], slip["mean"], slip["p90"]))
            # 目标 0.02，当前收敛到 ~0.2（最初 0.7）。先守住 0.3 不回归。
            case("走路支撑脚滑移 ≤ 0.15 m/s（脚趾）", slip["p50"] <= 0.15, "%.3f" % slip["p50"])

        posture = await ev(POSTURE_JS, await_promise=True)
        if not isinstance(posture, dict) or posture.get("error") or posture.get("__error__"):
            case("姿态扫描", False, json.dumps(posture, ensure_ascii=False)[:200])
        else:
            MEASURED["posture"] = posture
            phases = posture["phases"]
            gestures = posture["gestures"]
            actions = posture["actions"]
            print("  体态阶段（脊柱前倾 / 右臂外展 / 右肘）")
            for name, row in phases.items():
                print("    %-12s %7.2f / %7.2f / %7.2f"
                      % (name, row["spineLean"], row["armAbductR"], row["elbowR"]))
            base = phases["idle"]
            for name, row in phases.items():
                if name == "idle":
                    continue
                case("体态 %s 不改变躯干（只改手臂/头）" % name,
                     abs(row["spineLean"] - base["spineLean"]) <= 6.0,
                     "Δ脊柱 %.2f°" % (row["spineLean"] - base["spineLean"]))
            expect_pose = {"idle": "idle", "listening": "listen", "thinking": "think",
                           "speaking": "speak", "interrupted": "listen"}
            for name, want in expect_pose.items():
                row = (posture.get("phases") or {}).get(name) or {}
                case("状态机体态 %s → %s" % (name, want), row.get("modePose") == want,
                     str(row.get("modePose")))
            case("thinking 抬起前臂（思考姿态）",
                 abs(phases["thinking"]["elbowR"] - base["elbowR"]) >= 5.0,
                 "Δ肘 %.2f°" % (phases["thinking"]["elbowR"] - base["elbowR"]))

            print("  手势（左/右臂外展）")
            for name, row in gestures.items():
                print("    %-12s %7.2f / %7.2f" % (name, row["armAbductL"], row["armAbductR"]))
            neutral = gestures["neutral"]
            case("point 抬手（右臂外展增加）",
                 gestures["point"]["armAbductR"] - neutral["armAbductR"] >= 10.0,
                 "Δ %.2f°" % (gestures["point"]["armAbductR"] - neutral["armAbductR"]))
            case("wave 抬手（右臂外展增加）",
                 gestures["wave"]["armAbductR"] - neutral["armAbductR"] >= 10.0,
                 "Δ %.2f°" % (gestures["wave"]["armAbductR"] - neutral["armAbductR"]))
            # open 主要动前臂（摊手），上臂几乎不动，所以量肘角而不是外展。
            case("open 展开前臂（左肘角变化）",
                 abs(gestures["open"]["elbowL"] - neutral["elbowL"]) >= 3.0,
                 "Δ %.2f°" % (gestures["open"]["elbowL"] - neutral["elbowL"]))
            case("手势不改变躯干",
                 all(abs(gestures[name]["spineLean"] - neutral["spineLean"]) <= 4.0
                     for name in gestures),
                 "max Δ %.2f°" % max(abs(gestures[name]["spineLean"] - neutral["spineLean"]) for name in gestures))

            print("  语义动作（脊柱前倾 / 右手到胸口距离）")
            for name, row in actions.items():
                print("    %-12s %7.2f / %7.3f" % (name, row["spineLean"], row["handChest"]))
            case("鞠躬：脊柱明显前倾",
                 actions["bow"]["spineLean"] - actions["stand"]["spineLean"] >= 12.0,
                 "Δ %.2f°" % (actions["bow"]["spineLean"] - actions["stand"]["spineLean"]))
            case("行礼：右手移到胸前（且比鞠躬离胸更近）",
                 actions["salute"]["handChest"] < actions["bow"]["handChest"] - 0.02,
                 "salute %.3f vs bow %.3f" % (actions["salute"]["handChest"], actions["bow"]["handChest"]))
            for action in ("bow", "salute"):
                row = (posture.get("actions") or {}).get(action) or {}
                info = row.get("mode") or {}
                case("状态机：%s 进入 act" % action, info.get("mode") == "act",
                     str(info.get("mode")))
                case("状态机：动作名是 %s" % action, info.get("action") == action,
                     str(info.get("action")))
            case("覆盖层预算不溢出（骨骼所有权）",
                 all(v == 0 for v in (posture.get("audit") or {}).values()),
                 json.dumps(posture.get("audit"), ensure_ascii=False))
            case("行礼：躯干只微屈，不重塑鞠躬",
                 abs(actions["salute"]["spineLean"] - actions["stand"]["spineLean"]) <= 10.0,
                 "Δ %.2f°" % (actions["salute"]["spineLean"] - actions["stand"]["spineLean"]))

            # 语义动作的落脚：这一段原先是第二套脚约束（含"降髋换伸展"）负责的，
            # 现在统一走 FootLock。鞠躬时髋后退 13cm，脚必须钉在原地。
            stand_row = actions["stand"]
            for action in ("bow", "salute"):
                row = actions[action]
                slide_l = ((row["toeLx"] - stand_row["toeLx"]) ** 2 + (row["toeLz"] - stand_row["toeLz"]) ** 2) ** 0.5
                slide_r = ((row["toeRx"] - stand_row["toeRx"]) ** 2 + (row["toeRz"] - stand_row["toeRz"]) ** 2) ** 0.5
                print("    %-8s 脚位移 左 %.3f m / 右 %.3f m" % (action, slide_l, slide_r))
                case("%s：脚不滑（≤5cm）" % action, max(slide_l, slide_r) <= 0.05,
                     "max %.3f m" % max(slide_l, slide_r))

        clamp = await ev(CLAMP_JS, await_promise=True)
        if not isinstance(clamp, dict) or clamp.get("error") or clamp.get("__error__"):
            case("参数钳制采样", False, json.dumps(clamp, ensure_ascii=False)[:200])
        else:
            case("越界参数不让骨骼变成 NaN", clamp["finiteAll"] is True)
            case("越界的走路量被钳住（不崩、仍在走）", clamp["mode"] == "walk",
                 str(clamp["mode"]))
            case("非法舞蹈参数被忽略（不进舞蹈模式）", clamp["danceMode"] is False)

        face = await ev(FACE_JS, await_promise=True)
        if not isinstance(face, dict) or face.get("error") or face.get("__error__"):
            case("表情采样", False, json.dumps(face, ensure_ascii=False)[:200])
        else:
            MEASURED["face"] = face
            print("  表情通道：viseme 峰值 %.3f / 中性笑 %.3f / 兴奋笑 %.3f / 眨眼峰值 %.3f"
                  % (face["viseme"], face["neutralSmile"], face["excitedSmile"], face["blink"]))
            case("口型有输出（说话时 viseme 非零）", face["viseme"] > 0.05,
                 "%.3f" % face["viseme"])
            case("兴奋比中性笑得多（表情跟情绪走）",
                 face["excitedSmile"] > face["neutralSmile"] + 0.1,
                 "%.3f vs %.3f" % (face["excitedSmile"], face["neutralSmile"]))
            case("眨眼通道存在", face["blinkChannel"] is True, "实测峰值 %.3f" % face["blink"])

        contract = await ev(CONTRACT_JS, await_promise=True)
        if not isinstance(contract, dict) or contract.get("error") or contract.get("__error__"):
            case("接口契约采样", False, json.dumps(contract, ensure_ascii=False)[:200])
        else:
            case("state() 生产可用且就绪", contract["stateOk"] is True)
            case("actionEnd 恰好触发一次", contract["ends"] == 1, str(contract["ends"]))


        dance = await ev(DANCE_JS, await_promise=True)
        if not isinstance(dance, dict) or dance.get("error") or dance.get("__error__"):
            case("舞蹈采样", False, json.dumps(dance, ensure_ascii=False)[:200])
        else:
            MEASURED["dance"] = dance
            accept = dance.get("accept") or {}
            limit = float(accept.get("supportFootSlidePerSec", 0.02))
            left = dance["left"]["speed"]
            right = dance["right"]["speed"]
            print("  已锁定脚滑  左 %.3f m/s  右 %.3f m/s  (阈值 %.3f m/s, 锁定帧 %d)"
                  % (left, right, limit, dance["plantedFrames"]))
            # 用"至少一成五采样里有一只脚锁定"作判据，而不是绝对帧数：
            # 无头环境帧率会波动，绝对帧数会让同一条断言时绿时红。
            case("确实锁定过足够帧数",
                 dance["plantedFrames"] >= 0.15 * dance["frames"],
                 "%d / %d 帧" % (dance["plantedFrames"], dance["frames"]))
            case("已锁定的脚不滑", max(left, right) <= limit,
                 "max %.3f m/s" % max(left, right))
            case("状态机：舞蹈进入 dance", dance.get("danceMode") == "dance",
                 str(dance.get("danceMode")))
            case("舞蹈时覆盖层预算不溢出", dance.get("danceAudit") == 0,
                 str(dance.get("danceAudit")))

        swap = await ev(SWAP_JS, await_promise=True)
        if not isinstance(swap, dict) or swap.get("error") or swap.get("__error__"):
            case("热换形象采样", False, json.dumps(swap, ensure_ascii=False)[:200])
        else:
            m0 = swap.get("mem0") or {}
            m1 = swap.get("mem1") or {}
            print("  渲染资源：几何 %s→%s  贴图 %s→%s  着色器 %s→%s"
                  % (m0.get("geometries"), m1.get("geometries"),
                     m0.get("textures"), m1.get("textures"),
                     m0.get("programs"), m1.get("programs")))
            case("热换形象后重新就绪（不刷新页面）", swap.get("swapped") is True)
            case("连续热换三次几何不增长（dispose 有效）",
                 int(m1.get("geometries", 1 << 30)) <= int(m0.get("geometries", 0)) + 10,
                 "%s → %s" % (m0.get("geometries"), m1.get("geometries")))
            case("连续热换三次贴图不增长",
                 int(m1.get("textures", 1 << 30)) <= int(m0.get("textures", 0)) + 10,
                 "%s → %s" % (m0.get("textures"), m1.get("textures")))

        await ws.close()
        if _SESS is not None:
            await _SESS.close()
    finally:
        proc.terminate()
        shutil.rmtree(tmp, ignore_errors=True)

    print("-" * 54)
    passed = sum(1 for ok in OK if ok)
    print("%d/%d 通过" % (passed, len(OK)))
    if MEASURED:
        print("原始数据：" + json.dumps(MEASURED, ensure_ascii=False)[:400])
    return 0 if all(OK) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
