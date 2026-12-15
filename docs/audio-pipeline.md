# 音频链路与上行前处理

> 从麦克风到 `/rtc`、从 `/rtc` 回扬声器的完整信号链，以及每一段「为什么要这么处理」。
> 代码：`frontend/src/lib/voice-client.ts`（浏览器）+ `app/audio/`（服务端 DSP）。

---

## 0. 一张图

```
浏览器（48k 单声道）
  mic ──▶ AEC(echoCancellation) + NS(noiseSuppression) ──▶ 降采样 3:1 → 16k
        ──▶ 拼帧头(0xA7 seq flags) ──▶ WS 上行（640B/帧 = 20ms）

服务端 app/audio/
  拆帧 MicIngest ──▶ 体检(电平/峰值/跳帧)
        ──▶ VoiceChain: 人声检测(原始帧) → AGC → 谱减 → 门控
        ──▶ 帧级静音门(-42dBFS) ──▶ rtc_q / tr_q
        ──▶ rtc_loop 里的端点 VAD(判「说完」) ──▶ finish_audio
        ──▶ Opus 编码（16k / 20ms 一包，?codec=opus）──▶ /rtc（ASR→LLM→TTS）

下行（Opus 48k 20ms/包，或协商 PCM 24k）← /rtc
  agentic_rtc/downlink ──▶ 解包/直通 → 48k PCM ──▶ WS ──▶ 浏览器播放队列 ──▶ 扬声器
```

---

## 1. 上行：麦克风 → 引擎

### 1.1 浏览器侧（`voice-client.ts`）

- **采样率 48k**，单声道；`AudioWorklet` 每帧 960 samples（20ms）。
- **降采样 3:1 → 16k**（`N_DOWN=3`），得到 320 samples = 640B。
- **AEC + NS 在浏览器**（`echoCancellation`/`noiseSuppression`），`autoGainControl` 关掉
  （AGC 在服务端，见下）。外放场景必须先做 AEC，这是 `/rtc` 的前提。
- 帧头：`0xA7`（magic，1B）+ `seq`（2B 小端）+ `flags`（1B，`0x01`=CLIENT_ZERO）
  + 640B PCM。**v2 在 flags 后追加 `cap_ms`（4B 小端）= 采集时刻**，整帧 648B；
  v1（644B）服务端仍接收，按帧长区分。**帧头常量必须与 `app/audio/mic.py` 完全一致**。

### 1.2 服务端拆帧与体检（`app/audio/mic.py`）

`MicIngest` 拆帧，校验 magic/seq（乱序、丢帧、跳变都记），产出帧级指标。
`FLAG_CLIENT_ZERO` 表示「客户端已经静音」，与服务端填零分开记账。
帧头只是观测协议：拆不开时原样透传，绝不吞音频。

### 1.3 上行前处理（`app/audio/enhance.py`）

`VoiceChain` 逐 20ms 帧处理，完整帧进出严格等长：

| 环节 | 作用 | 默认 |
| --- | --- | --- |
| 人声检测 | 在**原始帧**上判「这段是不是人声」，驱动门控与 AGC | silero/energy |
| AGC（`Agc`） | 只在人声（或起音预判）时抬增益，静音缓慢回落；目标 -20 dBFS | 上限 30 dB |
| 谱减（`SpectralGate`） | 谱域抑制稳态底噪；50% 重叠 OLA，固定延迟一帧 | `AUDIO_ENHANCE=spectral` |
| 门控（`gate`） | 非人声段整体压低（不是填零） | 保留 0.15（-16dB） |

顺序是 **检测(原始) → AGC → 谱减/门控**。检测必须看原始信号：看处理后信号会
「越静音越确认静音」，门就再也开不回来。

### 1.4 帧级静音门（`app/audio/dsp.py:NoiseGate`）

低于 `NOISE_GATE_DB`（默认 -42）的帧替换成全零，再送引擎：
没人说话时底噪约 -45~-54 dBFS，服务端 VAD 会把它当语音，ASR 于是在无人声输入上
脑补文本。填零（而非丢帧）保住本地 VAD 的静音检测和协议时序。
带 **3 dB 回滞 + 5 帧（100ms）拖尾**，避免门槛附近逐帧翻转切碎尾音。

### 1.5 端点 VAD（`app/audio/vad.py`）

本地只判「**说完没有**」（`finish_audio` 该不该发），**不判「答不答」**——那是云端 LLM 的事。
`rtc_loop` 里另建一个 `TurnDetector`，消费已经过前处理的帧：

- 后端：`silero`（512 samples = 32ms 判决，带 64 样本 context）/ `energy`（20ms）/ `off`。
- 静音判定：`VAD_MIN_SILENCE_MS`（默认 550ms）连续静音才触发 `speech_stopped`；
  550ms 会被 hop 量化（silero 18×32ms = 576ms）。
