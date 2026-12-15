# co-cast · 代码里程碑

> 只定义**代码质量目标与验收口径**，不是功能路线图。
> 基线：`0.35.0`，commit `ae67aa2`（2026-12-14）。
> 当前：M0、M1、M2、M3、M4 已收口；版本候选 `0.36.0`（未打 tag）。
> 状态：M4 审查新发现的 P2 与 7 条历史 P2 已于 2026-12-15 清账；真机验收已通过（Chrome 假麦，未做物理麦/摄像头人工走查）；前序章节的“延期”以后续章节为准。

## 规则

- 每个里程碑结束时，代码保持可运行；验收必须有命令结果、测试或可复现步骤作证据。
- 先有证据再修改。修缺陷与重构分开做，不在修复里顺手改结构。
- 最小改动优先。没有明确收益不新增分层、文件、抽象或配置。
- 发现项只有三种结局：已修、明确接受、延期。P0 不延期；P1 延期必须写清理由和承担人。
- 每个缺陷修复带回归证据。不能回归的部分要写清人工验证步骤。
- 测试使用隔离临时目录和端口，不读取真实 `.env`，不触碰正在运行的服务与场次数据。
- 逐行审查是跨里程碑要求，不是单独阶段；M4 前所有范围内的文件都要有覆盖记录。

## 范围

- 逐行审查：`server.py`、`live.py`、`audit.py`、`voice-client.js`、`app/`、`show/`、`agentic_rtc/`、`mcp/`、`frontend/src/`、`tools/`、`tests/` 中的代码。
- 接口与行为依据：`docs/`、`prompts/`、配置与 CI。问题以代码为准，同步修文档；不各自维护两套契约。
- 排除：`.private/`、`sessions/`、`node_modules/`、`frontend/dist/`、`.vc-test/`、二进制资源、lockfile、生成文件。
- 基线盘点（2026-12-14，提交内代码）：后端 99 文件 / 22,915 行，前端 61 / 25,027，测试 106 / 16,750，工具 35 / 6,853，另有配置 13 / 521。

## 里程碑

| 里程碑 | 目标 | 退出条件 |
|---|---|---|
| **M0 基线** | 后续判断有稳定参照 | 范围固定；现有检查、失败与依赖阻塞已记录；失败已区分代码、测试夹具、环境原因 |
| **M1 架构与接口闭合** | 边界清楚、契约可验证 | 架构与依赖方向核对完成；HTTP/SSE/WS/MCP/CLI 及内部协议的清单、错误、取消、重连、兼容语义完整；文档与代码偏差已修或有明确例外的记录 |
| **M2 直播主链可靠** | 直播不中断、不重复出声、不卡死、不丢状态 | 状态持久化、时钟与音频、轮次与打断、RTC 适配、重连补偿、leader、委托均有验证路径；正常与故障注入结果齐全；P0=0，关键 P1 已修或明确接受 |
| **M3 交互体验** | 主要任务在真实页面上走得通 | 演播室、控制台、观测台的主要流程用本地测试场次实测；加载/空/错误/离线/重连/多标签都有明确反馈；无静默失败和重复出声；问题有步骤、预期、实际与证据 |
| **M4 可回归发布基线** | 后续修改能及时发现回归 | 范围内逐行覆盖齐全；P0/P1 有回归测试；CI 闸门固化；所有发现项已修、接受或延期；版本与说明对齐，可切下一版本候选 |

## M0 基线快照

- 执行方式：`git archive HEAD` 到临时目录，不带 `.env`，隔离端口；本地 Python 3.11.14、Node 26.5.0（CI 为 Python 3.11、Node 20）。
- 结果：71 项 CI 等价检查，**67 通过、3 失败、1 阻塞**；本阶段未改运行时代码。
- 阻塞：`test_cross_repo_contract.py` 需要 `xknot_tools_api` 源码（`XKNOT_SRC`），本机未取得。
- 失败：
  - `test_engine.py`：代码默认 WSS 握手超时为 8s，测试仍断言 ≤4s；历史记录显示 8s 是有意调整，测试契约需对齐。
  - `test_busy.py` / `audio_e2e.py --engine cassette` 的 busy 场景：没有出现“本页停止自动重连”，且出现“常开流重连”。
  - `audio_e2e.py --engine cassette` 的 clean 场景：常开流未就绪。mock 音频 E2E 通过，cassette 路径需区分夹具过期与真实行为回归。
