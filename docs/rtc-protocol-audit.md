# /rtc v5 对接审计（对照 `xknot_tools_api/doc/rtc.md`，2026-12-04）

结论（v0.34.18）：**P0 已全部修完**；剩下 ①服务端的 none 重启聆听 ②结构重构。
v5 把决策权交给 LLM 后，`reply_mode=none` 是**静默**的、打断是**服务端语义判定**的——
这两点端侧原来仍是 v4 写法，现在已按文档改掉。

## 0. 已核对的事实

| 事实 | 依据 |
|---|---|
| `session.created` 仍 v5，features 含 assist | 10:38:00 线上握手 |
| `response.created` 一定先于该轮所有音频 | session.py:819/849/911/895 |
| `assist.request` 在 `response.created` 之后、`response.done` 之前 | session.py:911-1035 |
| `reply_mode=none` **不发任何事件**（无 created/done/state） | session.py:1088-1101 |
| 服务端委托默认等 `agent_timeout_s=120s`，3s 时播进度垫话 | settings.py:94/108 |
| 打断是“候选转写 + 决策”，客户端不应按第一帧语音切流 | rtc.md §4.4 |
| 下行 24k PCM（48000 B/s） | tts.md:147 |

## 1. 客户端必须改（P0 · v0.34.18 已全部改完）

### 1.1 `none` 被当成一轮 → 20s 假卡死 ✅
**已改**：轮次改由 `session.state responding` / `response.created` 开启；`finish_text` 只记转写并进入
`_pending_decision`，`LIVE_DECISION_GRACE`（默认 2.5s）内没有 created 就静默回到聆听。
回归：`tests/test_none_silent.py`（把 TURN_TIMEOUT 压到 3s，断言不开回合、不超时）。
今天的 `这一轮卡住（没有出声）` 大多是这个：用户说了一句，LLM 判定 `none`（空转/垫话），
服务端**一个事件都不发**；我方在 `finish_text` 就 `begin_turn`，于是一直等到
`TURN_TIMEOUT=20s`，再发一个没人要的 `cancel`。

- 位置：`app/turn/rtc.py:730-790`（finish_text 分支里的 `begin_turn`）
- 修复：**轮次由服务端开启**——`session.state responding` 或 `response.created` 才 `begin_turn`；
  `finish_text` 只记转写、发字幕。`none` 自然什么都不发生。
- 附带：文本轮（`_start_text`）也同理，要加 2s 宽限；到点没有 `response.created`
  就把 `session.config.patch` 切回 audio，否则会话卡在 `input=text`。

### 1.2 本地 VAD 抢切流 → 违背语义 barge-in ✅
**已改**：`pump()` 不再在 `speech_started` 置 `cut` / `stop_play`；只由用户按打断和服务端
`response.canceled` 切流；打断时立刻置 `cut`，canceled 回来前的音频块也不播。
`pump()` 在 `speech_started` 时 `sess.cut=True` + `stop_play`，之后**所有 AudioChunk 被丢**
（rtc.py:559 / :630）。v5 里“嗯嗯”这种 backchannel 服务端会继续播；我方却把整段回答掐了，
服务端还在生成——最后 `response.done` 时页面有字、没声。

- 位置：`app/turn/rtc.py:556-566`、`:630`
- 修复：删除本地切流；只保留两种切：用户按“打断”（ws interrupt）、服务端 `response.canceled`。
  `sess.cut` 只由这两条路径置位。

### 1.3 `session.state phase=awaiting` 没处理 ✅
**已改**：`awaiting` 时 `turn_state=awaiting`（保持 busy），不再落到 `continue`。
v5 在委托等待期广播 `awaiting`（session.py:953）。我方 `session.state` 只认 responding/listening，
`awaiting` 落到 `continue`，`turn_state` 仍是 `responding`。不影响主链，但状态/观测不准。

### 1.4 `finish` code 只认两种 ✅
**已改**：适配器对 `busy/config_required/rate_limited/invalid_input/service_error` 各打一句中文说明；
正常收尾仍按 1000 降级。
`_on_finish` 把 `success/input_timeout` 当正常，其余当故障（xknot_rtc.py:273-281）。
v5 新增 `busy`（同 token 另一条会话）、`config_required`（10s 内没 configure）、`rate_limited`。
`busy` 恰恰是“被另一条会话占着”，应单独日志 + 退避，而不是笼统 error。

### 1.5 `_director_hush` 调了不存在的 `interrupt_http` ✅
**已改**：当时改调 `session_interrupt()`（in-band，rtc.md §7）。
`app/director/orchestrate.py:_director_hush` 调 `eng.interrupt_http()`，适配器只有
`session_interrupt()`（in-band，rtc.md §7）。所以“纠偏打断”永远走不到。
（默认关，影响小。后来「带外递话 / 纠偏打断」整块删除，`_director_hush` 已不存在。）

### 1.6 手动 say 仍是第二条会话 ✅
**已改**：直播中 `rtc_q` 存在时不再开引擎，回退本地 `say`；音色不同，但不踢断直播。
`stream_engine_tts()` 会 `ENGINE.open()`。v5 没有“逐字 TTS”控制面，`session.inject` 是
**注入用户轮、触发回答**，不是念稿。直播中按“说一句”= 第二条会话 = 服务端回 `busy`。
要么直播中退回本地 `say`，要么去掉这个按钮。

## 2. 服务端疑似 bug（建议反馈给 /rtc）

