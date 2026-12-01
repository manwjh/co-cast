#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
上行采集探针：量「客户端到底发出了什么」。

为什么需要它：ASR 听不清时，能出问题的地方有四处 —— 浏览器音频处理、
采集代码、传输、服务端入口。前两处都在页面里，`audio-quality.jsonl`
只能看到服务端收到的结果，看不到发送侧。这个工具把发送侧原样抓下来。

两种模式：

  python3 probe_mic.py --wav /tmp/x.wav      # 虚拟麦克风喂已知音频（不碰真麦克风）
  python3 probe_mic.py --real --seconds 10   # 真麦克风（**会录到房间里 10 秒**）

输出：
  <out>/sent.wav     客户端实际发出的 PCM（已剥掉帧头）
  <out>/report.json  逐帧统计 + 结论

  --wav 模式是**基准**：输入已知，输出就该和输入同量级、同样零散度。
  真实麦克风跑出和基准不同的形态，说明问题在浏览器处理或设备上，
  而不在采集代码 —— 这一步把"猜"变成"定位"。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
FRAME_BYTES = 640
HEADER = 4


def free_port() -> int:
    """让内核给一个空端口。写死端口会在上次 Chrome 没退干净时连到旧实例上，
    表现就是「抓到 0 帧」—— 这个坑踩过一次。"""
    import socket
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


class Capture:
    """假装成 /ws：收帧、回 config_ack、把二进制原样留下来。"""

    def __init__(self) -> None:
        self.frames = []      # 剥掉帧头后的 PCM
        self.raw = []
        self.texts = []

    async def handle(self, request):
        from aiohttp import web
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        async for msg in ws:
            if msg.type == web.WSMsgType.BINARY:
                data = msg.data
                self.raw.append(data)
                if len(data) > HEADER and data[0] == 0xA7:
                    self.frames.append(data[HEADER:])
                else:
                    self.frames.append(data)
            elif msg.type == web.WSMsgType.TEXT:
                try:
                    d = json.loads(msg.data)
                except Exception:
                    d = {"raw": msg.data[:80]}
                self.texts.append(d)
                if d.get("type") == "config":
                    await ws.send_str(json.dumps(
                        {"type": "config_ack", "mic": 1, "micProbe": True}))
        return ws

    async def page(self, request):
        from aiohttp import web
        return web.Response(
            text="<!doctype html><meta charset='utf-8'><title>probe</title>",
            content_type="text/html")


def _longest_run(flags) -> int:
    best = cur = 0
    for v in flags:
        cur = cur + 1 if v else 0
        best = max(best, cur)
    return best


def _constraints(args) -> dict:
    """命令行开关 → getUserMedia 约束。只影响探针，不改客户端。"""
    cs = {}
    if args.voice_isolation:
        cs["voiceIsolation"] = True
    if args.no_ns:
        cs["noiseSuppression"] = False
    if args.no_agc:
        cs["autoGainControl"] = False
    if args.no_aec:
        cs["echoCancellation"] = False
    return cs


def analyze(frames, src_pcm=None) -> dict:
    """逐帧体检。只有 640 字节的帧才参与统计。"""
    good = [f for f in frames if len(f) == FRAME_BYTES]
    out = {"frames": len(frames), "well_formed": len(good),
           "bad_length": len(frames) - len(good)}
    if not good:
        out["verdict"] = "没抓到任何完整帧"
        return out
    A = np.stack([np.frombuffer(f, dtype=np.int16) for f in good])
    zero = (A == 0).all(axis=1)
    rms = np.sqrt(((A.astype(np.float32) / 32768.0) ** 2).mean(axis=1))
    db = 20 * np.log10(np.maximum(rms, 1e-8))
    out.update({
        "zero_frames": int(zero.sum()),
        "zero_ratio": round(float(zero.mean()), 3),
        "dbfs_median": round(float(np.median(db)), 1),
        "dbfs_min": round(float(db.min()), 1),
        "dbfs_max": round(float(db.max()), 1),
        # 零段长度：整段 320 样本（=一个上行帧）说明是"按帧丢失"
        "longest_zero_run": _longest_run(zero),
    })
    if src_pcm:
        a = np.frombuffer(src_pcm, dtype=np.int16)
        out["source_dbfs"] = round(float(20 * np.log10(max(
            np.sqrt((a.astype(np.float32) / 32768) ** 2).mean(), 1e-8))), 1)
    if out["zero_ratio"] >= 0.99:
        out["verdict"] = ("整段静音 —— 输入设备没在送音频。先确认不是虚拟声卡"
                          "（TFFAudio / tranScreen / BlackHole 等）")
    elif out["zero_ratio"] >= 0.3:
        if out["longest_zero_run"] <= 2:
            out["verdict"] = ("逐帧交替的零 —— 设备按 20ms 脉冲送音（虚拟声卡典型），"
                              "或浏览器 APM 在插零")
        else:
            out["verdict"] = "整段整段静音 —— 查 audio constraints 或改原生采集"
    elif out["dbfs_median"] < -45:
        out["verdict"] = "电平过低（< -45 dBFS）—— 提高输入增益，或让麦克风靠近"
    elif out["bad_length"]:
        out["verdict"] = "有长度异常的帧 —— 查帧头协商"
    else:
        out["verdict"] = "正常"
    return out


