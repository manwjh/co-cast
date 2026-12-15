# 音频 E2E（audio_e2e）

> 一条命令把「音频进 → 文本+音频出」整条链路跑完，失败时自动留取证。
> 入口：[`tools/audio_e2e.py`](../tools/audio_e2e.py)；实现：[`tests/e2e/`](../tests/e2e/)。

---

## 1. 四层

| 层 | 引擎 | 用途 | 是否联网 |
| --- | --- | --- | --- |
| **L1（默认）** | `mock_server` | PR 回归：拆帧/前处理/VAD/回合状态/none/取消/静音/裸 PCM | 否 |
| **real** | 真实 `/rtc` | 本地/夜间语义与延迟抽检 | 是（需 `.private/rtc.json`） |
| **cassette** | 录制回放代理 | 真实协议离线复现 + 故障注入（replaced/close/drop） | 否 |
| **browser** | Chrome 假麦克风 | 真实 `AudioWorklet` → 舞台页 → 服务端冒烟 | 否（本机 Chrome） |

---

## 2. 用法

```sh
python3 tools/audio_e2e.py --list
python3 tools/audio_e2e.py --engine mock            # 全部 L1
python3 tools/audio_e2e.py --case clean_stream
python3 tools/audio_e2e.py --engine real --case real_clean   # 需真实凭据 + 语料
python3 tools/audio_e2e.py --preflight              # 开播前：真实引擎 + real_clean
```

产物默认写到 `.private/audio-e2e/<case>/`：

```
input.wav  sent.wav  recv.wav
events.jsonl  health-before.json  health-after.json
agentic-rtc.log  server.out  scenario.json  report.json
```

`report.json` 里有每条断言、turns、audio_bytes、错误原因。

---

## 3. 场景格式

[`tests/e2e/scenarios/*.json`](../tests/e2e/scenarios)：

```json
{
  "id": "clean_stream",
  "tier": "l1",
  "audio": { "kind": "speech", "seconds": 1.4, "amp": 0.25 },
  "tail_ms": 900,
  "client": { "framed": true, "play_reports": true },
  "env": { "VAD_BACKEND": "energy" },
  "mock_env": { "MOCK_NONE": "1", "MOCK_ASR_TEXT": "嗯" },
  "expect": {
    "turns": 1,
    "ai_done_min": 1,
    "ai_text_contains": ["替身回答"],
    "audio_bytes_min": 2000,
    "finish_text": true,
    "turn_state_after": "listening",
    "max_asr_to_turn_ms": 4000,
    "log_not_contains": ["这一轮卡住"],
    "no_error_log": true
  }
}
```

- `audio.kind`：`speech` / `filler` / `silence` / `noise` / `wav`（相对仓库路径）。
- `mock_env`：透传给 mock（`MOCK_NONE`、`MOCK_ASR_TEXT`、`MOCK_REPLY_DELAY_MS`、
  `MOCK_AUTO_CANCEL_MS`、`MOCK_ASSIST`、`MOCK_REPLACED_AFTER_MS` 等）。
- `client.framed=false` 测裸 PCM；`play_reports` 控制是否模拟播放回执。
- `tier: real` 的场景只在 `--engine real` 跑。

---

## 4. cassette：真实协议离线化

[`tools/rtc_cassette.py`](../tools/rtc_cassette.py) 是本地 WebSocket 代理：

```sh
# 录制：把 Live ↔ 云端的帧落成 JSONL（Authorization 只转发，不落盘）
python3 tools/rtc_cassette.py record --listen-port 8890 \
    --upstream wss://host/v1/tools/rtc --out /tmp/rtc.jsonl

# 回放：不连云端，按原时间轴重发 s2c 帧
python3 tools/rtc_cassette.py replay --listen-port 8890 --cassette /tmp/rtc.jsonl

# 故障：回放到 0.1s 时发 finish{replaced} 并 4001 关闭
echo '[{"at":0.1,"action":"finish","code":"replaced","close_code":4001}]' > /tmp/fault.json
python3 tools/rtc_cassette.py replay --listen-port 8890 \
    --cassette /tmp/rtc.jsonl --fault /tmp/fault.json
```