**audio 模式下 `none` 之后不重启聆听轮。** 代码路径：

- `_execute_decision` 的 none 分支只 `self.dialogue_state = LISTENING`，不 `_start_listen()`
  （session.py:1088-1101）；
- 主循环里 `decide_task` 成功完成也不重启（session.py:1766-1783，只有失败才 `_start_listen`）；
- 此时 `current_stream=None`、`active_turn=None`，下一帧音频在 `_feed_audio_pcm` 里
  `target=None` 直接丢（session.py:594-606）。

现象就是：说了句“嗯”/无关的话被 `none` 吞掉后，**会话变聋**，直到重连/重新 configure。
这能解释“说一句没反应，过一会重连才好”。建议在 none 分支补一行
`if self.config["input"] != "text": self._start_listen()`，或加一个回归测试：
audio 模式下连续两次 finish_audio，第二次仍能 ASR。

**长时间 awaiting 之后 TTS 流可能已经死了（待核实）。** 11:04 那次：委托等了
33.1s 才回传 `assist.result`，服务端 1.8s 后就以 `service_error`
（`response_task` 抛错「LLM or TTS failed」）结束整个会话。`_run_delegate`
在**发 `assist.request` 之前**就 `_open_tts()`，整个等待期（服务端默认 120s）
不产生音频；如果 TTS 后端按空闲关闭了这条 stream，而客户端「已连」的 `_ws`
不会被置空，回传后的第一句 `append_text` 就会失败。建议二选一：等待结束后
重新 `_open_tts()`；或 `_ensure_open` 检测到 socket 已关闭时重连。
我方当前阶段不设委托 deadline，长等待走 `LIVE_KEEPALIVE` 顶住 input 空闲；
但这个问题仍应由服务端修（等待结束后重开 TTS）。

## 3. 需要重构（不是补丁）

> 3.5 已在 v0.34.18 顺手做掉：rtc.py 的未知事件现在会限流记日志；adapter 对
> `audio_started` 之前丢弃的二进制帧计数（`/__health.engine_protocol.dropped_audio_frames`）。

1. **回合状态机以服务端为准**：现在 `session.py`（本地）、`rtc_loop` 局部变量、adapter
   `audio_active` 三处各有一套。v5 的权威信号是 `session.state` + `response.*`。
   建议收敛成一个 `Turn`：`listening → responding → done`，`none` 不产生 Turn。
2. **事件层不统一**：`recv_event()` 返回 dict，`turn()` 产 dataclass，应用层只用 dict。
   建议适配器统一产出 typed event（带 raw），rtc.py 不再 `ev.get()`。
3. **协议知识四处**：adapter / rtc.py / mock / 前端。把 `doc/rtc.md` 收进仓库（或子模块），
   以它为唯一真源；事件名抽 `voice/protocol.py`。
4. **没有 golden**：mock 既是协议定义又是测试替身。用 `tools/rtc_probe.py` 录真实帧做基线。
5. **未知事件静默丢**：rtc.py 分发没有 else，云端加事件永远看不见
   （translate_loop 反而有）。加一条限流日志即可。

## 4. 明确不改 / 只是策略

- **委托不设 deadline**（2026-12-04 起，当前阶段）：
  - `assist.request` 的 `deadline_ms`（服务端默认 120s）只作参考，端侧不据此截断；
  - DSH 查到为止（`dsh.ask` 默认无超时），结果直接回传；
  - 引擎等满 120s 会发 `assist.canceled`，那之后 DSH 继续跑，结果写进
    `sessions/<id>/research.jsonl`，并 `session.config.patch` 进下一轮 prompt；
  - 用户打断/引擎取消都不杀进程（11:07 那次就是杀了进程，查询白做）。
  - 长委托期间每 `LIVE_KEEPALIVE=20s` 往引擎顶一帧 20ms 静音，顶住平台
    60s 的 input 空闲；回合没结束绝不主动续期。
  旧做法把 35s 全给 DSH：11:04 那次 33.1s 才回传，1.8s 后 service_error。
- **打断延迟**：语义 barge-in 有 ~1s 判定延迟（判定期间继续播），rtc.md §4.4 明说。
- **会话续接（v5 §9.7）**：一场直播 = 一个 `conversation_id`（`sessions/<id>/meta.json`
  里的 UUID）。握手带上它，服务端按 `(api_key, conversation_id)` 恢复 config/history，
  回 `session.created{resumed, history_turns}`。客户端看到 `resumed=true` 就不再往
  prompt 里回注「最近几轮」；没续上（历史过期/换场）才补。`finish{code:"replaced"}`
  （另一条连接接管，close 4001）**不自动重连**，否则两个实例会互相抢。
  旁路会话（聆听/翻译、计划、试听）同样必须带 id，且各用各的派生 id ——
  详见 [`session-lanes.md`](session-lanes.md)。v5 允许一把 key 同时跑多场，
  裸连不会再被踢掉，只会安静地在看板上多一张卡片。

## 5. 验证方式

```sh
# 下播后（直播中会拒绝）
python3 tools/rtc_probe.py --out docs/rtc-golden-v5.jsonl
python3 tools/rtc_probe.py --diff docs/rtc-golden-v5.jsonl
```

重点看三件事：`none` 之后有没有 `session.state listening`；`response.created` 与
`session.state responding` 的先后；`assist.request` 与垫话音频的相对顺序。