def write_wav(path: Path, pcm: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm)


async def drive(port_ws, seconds, chrome, wav, dbg_port=0, constraints=None,
                headless=True, device=None):
    """开一个无头 Chrome，注入 voice-client.js，让它自己连上抓包服务。"""
    import aiohttp
    tmp = tempfile.mkdtemp()
    flags = [chrome, "--no-sandbox", "--disable-gpu",
             "--use-fake-ui-for-media-stream",
             "--autoplay-policy=no-user-gesture-required",
             "--user-data-dir=" + tmp, "--window-size=1280,800",
             "--remote-debugging-port=%d" % dbg_port,
             "http://127.0.0.1:%d/" % port_ws]
    if headless:
        flags.insert(1, "--headless=new")
    if wav:
        # 只有喂文件时才挂虚拟设备；用真麦克风时绝不能带，否则抓的是测试音
        flags[1:1] = ["--use-fake-device-for-media-stream",
                      "--use-file-for-fake-audio-capture=" + wav]
    proc = subprocess.Popen(flags, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    sess = aiohttp.ClientSession()
    ws = None
    log = "ok"
    try:
        target = None
        for _ in range(40):
            try:
                t = await (await sess.get("http://127.0.0.1:%d/json" % dbg_port)).json()
                pages = [x for x in t if x.get("type") == "page"]
                if pages:
                    target = pages[0]
                    break
            except Exception:
                pass
            await asyncio.sleep(0.5)
        if target is None:
            raise RuntimeError("连不上 Chrome（调试端口 %d 被占？）" % dbg_port)
        ws = await sess.ws_connect(target["webSocketDebuggerUrl"], max_msg_size=2 ** 24)
        seq = [0]

        async def ev(expr):
            seq[0] += 1
            mid = seq[0]
            await ws.send_json({"id": mid, "method": "Runtime.evaluate",
                                "params": {"expression": expr, "returnByValue": True}})
            while True:
                r = await ws.receive_json()
                if r.get("id") == mid:
                    res = r.get("result", {})
                    if res.get("exceptionDetails"):
                        return "EXC " + json.dumps(res["exceptionDetails"])[:200]
                    return res.get("result", {}).get("value", None)

        await ev((ROOT / "voice-client.js").read_text("utf-8"))
        # 约束覆盖：在 start() 之前把 getUserMedia 包一层。
        # 这样 A/B「开不开 voiceIsolation / NS」不用改客户端一行代码。
        if constraints or device:
            patch = """
            (function(cs, dev){
              window.__cs = cs; window.__want = dev;
              var md = navigator.mediaDevices;
              var orig = md.getUserMedia.bind(md);
              md.getUserMedia = function(c){
                return md.enumerateDevices().then(function(list){
                  var audio = Object.assign({}, (c && c.audio) || {}, cs);
                  if (window.__want) {
                    var hit = list.filter(function(d){ return d.kind === 'audioinput'; })
                      .filter(function(d){ return d.label.indexOf(window.__want) >= 0
                                              || d.deviceId === window.__want; })[0];
                    if (!hit) throw new Error('找不到输入设备: ' + window.__want);
                    audio.deviceId = {exact: hit.deviceId};
                  }
                  return orig(Object.assign({}, c, {audio: audio}));
                }).then(function(st){
                  try { window.__settings = st.getAudioTracks()[0].getSettings(); } catch(e){}
                  window.__settingsLabel = st.getAudioTracks()[0].label;
                  window.__stream = st;
                  return st;
                });
              };
            })(%s, %s);
            """ % (json.dumps(constraints or {}), json.dumps(device))
            got = await ev(patch)
            if isinstance(got, str) and got.startswith("EXC"):
                raise RuntimeError("约束覆盖失败：%s" % got[:160])
        boot = """
        (function(){
          window.__vc = window.VoiceClient({
            wsUrl: 'ws://127.0.0.1:%d/ws?role=stage',
            onLog: function(m){ (window.__logs = window.__logs || []).push(m); }
          });
          window.__vc.start().then(function(ok){ window.__started = ok; });
        })();
        """ % port_ws
        await ev(boot)
        for _ in range(20):
            if await ev("window.__started") is True:
                break
            await asyncio.sleep(0.3)
        log = str(await ev("window.__logs"))
        settings = await ev("JSON.stringify(window.__settings||null)")
        label = await ev("(window.__vc && window.__vc.device) ? window.__vc.device() : null")
        if not label:
            label = await ev("window.__settingsLabel || null")
        await asyncio.sleep(seconds)
        await ev("window.__vc.stop()")
        await asyncio.sleep(0.8)
    finally:
        try:
            if ws is not None:
                await ws.close()
            await sess.close()
        except Exception:
            pass
        proc.terminate()
        shutil.rmtree(tmp, ignore_errors=True)
    return log, settings, label


async def run(args) -> int:
    from aiohttp import web
    src_pcm = None
    if args.wav:
        with wave.open(args.wav, "rb") as w:
            if w.getsampwidth() != 2 or w.getnchannels() != 1:
                print("--wav 需要 16bit 单声道")
                return 2
            src_pcm = w.readframes(w.getnframes())

    cap = Capture()
    app = web.Application()
    app.router.add_get("/ws", cap.handle)
    app.router.add_get("/", cap.page)
    runner = web.AppRunner(app)
    await runner.setup()
    ws_port = args.port or free_port()
    site = web.TCPSite(runner, "127.0.0.1", ws_port)
    await site.start()
    try:
        log, settings, label = await drive(ws_port, args.seconds, args.chrome, args.wav,
                                           args.dbg_port or free_port(), _constraints(args),
                                           headless=not args.headful, device=args.device)
    finally:
        await runner.cleanup()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report = analyze(cap.frames, src_pcm)
    report["mode"] = "虚拟麦克风（基准）" if args.wav else "真实麦克风"
    report["client_log"] = log
    report["track_settings"] = settings
    report["track_label"] = label
    report["client_stats"] = [d for d in cap.texts if d.get("type") == "mic_stat"]
    write_wav(out / "sent.wav", b"".join(cap.frames))
    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("模式            %s" % report["mode"])
    if args.voice_isolation or args.no_ns or args.no_agc or args.no_aec:
        print("约束覆盖        %s" % json.dumps(_constraints(args), ensure_ascii=False))
    if report.get("track_label"):
        print("实际设备        %s" % report["track_label"])
    st = report.get("track_settings")
    if st:
        print("实际生效        %s" % st)
    for k in ("frames", "well_formed", "bad_length", "zero_frames", "zero_ratio",
              "dbfs_median", "dbfs_min", "dbfs_max", "longest_zero_run",
              "source_dbfs"):
        if k in report:
            print("%-17s%s" % (k, report[k]))
    print("结论            %s" % report.get("verdict", ""))
    print("留证            %s" % (out / "sent.wav"))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="probe_mic",
        description="量客户端上行到底发出了什么（虚拟麦克风基准 / 真实麦克风）")
    ap.add_argument("--wav", help="用这个 wav 当虚拟麦克风输入（不碰真麦克风）")
    ap.add_argument("--real", action="store_true",
                    help="用真实麦克风（会录到房间里的声音，产物只留本机）")
    ap.add_argument("--seconds", type=float, default=8.0, help="采集时长，默认 8")
    ap.add_argument("--out", default="/tmp/probe-mic", help="输出目录")
    ap.add_argument("--port", type=int, default=0, help="抓包端口（0=自动）")
    ap.add_argument("--dbg-port", type=int, default=0, help="Chrome 调试端口（0=自动）")
    # 约束 A/B：用来验证浏览器音频处理到底做了什么
    ap.add_argument("--voice-isolation", action="store_true",
                    help="打开 Apple 神经语音隔离（macOS 原生，Siri 同款）")
    ap.add_argument("--no-ns", action="store_true", help="关掉浏览器降噪")
    ap.add_argument("--no-agc", action="store_true", help="关掉浏览器自动增益")
    ap.add_argument("--no-aec", action="store_true", help="关掉浏览器回声消除")
    ap.add_argument("--device", metavar="名称或ID",
                    help="钉死输入设备（按名字模糊匹配）。不指定就用系统默认 —— "
                         "注意系统默认可能是一块虚拟声卡，那会把整段变成静音")
    ap.add_argument("--headful", action="store_true",
                    help="不无头（真麦克风被系统拦住时用这个，会弹一个窗口）")
    ap.add_argument("--chrome", default=CHROME)
    a = ap.parse_args(argv)
    if not a.real and not a.wav:
        ap.error("要么 --wav（基准，建议先跑），要么 --real（真实麦克风）")
    if not os.path.exists(a.chrome):
        print("找不到 Chrome：%s" % a.chrome)
        return 2
    if a.real:
        if a.wav:
            ap.error("--real 和 --wav 二选一")
        print("!! 接下来 %0.0f 秒用真实麦克风，房间里的声音会被录进去" % a.seconds)
        print("   产物只写本机 %s，不会上传" % a.out)
    return asyncio.run(run(a))


if __name__ == "__main__":
    raise SystemExit(main())