把 Live 的 `VOICE_URI` 指到代理即可（`VOICE_ENGINE=xknot`）。支持
`drop` / `close` / `finish` 三种故障；自测见 `tests/test_cassette.py`。
仓库夹具按 PCM 录制，对应场景显式设 `VOICE_CODEC=pcm` / `VOICE_OUTPUT_CODEC=pcm`，
结果不依赖本机或 CI 是否装有 libopus。夹具在 `session.created` 与 `session.ready`
之间留有真实握手延迟，回放不会抢在客户端 `session.configure` 之前。

---

## 5. 浏览器冒烟

[`tests/test_browser_audio.py`](../tests/test_browser_audio.py)：

- 合成一段 16k WAV，Chrome `--use-file-for-fake-audio-capture` 喂给真实舞台页；
- 验证页面开麦、服务端收到上行帧、页面收到下行音频、服务端已建流。

需要本机 Chrome；CI 默认不跑，无 Chrome 时跳过。

---

## 6. 断言口径与覆盖

只做可判定的硬不变量，不猜 LLM 文风：

- 回合数 / `ai_done` / 是否 canceled / 是否有音频；
- `none` 后是否发 `decide`、是否开假回合；
- 定稿转写 → 开轮延迟上界；
- 结束时 `turn_state=listening`、`stream` 仍在线；
- 日志关键行（「语气词」「只听不说」「服务端未应答」）；
- 默认日志无 `ERROR`。

| 场景 | 覆盖 |
| --- | --- |
| `clean_stream` / `raw_mode` | 正常问答、帧头/裸 PCM |
| `frame_loss` / `frame_dup` | 丢帧/重帧仍能完成一轮 |
| `filler_only` | 语气词不开回合 |
| `silence` | 静音不触发端点 |
| `none_decision` | 有转写、无应答，不造假回合 |
| `engine_stall` | 引擎卡住后看门狗收尾、重开 |
| `canceled_reply` | `response.canceled` / interrupted |
| `muted` | 只听不说，不出音频 |
| `real_*` | 真实 ASR/LLM/TTS、真实延迟 |
| `cassette_clean` | 录制回放走真实协议 |
| `cassette_busy` | busy 拒绝后不自动重连 |
| `cassette_replaced` | 被接管后不重连、不开回合 |
| browser | 浏览器采集/播放全链路 |

缺口（仍靠现有单测/专项脚本）：`rate_limited`、磁盘只读、长场次 JSONL 增长。
新增场景优先补这些边界，而不是堆正常问答。

---

## 7. 真实引擎语料

真实场景需要先在本机用系统 TTS 生成 16k 单声道语料（不进版本库）：

```sh
python3 tools/make_audio_fixtures.py --list
python3 tools/make_audio_fixtures.py
```

默认输出 `tests/e2e/fixtures/audio/`。当前 real 场景：`real_clean`（自述）、
`real_ai_jobs`（AI 与工作）、`real_english`（英文提问）。
真实引擎会走真实 ASR/LLM/TTS；若问题触发 delegate，runner 会在沙盒里放一个
极简 DSH 替身，避免打真模型。真实引擎首次握手偶尔会超过 20s，runner 会等到
45s；仍失败时保留 artifacts 再重跑。

mock 会把 `LIVE_DECISION_GRACE` 压到 1s 加速；real 层强制用生产默认 2.5s，
否则慢决策会被误判成 `none`（测试床里踩过一次）。

CI 只跑 L1（10 条）+ cassette（3 条）；real / browser 放本地或夜间。

> 警告：real 场景与正在直播的服务共用同一个 token。直播中不要跑
> `--engine real` / `--preflight`，否则会触发 `busy` 或互相抢会话。