- 附带观察：把 `DSH_INSTALL_DIR` 指向层级不足的路径时，导入 `app.brain` 会抛 `IndexError`；正常安装路径不触发，M1 顺带检查入口参数校验。
- 审查结论与发现编号从 M1 起登记；每个发现项必须落入上述一种结局。

## M1（已收口）

- F-001（已修）`tests/test_engine.py`：握手超时仍断言 ≤4s，实际默认 8s 且历史记录说明 8s 是有意调整；测试对齐为 ≤8s。
- F-002（已修）cassette 路径：旧夹具缺 `capabilities`，回放在客户端 `session.configure` 之前发 `session.ready`，场景还隐式依赖本机 libopus。已用当前 mock 重录 PCM 夹具，留出真实握手延迟，三个场景显式指定 PCM；`test_busy`、`cassette_clean`、`cassette_busy`、`cassette_replaced` 通过。
- F-003（已修）`docs/audio-e2e.md`：场景表漏了 `cassette_busy` 并把它列为缺口；已同步。
- F-004（已修）`docs/architecture.md`：跨层依赖例外不完整；已补齐并注明这些引用冻结在 `lint_gate` 基线。
- F-005（已修）`app/brain/dsh.py`：`DSH_INSTALL_DIR` 层级不足时导入即抛 `IndexError`；已加安全判断，`tests/test_director_client.py` 补回归。
- F-006（已修）`tools/lint_gate.py`：`show → app.turn` 规则只比较顶层模块名，永远不会命中；改为完整模块前缀匹配，并把既有唯一例外 `show/director.py → app.turn.capabilities` 固定进基线，新增反向依赖会被拦住。
- B-001（已解阻）`test_cross_repo_contract.py` 需要 `xknot_tools_api` 源码；本地相邻仓库存在，设 `XKNOT_SRC=../xknot_tools_api` 后 60 项通过、0 失败。

M1 已核对的接口面：`server.py` 73 条路由；前端引用的 `/__*` 路径都能匹配，直接 fetch 的 method 无错配；CLI 与 MCP 使用的路径都存在。WS/SSE/内部端口协议及取消、重连、兼容语义已由代码审查、现有测试和跨仓契约核对。

回归：71 项 CI 等价检查在本机隔离副本中 70 项通过；唯一未通过项是隔离副本未设 `XKNOT_SRC`，用相邻 `xknot_tools_api` 单跑跨仓契约为 60/60。`audit.py` 11 项通过，`lint_gate.py` 0 失败。

### 接口语义审查补充（后端 + 客户端只读）

已修：

- F-007（P1）`POST /__restart` 没有当前场次时不拒绝，反而会创建空标题场次并直接切 live；已改为返回 400“没有当前场次”，并在 `test_voice_e2e.py` 加回归。
- F-008（P1）跟随页 `user_text` 写入自己的队列，只有 leader 的 `rtc_loop` 读队列，文字被确认却永远不到引擎；现改为进 leader 的会话队列，`test_multi_client.py` 加回归。
- F-009（P1）只有控制台或观测台订阅 SSE、没有舞台页时，`/__motion` 仍返回 `ok:true`；现要求存在舞台 WebSocket 且数字人状态非空/未报告未就绪，`test_motion.py` 加回归。
- F-013（P2）新 SSE 连接会推进全局 `_WATCH["rev"]`，可能吞掉旧订阅者的一条 state 广播；已移除该写入，首帧只发给新连接。
- F-015（P2）`live.py start` 与 `title` 只写场次 meta，不更新 `show.state` 的 title/subtitle；已同步两处状态，临时服务验证 `/__state` 标题一致。
- F-018（P3）`/__motion/status` 过滤掉前端上报的 `loadError`；已把 `loadError` 纳入状态字段，临时服务验证可读。

延期（不阻塞 M1，分派到后续里程碑）：

