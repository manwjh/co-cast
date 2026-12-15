#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""golden 姿态快照：拿重构**之前**的实现当基准，逐骨比对当前实现。

为什么不是"截个图比对"：截图会骗人（重定向研究里有"方向误差 0° 但整条手臂滚了 90°"）。
这里量的是每根骨的局部四元数，按状态取均值后比角度差。

基准的出处很关键：`tests/fixtures/anim_golden.json` 由修复后的当前实现现场采集
（见 fixture 的 `captured_from` / `regenerated_at`），并与重构前提交 `ccf4b4f`
做了逐骨等价比对（`equivalence_vs_ccf4b4f`）；不是拿旧实现直接当基准。

已知噪声：数字人的空闲层是随机的（自主情绪、眨眼、自动手势），同一份构建
跑两次的逐骨最大差就有 ~4.9°（Head 受自动点头相位影响最大）。所以判据分两层：

    每状态逐骨均值差 ≤ 1.0°   （均值把振荡抹平，信号很干净：实测 0.04–0.33°）
    每状态逐骨最大差 ≤ 5.0°   （等于同版本噪声底，超过就不是噪声了）

前置：
    LIVE_STAGE_PORT=8799 LIVE_STATE_FILE=/tmp/x/state.json \\
    LIVE_SESSIONS_DIR=/tmp/x/sessions VOICE_ENGINE=local python3 server.py &
    python3 tests/test_anim_golden.py

重新标定（只在"确实要改行为"时做，且必须说明为什么）：
    python3 tests/test_anim_golden.py --write
