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
  拆帧 MicIngest ──▶ 体检(电平/峰值/切流) ──▶ AGC ──▶ 谱减 ──▶ 静音门(-42dBFS)
                 ──▶ 本地 VAD(判「说完」) ──▶ rtc_q ──▶ /rtc（ASR→LLM→TTS）

下行（24k PCM）← /rtc
  agentic_rtc/adapters ──▶ 重采样 24k→48k ──▶ 播放队列（3 片延迟）──▶ 扬声器
```

---

## 1. 上行：麦克风 → 引擎

### 1.1 浏览器侧（`voice-client.ts`）

- **采样率 48k**，单声道；`AudioWorklet` 每帧 960 samples（20ms）。
- **降采样 3:1 → 16k**（`N_DOWN=3`），非整数倍用 `scipy resample_poly`（`app/audio/dsp.py` 的
  `resample` 兜底）。这一步必须准——24k 当 16k 送出去，转写就成乱码。
- **AEC + NS 在浏览器**（`echoCancellation`/`noiseSuppression`），`autoGainControl` 关掉
  （AGC 移到服务端，见下）。外放场景必须先做 AEC，这是 `/rtc` 的前提（它不做自动 AEC/VAD）。
- 帧头：`0xA7`（magic，1B）+ `seq`（2B 大端）+ `flags`（1B，`0x01`=CLIENT_ZERO 客户端已静音）
  + 640B PCM。**帧头常量必须与 `app/audio/mic.py` 完全一致**。

### 1.2 服务端拆帧与体检（`app/audio/mic.py`）

`MicIngest` 拆帧，校验 magic/seq（乱序、丢帧、跳变都记），产出帧级指标。
`FLAG_CLIENT_ZERO` 表示「客户端已经静音，别怪服务端 ASR 没字」。

### 1.3 上行前处理（`app/audio/enhance.py`）

| 环节 | 作用 | 默认 |
| --- | --- | --- |
| AGC（`Agc`） | 只在 VAD 判为人声时抬增益、静音回落（目标 -20 dBFS） | 上限 30 dB（`Agc` 硬编码） |
| 谱减（`Spectral`） | 去稳态底噪 | `AUDIO_ENHANCE=spectral` |
| 静音门（`gate`） | 低于阈值的帧填零，防「幽灵转写」 | `NOISE_GATE_DB=-42` |

静音门带 **3 dB 回滞 + 5 帧（100ms）拖尾**（`app/audio/dsp.py:NoiseGate`）：单阈值会在
门槛附近一帧帧翻，把音节尾音切碎。填零（而非丢帧）是为了保住本地 VAD 的静音检测和协议时序。

> 顺序：AGC → 谱减 → 静音门 → VAD。AGC 放在 silero VAD **之后**判断人声该不该过，
> 放在谱减之前（详见 `enhance.py` 顶部注释）。

### 1.4 本地 VAD（`app/audio/vad.py`）

本地只判「**说完没有**」（`finish_audio` 该不该发），**不判「答不答」**——那是云端 LLM 的事。

- 后端：`silero`（16×20ms=320ms 窗口，32ms 判决）/ `energy`（RMS 阈值）/ `off`。
- 静音判定：`VAD_MIN_SILENCE_MS`（默认 550ms）连续静音才触发 `speech_stopped`。
- `owns_vad=False`：Live 是半双工，本地 VAD 只做端点，不做回声/抢话。

---

## 2. 下行：引擎 → 扬声器

- `/rtc` 下行 **24k PCM**（48000 B/s），`app/turn/rtc.py` 收到 `AudioChunk` 后重采样到
  **48k** 再发浏览器。
- 浏览器 `playPCM` 用 Web Audio 调度，每片按 `ctx.currentTime + 0.06`（**60ms 前瞻**）排程，
  在「不爆音」与「快响应」之间取平衡。
- `response.audio_started` 标记第一片 PCM；`cancel` 时带 `played_ms`（从 audio_started 起算
  的实际播放毫秒数），让服务端 best-effort 截断到「已播到的位置」。

---

## 3. 关键配置（`app/config.py`）

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `AUDIO_ENHANCE` | `spectral` | 谱减；`off` 只关「谱减+门控+AGC」，帧级静音门仍跑（`-120` 才透传） |
| `NOISE_GATE_DB` | `-42` | 静音门阈值（dBFS） |
| `VAD_BACKEND` | `silero` | `silero` / `energy` / `off` |
| `VAD_MIN_SILENCE_MS` | `550` | 判「说完」的连续静音时长 |

---

## 4. 自测

```sh
# 体检一段麦克风录音
python3 -m app.audio.mic --in .private/last-mic.wav
# 谱减效果（离线）
python3 -m app.audio.enhance --in .private/last-mic.wav --out /tmp/clean.wav
# VAD 时序
python3 tools/probe_vad_timing.py
```

回归：`tests/test_mic.py`（帧协议/体检）、`tests/test_enhance.py`（AGC/谱减/静音门）、
`tests/test_vad.py`（端点判定）、`tests/test_peaks.py`（波形环）、`tests/test_pushtap.py`（逐帧留证）。