- F-010（P2，延期下一版本）多标签 leader 交接：被后续连接强制接管的一方收不到 `role:false`；leader 关闭后跟随页已关麦，不会再发帧触发接管，需刷新才能重新当 leader。（M3 已修后半：跟随页通过健康检查重连接管；同 cid 强制接管的旧页仍未收到 `role:false`。M4 最终处置：延至下一版本）
- F-011（P2，延期下一版本）多个 HTTP 入口收到非对象 body 或坏 JSON 会抛异常变 500，未统一返回 400 `ok:false`。
- F-012（P2，延期下一版本）`/__phase` 重复传 `live` 不幂等、非单飞：会重复提炼并广播开播过渡；`/__newshow` 在提炼等待中检查阶段存在竞态。
- F-016（P2，M3）`/__restart` 换场后演播室只按标题变化重拉 `/__meta`，同标题重开时 `motionGate` 的 session_id 不更新，DSH 动作可能被静默拒绝。
- F-017（P3，接受）HTTP 错误信封和状态码不统一：`/__link`、`/__upload` 失败可能 200；`/__motion` 系列用 `error` 而其他端点用 `why`。
- F-019（P3，接受）`live.py` 把服务端 4xx/5xx 当连接失败，显示“server.py 还在跑吗”，丢失服务端 `why`。
- F-020（P3，接受）存在未使用或已漂移的接口面：前端 HTTP 封装大多未使用、若干 SSE/WS 事件只有接收端或只有发送端、部分 TS 类型与实际载荷不一致。

本轮定向回归：`test_motion`、`test_multi_client`、`test_voice_e2e`、`test_text_barge`、`test_clock_protocol`、`test_flow`、`test_voice` 全部通过；`audit.py` 与 `lint_gate.py` 通过。新增的 P1 用例使 `test_voice_e2e` 为 12/12、`test_multi_client` 为 19/19、`test_motion` 30 项通过。

补充验证：F-013/F-015/F-018 修复后，临时服务实跑确认 `live.py start`/`title` 会同步 `/__state` 标题，`/__motion/status` 会返回 `avatar.loadError`；`test_voice_e2e` 12/12、`test_flow` 100/100、`test_motion` 30 项通过、`audit.py` 11 项通过、`lint_gate.py` 0 失败。F-013 另加源码级回归，禁止 SSE 首帧处理再引用全局游标 `_WATCH`。

M1 收口回归：隔离副本设置 `XKNOT_SRC=../xknot_tools_api` 后，71 项 CI 等价检查 **71/71 全部通过**；`audit.py` 11 项、`lint_gate.py` 0 失败。P0/P1=0，上述延期项进入后续里程碑。

## M2（已收口）

已修：

- F-014（P2，原 M1 延期）MCP stdio 在 `avatar_cue(wait:...)` 等待期间阻塞输入循环：改为每个请求一个守护线程、stdout 加锁；伪后台验证 `avatar_status` 在 1.2s wait 期间 0.06s 返回。`notifications/cancelled` 仍未处理（见 F-033）。
- F-021（P1）取消/打断后，浏览器已排进 WebAudio 的 TTS 仍在播放：客户端收到 `ai_cut`/`interrupted` 即清空播放源；SSE 的 `stop_play`/`interrupted` 也接入 `stopPlayback`；`test_client.cjs` 加回归。
- F-023（P2）快速关麦/开麦会复用已作废的 `startP`，完成后把麦克风留在关闭状态：`startP` 清理改为只清自己那个 Promise，关麦时清空，并用 `micGen` 防止旧结果覆盖新意图；`test_client.cjs` 加竞态用例。
- F-026（P1）`response.done` 后浏览器尾音仍在播、仍上报 `play start` 时，服务端把新轮当成“未经请求的音频”取消：新轮判定不再看本地播放态 `sess.gated()`（`begin_turn`、文字抢占、nudge），客户端在 `turn=start` 时清空旧音频。隔离复现由“第二轮被 interrupted 取消”变为“两轮都 ai_done、无 interrupted”；`test_text_barge.py` 在语音恢复前注入 `play start` 作为回归。
- F-027（P2）暂停阶段仍能由文字输入/迟到引擎事件产生回答：新轮判定与文字发送要求 `current_phase()=="live"`，主事件循环在非 live 丢弃 `llm.delta`。隔离复现 pause 后不再产生 `ai_text`/`ai_done`；自动化用例尚未入库。
- F-028（P2）已结束回合的 pull 委托结果迟到时重置当前轮 watchdog：`send_done_rec` 支持 `reset_turn`，只在该委托仍属于当前 answering 回合时重置；迟到的 done 不碰当前计时。
- F-031（P2）assist pull 槽位在知识库/落库异常时泄漏：并发槽位与 `_tasks` 索引改为在 DSH 结果返回后立即释放，后续处理异常不再占满 8 槽。