"""
import asyncio
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = int(os.environ.get("LIVE_UI_CDP_PORT", "9796"))
STAGE_PORT = int(os.environ.get("LIVE_STAGE_PORT", "8799"))
FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "anim_golden.json")

BONES = ["Hips", "Spine", "Spine1", "Spine2", "Neck", "Head",
         "LeftShoulder", "LeftArm", "LeftForeArm", "LeftHand",
         "RightShoulder", "RightArm", "RightForeArm", "RightHand",
         "LeftUpLeg", "LeftLeg", "LeftFoot", "RightUpLeg", "RightLeg", "RightFoot"]

OK = []


def case(name, cond, extra=""):
    OK.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (("  " + extra) if extra else ""))


DRIVER_JS = r"""
(async () => {
  const A = window.__avatar;
  if (!A) return { error: 'no __avatar' };
  const frame = () => new Promise((r) => requestAnimationFrame(r));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const BONES = %s;
  const read = () => {
    const out = {};
    for (const n of BONES) {
      const b = A.root.getObjectByName(n);
      if (!b) continue;
      out[n] = [b.quaternion.x, b.quaternion.y, b.quaternion.z, b.quaternion.w];
    }
    return out;
  };
  const collect = async (n) => {
    const rows = [];
    for (let i = 0; i < n; i += 1) { await frame(); rows.push(read()); }
    return rows;
  };
  // 四元数求均值：先按第一帧对齐符号，避免 q 与 -q 相消。
  const mean = (rows) => {
    const out = {};
    for (const n of BONES) {
      const first = rows[0][n];
      if (!first) continue;
      let sx = 0, sy = 0, sz = 0, sw = 0;
      for (const row of rows) {
        const q = row[n];
        const dot = q[0]*first[0] + q[1]*first[1] + q[2]*first[2] + q[3]*first[3];
        const s = dot < 0 ? -1 : 1;
        sx += q[0]*s; sy += q[1]*s; sz += q[2]*s; sw += q[3]*s;
      }
      const len = Math.hypot(sx, sy, sz, sw) || 1;
      out[n] = [sx/len, sy/len, sz/len, sw/len];
    }
    return out;
  };

  const result = {};
  // 情绪与手势固定，压掉自主轮换带来的方差。
  if (A.setMotion) A.setMotion({ mood: 'neutral', head: 'neutral', arms: 0.3, smile: 0, brows: 0 });
  if (A.setGesture) A.setGesture('neutral');

  for (const [name, phase] of [['stand','idle'], ['listen','listening'], ['think','thinking']]) {
    if (A.pinPhase) A.pinPhase(phase); else A.setPhase(phase);
    await sleep(800);
    result[name] = mean(await collect(150));
  }
  if (A.pinPhase) A.pinPhase(null);
  if (A.setGesture) A.setGesture('neutral');

  for (const action of ['bow','salute']) {
    A.setSemantic(action);
    await sleep(1100);
    result[action] = mean(await collect(40));
    A.setSemantic(null);
    await sleep(700);
  }

  if (A.setGesture) A.setGesture('point');
  await sleep(900);
  result.point = mean(await collect(60));
  if (A.setGesture) A.setGesture('neutral');
  if (A.setMotion) A.setMotion(null);
  return result;
})()
""" % json.dumps(BONES)


async def run_page():
    import aiohttp
    sess = aiohttp.ClientSession()
    tmp = tempfile.mkdtemp()
    proc = subprocess.Popen(
        [CHROME, "--headless=new", "--no-sandbox", "--use-angle=swiftshader",
         "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--hide-scrollbars",
         "--user-data-dir=" + tmp, "--window-size=1280,720",
         "--remote-debugging-port=%d" % PORT, "http://localhost:%d/?debug" % STAGE_PORT],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        page = None
        for _ in range(30):
            try:
                tabs = await (await sess.get("http://127.0.0.1:%d/json" % PORT)).json()
                cand = [x for x in tabs
                        if x.get("type") == "page" and str(STAGE_PORT) in (x.get("url") or "")]
                if cand:
                    page = cand[0]
                    break
            except Exception:
                pass
            await asyncio.sleep(0.5)
        if page is None:
            raise RuntimeError("找不到页面目标（沙箱服务起了吗？）")
        ws = await sess.ws_connect(page["webSocketDebuggerUrl"], max_msg_size=2 ** 24)
        seq = [0]

        async def call(method, params=None):
            seq[0] += 1
            mid = seq[0]
            await ws.send_json({"id": mid, "method": method, "params": params or {}})
            while True:
                response = await ws.receive_json()
                if response.get("id") == mid:
                    return response

        async def ev(expr, await_promise=False):
            response = await call("Runtime.evaluate", {
                "expression": expr, "returnByValue": True, "awaitPromise": await_promise,
            })
            result = response["result"]
            if result.get("exceptionDetails"):
                return {"__error__": str(result["exceptionDetails"])[:300]}
            return result["result"].get("value")

        # 就绪判定必须等到"站姿与片段都装好"：只看 root.children 会在 UA​L 片段还没
        # 加载、片段→站姿标定还没跑的时候就开始采样，量到的是 bind 姿态（实测差 11°）。
        ready = ("!!(window.__avatar && window.__avatar.root.children.length > 0"
                 " && window.__avatar.ual && window.__avatar.ual().loaded)" )
        for _ in range(80):
            if await ev(ready) is True:
                break
            await asyncio.sleep(0.5)
        await asyncio.sleep(1.5)
        data = await ev(DRIVER_JS, True)
        await ws.close()
        return data
    finally:
        proc.terminate()
        shutil.rmtree(tmp, ignore_errors=True)
        await sess.close()


def angle(a, b):
    dot = max(-1.0, min(1.0, abs(sum(x * y for x, y in zip(a, b)))))
    return math.degrees(2 * math.acos(dot))


async def main():
    write = "--write" in sys.argv
    try:
        current = await run_page()
    except Exception as exc:
        print("  ✗ 采样失败：%s" % exc)
        return 1
    if not isinstance(current, dict) or current.get("__error__"):
        print("  ✗ 采样失败：%s" % json.dumps(current, ensure_ascii=False)[:200])
        return 1

    if write:
        doc = json.load(open(FIXTURE, encoding="utf-8"))
        doc["poses"] = current
        doc["regenerated_at"] = "手动重新标定"
        json.dump(doc, open(FIXTURE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("已重写基准：%s" % FIXTURE)
        return 0

    doc = json.load(open(FIXTURE, encoding="utf-8"))
    base = doc["poses"]
    tol_max = float(doc.get("tolerance", {}).get("max_deg", 5.0))
    tol_mean = float(doc.get("tolerance", {}).get("mean_deg", 1.0))

    print("golden 姿态快照（基准来自 %s）" % doc.get("captured_from", "?"))
    print("  阈值：逐骨均值 ≤ %.1f°，逐骨最大 ≤ %.1f°" % (tol_mean, tol_max))
    print("-" * 52)
    for state, bones in base.items():
        if state not in current:
            case("状态 %s 有采样" % state, False)
            continue
        diffs = []
        for bone, q in bones.items():
            if bone in current[state]:
                diffs.append((angle(q, current[state][bone]), bone))
        if not diffs:
            case("状态 %s 有骨骼" % state, False)
            continue
        worst = max(diffs)
        mean = sum(d for d, _ in diffs) / len(diffs)
        print("  %-8s 均值 %.2f°  最大 %5.2f° (%s)" % (state, mean, worst[0], worst[1]))
        case("%s：逐骨均值 ≤ %.1f°" % (state, tol_mean), mean <= tol_mean, "%.2f°" % mean)
        case("%s：逐骨最大 ≤ %.1f°" % (state, tol_max), worst[0] <= tol_max,
             "%.2f° (%s)" % (worst[0], worst[1]))

    print("-" * 52)
    passed = sum(1 for ok in OK if ok)
    print("%d/%d 通过" % (passed, len(OK)))
    return 0 if passed == len(OK) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