- `owns_vad=False`：Live 是全双工（v6）：上行不停，本地 VAD 只做端点判定；
  抢话/打断由服务端语义判定，本地不抢先切流。

后端在每条连接建立时用 `resolve_backend(cfg.vad_backend)` 解析一次（本进程缓存），
门控 VAD 与端点 VAD 必须用同一个**实际**后端，否则判决会打架。

---

### 1.6 上行编码：PCM → Opus（`?codec=opus`）

浏览器和服务端之间仍是 16k PCM（本机回环，帧头/体检/前处理都按 640B 帧算），
**省带宽的是 Live → /rtc 这一段**：服务端 0.6.0 起 `?codec=opus` 会把每个二进制
帧当成一个 Opus 包，用 `libopus` 解到 48 kHz 再重采样回 16 kHz 喂 ASR。

- **协商**：连接带 `codec=opus`；v6 以
  `session.created.capabilities.audio.uplink.codec` 为准，必须与请求一致。
- **编码位置**：`agentic_rtc/uplink.py`（协商/降级）+ `agentic_rtc/opus.py`
  （ctypes 调系统 libopus）。适配器先 20 ms 切帧再编码：预卷 + 当前帧合成的大包
  也会被拆成一包一帧，**一个 WS 二进制帧 = 一个 Opus 包**。
- **采样率选 16k 不选 48k**：ASR 只要 16 kHz；按 16 kHz 编（宽频带）省掉一次
  上采样，网关解到 48k 再降回 16k，等于原样交回去。
- **实测**：真机 10s 录音 499 包、平均 34.8 B/包 ≈ **13.9 kbps**（PCM 16k 是
  256 kbps，约 1/18）；同一段音频 PCM / Opus 走真网关，ASR 转写完全一致。
- **降级**：本机没 libopus 时先选 PCM；服务端 `finish(service_error)` 明确说装不上
  libopus 时只退回 PCM 重连一次，不会在 opus 上死循环。协商不一致则直接报错。
  `/__health.engine_protocol` 的 `codec / codec_reason` 是现场判据。

## 2. 下行：引擎 → 扬声器

- `/rtc` 下行默认 **Opus**（服务端 0.7.0 起 `?output_codec=opus`）：48 kHz、20 ms
  一包，**一个 WS 二进制帧 = 一个完整 Opus 包**，`response.audio_started` 之后
  不能再按 PCM 的 60 ms 切片理解。`agentic_rtc/downlink.py` 解成 48k PCM，
  `app/turn/rtc.py` 直接发浏览器（本来就是 48k，不用再重采样）。
- 以 `capabilities.audio.downlink` 为准：PCM 会话按 24k 收，再重采样到 48k；
  两套路径在 `AudioChunk.sr` 上区分，上层不用改。解不开单包只丢那一包并计
  `output_decode_errors`，不终止本轮。
- 浏览器 `playPCM` 用 Web Audio 调度，每片按 `ctx.currentTime + 0.06`（**60ms 前瞻**）排程，
  在「不爆音」与「快响应」之间取平衡。
- `response.audio_started` 标记第一片 PCM；`cancel` 时带 `played_ms`（从 audio_started
  起算的实际播放毫秒数），让服务端 best-effort 截断到「已播到的位置」。

---

## 3. 关键配置（`app/config.py`）

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `AUDIO_ENHANCE` | `spectral` | 谱减；`off` 只关「谱减+门控+AGC」，帧级静音门仍跑（`-120` 才透传） |
| `NOISE_GATE_DB` | `-42` | 帧级静音门阈值（dBFS） |
| `VAD_BACKEND` | `silero` | `silero` / `energy` / `off` |
| `VAD_MIN_SILENCE_MS` | `550` | 判「说完」的连续静音时长 |
| `AUDIO_DEBUG` | `0` | 开体检日志 + 异常留证 + 客户端探针 |
| `VOICE_CODEC` | `opus` | 上行编码；本机/服务端缺 libopus 时退回 `pcm` |
| `VOICE_OUTPUT_CODEC` | `opus` | 下行编码；同上，独立协商（`pcm` 可单独回滚） |

---

## 4. 自测

```sh
# 体检一段麦克风录音
python3 -m app.audio.mic --in .private/last-mic.wav
# 谱减效果（离线）
python3 -m app.audio.enhance --in .private/last-mic.wav --out /tmp/clean.wav
# VAD 时序
python3 tools/probe_vad_timing.py --wav .private/last-mic.wav
```

回归：`tests/test_mic.py`（帧协议/体检）、`tests/test_enhance.py`（AGC/谱减/静音门）、
`tests/test_vad.py`（端点判定）、`tests/test_peaks.py`（波形环）、`tests/test_pushtap.py`（逐帧留证）。