延期（不阻塞 M2，转入 M3/M4）：

- F-022（P2，延期下一版本）`role:false` 与手动 `/__mic off` 没有锁存，切到 live 或 SSE 重连时会被阶段逻辑重新开麦。（M3 已修 follower 侧：`role:false` 后禁止再开麦；手动 `/__mic off` 仍不跨阶段保持。M4 最终处置：延至下一版本）
- F-024（P2，M3）输入设备只在挂载时对齐；WS 断线期间发生的 `mic_device` 变化不会重新应用。
- F-025（P3，接受）演播室拖放监听 `dragover/dragleave/drop` 未在卸载时移除。
- F-029（P2，延期下一版本）手动 `speak` 在引擎 TTS 失败后可能重复播放；两条 TTS 都失败时 `sess.speaking` 可能一直卡住。
- F-030（P2，延期下一版本）`rtc_pre`/`tr_pre` 的预排队音频在模式或场次切换时不清空，旧音频会被灌进新会话。
- F-032（P2，延期下一版本）直播热路径仍有同步阻塞：每句结束同步写 10s WAV 取证、每轮/重连同步重建 Silero VAD。
- F-033（P3，接受）MCP `notifications/cancelled` 仍未实现，等待中的请求不能显式取消。

本轮定向回归：前端构建通过，`test:client` 36/36（含新增打断停播、新轮停旧音频、麦开关竞态三项）；后端 `test_text_barge`、`test_nudge_live`、`test_voice_e2e`、`test_clock_protocol`、`test_multi_client`、`test_flow` 通过；`audit.py` 0 失败，`lint_gate.py` 0 失败。全量回归在 M2 收口时重跑。

暂停门控修复后：`test_text_barge`（含 F-026 新回归）、`test_voice_e2e`、`test_nudge_live`、`test_conversation`、`test_clock_protocol`、`test_flow` 通过；`audit.py` 与 `lint_gate.py` 0 失败。待补自动化用例：F-027（pause 阻断输出）目前只有隔离复现证据。

F-028/F-031 修复后：`test_assist_pull` 13/13、`test_delegation` 34/34、`test_voice_e2e` 12/12、`test_text_barge` 13/13 通过；`audit.py` 与 `lint_gate.py` 0 失败。F-028 的迟到结果时序与 F-031 的异常槽位路径目前只有代码级/现有回归覆盖，尚无独立自动化用例。

M2 收口回归：隔离副本设置 `XKNOT_SRC=../xknot_tools_api` 后，71 项 CI 等价检查 **71/71 全部通过**；`audit.py` 11 项、`lint_gate.py` 0 失败。本轮已发现 P0=0、P1=0；剩余 P2/P3 已按上面的目标里程碑延期。

## M3（已收口）

真实页面走查（隔离沙盒 + 无头 Chrome，不接真实服务）：

- 三个页面均可加载：演播室 3D 场景启动、控制台空态显示、观测台 SSE 已连接，无 page error。
- 控制台“新开一场”进入准备，演播室点“开始直播”进入 `live`，观测台看到直播状态；主流程初步走通。
- 已复现 P1：拒绝麦克风权限后，演播室仍显示 `LIVE SIGNAL` / `LINKED`，但语音 WS 未连、麦克风未开，仅 console 有日志。
- 已复现多标签：第二页收到 `role:false` 并关麦，但界面显示 `LIVE SIGNAL` / `LINKED`；关闭 leader 后第二页不接管。

已修：

- F-034（P1）演播室语音通道/麦克风失败、重连、降级无可见状态：顶栏新增语音状态（语音就绪/语音连接中/麦克风未开/麦克风已关/只同步画面），麦克风失败、track ended、WS 开关与 role 变化都转入可见状态，并可点击重试；对话屏的 `LINKED` 改为真实语音状态。隔离实测：拒绝麦权限显示红色“麦克风未开”；第二页显示“只同步画面”，关闭 leader 后数秒内恢复“语音就绪”并提示已接手。
- F-010（P2，已修主路径）leader 关闭后跟随页不接管：跟随页在 `role:false` 时轮询 `/__health`，发现无 leader 后重连 WS，服务端现有路径把同一浏览器页提升为 leader；实测第二页自动接班。
- F-022（P2，已修 follower 侧）`role:false` 不锁存：语音客户端记录 leader 状态，非 leader 的 `setMic(true)` 被拒绝，阶段 watcher 也先看角色；手动 `/__mic off` 的跨阶段保持仍未处理。
- F-035（P2）控制台过程遮罩在 SSE 重连后卡住：新增 `endBusy()`；SSE `onopen` 在没有本页阶段请求时清掉残留遮罩；`doPhase`/`workMode`/`restartSession` 均在 finally 收尾；`post` 把网络错误归一成 `{ok:false, why}`，不再抛未处理 rejection。
- F-036（P2）历史“重开”确认串行：`restartArm` 改为场次 id，确认只作用于被点的行；失败在弹层关闭时走 toast，在弹层打开时写 `newErr`；进行中 `newBusy` 锁并禁用历史按钮。
- F-037（P2）控制台阶段操作无 in-flight 锁：`doPhase` 与 `workMode` 共用 `phaseBusy`，阶段按钮与应用入口禁用，⌘↵ 走同一锁；实测同步双击“暂停”只发出 1 个 `/__phase`。
- F-038（P3）准备输入失败丢文本：`submitPrep` 改为 POST 成功后才清空输入，网络失败保留文本并 toast“没发出去”；实测失败后文本仍在，恢复后再发成功清空。
- F-039（P2）控制台/观测台连接状态与写失败反馈：控制台页头增加“实时连接/实时断开 · 重连中”；观测台页头增加“实时/事件流断开/健康轮询失败/日志轮询失败/离线 · 数据已过期”；观测台 SSE error 会写入事件流；控制台写失败统一有 toast。
- F-016（P2）换场同标题时 motionGate 不更新：演播室监听 `state.live_at`（`/__restart` 会重置它）并重新拉 `/__meta`，让 `motionGate.setSession` 跟上新场次 id。实测同标题 `/__restart` 后 id 从 `0001` 变 `0002`，页面新增 1 次 `/__meta` 请求。
- F-024（P2）输入设备断线期间变化丢失：演播室订阅 SSE `mic_device` 并更新客户端期望设备；语音 WS `onopen` 会比较 `deviceWant` 与 `deviceLabel`，不一致时重开麦。实测用 WebSocket 路由断开后再由 SSE 下发 `Fake Audio Input 1`，重连日志出现“重连后切换音源 → Fake Audio Input 1”，最终 `device()` 为新设备，语音状态从“语音连接中”恢复“语音就绪”。

延期（转入 M4；M4 已处置）：

- F-010 残留（P2）同一 cid 强制接管时，旧 leader 仍收不到 `role:false`。
- F-022 残留（P2）手动 `/__mic off` 的关闭意图仍不跨阶段锁存。
- F-040（P3，接受）`POST /__busy` 的 `ok` 只统计 WS 客户端；测试中只有 SSE 客户端收到并显示遮罩时仍返回 `ok:false`。`/__mic_device` 的 `heard` 同口径，SSE 已应用时仍返回 false；接口语义需要统一。

本轮前端验证：`npm run build` 通过；`test_client.cjs` 19/19（新增跟随页停麦、禁止自行开麦、重新成为 leader 后可开麦）；Playwright 走查覆盖三页面加载、麦克风拒绝、多标签降级与接管。

M3 第二轮浏览器验证（隔离沙盒，无头 Chrome）：控制台 SSE 正常“实时连接”、阻断后“实时断开 · 重连中”、恢复后回到“实时连接”；观测台 SSE/健康同时阻断显示“离线 · 数据已过期”，恢复后“实时”；准备输入失败保留原文并提示，恢复后再发成功清空；历史“重开”先点行 A 再点行 B 时只有行 B 变“再按确认”；阻断重开请求时显示 toast 且不打开弹层；同步双击“暂停”只发出 1 个 `/__phase`，阶段为 pause；阶段写失败提示“没暂停成：服务没应：Failed to fetch”；在页面内重建 EventSource 模拟 SSE 重连时，残留的 busy 遮罩被清掉；控制台与演播室无 page error。`npm run build`、`test:client` 全量通过。

M3 收尾浏览器验证：用 Playwright WebSocket 路由断开语音通道，窗口内由 SSE 下发新音源，重连后客户端实际切到 `Fake Audio Input 1`；同标题 `/__restart` 后 `/__meta` 被重新请求；两轮均无 page error。

M3 收口回归：隔离副本设置 `XKNOT_SRC=../xknot_tools_api` 后，71 项 CI 等价检查 **71/71 全部通过**；`audit.py` 11 项、`lint_gate.py` 0 失败。

## M4（已收口）

- 覆盖范围（当前工作树）：`server.py`、`live.py`、`audit.py`、`voice-client.js`、`app/`、`show/`、`agentic_rtc/`、`mcp/`、`frontend/src/`、`tools/`、`tests/` 下的代码文件，共 **298 个文件 /约 7.07 万行**（含 `tools/rocketbox/convert3.html`；不含生成资源、lockfile、测试数据/二进制）；`docs/`、`prompts/`、配置与 CI 另做说明一致性审查。
- 覆盖方式：按模块切成 22 个约 2–5k 行的批次（B1–B8、F1–F7、T1–T4、U1–U2、D1），逐行读代码并记录文件级覆盖范围/发现；审查只读，不改运行时代码。
- P1 回归矩阵（均已入 CI）：F-007 `tests/test_voice_e2e.py`；F-008 `tests/test_multi_client.py`；F-009 `tests/test_motion.py`；F-021 `tests/test_client.cjs`（旧音频停播）；F-026 `tests/test_text_barge.py`（旧尾音期间新轮）；F-034 `tests/test_client.cjs`（link / micError / role 回调）+ `tests/test_studio_route.py`（演播室语音状态接线）；F-042 `tests/test_motion.py`；F-043 `tests/test_engine.py`；F-044 `tests/test_flow.py`；F-045 `tests/test_studio_route.py`；F-046 `tests/test_loop_manifest.py`。
- M4 新发现 P0/P1 回归：F-041（P0）`show/render_slides._shot` 在 Chrome 缺失/截图失败时抛 `SystemExit`，会穿透 `distill` 的 `except Exception` 终止服务；已改普通 `RuntimeError`，`tests/test_cues.py` 加回归。F-042（P1）`app/turn/motion.py` 的导入 `spawn` 被同名函数遮蔽，DSH 动作导演永远走不到；已改导入别名，`tests/test_motion.py` 加“spawn 必须调度 _emit_motion”回归。F-043（P1）`agentic_rtc/adapters/xknot_rtc.py` 握手前若收到 `finish(busy/rate_limited)` 会丢失 `finish_code/retry_after_ms`，上游无法停止重连；已改交给 `_on_finish`，`tests/test_engine.py` 加回归。F-044（P1）`_snapshot`/`/__state` 用 `max` 合并预设/世界 rev 与 state rev，时间戳型预设 rev 之和长期掩盖 state 变化，SSE watcher 漏推阶段/自动翻图等；已改为各独立 rev 分量求和，`tests/test_flow.py` 加“预设 rev 大时 state rev 增加仍改变 composite rev”回归。F-045（P1）`closeLiveScreen` 先关共享玻璃且未看 `prepScreenOn`，进入准备阶段会把刚打开的对词屏玻璃关掉；已在共享玻璃关闭前判断直播屏/准备屏归属，`tests/test_studio_route.py` 加源码守卫。F-046（P1）`tests/test_console.py` 默认连接正在运行的 8765 并新建/删除真实场次、切阶段；已改为强制显式隔离（`LIVE_TEST_WRITE=1`、沙盒状态/场次目录、`LIVE_STAGE` 端口一致且拒绝默认 8765），`tools/manual_gates.sh` 同步；`tests/test_loop_manifest.py` 加默认拒绝/显式通过/拒绝真实数据/主流程调用守卫回归。
- 覆盖结果（M4 收口时）：22 批、339 条文件记录（298 个代码文件 / 70,748 行；40 个说明/配置/CI 文件 / 3,725 行，D1 另复核 1 个代码 HTML）全部 covered，无 partial/missing。新发现 238 条（P0 1 / P1 5 / P2 51 / P3 181）：已修 30 条，剩余 P2 44 条延期下一版本、P3 164 条接受；P0/P1 待处理 0。逐文件记录与逐条处置见 [review-coverage.md](review-coverage.md)，原始批次结果在 `.m4-review/results/*.json`。M4 收口后又修了 44 条 P2，见下节。
- 旧发现最终处置：F-010 / F-011 / F-012 / F-022 / F-029 / F-030 / F-032（P2）在 M4 时延期下一版本，M4 后已全部修复（见文末“历史 P2 收口”）；F-017 / F-019 / F-020 / F-025 / F-033 / F-040（P3）接受为已知限制。
- 其他修复（24 条 P2/P3）：D1 的 18 条说明/配置/CI 漂移全部按代码对齐（hold 默认移除与 `VOICE_FEATURES_REMOVE`、pull/canceled 语义、pack 的 prepared/tradeoffs、L1=10、648B/48k 等）；6 条测试门禁/隔离：`test_prompts` 失败计数、`test_cassette` 假通过、`test_browser_audio` 假通过、`test_ui` 默认真实端口、`test_studio_route` 守卫加强、`test_anim_golden` 出处声明（`test_console` 的 P1 已在 F-046 处置）。
- 最终回归（隔离副本，`XKNOT_SRC=../xknot_tools_api`）：`run_baseline.py` **71/71 全部通过**；`audit.py` 11 项、`lint_gate.py` 0 失败；前端 build 与 `test:client` 通过；`test_loop_manifest` 校验 69 个 `test_*.py`（63 CI + 6 豁免）并通过新增守卫；`tests/test_browser_audio.py` 自隔离 6/6。
- 版本：`show/version.py` 切到候选 **0.36.0**（未打 tag）；`docs/`、`prompts/`、配置/CI 与 `docs/review-coverage.md` 已对齐；M4 收口。

## M4 后续修复（P2 批次，2026-12-15）

- B1-01：CLI 阶段请求超时不再误判服务离线并重复提炼；`tests/test_flow.py` 加“服务在跑/确实离线”双向回归。
- B2-03：`finish_text` 回声判定前移到字幕广播和用户发言落记录之前；`tests/test_flow.py` 加顺序守卫。
- B4-01：`record()` 保存 state 快照，原地变更也能落 `stage.jsonl`；`tests/test_flow.py` 加回归。
- B5-02：EnergyVad 数字静音不再训练噪声底，底噪有下限；`tests/test_vad.py` 加静音→底噪→人声→静音回归。
- F6-01：`/__sky` 天气字段改为前端契约的 `cloudCover` / `tempC`；`tests/test_flow.py` 加回归。
- F7-01：语音 WS 断线时清空残留 busy，避免对词屏永久锁住；`tests/test_studio_route.py` 加守卫。
- B6-02：`current_session` 拆分指针与侧 meta 读取，侧 meta 坏 JSON 仍按指针保留当前场；指针/侧 meta 改为临时文件 + `os.replace` 原子写；`tests/test_recorder.py` 加回归。
- F6-02：`openMic` 不在校验前写共享状态，过期 doStart 只回收自己的流，避免并发开麦时丢掉新 MediaStream；`tests/test_client.cjs` 加乱序返回回归。

本批把覆盖记录推进到 38 已修 / P2 36 剩余 / P3 164 接受；后续 36 条清账见下节。隔离全量回归 `run_baseline.py` **71/71 全部通过**，`lint_gate.py` 0 失败，前端 build / `test:client` 通过。

## M4 后 P2 清账（36 条，2026-12-15）

- 本批处理 M4 审查剩余的 36 条 P2：`app/turn` 4 条（B2-01/04/05、B3-02）、show/HTTP 7 条（B4-02/03/04、B6-01/03、B7-02/06）、RTC 适配器 1 条（B8-02）、前端 12 条（F1-01..04、F2-02..04、F3-01、F4-01..03、F5-01）、测试隔离 5 条（T2-02/03、T3-02、T4-01/02）、工具 7 条（U1-01/03、U2-01/02/07/08/09）。
- 回归：`tests/test_flow.py`、`test_text_barge.py`、`test_none_silent.py`、`test_assist_pull.py`、`test_knowledge.py`、`test_research.py`、`test_rtc_api_v6.py`、`test_console.py`、`test_studio_route.py`、`test_studio_semantics.cjs`、`test_studio_performance.cjs`、`test_conversation.py`、`test_director_client.py`、`test_persona_apply.py`、`test_holo_export.py`、`test_cassette.py` 等；工具项采用 in-process 自检/单测证据（未新增 CI 文件）。
- 状态机：B2-04 用服务端 `turn_id` + 已放弃轮集合过滤旧终态；B2-05 在 `finish_audio` 后进入 `waiting`，none/服务端 listening/空转写/语气词/回声兜底退出；`docs/architecture.md` 已把 `awaiting` 记为第四态。
- 覆盖记录最终：已修 **74** 条 / 剩余 P2 **0** / P3 164 接受；P0/P1 待处理 0。审查新发现中的 P2 清零。
- 已知边界：F5-01 的旧序列 `stopped` 回执已在后续补收（开新序列前先停旧序列，按旧 context 回执，`tests/test_studio_route.py` 加守卫）；B7-06 的 `--new` 同步了 state/记忆/视图/cues，离线入口仍不强制清 RTC context。
- 验证与基线：隔离全量 `run_baseline.py` **71/71 全部通过**；`lint_gate.py` 0 失败；前端 build / `test:client` 通过。因真实修复增长，冻结基线 `app/turn/assist.py` 462→473、`app/turn/rtc.py` 1462→1522（`rtc_loop` 919→972）已同步上调；其余生产文件持平或下降。
- 版本仍为 **0.36.0** 候选（未打 tag）。

## 历史 P2 收口（7 条，2026-12-15）

- F-010：同 cid 强制接管 leader 时，服务端向旧 leader 补发 `role:false`，旧页会关麦；`tests/test_multi_client.py` 增加“同 cid 接管后旧 leader 收到 role:false”回归。
- F-011：新增 `json_object_middleware`，所有 JSON 请求的坏 JSON/非对象 body 统一返回 400 `ok:false`，不再冒成 500；`tests/test_flow.py` 加全局中间件回归。
- F-012：新增 `phase_gate_middleware`，`/__phase`、`/__newshow`、`/__restart` 共享互斥锁；`/__phase` 重复同阶段直接幂等返回；`tests/test_flow.py` 验证并发串行与重复 live 幂等。
- F-022：语音客户端锁存手动 `/__mic off`（`micCommandOff`），阶段 watcher 的自动 `setMic(true)` 不再顶开，手动 `/__mic on` 才解除；`tests/test_client.cjs` 加锁存回归。
- F-029：`stream_engine_tts` 返回（已发音频, 错误），已发过部分音频则失败后不再回退本地 TTS；两条路径都失败时显式 `sess.play_end()` 清除 speaking；`tests/test_flow.py` 加部分失败回归。
- F-030：模式切换（对话/聆听）和换场清空 `rtc_pre`/`tr_pre` 预排队音频；`tests/test_flow.py` 加换场清空与源码守卫。
- F-032：Silero/VAD 后端解析、VoiceChain 与路由 VAD 构建移到 `asyncio.to_thread`；每句留证 WAV 先在主线程快照 PCM，再后台线程写盘；`tests/test_flow.py` 加源码守卫。
- 本批把冻结基线同步为 `app/http/__init__.py` 3→42、`server.py` 264→266、`app/http/voice.py` 658→660（`phase_endpoint` 143→145）、`app/turn/core.py` 675→701、`app/turn/ws.py` 732→758（`ws_handler` 608→631）；`lint_gate.py` 0 失败。
- 最终验证：隔离全量 `run_baseline.py` **71/71 全部通过**；前端 build / `test:client` 通过。

## 真机验收（2026-12-15）

- 真机 8765 从 0.35.0 无损重启到 0.36.0，历史数据保留。
- 真实 HTTP：坏 JSON / 数组 body 到 `/__phase`、`/__newshow` 返回 400；重复 `phase=end` 返回 200 `unchanged:true`。
- 真实 Chrome：舞台页 10/10（3D Canvas、语音 WS、无场景错误）；`/console`、`/studio`、`/observe` 加载正常且无前端脚本异常。
- 真实引擎：`audio_e2e --engine real` 的 `real_clean` / `real_ai_jobs` / `real_english` 全部通过。
- 8765 现场闭环：验证场 `0003` 从 `prep → live` 接入真实引擎 v6（`input=both`），Chrome 假麦产生 57 帧上行，真实 ASR 返回「天气怎么？」后收播 `end`。
- 验证后已清理测试数据：删除 `0003`，当前场恢复为 `0001`「12-14 · 第 1 场」；真机验证使用 Chrome 假麦，未采集房间真实声音。真实物理麦克风/摄像头的人工感知走查仍未做。
