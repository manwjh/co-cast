# co-cast · M4 逐行覆盖与审查记录

- 审查日期：2026-12-15
- 代码基线：`ae67aa2` + M1–M4 审查工作树（后提交为 `c50945d`；M4 后 P2 修复见下）
- 审查范围：`server.py`、`live.py`、`audit.py`、`voice-client.js`、`app/`、`show/`、`agentic_rtc/`、`mcp/`、`frontend/src/`、`tools/`、`tests/` 中的代码；`docs/`、`prompts/`、配置与 CI 作为接口/行为依据一并检查。
- 排除范围：`.private/`、`sessions/`、`node_modules/`、`frontend/dist/`、`.vc-test/`、二进制资源、lockfile、生成文件、测试数据/夹具 JSON。
- 覆盖口径：**298 个代码文件 / 70,748 行**（含 `tools/rocketbox/convert3.html`）；另检查 **40 个说明/配置/CI 文件 / 3,725 行**（D1 还复核了 1 个已列入代码的 HTML 工具）。
- 方法：按模块切 2–5k 行批次，逐文件 read 到 EOF 做静态逐行审查；本轮未引入运行时覆盖率仪器。每一文件的批次、覆盖范围与要点见下表。
- 原始证据：工作区 `.m4-review/assignments/*.json` 与 `.m4-review/results/*.json`（含每条发现的 detail/suggestion）；本文件是汇总记录。
- CI 门禁：本轮 P0/P1 回归均在现有 CI 步骤内；`tests/test_loop_manifest.py` 校验 69 个 `test_*.py`（63 个进 CI、6 个豁免），并新增 console/UI 隔离与 prompt 计数守卫。
- 审查后变更：F-041–F-046 及测试/文档漂移修复是在逐行审查之后落地的；修改的 diff 已复核并补回归。文件记录为审查时覆盖范围，行号可能随修复略有偏移；最终工作树全量回归结果见 `docs/milestones.md`。
- M4 后延续修复：收口后继续修了 44 条 P2（B1-01、B2-01、B2-03、B2-04、B2-05、B3-02、B4-01、B4-02、B4-03、B4-04、B5-02、B6-01、B6-02、B6-03、B7-02、B7-06、B8-02、F1-01、F1-02、F1-03、F1-04、F2-02、F2-03、F2-04、F3-01、F4-01、F4-02、F4-03、F5-01、F6-01、F6-02、F7-01、T2-02、T2-03、T3-02、T4-01、T4-02、U1-01、U1-03、U2-01、U2-02、U2-07、U2-08、U2-09），逐条处置已在本表中更新；隔离全量回归仍为 71/71。
- 历史 P2：F-010 / F-011 / F-012 / F-022 / F-029 / F-030 / F-032（7 条，非本轮 M4 新发现）也在 M4 后修复，见 `docs/milestones.md` 的“历史 P2 收口”。
- 批次：22 个；文件覆盖 **339/339**；审查新发现 **238** 条（P0 1 / P1 5 / P2 51 / P3 181）。
- 处置结果（截至 M4 后延续修复）：已修 **74** 条；剩余 P2 **0** 条；剩余 P3 **164** 条接受为已知限制；P0/P1 待处理 **0** 条。M4 的发布阻断项为 0（逐条见“审查发现”）。

## 批次总览

| 批次 | 模块 | 文件 | 行数 | 已覆盖 | 部分 | 缺失 | P0 | P1 | P2 | P3 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| B1 | root + mcp | 6 | 2,352 | 6 | 0 | 0 | 0 | 0 | 1 | 6 |
| B2 | app.turn 核心 | 3 | 2,869 | 3 | 0 | 0 | 0 | 0 | 4 | 9 |
| B3 | app.turn 其余 | 12 | 2,187 | 12 | 0 | 0 | 0 | 1 | 1 | 7 |
| B4 | app.http | 10 | 2,893 | 10 | 0 | 0 | 0 | 0 | 4 | 7 |
| B5 | app 其余 | 25 | 4,542 | 25 | 0 | 0 | 0 | 1 | 1 | 10 |
| B6 | show A | 17 | 2,985 | 17 | 0 | 0 | 0 | 0 | 3 | 7 |
| B7 | show B | 14 | 2,023 | 14 | 0 | 0 | 1 | 0 | 2 | 8 |
| B8 | agentic_rtc | 12 | 3,075 | 12 | 0 | 0 | 0 | 1 | 1 | 9 |
| F1 | 控制台 | 1 | 3,755 | 1 | 0 | 0 | 0 | 0 | 4 | 8 |
| F2 | 演播室 | 2 | 3,068 | 2 | 0 | 0 | 0 | 1 | 3 | 5 |
| F3 | 观测台 + 样式 | 3 | 4,454 | 3 | 0 | 0 | 0 | 0 | 1 | 6 |
| F4 | 演员 + 场景 | 2 | 4,940 | 2 | 0 | 0 | 0 | 0 | 3 | 9 |
| F5 | 3D/动画库 | 16 | 3,787 | 16 | 0 | 0 | 0 | 0 | 1 | 5 |
| F6 | 动画 + 其余库 | 29 | 4,415 | 29 | 0 | 0 | 0 | 0 | 2 | 1 |
| F7 | API/voice/store | 8 | 890 | 8 | 0 | 0 | 0 | 0 | 1 | 3 |
| T1 | 测试 | 25 | 4,209 | 25 | 0 | 0 | 0 | 0 | 3 | 10 |
| T2 | 测试 | 26 | 4,208 | 26 | 0 | 0 | 0 | 1 | 2 | 8 |
| T3 | 测试 | 28 | 4,206 | 28 | 0 | 0 | 0 | 0 | 2 | 10 |
| T4 | 测试 | 27 | 4,241 | 27 | 0 | 0 | 0 | 0 | 2 | 12 |
| U1 | tools | 16 | 2,832 | 16 | 0 | 0 | 0 | 0 | 2 | 14 |
| U2 | tools | 16 | 2,817 | 16 | 0 | 0 | 0 | 0 | 5 | 12 |
| D1 | docs/prompts/config/CI | 41 | 3,855 | 41 | 0 | 0 | 0 | 0 | 3 | 15 |

## 本轮新 P0/P1 修复

- **M4-B3-01 → F-042**（P1，`app/turn/motion.py:299`）：动作导演的 spawn 被同名函数遮蔽，DSH 动作永远不会下发；回归 `tests/test_motion.py`。
- **M4-B5-01 → F-044**（P1，`app/studio_presets.py:301`）：snapshot rev 把两个时间戳 rev 相加，导致 state SSE 变更被 max 掩盖；回归 `tests/test_flow.py`。
- **M4-B7-01 → F-041**（P0，`show/render_slides.py:266`）：截图失败抛 SystemExit，绕过所有 except Exception 并可终止服务进程；回归 `tests/test_cues.py`。
- **M4-B8-01 → F-043**（P1，`agentic_rtc/adapters/xknot_rtc.py:303`）：握手前 finish 被当成普通首帧，丢失 busy/rate_limited 等终止语义；回归 `tests/test_engine.py`。
- **M4-F2-01 → F-045**（P1，`frontend/src/views/studio/StudioApp.vue:1354`）：进入准备阶段时 closeLiveScreen 无条件关闭共享玻璃屏，刚打开的对词屏被收起；回归 `tests/test_studio_route.py`。
- **M4-T2-01 → F-046**（P1，`tests/test_console.py:248`）：控制台自测默认操作真实运行中的服务，并会改写/删除真实场次数据；回归 `tests/test_loop_manifest.py`。

## M4 后延续修复（P2）

- **M4-B1-01**（P2，`live.py:705`）：阶段命令把请求超时/任意异常当成服务未启动，离线兜底会与服务端并发跑提炼并重复写 phase；回归 `tests/test_flow.py`。
- **M4-B2-01**（P2，`app/turn/core.py:663`）：_SafeLock 超时后仍进入临界区，TTS 串行化实际失效；回归 `tests/test_text_barge.py`。
- **M4-B2-03**（P2，`app/turn/rtc.py:938`）：回声判定在发字幕/落记录之后，AI 自己的回声仍被当成用户发言；回归 `tests/test_flow.py`。
- **M4-B2-04**（P2，`app/turn/rtc.py:1059`）：看门狗/文字超时自行收尾后，旧轮的 response.canceled/done 会改写当前回合；回归 `tests/test_text_barge.py`。
- **M4-B2-05**（P2，`app/turn/rtc.py:559`）：finish_audio 后从不进入 waiting，_release_waiting 永不生效；turn_state 还写入协议外的 awaiting；回归 `tests/test_none_silent.py`。
- **M4-B3-02**（P2，`app/turn/assist.py:256`）：send_done/send_assist 在 await 发送后无条件改写 turn 计时，回合归属校验仍可被跨轮竞态击穿；回归 `tests/test_assist_pull.py`。
- **M4-B4-01**（P2，`app/http/stage.py:368`）：recorder 状态比较基线被原地修改，POST /__state 的状态变化不会落 stage.jsonl；回归 `tests/test_flow.py`。
- **M4-B4-02**（P2，`app/http/stage.py:147`）：_watch_loop 每 50ms 全量读取并解析 prep.jsonl；回归 `tests/test_flow.py`。
- **M4-B4-03**（P2，`app/http/stage.py:1158`）：上传 xlsx 解析先把整张工作表 materialize 再取前 40 行；回归 `tests/test_flow.py`。
- **M4-B4-04**（P2，`app/http/stage.py:707`）：/__restart 失败路径不收 busy 遮罩，且失败前已切走当前场次指针；回归 `tests/test_flow.py`。
- **M4-B5-02**（P2，`app/audio/vad.py:134`）：EnergyVad 噪声底无下限衰减：长时间数字静音后环境声被永久判为人声；回归 `tests/test_vad.py`。
- **M4-B6-01**（P2，`show/research.py:38`）：跨场次委托结果只把旧场次写成 sid 字段，却仍写进当前场次目录，结果在两场都查不到；回归 `tests/test_research.py`。
- **M4-B6-02**（P2，`show/recorder.py:258`）：current_session 遇 side meta 解析失败即整场判空，且 pointer/meta 非原子写；删场保护会被绕过；回归 `tests/test_recorder.py`。
- **M4-B6-03**（P2，`show/knowledge.py:273`）：知识库兜底先按全类型截前 3 再筛类型，准备/笔记条目可挤掉库里的答案；回归 `tests/test_knowledge.py`。
- **M4-B7-02**（P2，`show/distill.py:138`）：下播总结只取对白开头 6000 字，长场次后半段被静默丢弃；回归 `tests/test_flow.py`。
- **M4-B7-06**（P2，`show/transcript.py:148`）：show.transcript --new 只建场不重置 show.state/记忆/视图，和开新场主流程不一致；回归 `tests/test_flow.py`。
- **M4-B8-02**（P2，`agentic_rtc/adapters/xknot_rtc.py:769`）：open_stream 配置阶段被取消或失败后不关闭半握手连接，重试复用会重复 configure 卡死；回归 `tests/test_rtc_api_v6.py`。
- **M4-F1-01**（P2，`frontend/src/views/console/ConsoleApp.vue:519`）：新开一场成功后不重置场次级界面态，旧场的准备记录与识别结果会留在新场；回归 `tests/test_console.py`。
- **M4-F1-02**（P2，`frontend/src/views/console/ConsoleApp.vue:638`）：保存人设期间继续编辑，保存返回后会被无条件回灌的已落盘版本覆盖；回归 `tests/test_console.py`。
- **M4-F1-03**（P2，`frontend/src/views/console/ConsoleApp.vue:585`）：新建人设不校验 id 重复，保存会静默覆盖已有卡（含默认 banpai）；回归 `tests/test_console.py`。
- **M4-F1-04**（P2，`frontend/src/views/console/ConsoleApp.vue:676`）：删除人设既不二次确认也不阻止删除当前场正在用的卡，场次元数据会指向已不存在的人设；回归 `tests/test_console.py`。
- **M4-F2-02**（P2，`frontend/src/views/studio/StudioApp.vue:2924`）：形象加载失败的全屏错误遮罩挡住设置/重试入口，页面内无法热换模型恢复；回归 `tests/test_studio_route.py`。
- **M4-F2-03**（P2，`frontend/src/views/studio/StudioApp.vue:521`）：预设保存失败后页面保留乐观修改，刷新回来的服务端快照又被 appliedPresetKey 判为未变化而不回滚；回归 `tests/test_studio_route.py`。
- **M4-F2-04**（P2，`frontend/src/views/studio/StudioApp.vue:2404`）：motion 的 stop 分支丢弃同一 cue 中 stop 之前的 sequence，且 DSH 路径的 stop 绕过回合闸门；回归 `tests/test_studio_route.py`。
- **M4-F3-01**（P2，`frontend/src/views/observe/ObserveApp.vue:1158`）：DSH 导演卡片出现后网格变成 5 张卡，日志卡片被挤进隐式行只剩标题条；回归 `tests/test_studio_route.py`。
- **M4-F4-01**（P2，`frontend/src/lib/studio-avatar.ts:1215`）：GLB 加载失败时 loadError 不广播，宿主错误界面不会出现；回归 `tests/test_studio_route.py`。
- **M4-F4-02**（P2，`frontend/src/lib/studio-avatar.ts:1257`）：setSemantic(null) 不打断正在播的一次性动作，stop 后仍继续鞠躬/行礼；回归 `tests/test_studio_semantics.cjs`。
- **M4-F4-03**（P2，`frontend/src/lib/studio-scene.ts:2180`）：热换形象丢弃当前体态/语义/表情状态，且不广播新实例的 ready=false；回归 `tests/test_studio_route.py`。
- **M4-F5-01**（P2，`frontend/src/lib/studio-performance.ts:296`）：execute 抢占上一段序列时不清理语义/行走状态，新走位会被旧语义层压成滑步；回归 `tests/test_studio_performance.cjs + tests/test_studio_route.py`。
- **M4-F6-01**（P2，`frontend/src/lib/studio-sky.ts:184`）：/__sky 下发的云量字段是 cloud_cover，前端按 cloudCover 读取，云量变 NaN、云层永远不渲染；回归 `tests/test_flow.py`。
- **M4-F6-02**（P2，`frontend/src/lib/voice-client.ts:387`）：并发开麦时旧 doStart 会停止并清空新采集的 stream，MediaStreamTrack 失去引用后关麦/stop 无法停止麦克风；回归 `tests/test_client.cjs`。
- **M4-F7-01**（P2，`frontend/src/composables/useVoice.ts:307`）：语音 WS 重连后 busy 过程状态不清理，丢失 busy:false 会让演播室对词屏永久锁住；回归 `tests/test_studio_route.py`。
- **M4-T2-02**（P2，`tests/test_director_client.py:21`）：只隔离 state，未隔离 sessions：DSH 调用账本会写入真实场次的 jobs.jsonl；回归 `tests/test_director_client.py`。
- **M4-T2-03**（P2，`tests/test_none_silent.py:41`）：E2E 脚本固定端口且只探测 TCP 可连，端口被占时会连到别的服务；回归 `tests/test_none_silent.py`。
- **M4-T3-02**（P2，`tests/test_conversation.py:152`）：负向断言检查源码中已不存在的日志，“续接后不再补 prompt”未被验证；回归 `tests/test_conversation.py`。
- **M4-T4-01**（P2，`tests/test_persona_apply.py:94`）：人设探针写进真实仓库 prompts/personas，测试没有隔离生产人设库；回归 `tests/test_persona_apply.py`。
- **M4-T4-02**（P2，`tests/test_holo_export.py:49`）：导出测试未隔离 holo_worlds，成功的每次导出都会把世界写进真实 .private/holo-worlds.json；回归 `tests/test_holo_export.py`。
- **M4-U1-01**（P2，`tools/rtc_probe.py:164`）：--diff 对整个 JSONL 调 json.loads，无法对比本工具写出的 golden；回归 `tools 自检（rtc_probe --diff）`。
- **M4-U1-03**（P2，`tools/rtc_cassette.py:173`）：Recorder 在每个连接收尾 close，重连/并发连接会让下次 add 以 w 重开并截断 cassette；回归 `tests/test_cassette.py`。
- **M4-U2-01**（P2，`tools/ui_longrun.py:145`）：长场次 HTML 断言使用的 .ai-body 已不存在，seen 恒为 None，页面正常也必然判失败；回归 `tools 自检（ui_longrun CDP）`。
- **M4-U2-02**（P2，`tools/rtc_clock_probe.py:191`）：读取 session.created 顶层 features，v6 契约的能力在 capabilities.clock.*，clock/hold 回显检查必然误报；回归 `tools 自检（rtc_clock_probe）`。
- **M4-U2-07**（P2，`tools/blender/export_holo.py:90`）：导出前未清空已有选择集，use_selection 会导出 .blend 里原本选中的额外对象；回归 `tools 自检（fake bpy 选择集）`。
- **M4-U2-08**（P2，`tools/rocketbox/batch.py:41`）：批量转换仍在使用已漂移的旧路径（prep.py cwd、rbwork/_work、/tmp/avatar-check/out、out/_out），按 README 必然跑不通；回归 `tools 自检（batch 路径 mock）`。
- **M4-U2-09**（P2，`tools/rocketbox/batch.py:57`）：并发端口按提交索引取模分配而非按占用的 worker，任务重叠时会共用 Chrome 调试端口；回归 `tools 自检（batch 并发端口）`。

## 逐文件覆盖记录

### B1 · root + mcp

清单 6 文件 / 2,352 行；结果发现 7 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `audit.py` | 247 | 1–246 | covered | 静态自检：语法、未定义名、死函数/未用 import、关键入口、重复分支、端点、日志。核对文件枚举范围、名字分析口径与检查项可靠性。 |
| `live.py` | 1098 | 1–1097 | covered | CLI：HTTP 控制、阶段切换与离线兜底、开播自检、记录/凭据读取。重点核对错误路径、回退语义与参数校验。 |
| `mcp/__init__.py` | 3 | 1–2 | covered | MCP 包说明，仅文档字符串。 |
| `mcp/motion_server.py` | 196 | 1–195 | covered | MCP stdio JSON-RPC：initialize/tools/list/tools/call/ping，线程化响应。核对超时、错误信封、参数校验与协议处理。 |
| `server.py` | 264 | 1–263 | covered | aiohttp 路由组装、启动自检、生命周期与带外凭据落盘。核对路由注册、启动顺序和凭据文件权限。 |
| `voice-client.js` | 544 | 1–543 | covered | 探针版语音客户端（tools/probe_mic.py 专用）：采集/播放/电平上报。核对与生产 TS 的语义一致性、生命周期与测试覆盖。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-B1-01 | P2 | `live.py:705` | 阶段命令把请求超时/任意异常当成服务未启动，离线兜底会与服务端并发跑提炼并重复写 phase | 已修（tests/test_flow.py） |
| M4-B1-02 | P3 | `live.py:689` | prep 阶段的离线兜底实际不可达：get_state 的 die() 抛出 SystemExit，不会被 except Exception 捕获 | 接受（已知限制） |
| M4-B1-03 | P3 | `audit.py:47` | 审计脚本的文件枚举漏掉 mcp/ 和 tools 子目录，CI 唯一静态检查覆盖不到 MCP 服务 | 接受（已知限制） |
| M4-B1-04 | P3 | `audit.py:65` | 名字集合不分作用域，且把 Store、属性名和字符串都当引用，未定义名与未用 import 检查会漏报 | 接受（已知限制） |
| M4-B1-05 | P3 | `mcp/motion_server.py:128` | params/arguments 非对象或处理抛异常时请求无响应，客户端会一直等到自己超时 | 接受（已知限制） |
| M4-B1-06 | P3 | `server.py:218` | 带外凭据 rtc.json 先按默认权限写入再做 chmod，且覆盖不是原子的 | 接受（已知限制） |
| M4-B1-07 | P3 | `voice-client.js:381` | 探针版关麦只清数组电平，不清标量 micRms/micPreRms，ambient/micRms 访问器保留旧值 | 接受（已知限制） |

批次备注：按当前工作树逐行读完 6 个文件（wc -l 实际合计 2346 行；B1 清单每项行数比实际多 1，疑似计数口径差异，这里按实际行数记录）。只读审查，未修改任何源码/测试/文档，未启动服务或运行测试。已按 docs/milestones.md 排除 F-001..F-040 已有项；F-019（CLI 丢失服务端 why）与 F-012（/__phase 重复 live）未重复报告，本批涉及的是超时误判回退和不影响这些修正的独立路径。

### B2 · app.turn 核心

清单 3 文件 / 2,869 行；结果发现 13 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `app/turn/core.py` | 675 | 1–350, 351–674 | covered | 共享运行时/常量/缓存、prompt 拼装、语气词与归属判定、广播、上行体检、TTS 串行锁。逐行核对了锁超时语义、跨场缓存重置、门控回退与错误路径。 |
| `app/turn/rtc.py` | 1462 | 1–500, 501–1000, 1001–1461 | covered | 常开流 rtc_loop 的回合状态机/委托/时钟/看门狗、聆听翻译 lane、阶段切换、nudge/reset_context。逐行核对了无事件路径、异常清理、turn_state 契约、终态事件与文字抢占。 |
| `app/turn/ws.py` | 732 | 1–400, 401–731 | covered | 语音 WS 接入、leader 选举与重连 supervisor、上行音频前处理/门控/缓冲、手动 TTS 与文本指令。逐行核对了多连接状态、输入校验、异常路径与缓冲区处理。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-B2-01 | P2 | `app/turn/core.py:663` | _SafeLock 超时后仍进入临界区，TTS 串行化实际失效 | 已修（tests/test_text_barge.py） |
| M4-B2-02 | P3 | `app/turn/core.py:281` | is_muted 的会话 mode 兜底在静音写盘失败时不会生效 | 接受（已知限制） |
| M4-B2-03 | P2 | `app/turn/rtc.py:938` | 回声判定在发字幕/落记录之后，AI 自己的回声仍被当成用户发言 | 已修（tests/test_flow.py） |
| M4-B2-04 | P2 | `app/turn/rtc.py:1059` | 看门狗/文字超时自行收尾后，旧轮的 response.canceled/done 会改写当前回合 | 已修（tests/test_text_barge.py） |
| M4-B2-05 | P2 | `app/turn/rtc.py:559` | finish_audio 后从不进入 waiting，_release_waiting 永不生效；turn_state 还写入协议外的 awaiting | 已修（tests/test_none_silent.py） |
| M4-B2-06 | P3 | `app/turn/rtc.py:356` | rtc_loop 初始化在 try/finally 之外，异常会遗留 rtc_q 并让 supervisor 误判就绪 | 接受（已知限制） |
| M4-B2-07 | P3 | `app/turn/rtc.py:1372` | reset_context 不清 _HOT，上一场热词缓存跨场残留最多 30 秒 | 接受（已知限制） |
| M4-B2-08 | P3 | `app/turn/rtc.py:1446` | 非直播期 nudge 绕过静音/观看门控 | 接受（已知限制） |
| M4-B2-09 | P3 | `app/turn/rtc.py:1449` | nudge 空回答时重复发送 ai_done | 接受（已知限制） |
| M4-B2-10 | P3 | `app/turn/rtc.py:298` | 引擎不支持 full 时 rtc_loop 静默返回，supervisor 无限重试并累积重连数 | 接受（已知限制） |
| M4-B2-11 | P3 | `app/turn/ws.py:462` | 关闭静音门后 last_voice 永不刷新，主动续期把有人声当安静 | 接受（已知限制） |
| M4-B2-12 | P3 | `app/turn/ws.py:515` | WS 文本帧未校验对象/字段类型，坏帧会断开整条语音连接 | 接受（已知限制） |
| M4-B2-13 | P3 | `app/turn/ws.py:668` | 任意连接上报的 player 状态覆盖全局 ACT[player]，多标签互相覆盖 | 接受（已知限制） |

批次备注：B2 覆盖 app/turn/core.py、app/turn/rtc.py、app/turn/ws.py 共 2866 行，均分段逐行 read 完毕并通过 tests/契约文档交叉核对。已先读 docs/milestones.md（F-001..F-040），未重复已有项；同时对照 docs/architecture.md、docs/rtc-protocol.md 检查状态机、错误路径、清理与多连接语义。分配清单行数 675/1462/732 与实际文件 674/1461/731 差 1 行，以实际文件为准。严格只读，未修改任何生产/测试/文档文件，未启动或停止服务，未运行测试，未访问 8765 端口，未读取 .env/.private 或真实场次数据。

### B3 · app.turn 其余

清单 12 文件 / 2,187 行；结果发现 9 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `app/turn/__init__.py` | 3 | 1–2 | covered | 轮次编排包说明，无逻辑；实际 2 行。 |
| `app/turn/assist.py` | 462 | 1–461 | covered | 委托生命周期：知识库/预研/同问缓存→导演或本地兜底；pull 落库、done/fetch/cancel/replay。检查容量槽位、异常清理、重复 id、取消与迟到的回合归属。 |
| `app/turn/capabilities.py` | 116 | 1–115 | covered | 数字人身体/场景可执行契约与几何；核对 shared/capabilities.json、前端常量、走道弧长/上限与 CAPABILITIES 字段。 |
| `app/turn/engine.py` | 84 | 1–83 | covered | 按场次常驻的 talk 引擎获取与开播预连；检查换场释放、预连失败与异常路径。 |
| `app/turn/holo_tools.py` | 177 | 1–176 | covered | holo_world MCP 工具定义与调用校验，转 POST /__holo/world；核对 schema 描述与 call_tool/server 语义。 |
| `app/turn/hub.py` | 112 | 1–111 | covered | lane 身份/登记/关闭唯一出口与 /__health 快照；检查覆盖、重复 spawn 与释放语义。 |
| `app/turn/motion.py` | 302 | 1–301 | covered | 动作导演 cue 归一化、DSH 输出解析、feedback/pending 状态、SSE 下发与防重入；检查后台调度是否真的发生、跨连接状态。 |
| `app/turn/motion_tools.py` | 373 | 1–372 | covered | avatar_cue/status/stop 的 MCP schema 与参数校验、notes/wait；核对与 normalize_cue、前端执行器、capabilities 的契约一致。 |
| `app/turn/pump.py` | 252 | 1–251 | covered | AudioPump/ListenPump：PCM→VAD 段→audio.meta/finish_audio，预卷、段号与退出清理；检查异常路径与重复 trigger 防护。 |
| `app/turn/session.py` | 213 | 1–212 | covered | 连接级回合状态、播放时钟、门控与惰性 asyncio 原语；检查状态机转换与时钟边界。 |
| `app/turn/turnstate.py` | 55 | 1–54 | covered | 回合号/时钟/awaiting 纯状态；检查 begin/reset/rearm 不变量。 |
| `app/turn/watchdog.py` | 38 | 1–37 | covered | 回合卡死判定纯函数；检查三条规则的顺序、时间来源与阈值比较。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-B3-01 | P1 | `app/turn/motion.py:299` | 动作导演的 spawn 被同名函数遮蔽，DSH 动作永远不会下发 | 已修（F-042，回归 tests/test_motion.py） |
| M4-B3-02 | P2 | `app/turn/assist.py:256` | send_done/send_assist 在 await 发送后无条件改写 turn 计时，回合归属校验仍可被跨轮竞态击穿 | 已修（tests/test_assist_pull.py） |
| M4-B3-03 | P3 | `app/turn/engine.py:61` | current_session 读取失败被当成换场次，会关掉正在直播的 talk 引擎 | 接受（已知限制） |
| M4-B3-04 | P3 | `app/turn/motion.py:70` | pending.settled 只按 turn_id 匹配，重连后回合号重置会被旧终态误判为已结算 | 接受（已知限制） |
| M4-B3-05 | P3 | `app/turn/assist.py:306` | assist.fetch 回包发送失败仍标记 fetched，导致结果不再重连补报 | 接受（已知限制） |
| M4-B3-06 | P3 | `app/turn/assist.py:285` | 早到 fetch 用 _tasks 判断 not_ready 存在注册到 run 启动之间的窗口，会误回 not_found | 接受（已知限制） |
| M4-B3-07 | P3 | `app/turn/motion_tools.py:151` | speed 描述默认 1.0，实际不传时按 1.25 m/s 执行 | 接受（已知限制） |
| M4-B3-08 | P3 | `app/turn/motion_tools.py:84` | cue 步骤 schema 不约束 go/act/wait/stop 互斥，多键步骤会被静默丢掉一部分 | 接受（已知限制） |
| M4-B3-09 | P3 | `app/turn/holo_tools.py:60` | apply 文档允许 id=null 关闭世界，但 inputSchema 的 id 只允许 string | 接受（已知限制） |

批次备注：严格只读完成：未修改任何生产/测试/文档文件，未运行测试或应用，未访问端口 8765，未读取 .env/.private 或场次数据。12 个分配文件全部用 read 逐行读完并覆盖到实际末行；实际合计 2175 行（分配单每个文件行数均比工作区当前文件多 1，疑为旧快照，本结果按实际文件行号记录）。跨文件观察（不计入本批 findings，属 B2/文档范围）：rtc_loop 会写 Session.turn_state='awaiting'，但 session.py 注释与 docs/architecture.md §5.2 又写只有 listening/waiting/responding 三态；rtc.py 中关于 begin_turn 不复位 cut 的注释也与 session.begin_turn 实际会复位 cut 不符。

### B4 · app.http

清单 10 文件 / 2,893 行；结果发现 11 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `app/http/__init__.py` | 3 | 1–3 | covered | HTTP 路由层包说明；无逻辑代码。 |
| `app/http/avatar_io.py` | 107 | 1–107 | covered | 数字人状态上报 / 动作状态查询 / 门禁拒绝与终态等待 / complete_motion；检查了替换式状态更新、轮询超时、pending 记录与 409 路径。 |
| `app/http/holo.py` | 75 | 1–75 | covered | 内层世界库与 GLB 自动导出端点；检查世界库动作异常映射、导出参数、缓存头与模型文件路径。 |
| `app/http/hotwords.py` | 52 | 1–52 | covered | 热词读取 / 刷新 / 手动增删（pack 优先级与墓碑）；检查输入与写盘路径。 |
| `app/http/rtc_config.py` | 137 | 1–137 | covered | RTC 地址/Token 校验、脱敏、写 .env 与进程重启；检查脱敏、原子写与重启环境继承。 |
| `app/http/sky.py` | 173 | 1–173 | covered | 天气抓取 + 太阳位置计算 + 缓存；检查超时、兜底、坐标钳制与缓存边界。 |
| `app/http/stage.py` | 1517 | 1–1517 | covered | 舞台状态、场次/重开/素材带、人设、上传/链接、SSE、录音事件、静态托管；逐行检查状态合并、recorder 事件、并发与失败清理。 |
| `app/http/studio.py` | 82 | 1–82 | covered | 演播室预设 CRUD / 选择与直播中限制；检查直播中更新范围、错误码与状态快照。 |
| `app/http/vision.py` | 89 | 1–89 | covered | 摄像头帧 → worker → prompt patch；检查输入/结果异常、会话注入路径与资源上限。 |
| `app/http/voice.py` | 658 | 1–658 | covered | 阶段/中断/健康/电平/麦克风/静音/字幕/导演 nudge/session 信息；检查阶段编排清理、锁、广播返回值与健康字段。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-B4-01 | P2 | `app/http/stage.py:368` | recorder 状态比较基线被原地修改，POST /__state 的状态变化不会落 stage.jsonl | 已修（tests/test_flow.py） |
| M4-B4-02 | P2 | `app/http/stage.py:147` | _watch_loop 每 50ms 全量读取并解析 prep.jsonl | 已修（tests/test_flow.py） |
| M4-B4-03 | P2 | `app/http/stage.py:1158` | 上传 xlsx 解析先把整张工作表 materialize 再取前 40 行 | 已修（tests/test_flow.py） |
| M4-B4-04 | P2 | `app/http/stage.py:707` | /__restart 失败路径不收 busy 遮罩，且失败前已切走当前场次指针 | 已修（tests/test_flow.py） |
| M4-B4-05 | P3 | `app/http/stage.py:557` | 换场不重置 recorder 的 PREV，后续场次缺 show.start | 接受（已知限制） |
| M4-B4-06 | P3 | `app/http/stage.py:726` | /__restart 直接写 live，绕过开播身份校验 | 接受（已知限制） |
| M4-B4-07 | P3 | `app/http/stage.py:1426` | /__motion 的 turn_id 用毫秒时间戳，并发调用可能撞号 | 接受（已知限制） |
| M4-B4-08 | P3 | `app/http/stage.py:351` | POST /__state 直接持久化未校验的 rundown 内容 | 接受（已知限制） |
| M4-B4-09 | P3 | `app/http/stage.py:365` | POST /__state 改 scene/media 不触发 cues.hold，手动接管会被自动翻图覆盖 | 接受（已知限制） |
| M4-B4-10 | P3 | `app/http/sky.py:169` | /__sky 缓存按请求坐标无限增长且没有淘汰 | 接受（已知限制） |
| M4-B4-11 | P3 | `app/http/rtc_config.py:112` | 写入 .env 后 os.execv 保留旧环境变量，保存的 RTC 配置可能不生效 | 接受（已知限制） |

批次备注：B4 逐行审查：10 个文件全部按 read 分段读完，stage.py 与 voice.py 均覆盖到末行。已知 F-001..F-040 未重复报告（F-011 的坏 JSON/非对象 500、F-012 的 /__phase 非单飞、F-030 的预排队音频等均按已知项跳过）。未运行任何服务、测试或访问端口；仅写入本结果文件。

### B5 · app 其余

清单 25 文件 / 4,542 行；结果发现 12 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `app/__init__.py` | 7 | 1–7 | covered | 包说明；无逻辑。 |
| `app/audio/__init__.py` | 3 | 1–3 | covered | 包说明。 |
| `app/audio/dsp.py` | 115 | 1–115 | covered | resample（目标/源采样率语义）、frame_dbfs、NoiseGate 回滞/拖尾状态机已逐行核对。 |
| `app/audio/enhance.py` | 412 | 1–412 | covered | AGC/谱减/门控/VoiceChain 帧对齐与噪声底；离线 CLI resample 参数顺序有问题。 |
| `app/audio/mic.py` | 386 | 1–386 | covered | v1/v2 帧头拆解、seq/零帧/电平体检、诊断环；核对坏帧原样透传与窗口告警。 |
| `app/audio/peaks.py` | 84 | 1–84 | covered | PeakRing 时间分桶、since 增量比较与 WaveCursor 游标复用。 |
| `app/audio/pushtap.py` | 83 | 1–83 | covered | 推送 PCM/帧元数据环与 wav/jsonl 导出。 |
| `app/audio/vad.py` | 396 | 1–396 | covered | silero/energy 帧判定、TurnDetector 状态机、模型下载与后端缓存；energy 噪声底衰减有问题。 |
| `app/brain/__init__.py` | 52 | 1–52 | covered | ask 的 DSH→PLAN 兜底链与账本入口。 |
| `app/brain/dsh.py` | 254 | 1–254 | covered | DSH headless 调用、超时/取消、JSON 解析、STATS 与事件发布；清理路径不完整。 |
| `app/brain/local.py` | 95 | 1–95 | covered | 本地兜底分支顺序与数据源匹配；材料分支过滤条件与现有写入方不一致。 |
| `app/brain/rtc_plan.py` | 78 | 1–78 | covered | PLAN lane 串行锁、常开流冲突检查、引擎装配与释放。 |
| `app/bus.py` | 39 | 1–39 | covered | SSE 发布、满队列丢最旧与死订阅清理。 |
| `app/config.py` | 411 | 1–411 | covered | env/.env 读取与引擎/凭据/行为开关派生；rtc.json scheme 往返不一致。 |
| `app/director/__init__.py` | 3 | 1–3 | covered | 包说明。 |
| `app/director/orchestrate.py` | 124 | 1–124 | covered | 准备阶段导演串行合并、并发 pending 与重启续跑；续跑判定只看末行 who。 |
| `app/holo_export.py` | 490 | 1–490 | covered | holo-src 扫描、Blender 子进程、印记/锁与自动登记；取消清理与重导字段同步有问题。 |
| `app/holo_worlds.py` | 524 | 1–524 | covered | 世界库校验/CRUD/墓碑/apply/dispatch；嵌套类型校验与增量 update 语义有问题。 |
| `app/runtime.py` | 99 | 1–99 | covered | CTX 单会话不变量、引擎关闭与后台任务强引用。 |
| `app/selfcheck.py` | 56 | 1–56 | covered | 关键入口清单与惰性 import 检查。 |
| `app/singleton.py` | 45 | 1–45 | covered | 按 state 目录 fcntl 单例锁与降级路径。 |
| `app/state.py` | 298 | 1–298 | covered | 状态落盘/跨进程锁/时间戳 rev/缓存/媒体与形象校验；浅拷贝 DEFAULT 有副作用。 |
| `app/studio_presets.py` | 363 | 1–363 | covered | 预设校验/CRUD/快照/直播限制（HTTP 强制）；快照 rev 相加会掩盖 state 更新。 |
| `app/vision/__init__.py` | 8 | 1–8 | covered | 包说明。 |
| `app/vision/client.py` | 117 | 1–117 | covered | 视觉 worker HTTP 客户端、置信度过滤与观察文本拼接。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-B5-01 | P1 | `app/studio_presets.py:301` | snapshot rev 把两个时间戳 rev 相加，导致 state SSE 变更被 max 掩盖 | 已修（F-044，回归 tests/test_flow.py） |
| M4-B5-02 | P2 | `app/audio/vad.py:134` | EnergyVad 噪声底无下限衰减：长时间数字静音后环境声被永久判为人声 | 已修（tests/test_vad.py） |
| M4-B5-03 | P3 | `app/audio/enhance.py:393` | enhance 离线 CLI 的 resample 目标/源采样率传反，非 16k 输入被上采样 | 接受（已知限制） |
| M4-B5-04 | P3 | `app/holo_worlds.py:499` | holo_worlds 对嵌套 params 非对象未校验，dispatch 抛未知异常变 HTTP 500 | 接受（已知限制） |
| M4-B5-05 | P3 | `app/holo_export.py:366` | 重导只发增量字段，sidecar 删除的 place/clips/maxHeight/edge 不会从世界记录清掉 | 接受（已知限制） |
| M4-B5-06 | P3 | `app/holo_export.py:401` | 导出任务取消时未终止 Blender 子进程与临时 GLB | 接受（已知限制） |
| M4-B5-07 | P3 | `app/config.py:89` | rtc.json 的 ws:// 引擎回读成 http://，cfg.engine 生成非法 WebSocket URL | 接受（已知限制） |
| M4-B5-08 | P3 | `app/director/orchestrate.py:69` | 重启续跑只看最后一行 who，末尾有后台进度行时漏掉未回复的王哥交办 | 接受（已知限制） |
| M4-B5-09 | P3 | `app/brain/dsh.py:222` | DSH 调用的通用异常/启动期取消路径不清理子进程和 active 计数 | 接受（已知限制） |
| M4-B5-10 | P3 | `app/brain/local.py:41` | 本地兜底的“本场材料”过滤匹配不到当前上传材料行 | 接受（已知限制） |
| M4-B5-11 | P3 | `app/state.py:177` | read() 浅拷贝 DEFAULT：无状态文件时 set_work 会改写模块级默认对象 | 接受（已知限制） |
| M4-B5-12 | P3 | `app/holo_worlds.py:131` | downtown/mesas 数组中的非对象行被静默丢弃，clips 元素被强转 | 接受（已知限制） |

批次备注：按分配清单逐行用 read 读完 25 个文件到 EOF（未运行测试/应用/服务，未访问 8765，未读 .env/.private）。分配行数比实际 wc -l 多 1/文件（末尾换行计一行的口径），covered_ranges 按分配数字区间记录，实际内容已读至 EOF。新发现 12 条（P1×1、P2×1、P3×10），未重复 F-001..F-040；其中 rev 相加问题的组合点 app/http/stage.py:143 在另一文件，但根因与修复落点在 studio_presets.py:301。

### B6 · show A

清单 17 文件 / 2,985 行；结果发现 10 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `show/attribution.py` | 102 | 1–102 | covered | 归属三态判定与 0.25s 缓存；核对 phase/studio 判定、invalidate 与无状态分支 |
| `show/brief.py` | 171 | 1–171 | covered | 开播前素材暂存、卡片生成、consume/discard 与暂存 meta；核对写入时机与丢弃逻辑 |
| `show/clock.py` | 154 | 1–154 | covered | 全场时钟锚点、t_ms/live_ms/audio_ms 偏移与格式化；核对换场同步、无场次分支 |
| `show/delegation.py` | 323 | 1–323 | covered | pull 委托正文库、索引、切片、TTL、取消与重连补报；核对 revision、文件名编码、切片边界 |
| `show/doctor.py` | 160 | 1–160 | covered | Python/依赖/端口/引擎/场次/磁盘自检；核对只读约束、失败分支与错误文案 |
| `show/hotwords.py` | 34 | 1–34 | covered | 热词兼容门面，转调 pack 并替换 SESSIONS；核对签名透传 |
| `show/jobs.py` | 93 | 1–93 | covered | DSH 任务账本落行、坏行跳过、p50/p95；核对读取上限与统计口径 |
| `show/knowledge.py` | 356 | 1–356 | covered | 知识库收料、词法打分、block/best/recent、remember 去重写回；核对 sid 语义与排序截断 |
| `show/logging_setup.py` | 101 | 1–101 | covered | 统一日志格式、轮转文件分配、clear 截断；核对句柄与锁 |
| `show/logtext.py` | 18 | 1–18 | covered | 日志正文压空白与截断 |
| `show/notes.py` | 58 | 1–58 | covered | 聆听笔记追加、尾部读取与旧记录归属兼容 |
| `show/pack.py` | 637 | 1–637 | covered | 热词抽取/编辑/归一、brief/claims/prepared/cards 编译与 pack 清单；核对写入错误路径、词边界与过滤 |
| `show/prepared.py` | 157 | 1–157 | covered | 预研条目解析、TTL、find/block；核对保存失败返回值与过期判断 |
| `show/recorder.py` | 479 | 1–479 | covered | 场次指针/meta、列表与删除、编号分配、JSONL Recorder 与尾部读；核对原子性、换场与锁 |
| `show/research.py` | 94 | 1–94 | covered | 研究结果追加、按 sid 读取与提示块；核对跨场次读写目的不一致 |
| `show/schema.py` | 43 | 1–43 | covered | 开播身份校验（标题/副标题/话题/开始时间） |
| `show/version.py` | 5 | 1–5 | covered | 版本常量 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-B6-01 | P2 | `show/research.py:38` | 跨场次委托结果只把旧场次写成 sid 字段，却仍写进当前场次目录，结果在两场都查不到 | 已修（tests/test_research.py） |
| M4-B6-02 | P2 | `show/recorder.py:258` | current_session 遇 side meta 解析失败即整场判空，且 pointer/meta 非原子写；删场保护会被绕过 | 已修（tests/test_recorder.py） |
| M4-B6-03 | P2 | `show/knowledge.py:273` | 知识库兜底先按全类型截前 3 再筛类型，准备/笔记条目可挤掉库里的答案 | 已修（tests/test_knowledge.py） |
| M4-B6-04 | P3 | `show/recorder.py:281` | 写入型 meta 读取只看 pointer，会覆盖只存在于 meta.json 的字段；读改写也无锁 | 接受（已知限制） |
| M4-B6-05 | P3 | `show/delegation.py:141` | 委托 revision 默认恒为 1；取消后同 id 重试的新结果会被旧 revision 2 压住，sweep 还会按旧行删共享正文 | 接受（已知限制） |
| M4-B6-06 | P3 | `show/jobs.py:80` | jobs.stats 只统计末尾 500 条，total 与 p50/p95 静默截断 | 接受（已知限制） |
| M4-B6-07 | P3 | `show/pack.py:344` | ASCII 专名归一的词边界断言对 C++ 等以非单词字符结尾的词完全不生效 | 接受（已知限制） |
| M4-B6-08 | P3 | `show/delegation.py:57` | 委托 id 落盘名把冒号等映射为下划线，不同 id 会共用同一正文文件 | 接受（已知限制） |
| M4-B6-09 | P3 | `show/delegation.py:235` | fetch 的 offset 落在多字节字符中间时不前进，next_offset 可等于 offset 形成取数死循环 | 接受（已知限制） |
| M4-B6-10 | P3 | `show/prepared.py:70` | prepared.save 写失败仍返回成功条目，compile_brief 的校验会被旧 prepared.jsonl 骗过 | 接受（已知限制） |

批次备注：按 B6.json 分配的 17 个文件逐一从头读到尾，全部 covered；行数/覆盖范围沿用分配清单行数口径（含文件末尾换行计数，清单总行 2985，文件实际行 2968）。只读审查，未修改代码、未运行测试/服务、未访问 8765 或 .env/.private。对照了 docs/milestones.md（F-001..F-040）、docs/architecture.md（§1.2/§1.4/§5）、docs/rtc-protocol.md（§5/§5.1/§9）与 docs/prep-pack.md。

### B7 · show B

清单 14 文件 / 2,023 行；结果发现 11 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `show/__init__.py` | 1 | — | covered | 空包初始化文件（0 行），无逻辑。 |
| `show/compose.py` | 316 | 1–315 | covered | 提示词拼装与人设绑定：角色/任务模板替换、状态 skill、人设卡绑定读写；核对了占位符顺序与绑定落盘失败路径。 |
| `show/cues.py` | 259 | 1–258 | covered | 自动翻图状态机：slides.json mtime 缓存、cue 强/弱匹配、hold/dwell、手动上屏状态同步；检查了锁与换场缓存。 |
| `show/director.py` | 100 | 1–99 | covered | 准备/图片/暗线/动作导演 prompt 拼装并调用 app.brain.ask；检查了空内容与占位符替换。 |
| `show/distill.py` | 194 | 1–193 | covered | 开播前提炼 brief/cards/slides、发布快照回退、下播总结；检查了截断、失败回退与模板替换顺序。 |
| `show/memory.py` | 147 | 1–146 | covered | 上一场记忆规则提炼与 memory.md 落盘；检查了候选场次顺序、空内容不覆盖、写失败路径。 |
| `show/prep.py` | 64 | 1–63 | covered | 准备记录 prep.jsonl 追加/读取；检查了无场次处理、字段截断与读路径的目录副作用。 |
| `show/publish.py` | 57 | 1–56 | covered | 发布包 9 个文件的快照/回退；检查了回退完整性与失败语义（渲染 PNG 不在快照范围）。 |
| `show/render_slides.py` | 280 | 1–279 | covered | spec→HTML→PNG 渲染；检查了错误类型、旧 PNG、HTML 转义与固定路径配置。 |
| `show/slides.py` | 123 | 1–122 | covered | outline/cards/热词→slides.json 编译、渲染校验、素材带注册；检查了损坏 spec、回退与自动标记。 |
| `show/speech.py` | 68 | 1–67 | covered | 语音段 JSONL 写入与尾部读回；检查了 sid 参数、写入目标与脏数据拒绝。 |
| `show/topics.py` | 77 | 1–76 | covered | 话题/分类建议（热词优先、记忆摘要兜底）；检查了兜底文本来源与过滤规则。 |
| `show/transcript.py` | 167 | 1–166 | covered | stage/audio 记录合成 transcript.md 与 CLI（含 --new）；检查了新场入口与 show.state 同步。 |
| `show/view.py` | 170 | 1–169 | covered | SessionView 最近对白/当前图/悬空问题摘要与节流落盘；检查了换场清空、长度上限与落盘锁。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-B7-01 | P0 | `show/render_slides.py:266` | 截图失败抛 SystemExit，绕过所有 except Exception 并可终止服务进程 | 已修（F-041，回归 tests/test_cues.py） |
| M4-B7-02 | P2 | `show/distill.py:138` | 下播总结只取对白开头 6000 字，长场次后半段被静默丢弃 | 已修（tests/test_flow.py） |
| M4-B7-03 | P3 | `show/render_slides.py:276` | 重渲染失败时旧 PNG 被当作新图成功，部分覆盖无法回滚 | 接受（已知限制） |
| M4-B7-04 | P3 | `show/topics.py:53` | 准备记录为空时用 memory.digest 的模板句抽话题，产出模板词话题 | 接受（已知限制） |
| M4-B7-05 | P3 | `show/speech.py:43` | append 的 sid 参数被忽略，始终写入当前场次且可能假装成功 | 接受（已知限制） |
| M4-B7-06 | P2 | `show/transcript.py:148` | show.transcript --new 只建场不重置 show.state/记忆/视图，和开新场主流程不一致 | 已修（tests/test_flow.py） |
| M4-B7-07 | P3 | `show/render_slides.py:118` | 幻灯片模板把 spec 文本直接拼入 HTML，未做转义 | 接受（已知限制） |
| M4-B7-08 | P3 | `show/slides.py:75` | slides.json 解析失败会被当成手工 spec 并永久停止自动生成 | 接受（已知限制） |
| M4-B7-09 | P3 | `show/distill.py:165` | 模板先替换 {content} 再替换身份占位符，准备材料里的占位符会被二次替换 | 接受（已知限制） |
| M4-B7-10 | P3 | `show/render_slides.py:15` | render_slides 固定仓库路径，忽略 cfg 的 sessions/state 隔离配置 | 接受（已知限制） |
| M4-B7-11 | P3 | `show/compose.py:201` | 正文与绑定分两步落盘，绑定写失败会留下半张人设卡 | 接受（已知限制） |

批次备注：按 read 工具逐行读完 B7 全部 14 个文件，实际合计 2009 行（分配表 2023 行是每文件多计一个末尾空行的口径；show/__init__.py 为 0 行空文件）；无 partial、无未覆盖文件。检查为严格只读，未修改生产/测试/文档文件、未启动服务、未运行测试或应用、未访问 8765、未读取 .env/.private/真实场次数据。

### B8 · agentic_rtc

清单 12 文件 / 3,075 行；结果发现 11 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `agentic_rtc/__init__.py` | 15 | 1–15 | covered | 包说明：ports/protocol 为纯接口，registry 为装配点；无运行逻辑。 |
| `agentic_rtc/adapters/__init__.py` | 1 | 1 | covered | 空包初始化文件（0 行文本）。 |
| `agentic_rtc/adapters/local_say.py` | 73 | 1–73 | covered | 本地 say/ffmpeg TTS 兜底：能力声明、turn 事件流转、_render 子进程；未发现独立新缺陷。 |
| `agentic_rtc/adapters/xknot_rtc.py` | 1134 | 1–1134 | covered | 协议适配器主实现：连接/握手/编解码协商/配置/常开流/一次性回合/时钟/pull 委托；重点核对错误路径与重连状态，发现见 B8-1/2/3/11。 |
| `agentic_rtc/downlink.py` | 143 | 1–143 | covered | 下行 Opus/PCM 协商与逐帧解码、单包容错计数；未发现新缺陷。 |
| `agentic_rtc/mock_server.py` | 755 | 1–755 | covered | 协议替身网关（测试/联调）：握手、模式、时钟、assist pull、取消与场景开关；测试保真问题见 B8-6/7/8。 |
| `agentic_rtc/opus.py` | 227 | 1–227 | covered | ctypes libopus 懒加载与编解码：帧长校验、缓冲、资源销毁；未发现新缺陷。 |
| `agentic_rtc/ports.py` | 205 | 1–205 | covered | VoiceEngine 端口、Capabilities、TurnRequest 与事件 dataclass；未发现新缺陷。 |
| `agentic_rtc/protocol.py` | 138 | 1–138 | covered | wire 事件/finish/features/mode/phase 常量与 KNOWN_EVENTS；pull 上行事件不在 KNOWN_EVENTS（仅下行，符合用途）。 |
| `agentic_rtc/registry.py` | 83 | 1–83 | covered | 引擎装配：环境变量与 xknot:// URL spec 解析；发现 query 丢失与畸形 spec 崩溃，见 B8-9/10。 |
| `agentic_rtc/uplink.py` | 129 | 1–129 | covered | 上行 PCM/Opus 协商、编码器生命周期、一次性 PCM 重连；未发现新缺陷。 |
| `agentic_rtc/v6.py` | 172 | 1–172 | covered | v6 握手解析、连接状态、能力构造、命令 ID 关联/卡带回放重绑；发现见 B8-4/5。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-B8-01 | P1 | `agentic_rtc/adapters/xknot_rtc.py:303` | 握手前 finish 被当成普通首帧，丢失 busy/rate_limited 等终止语义 | 已修（F-043，回归 tests/test_engine.py） |
| M4-B8-02 | P2 | `agentic_rtc/adapters/xknot_rtc.py:769` | open_stream 配置阶段被取消或失败后不关闭半握手连接，重试复用会重复 configure 卡死 | 已修（tests/test_rtc_api_v6.py） |
| M4-B8-03 | P3 | `agentic_rtc/adapters/xknot_rtc.py:903` | recv_event 遇到兼容收尾 done 不清 audio_active，迟到音频仍会被投递 | 接受（已知限制） |
| M4-B8-04 | P3 | `agentic_rtc/v6.py:147` | 命令 ID 映射按事件名覆盖，且把所有 response.canceled 都回填成 cancel 回执 | 接受（已知限制） |
| M4-B8-05 | P3 | `agentic_rtc/v6.py:38` | v6 解析/重绑硬编码 event 与 feature 名称，违背 protocol.py 单一真源约束 | 接受（已知限制） |
| M4-B8-06 | P3 | `agentic_rtc/mock_server.py:312` | 替身网关无视 ?features= 协商，capabilities/rejected_features 永远是固定值 | 接受（已知限制） |
| M4-B8-07 | P3 | `agentic_rtc/mock_server.py:636` | 替身网关在 input=audio 时静默丢弃 text/finish_text，而不是回 input.rejected | 接受（已知限制） |
| M4-B8-08 | P3 | `agentic_rtc/mock_server.py:638` | 替身网关的键盘提交缓冲 text_in 从不按轮清空，repeat/translate 会带入上一轮文本 | 接受（已知限制） |
| M4-B8-09 | P3 | `agentic_rtc/registry.py:51` | _from_url 丢弃 URL spec 中除 token 外的全部 query，features/codec/output_codec 被静默忽略 | 接受（已知限制） |
| M4-B8-10 | P3 | `agentic_rtc/registry.py:49` | 畸形 xknot:// spec 触发 IndexError 而非 EngineError，可在 import 期崩服务 | 接受（已知限制） |
| M4-B8-11 | P3 | `agentic_rtc/adapters/xknot_rtc.py:1071` | 一次性 ASR 模式扫尾吞掉 finish 异常，replaced/service_error 被当成正常结束 | 接受（已知限制） |

批次备注：只读审查完成，未修改任何源码/测试/文档，未运行测试或服务，未访问真实端口/场次数据。按 B8.json 口径覆盖 12 个文件、3075 行（文件实际 splitlines 合计 3063 行，差异为末尾空行计数）。另观察到不在本批文件内的契约不一致：docs/rtc-protocol.md §9.2/architecture.md §1.7 仍写 Live 默认请求 features=clock,hold，而 app/config.py 默认 VOICE_FEATURES=assist,assist.pull,clock 且 VOICE_FEATURES_REMOVE=hold，建议文档批次核对。

### F1 · 控制台

清单 1 文件 / 3,755 行；结果发现 12 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `frontend/src/views/console/ConsoleApp.vue` | 3755 | 1–3754 | covered | 导演台（/console MPA 页面）：阶段/工作/音频采集与识别/演播室预设与素材/准备/场次历史/人设/RTC 设置。逐行读完 1–3754 行；清单记 3755 行，实际 wc/EOF 为 3754（多 1 行口径差异）。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-F1-01 | P2 | `frontend/src/views/console/ConsoleApp.vue:519` | 新开一场成功后不重置场次级界面态，旧场的准备记录与识别结果会留在新场 | 已修（tests/test_console.py） |
| M4-F1-02 | P2 | `frontend/src/views/console/ConsoleApp.vue:638` | 保存人设期间继续编辑，保存返回后会被无条件回灌的已落盘版本覆盖 | 已修（tests/test_console.py） |
| M4-F1-03 | P2 | `frontend/src/views/console/ConsoleApp.vue:585` | 新建人设不校验 id 重复，保存会静默覆盖已有卡（含默认 banpai） | 已修（tests/test_console.py） |
| M4-F1-04 | P2 | `frontend/src/views/console/ConsoleApp.vue:676` | 删除人设既不二次确认也不阻止删除当前场正在用的卡，场次元数据会指向已不存在的人设 | 已修（tests/test_console.py） |
| M4-F1-05 | P3 | `frontend/src/views/console/ConsoleApp.vue:1198` | 时钟只在 SSE/健康响应到达时推进；两路都断开后过期电平不会失效、采样态和识别龄永久冻结 | 接受（已知限制） |
| M4-F1-06 | P3 | `frontend/src/views/console/ConsoleApp.vue:1160` | 直播已播时长不会随时间自增：nowStrip 读取 Date.now 但不是响应式依赖 | 接受（已知限制） |
| M4-F1-07 | P3 | `frontend/src/views/console/ConsoleApp.vue:1466` | 演播室元素里的内层世界按 GLB 导出任务 id 取名，永远匹配不到 world:* 预设，只显示原始 id | 接受（已知限制） |
| M4-F1-08 | P3 | `frontend/src/views/console/ConsoleApp.vue:1571` | 素材上传前端硬限 60MB 但提示与后端上限都是 80MB，60–80MB 文件被误拒 | 接受（已知限制） |
| M4-F1-09 | P3 | `frontend/src/views/console/ConsoleApp.vue:1784` | 新开一场请求进行中仍可关闭弹层，失败错误只写入已关闭的弹层，用户看不到建场失败 | 接受（已知限制） |
| M4-F1-10 | P3 | `frontend/src/views/console/ConsoleApp.vue:1522` | 演播室预设新建/改名在请求前清空输入，失败即丢名字；改名确认还会在 studioBusy 时被静默丢弃 | 接受（已知限制） |
| M4-F1-11 | P3 | `frontend/src/views/console/ConsoleApp.vue:1616` | 内层世界导出状态轮询遇到一次失败就永久停止，新出现的工程也永远不会被发现 | 接受（已知限制） |
| M4-F1-12 | P3 | `frontend/src/views/console/ConsoleApp.vue:1135` | 刷新输入设备忽略服务端 heard:false，没有舞台页接收时仍提示「设备列表已刷新」 | 接受（已知限制） |

批次备注：按当前工作树逐行分段读完 ConsoleApp.vue 1–3754 行（分配清单记 3755 行，实际 wc/read 为 3754，差 1 行为清单口径差异）。已对照 docs/architecture.md、docs/rtc-protocol.md、docs/milestones.md 及 server.py/app/http 路由、show.compose/prep 等后端实现核对 /__* 响应与字段；已避开 F-001..F-040 重复项。严格只读：未修改生产/测试/文档，未启动或停止服务，未运行测试/应用，未访问 8765，未读取 .env/.private；仅写本结果文件。

### F2 · 演播室

清单 2 文件 / 3,068 行；结果发现 9 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `frontend/src/views/studio/StudioApp.vue` | 2927 | 1–2926 | covered | 演播室主页面：预设/内层世界、自定义机位、排练与舞蹈、焦点走位、准备对词屏、直播对话屏、语音/摄像头/窗口接入、SSE 动作与生命周期；发现见下。清单记 2927 行、文件实际 2926 行。 |
| `frontend/src/views/studio/AvatarDemoPanel.vue` | 141 | 1–140 | covered | 全动作演练面板：分组切换、参数展示、自动计时/逐项应用；唯一调用方传常量 DRILLS，未发现可触达的新缺陷（空列表会除零/渲染异常，但当前不可达）。清单记 141 行、文件实际 140 行。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-F2-01 | P1 | `frontend/src/views/studio/StudioApp.vue:1354` | 进入准备阶段时 closeLiveScreen 无条件关闭共享玻璃屏，刚打开的对词屏被收起 | 已修（F-045，回归 tests/test_studio_route.py） |
| M4-F2-02 | P2 | `frontend/src/views/studio/StudioApp.vue:2924` | 形象加载失败的全屏错误遮罩挡住设置/重试入口，页面内无法热换模型恢复 | 已修（tests/test_studio_route.py） |
| M4-F2-03 | P2 | `frontend/src/views/studio/StudioApp.vue:521` | 预设保存失败后页面保留乐观修改，刷新回来的服务端快照又被 appliedPresetKey 判为未变化而不回滚 | 已修（tests/test_studio_route.py） |
| M4-F2-04 | P2 | `frontend/src/views/studio/StudioApp.vue:2404` | motion 的 stop 分支丢弃同一 cue 中 stop 之前的 sequence，且 DSH 路径的 stop 绕过回合闸门 | 已修（tests/test_studio_route.py） |
| M4-F2-05 | P3 | `frontend/src/views/studio/StudioApp.vue:1221` | reopenPrepScreen 未清理 prepCloseTimer，对词屏收起后 900ms 内点「对词」会被挂起的定时器再次关掉 | 接受（已知限制） |
| M4-F2-06 | P3 | `frontend/src/views/studio/StudioApp.vue:2042` | 新场次重置 prepDismissed 后不重新同步预备屏，手动收起过一次后新场次对词屏不再出现 | 接受（已知限制） |
| M4-F2-07 | P3 | `frontend/src/views/studio/StudioApp.vue:626` | 旧 localStorage 迁移在保存失败时仍清除旧键并标记完成，用户旧设置永久丢失 | 接受（已知限制） |
| M4-F2-08 | P3 | `frontend/src/views/studio/StudioApp.vue:1328` | 重拉 /__transcript 时按 speaker+text 的 Set 去重会把尚未落盘的重复发言一并过滤掉 | 接受（已知限制） |
| M4-F2-09 | P3 | `frontend/src/views/studio/StudioApp.vue:1806` | 拖放画框换图在图片解码/压缩抛错时静默吞掉，用户没有任何失败提示 | 接受（已知限制） |

批次备注：只读逐行审查，未修改生产/测试/文档，未运行测试或应用，未访问 8765，未读 .env/.private。覆盖清单 2 个文件全部行（实际 3066 行，清单 3068 行为每文件多算 1 行）。已知 F-001..F-040 不重复登记；其中 F-025（onMounted 在 2267-2269 加的 dragover/dragleave/drop 监听未在 onUnmounted 移除）在本文件仍存在，按要求未列为新发现。本批文件没有前端行为级自动化测试，现有 test_console.py 只做源码字符串断言，以上准备屏/错误恢复类问题现无回归覆盖。

### F3 · 观测台 + 样式

清单 3 文件 / 4,454 行；结果发现 7 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `frontend/src/views/observe/ObserveApp.vue` | 1471 | 1–1470 | covered | 观测台：自绘折线/波形图、SSE 事件流、健康与日志轮询、徽章/指标、响应式布局。 |
| `frontend/src/styles/studio.css` | 2957 | 1–2956 | covered | 演播室全局样式：顶栏、机位栏、设置面板、玻璃对词/对话屏、动作演练与纯净画面、响应式。 |
| `frontend/src/style.css` | 26 | 1–25 | covered | console/observe 入口共用的重置与暗色基础样式。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-F3-01 | P2 | `frontend/src/views/observe/ObserveApp.vue:1158` | DSH 导演卡片出现后网格变成 5 张卡，日志卡片被挤进隐式行只剩标题条 | 已修（tests/test_studio_route.py） |
| M4-F3-02 | P3 | `frontend/src/views/observe/ObserveApp.vue:823` | 观测台不处理 ai_cut：被打断后把未播出的生成文本当作回答展示 | 接受（已知限制） |
| M4-F3-03 | P3 | `frontend/src/views/observe/ObserveApp.vue:905` | 健康/日志轮询无在途保护，重叠请求会按旧尾部锚点重复追加日志并算错帧率 | 接受（已知限制） |
| M4-F3-04 | P3 | `frontend/src/views/observe/ObserveApp.vue:516` | 导演卡片只有单槽状态/计时器，并发 DSH 调用时先结束的一单会清掉仍在跑那单的计时 | 接受（已知限制） |
| M4-F3-05 | P3 | `frontend/src/views/observe/ObserveApp.vue:1167` | 观测台引用了未定义的 CSS 变量 --line-hi，DSH 状态徽章的边框声明整条失效 | 接受（已知限制） |
| M4-F3-06 | P3 | `frontend/src/styles/studio.css:792` | 纯净画面（H）只隐藏 .interface-layer，对词屏/对话屏仍显示并可交互 | 接受（已知限制） |
| M4-F3-07 | P3 | `frontend/src/styles/studio.css:647` | 直播锁定的机位编辑按钮没有 disabled 视觉态，悬停仍高亮、光标仍为 pointer | 接受（已知限制） |

批次备注：按当前工作树逐行读完 3 个文件（wc -l 实际 1470/2956/25 行；F3 清单每项比实际多 1，疑似计数口径差异，这里按实际行数记录）。已对照 docs/architecture.md、docs/rtc-protocol.md、docs/milestones.md 以及 app/turn/rtc.py、app/brain/dsh.py、app/turn/ws.py、app/http/voice.py、frontend/src/api/sse.ts、StudioApp.vue 等前后端契约；已排除 F-001..F-040 既有项。style.css 25 行未发现新缺陷。严格只读：未修改生产/测试/文档，未启动/停止服务，未运行测试或应用，未访问 8765/.env/.private。

### F4 · 演员 + 场景

清单 2 文件 / 4,940 行；结果发现 12 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `frontend/src/lib/studio-avatar.ts` | 2694 | 1–2693 | covered | 3D 数字人挂载：GLB/契约校验、身高归一、idle/walk/UAL 片段、姿态层栈、表情、口型、手势、语义动作、舞蹈、足锁/IK、身体状态机、事件与释放。 |
| `frontend/src/lib/studio-scene.ts` | 2246 | 1–2245 | covered | 演播室场景装配：房间/大屏/挂画/灯光、相机机位与拖拽、焦点拾取、墙面/媒体/窗口画布、玻璃屏/全息世界转发、形象热换、销毁。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-F4-01 | P2 | `frontend/src/lib/studio-avatar.ts:1215` | GLB 加载失败时 loadError 不广播，宿主错误界面不会出现 | 已修（tests/test_studio_route.py） |
| M4-F4-02 | P2 | `frontend/src/lib/studio-avatar.ts:1257` | setSemantic(null) 不打断正在播的一次性动作，stop 后仍继续鞠躬/行礼 | 已修（tests/test_studio_semantics.cjs） |
| M4-F4-03 | P2 | `frontend/src/lib/studio-scene.ts:2180` | 热换形象丢弃当前体态/语义/表情状态，且不广播新实例的 ready=false | 已修（tests/test_studio_route.py） |
| M4-F4-04 | P3 | `frontend/src/lib/studio-avatar.ts:2655` | dispose 不取消在途 GLB/UAL 加载，加载完成后仍挂回已释放的 root | 接受（已知限制） |
| M4-F4-05 | P3 | `frontend/src/lib/studio-avatar.ts:446` | 体态 pose 变化不触发 Avatar 事件，后端 avatar_status 的 pose 长期停在旧值 | 接受（已知限制） |
| M4-F4-06 | P3 | `frontend/src/lib/studio-scene.ts:1559` | setLight 未校验 mode，未知灯光名会让预设应用抛 TypeError | 接受（已知限制） |
| M4-F4-07 | P3 | `frontend/src/lib/studio-scene.ts:1102` | 画框换图没有请求序号，慢返回的旧图/预设重置会被更晚的回调覆盖 | 接受（已知限制） |
| M4-F4-08 | P3 | `frontend/src/lib/studio-scene.ts:2202` | destroy 漏掉 cancelAiDrag，AI 机位拖拽的 window 指针监听残留 | 接受（已知限制） |
| M4-F4-09 | P3 | `frontend/src/lib/studio-scene.ts:1695` | setHostVideo 只移除 loadedmetadata，resize 监听在重复接入/销毁后累积 | 接受（已知限制） |
| M4-F4-10 | P3 | `frontend/src/lib/studio-scene.ts:2090` | onAvatarEvent 的订阅表不记录退订，热换形象后已退订回调会被重新挂上 | 接受（已知限制） |
| M4-F4-11 | P3 | `frontend/src/lib/studio-scene.ts:2108` | 横竖屏切换会丢弃自定义机位，但宿主 UI 仍显示自定义机位 | 接受（已知限制） |
| M4-F4-12 | P3 | `frontend/src/lib/studio-scene.ts:985` | 画框图片加载未设 crossOrigin，外部 http(s) 画框会污染 WebGL 纹理 | 接受（已知限制） |

批次备注：按 read 工具逐行读完 F4 分配的两个文件（studio-avatar.ts 1-2693、studio-scene.ts 1-2245），实际合计 4938 行；分配表写的 4940 行是每文件多计一个末尾空行的口径。无 partial、无未覆盖文件。审查为严格只读：未修改生产/测试/文档文件，未启动或停止服务，未运行测试或应用，未访问 8765，未读取 .env/.private。已对照 docs/architecture.md、docs/milestones.md（F-001..F-040 已知项未重复）及前后端契约（studio-presets 的 light 只校验 token、studio-avatar 的 loadError/ready 契约、MCP avatar_stop 走 performance.stop→setAvatarSemantic(null)）。

### F5 · 3D/动画库

清单 16 文件 / 3,787 行；结果发现 6 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `frontend/src/lib/studio-holo-world.ts` | 1011 | 1–1010 | covered | 内层全息世界：城市/沙漠/GLB 材质与着色器、清空区、世界切换淡入淡出、缓存与资源释放。 |
| `frontend/src/lib/studio-performance.ts` | 382 | 1–381 | covered | 动作序列校验与执行器：走位/弧线/焦点步、语义/手势/表情/机位/等待的时长与场景状态写入。 |
| `frontend/src/lib/studio-dance.ts` | 375 | 1–374 | covered | 暖场舞蹈：节拍姿态计算、编排步骤查找、播放器事件。 |
| `frontend/src/lib/studio-rig.ts` | 238 | 1–237 | covered | 骨骼契约：四元数工具、bind×delta 合成、站姿偏移、轴向实测校验。 |
| `frontend/src/lib/studio-holo-glb.ts` | 223 | 1–222 | covered | GLB 世界放置/贴合/缩放、取色与动画片段选择。 |
| `frontend/src/lib/studio-holo-desert.ts` | 119 | 1–118 | covered | 沙漠高度场：沙丘/平顶山/大屏限高/压平区采样。 |
| `frontend/src/lib/studio-holo-city.ts` | 103 | 1–102 | covered | 城市布局：街区随机切分、禁建区、限高扇形、确定性随机。 |
| `frontend/src/lib/studio-holo-layout.ts` | 69 | 1–68 | covered | 共用几何工具：胶囊距离、平滑阶跃、mulberry32、值噪声。 |
| `frontend/src/lib/studio-glass-screen.ts` | 251 | 1–250 | covered | 悬浮玻璃屏：玻璃/扫描线/地光/灯光资源、跟随数字人、四角投影、显隐动画与释放。 |
| `frontend/src/lib/studio-focus.ts` | 173 | 1–172 | covered | 焦点朝向分摊与点击保持/淡出状态机（纯逻辑，无 three）。 |
| `frontend/src/lib/studio-turn.ts` | 305 | 1–304 | covered | 转身曲线控制器：预备/主转/收势/重定向/回正与速率输出。 |
| `frontend/src/lib/studio-rehearsal.ts` | 150 | 1–149 | covered | 排练目录与互斥规则：节目、步态、全动作 drill 清单与停留时长。 |
| `frontend/src/lib/studio-ik.ts` | 103 | 1–102 | covered | 腿部两骨 IK：可达范围、余弦定理解角度、向量旋转。 |
| `frontend/src/lib/studio-ual.ts` | 144 | 1–143 | covered | UAL 片段二进制解析、时间轴、骨骼轨道提取。 |
| `frontend/src/lib/studio-command.ts` | 92 | 1–91 | covered | 动作命令门禁策略与拒绝原因文案。 |
| `frontend/src/lib/studio-motion.ts` | 49 | 1–48 | covered | 动作回执闸门：场次/回合/时间戳校验与外部 MCP 通道。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-F5-01 | P2 | `frontend/src/lib/studio-performance.ts:296` | execute 抢占上一段序列时不清理语义/行走状态，新走位会被旧语义层压成滑步 | 已修（tests/test_studio_performance.cjs + tests/test_studio_route.py） |
| M4-F5-02 | P3 | `frontend/src/lib/studio-performance.ts:289` | gesture 步骤的 duration 到期后不归位，后续步骤全程保留该手势 | 接受（已知限制） |
| M4-F5-03 | P3 | `frontend/src/lib/studio-holo-world.ts:924` | invalidate 无 id 时只重建当前 desired 世界，缓存中的其它世界与在途加载不会失效 | 接受（已知限制） |
| M4-F5-04 | P3 | `frontend/src/lib/studio-holo-world.ts:828` | GLB 的 yaw 绕 holder 原点旋转，偏心模型的 bbox 中心会偏离 fitGlb 算好的目标位置 | 接受（已知限制） |
| M4-F5-05 | P3 | `frontend/src/lib/studio-glass-screen.ts:155` | 玻璃屏用默认 XYZ 欧拉序设置 (pitch, yaw, 0)，pitch 实际绕世界 X 轴而非本地 X，转身后变成屏内滚转 | 接受（已知限制） |
| M4-F5-06 | P3 | `frontend/src/lib/studio-rehearsal.ts:141` | 全动作演练的 seconds 短于 cue 实际执行时长，自动切换会在走位中截断（walk.arc.right / walk.show） | 接受（已知限制） |

批次备注：按当前工作树用 read 逐行读完 16 个文件到 EOF（wc -l 实际合计 3771 行；F5 清单每项行数比实际多 1，疑为计数口径差异，这里按实际行数记录）。只读审查，未修改源码/测试/文档，未启动服务/应用、未运行测试、未访问 8765、未读 .env/.private。已对照 docs/milestones.md 避免重复 F-001..F-040。studio-dance / studio-rig / studio-holo-glb / studio-holo-desert / studio-holo-city / studio-holo-layout / studio-focus / studio-turn / studio-ik / studio-ual / studio-command / studio-motion 逐行核对后未发现达到报告门槛的新缺陷。观察（非正式发现，供 M4 口径判断）：studio-focus.ts 的 createStudioFocus/focusPoseFor 状态机在 StudioApp 中从未被 focus() 驱动（真实点击走 startFocusWalk + focusWalkTarget 的另一套计时），StudioApp:1562 的 focus.update 永不进入 active/releasing，?debug 的 __focus 会恒报 idle；若该状态机测试被视为生产行为的回归保护，需要另立条目（与 F-020 的“已漂移接口面”相关）。跨文件候选（应转 StudioApp 批次）：StudioApp.vue:2404/2416 遇到 event.stop 直接 performance.stop() 并 return，丢弃 normalize_cue 返回的 stop 之前步骤，和 docs/architecture.md:183 “stop（前面的步骤照跑，之后的丢弃）”的 cue 语义不一致（后端 app/turn/motion.py:141-142 会保留前面的 sequence 并置 stop）。

### F6 · 动画 + 其余库

清单 29 文件 / 4,415 行；结果发现 3 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `frontend/src/lib/anim/bridge.ts` | 100 | 1–99 | covered | three 骨骼与 PoseBuffer 适配：四元数读写、缺骨报告、骨骼下标。 |
| `frontend/src/lib/anim/clipcal.ts` | 114 | 1–113 | covered | 片段→站姿标定：平均四元数、右乘修正、批量标定。 |
| `frontend/src/lib/anim/footlock.ts` | 180 | 1–179 | covered | 逐脚接触/锁定状态机、趾目标、惯性化释放与作者声明接触。 |
| `frontend/src/lib/anim/inertialize.ts` | 124 | 1–123 | covered | 三次惯性化偏移与阻尼，足锁过渡用。 |
| `frontend/src/lib/anim/layers.ts` | 233 | 1–232 | covered | override/offset/additive 层求值、遮罩权重、写入者冲突与权重预算审计。 |
| `frontend/src/lib/anim/locomotion.ts` | 55 | 1–54 | covered | 里程驱动步态相位与转身垫步纯计算。 |
| `frontend/src/lib/anim/mask.ts` | 68 | 1–67 | covered | 骨骼遮罩构造、分支衰减、合并与查询。 |
| `frontend/src/lib/anim/pose.ts` | 288 | 1–287 | covered | 姿态缓冲与四元数代数（slerp/exp/log/乘/夹角）。 |
| `frontend/src/lib/anim/state.ts` | 152 | 1–151 | covered | 身体模式状态机（stand/walk/act/dance）与基础片段选择。 |
| `frontend/src/lib/anim/tuning.ts` | 142 | 1–141 | covered | 动画常数表（值/单位/来源/标定）与取值工具。 |
| `frontend/src/lib/anim/vec.ts` | 18 | 1–17 | covered | 三维向量原语。 |
| `frontend/src/lib/avatar-contract.ts` | 65 | 1–64 | covered | 20 骨 + 9 表情接入契约检查与可读描述。 |
| `frontend/src/lib/avatar-presets.ts` | 141 | 1–140 | covered | 形象模型清单、分级、能力声明与 id 归一。 |
| `frontend/src/lib/media.ts` | 29 | 1–28 | covered | YouTube/Bilibili 链接转嵌入地址。 |
| `frontend/src/lib/presence.ts` | 12 | 1–11 | covered | PresenceMode 类型定义。 |
| `frontend/src/lib/rocketbox-presets.ts` | 121 | 1–120 | covered | Rocketbox 110 个模型静态清单。 |
| `frontend/src/lib/studio-backdrop.ts` | 132 | 1–131 | covered | 墙面氛围预设与全景/贴图 UV 计算。 |
| `frontend/src/lib/studio-capabilities.ts` | 149 | 1–148 | covered | 房间/大屏/走道几何与 cue 上限，与后端共享能力对齐。 |
| `frontend/src/lib/studio-director.ts` | 40 | 1–39 | covered | 机位导演：手动切换与动作序列持锁。 |
| `frontend/src/lib/studio-head.ts` | 54 | 1–53 | covered | 头部三轴一阶跟随。 |
| `frontend/src/lib/studio-math.ts` | 11 | 1–10 | covered | 夹取与角度差归一化。 |
| `frontend/src/lib/studio-music.ts` | 81 | 1–80 | covered | BGM 加载/播放与节拍时钟，自动播放失败退回内部时钟。 |
| `frontend/src/lib/studio-preset-legacy.ts` | 132 | 1–131 | covered | 旧 localStorage 演播室设置读取、校验归一与一次性迁移标记。 |
| `frontend/src/lib/studio-presets.ts` | 242 | 1–241 | covered | 演播室预设类型、快照清洗、直播锁分区、内层世界定义清洗。 |
| `frontend/src/lib/studio-semantics.ts` | 337 | 1–336 | covered | 站/走/转身/弯腰/行礼语义表与一次性动作执行器（链式延迟/打断）。 |
| `frontend/src/lib/studio-sky.ts` | 226 | 1–225 | covered | three Sky 天气/太阳映射、云遮罩补丁与天气参数阻尼。 |
| `frontend/src/lib/studio-types.ts` | 46 | 1–45 | covered | 3D 演播室共享类型与视线/舞蹈常量。 |
| `frontend/src/lib/studio-window-source.ts` | 179 | 1–178 | covered | 应用窗口采集→固定画布、标题归一、轨道与帧循环生命周期。 |
| `frontend/src/lib/voice-client.ts` | 944 | 1–943 | covered | 舞台页语音客户端：采集/worklet 下行播放、WS 重连、角色/麦克风/设备状态与电平上报。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-F6-01 | P2 | `frontend/src/lib/studio-sky.ts:184` | /__sky 下发的云量字段是 cloud_cover，前端按 cloudCover 读取，云量变 NaN、云层永远不渲染 | 已修（tests/test_flow.py） |
| M4-F6-02 | P2 | `frontend/src/lib/voice-client.ts:387` | 并发开麦时旧 doStart 会停止并清空新采集的 stream，MediaStreamTrack 失去引用后关麦/stop 无法停止麦克风 | 已修（tests/test_client.cjs） |
| M4-F6-03 | P3 | `frontend/src/lib/studio-presets.ts:178` | 内层世界名字后端允许 40 字，前端清洗按预设的 MAX_NAME=24 截断，长名字在演播室下拉与状态里被截短 | 接受（已知限制） |

批次备注：按当前工作树用 read 逐行读完 F6 清单 29 个文件（实际 wc -l 合计 4386 行；分配清单每项行数比实际多 1，按实际行数记录，覆盖范围均为 1..实际末行）。只读审查：未修改生产/测试/文档，未启动/停止服务，未运行测试或应用，未访问 8765，未读取 .env/.private。先读 docs/milestones.md 并排除 F-001..F-040；F-020 只是笼统记录部分 TS 类型与载荷不一致，本批 studio-sky 项给出了云层渲染实际失效的具体字段路径与后果，是否并入 F-020 由 lead 决定。

### F7 · API/voice/store

清单 8 文件 / 890 行；结果发现 4 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `frontend/src/api/http.ts` | 61 | 1–60 | covered | 统一 fetch 封装（no-store、204 归 null）与后端端点表；页面侧主要未被使用 |
| `frontend/src/api/sse.ts` | 97 | 1–96 | covered | EventSource 订阅 /__events，按事件名分发到各 handler 并 JSON 解析 |
| `frontend/src/api/types.ts` | 280 | 1–279 | covered | 与后端 /__state、/__events、WS、/__prep 载荷对齐的 TS 类型定义 |
| `frontend/src/composables/useVoice.ts` | 389 | 1–388 | covered | voice-client 回调转响应式状态（转录/字幕/遮罩/过程卡/语音链接状态） |
| `frontend/src/main.console.ts` | 6 | 1–5 | covered | 控制台页 Vue 挂载入口 |
| `frontend/src/main.observe.ts` | 6 | 1–5 | covered | 观测台页 Vue 挂载入口 |
| `frontend/src/main.studio.ts` | 7 | 1–6 | covered | 演播室页 Vue + Pinia 挂载入口 |
| `frontend/src/stores/stage.ts` | 44 | 1–43 | covered | Pinia 场次态：HTTP 兜底刷新（rev 防回退）与 SSE state/director 订阅 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-F7-01 | P2 | `frontend/src/composables/useVoice.ts:307` | 语音 WS 重连后 busy 过程状态不清理，丢失 busy:false 会让演播室对词屏永久锁住 | 已修（tests/test_studio_route.py） |
| M4-F7-02 | P3 | `frontend/src/stores/stage.ts:33` | SSE state 处理无条件覆盖，缺少 rev 比较，旧快照可回退 HTTP 已取得的新状态 | 接受（已知限制） |
| M4-F7-03 | P3 | `frontend/src/api/http.ts:13` | HTTP 封装丢弃服务端结构化错误 why/fix，只保留状态码 | 接受（已知限制） |
| M4-F7-04 | P3 | `frontend/src/composables/useVoice.ts:316` | 过程卡 busySince 在每一步进展事件上被重置，不符合『起始时刻』契约 | 接受（已知限制） |

批次备注：F7 全量覆盖 8 个文件、882 行（read 工具内容行数；分配清单的 890 为带末尾空行的计数口径，与此前 B1 结果一致采用 wc/read 口径）。已先读 docs/milestones.md 的全部已知发现并排除 F-001..F-043（含 F-020 的未使用接口/类型漂移、F-019 的 live.py 错误 why 丢失、F-022 的 mic 关闭意图不锁存等）。逐行只读，未改任何代码/文档，未启停服务，未运行测试或应用，未访问 8765。

### T1 · 测试

清单 25 文件 / 4,209 行；结果发现 13 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `tests/e2e/audio.py` | 147 | 1–146 | covered | 合成语料 speech/silence/noise/filler、16k wav 读写与线性重采样、20ms 帧化（v1 4 字节 / v2 8 字节帧头）与 make_audio；与 app/audio/mic.py 帧头契约一致。 |
| `tests/e2e/runner.py` | 181 | 1–180 | covered | 场景加载与 mock/real/cassette tier 选择、沙盒 Services、按 expect 等待事件、_dump_events/取证落盘、断言汇总；取消等待条件见发现。 |
| `tests/test_anim_acceptance.py` | 898 | 1–897 | covered | 无头 Chrome CDP 探针：走路姿态与脚滑、阶段体态/手势/语义动作/覆盖层审计、钳制、口型/表情、actionEnd 契约、舞蹈足锁、热换 GLB 内存；仅 3 个阈值读 __avatar.acceptance()，其余多数阈值写死在测试内（文件头声称不写死，docs 说“多数”）。 |
| `tests/test_anim_footlock.cjs` | 198 | 1–197 | covered | 足锁纯逻辑：三次惯性化权重、锁住/输入抖动/慢滑仍钉住、跑远/抬脚/高速解锁、解锁连续性、作者声明接触、释放时长自适应与锁定复位 blendTime；直接驱动编译后的 .vc-test 模块。 |
| `tests/test_browser_audio.py` | 207 | 1–206 | covered | Chrome 假麦克风 WAV → 真实舞台页 → 服务端的上行/下行/建流冒烟；端口和临时目录隔离。核心状态判定用 ok() 而不失败（见发现），post 结果未校验。 |
| `tests/test_client.cjs` | 255 | 1–276 | covered | 假浏览器 API 跑编译后 voice-client：start/config/WS/设备精确匹配、开关麦复用、播放计数、interrupted 与 turn start 停播、开关麦竞态、role 锁麦与回调、麦失败回调、stop 清理。仅测 WS interrupted，ai_cut/stop_play 与 SSE 路径未覆盖；竞态替身过弱见发现。实际 276 行（清单 255）。 |
| `tests/test_clock_protocol.py` | 175 | 1–174 | covered | 对 mock 网关验 clock.hello/ack/ping/pong、VAD audio.meta start/end 与顺序/字段、键盘 finish_text 时钟字段；mock_clock 对随机 session id 排序取最后（单连接下可用）；清理错目录见发现。 |
| `tests/test_geometry_contract.py` | 116 | 1–115 | covered | 静态对比 shared/capabilities.json 与前端 studio-capabilities.ts 的 7 个常量、开口角、走道余量与 CUE_LIMITS；正则解析对 TS 格式敏感但当前匹配。 |
| `tests/test_jsonl_tail.py` | 55 | 1–54 | covered | tail_jsonl：尾 N 行、顺序、limit 超限、空/不存在文件、UTF-8 与无末换行、原始 JSON 行保留；用隔离临时目录。未验证“只读尾部、不整读”这一性能契约。 |
| `tests/test_knowledge.py` | 162 | 1–161 | covered | 知识库 block/best/size/remember/recent、跨场隔离、brief/prep/notes 来源与可信度、重复与空答案、director.answer 的 prompt 注入；环境变量在 import show 前设置并指向临时目录，monkeypatch brain.ask。 |
| `tests/test_loop_manifest.py` | 80 | 1–79 | covered | opt_loop GATES_FAST/FULL 与 CI/tests 的防漂移：fast⊆full、门禁名唯一、门禁脚本存在且在 CI、未进 CI 的 py 测试必须豁免；只枚举 .py（发现）且不校验 CI 引用的执行方式。 |
| `tests/test_nudge_live.py` | 170 | 1–169 | covered | 直播中 /__nudge 走 session.inject：不新增 mock 握手、收到 ai_text/音频、日志确认；起真实 mock 与 server，固定 8858/8859（与 test_conversation 冲突，见发现），未 await 被取消的 drain task。 |
| `tests/test_peaks.py` | 106 | 1–105 | covered | PeakRing 时间戳/峰值/静音点/增量/上限、WaveCursor 首帧/不重复/新点、上行 MicIngest 接线；断流后重新对齐的断言恒真（见发现）。 |
| `tests/test_prompts.py` | 242 | 1–241 | covered | 角色/任务模板/占位符/skill 谓词/assemble/task 热更新与 RUN_DSH 才跑的行为探针；case() 失败不写入 BAD，脚本永远 exit 0（见发现）。 |
| `tests/test_replaced.py` | 135 | 1–134 | covered | mock 在 1.5s 发 finish(replaced) 后：只握手 1 次、health.stream 停止、日志“停止自动重连/本页停止重连”、不出现“常开流重连”；起真实子进程，固定 8868/8869，terminate 后未 wait。 |
| `tests/test_rtc_config.py` | 100 | 1–99 | covered | unittest：_validate 规范化/嵌入 token/拒绝 scheme/path/缺 token，_write_env 只改 RTC 三键且 0600，get 响应脱敏（含嵌套 token），post 写 env 并返回 restarting；post 用例未断言重启调度且 loop 留真实 _restart 回调。 |
| `tests/test_speech.py` | 84 | 1–83 | covered | speech.append/rows：写入返回行与字段、ms 计算、VAD 边界、倒序/空值拒绝、短段照记、limit、混入非 speech 行过滤、无场次不写不读；临时 sessions/state。 |
| `tests/test_studio_director.cjs` | 44 | 1–43 | covered | createStudioDirector：初始 wide、manual 立即回调、hold 只记账、release 解锁、之后 manual；声明的“持锁期间 manual 仍可打断”未覆盖（见发现）。 |
| `tests/test_studio_focus.cjs` | 123 | 1–122 | covered | 焦点角度分摊/身体上限/单物件覆盖/homeYaw/lookAt 拷贝/连续切换有界；状态机激活、保持、淡出、换目标、点空白、abort、淡出后重选同一物件。若干角度与 gaze 常量硬编码为期望值。 |
| `tests/test_studio_holo_glb.cjs` | 218 | 1–217 | covered | GLB 摆放/缩放/高度与占地约束、factor、退化与 400+200 随机模型、侧边空地取位与镜像、无空地/只堵一侧、底色回落/冷暖、pickGlbClips；演播室留空常量在测试内复制（见发现）。 |
| `tests/test_studio_route.py` | 70 | 1–95 | covered | make_app 路由（/、/studio、/studio/）、studio.html 托管、server 自检/横幅、静态白名单 .glb；F-034 语音状态与回调源码 token 检查；新增 F-045 closeLiveScreen 玻璃回归为字符串/顺序断言（见发现）。审查期间从 83 行增至 95 行，已重读到末尾。 |
| `tests/test_turnstate.py` | 59 | 1–58 | covered | TurnState begin/reset/rearm 不变量：id/seq、answering、t0/first_audio、awaiting、seq 不回退；纯逻辑无外部依赖。 |
| `tests/test_ui.py` | 127 | 1–126 | covered | 无头 Chrome 打开运行中的舞台页：CDP 连接、场景 canvas、scene-error、phase、语音 WS、ambientLevels 64 点、uplink、无 original-link；默认端口 8765 且不自起沙盒（见发现），CI 豁免。 |
| `tests/test_view.py` | 90 | 1–89 | covered | SessionView：recent 8 句上限与最新值、切片含图/对白/问题与长度限制、问题去重/解决、换场清空与 sid/slide、reset；空句断言恒真（见发现），临时 sessions。 |
| `tests/test_weak_speech.py` | 167 | 1–166 | covered | 合成 -56dBFS“数数”语料按 ws.py 顺序跑 VoiceChain→pre_gate→NoiseGate(-42)→energy VAD：AGC 600ms 起音、pre_gate 过门限、端点 VAD 单段不截断、引擎侧非零帧；旧链路对照只打印不再断言。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-T1-01 | P2 | `tests/test_prompts.py:34` | case() 失败的断言不计入 BAD，提示词回归脚本永远以 0 退出 | 已修（tests/test_prompts.py + tests/test_loop_manifest.py） |
| M4-T1-02 | P2 | `tests/test_browser_audio.py:171` | 浏览器音频冒烟的关键断言用 ok() 记录，开麦/上行/下行/建流为假也退出 0 | 已修（tests/test_browser_audio.py） |
| M4-T1-03 | P2 | `tests/test_ui.py:15` | test_ui 默认直连生产端口 8765，未做沙盒/占用校验，可能接管正在直播的 leader | 已修（tests/test_ui.py + tests/test_loop_manifest.py） |
| M4-T1-04 | P3 | `tests/test_client.cjs:242` | 开关麦竞态回归的替身复用同一 stream 且 track.stop 为空操作，无法发现新 stream 被旧启动停掉 | 接受（已知限制） |
| M4-T1-05 | P3 | `tests/test_peaks.py:90` | “断流后重新对齐”断言恒真：采样时刻没有可观测点 | 接受（已知限制） |
| M4-T1-06 | P3 | `tests/test_view.py:52` | “空句不进”断言恒真：recent 已满 8 句，压入空句后长度不变 | 接受（已知限制） |
| M4-T1-07 | P3 | `tests/test_studio_director.cjs:38` | 声明的“持锁期间 manual 仍可打断”没有测试 | 接受（已知限制） |
| M4-T1-08 | P3 | `tests/test_loop_manifest.py:19` | 清单防漂移只枚举 .py 测试，30 个 .cjs/.js 测试不在覆盖内 | 接受（已知限制） |
| M4-T1-09 | P3 | `tests/test_nudge_live.py:20` | 固定端口 8858/8859 与 test_conversation.py 重复，不满足隔离端口要求 | 接受（已知限制） |
| M4-T1-10 | P3 | `tests/test_clock_protocol.py:167` | 清理了错误的临时目录：Services 内部沙盒从未删除 | 接受（已知限制） |
| M4-T1-11 | P3 | `tests/e2e/runner.py:100` | 取消场景只等 interrupted/ai_done 任一，oracle 却要求带 canceled 的 ai_done，存在竞态 | 接受（已知限制） |
| M4-T1-12 | P3 | `tests/test_studio_holo_glb.cjs:25` | 演播室留空几何常量在测试内复制，与 studio-holo-world 没有同步机制 | 接受（已知限制） |
| M4-T1-13 | P3 | `tests/test_studio_route.py:85` | F-045 回归只按字符串/位置判断，条件极性写反仍会通过 | 已修（tests/test_studio_route.py） |

批次备注：T1 批次（tests/tools）：按当前工作树用 read 逐行读完清单 25 个文件，合计 4232 行（分配清单记 4209 行：除 test_client.cjs 实际 276 行/清单 255 行、test_studio_route.py 实际 95 行/清单 70 行外，其余均为清单行数-1；test_studio_route.py 在审查期间从 83 行增至 95 行并加入 F-045 回归，已重读至末尾）。严格只读：未修改生产/测试/文档，未启动/停止服务，未运行测试或应用，未访问 8765，未读取 .env/.private。先读 docs/milestones.md 与 docs/architecture.md，F-001..F-043 不重复；不重复其它批次已报的源码缺陷（如 F-045 本身所在 closeLiveScreen 的修复状态以对应批次为准）。补充观察（未单列 finding）：test_rtc_config.py 的 post 用例只校验响应与写盘、未断言 0.6s 重启调度，且事件循环上留有真实 _restart（os.execv）回调；test_anim_acceptance.py 仅 walkSpineLeanDeg/walkSpineRollDeg/supportFootSlidePerSec 读 acceptance()，其余阈值硬编码（文件头称“阈值不写死”，docs 表述为“多数”）；test_client.cjs 只覆盖 WS interrupted 停播，ai_cut/stop_play 与 SSE 停播路径未覆盖；test_clock_protocol.py 的 mock_clock 按随机 session id 排序取最后，只在单连接下成立；test_weak_speech.py 的旧链路对照只打印不断言。

### T2 · 测试

清单 26 文件 / 4,208 行；结果发现 11 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `tests/e2e/support.py` | 216 | 1–215 | covered | E2E 基础设施：free_port、带进程检查的 wait_port、mock/cassette/真实引擎与 server 启停、沙盒环境组装、HTTP 助手、日志取证与清理。 |
| `tests/test_anim_clipcal.cjs` | 116 | 1–115 | covered | clipcal 纯数学：meanQuat 符号对齐/空轨道、standCorrection 对齐、calibrateTracks 只改四元数轨道、normalize 退化输入；加载 .vc-test 编译产物。 |
| `tests/test_anim_state.cjs` | 169 | 1–168 | covered | 骨骼适配器读写往返/缺骨/骨骼数校验，BodyMachine 的 stand/walk/act/dance 独占、恢复、revision/elapsed；fakeBone/fakeRoot 是最小结构假对象。 |
| `tests/test_avatar_slot.cjs` | 72 | 1–71 | covered | AVATAR_MODELS 数据形状、normalizeAvatarLook/resolveAvatarModel、20 骨+9 表情接入契约；纯数据与纯函数，加载 .vc-test。 |
| `tests/test_console.py` | 330 | 1–329 | covered | 控制台手测脚本：访问实跑服务的页面与端点、按钮文案、演播室文案、阶段/静音/素材/场次增删与还原；默认连真实服务，非隔离。 |
| `tests/test_delegate_detach.py` | 241 | 1–240 | covered | mock 引擎 + 假 DSH：慢委托照常回传、打断不杀进程、结果落 research.jsonl、补提示、keepalive；固定端口 8838/8839、8848/8849。 |
| `tests/test_delegation.py` | 137 | 1–136 | covered | 委托结果库：落库/0600 权限、摘要、按字节切片不切坏多字节、取消删正文、过期清扫、重连补报与 fetched 去重；env 指向临时目录。 |
| `tests/test_delta_keepalive.py` | 166 | 1–165 | covered | MOCK_DELTA_SPREAD_MS 拉长正文增量间隔，验证 llm.delta 续命看门狗、超时收尾字段与日志；固定端口 8938/8939。 |
| `tests/test_director_client.py` | 187 | 1–186 | covered | DSH ask：解析、事件内容、超时、取消、PLAN 兜底、账本、DSH_INSTALL_DIR 层级不足导入不崩；只隔离 state 文件，_cmd 用替身脚本。 |
| `tests/test_flow.py` | 571 | 1–593 | covered | 主逻辑门：热词/卡片/准备渲染/门控/版面/阶段/话语权/归属/翻译/记忆/运行时/回声/prompt/leader/SSE/复合 rev、端点连通；当前 593 行（分配表旧值 571），含真实端口 HTTP 自测。 |
| `tests/test_multi_client.py` | 123 | 1–122 | covered | Services mock + 两个 StageClient：role、mic_device 广播/落盘、leader 出声、跟随页文本一致且不播音频、跟随页 user_text 进主会话。 |
| `tests/test_none_silent.py` | 162 | 1–161 | covered | MOCK_NONE：无假回合、无 timeout ai_done、日志走 none 宽限；固定端口 8908/8909。 |
| `tests/test_persona_binding.py` | 100 | 1–99 | covered | 人设卡 voice/rate/avatar 绑定读写、默认人设兜底、部分 avatar、旧字段与非法值丢弃、仅改正文保留绑定、删卡；temp 目录替换 compose 路径。 |
| `tests/test_played.py` | 63 | 1–62 | covered | Session 播放时钟：新轮从 0、播放中按真实位置、play_end/end_turn 后 played_or_last 保留最后位置、下一轮归零。 |
| `tests/test_prep_delegate.py` | 255 | 1–254 | covered | 准备阶段导演一次委托/brief/提示词、空记录、distill 落盘与渲染失败、连发合并；env 指向 temp，fake brain，mock prepare。 |
| `tests/test_pushtap.py` | 46 | 1–45 | covered | PushTap 帧/来源/字节计数、WAV 头、JSONL、环容量；纯内存。 |
| `tests/test_reconnect_watchdog.py` | 139 | 1–138 | covered | mock 首帧延迟 4s + 1s 建流看门狗：流恢复、至少两次握手、日志有建流超时；固定端口 8848/8849。 |
| `tests/test_recorder.py` | 95 | 1–94 | covered | 记录流成功/写失败置 broken/重试自愈/status 行数，delete_session 当前场与路径穿越保护；文件写 temp 但未清理。 |
| `tests/test_speech_text.py` | 108 | 1–107 | covered | speech_text 默认不发送/显式开启、TTS 有音频、逐段 speech.text 记日志且 kind=话；固定端口 8885。 |
| `tests/test_studio_dance.cjs` | 130 | 1–129 | covered | 编译后的 studio-dance：编排词汇/时长/中文名/无 camera、动作数学有限与左右对称、拍点边界、播放器事件/结束/stop 不推进。 |
| `tests/test_studio_holo_city.cjs` | 71 | 1–70 | covered | 编译后的 cityLayout：确定性、圆内四角、高度/seed、站位与走廊禁建、限高扇形、互不重叠、退化参数；演播室 clear 参数手写。 |
| `tests/test_studio_holo_desert.cjs` | 83 | 1–82 | covered | 编译后的 duneSample：确定性、高度范围、圆外为 0、压平区/过渡、限高、平顶山贡献、5cm 连续性。 |
| `tests/test_studio_motion.cjs` | 52 | 1–51 | covered | createMotionGate：会话/回合/重复/跨场/120s 过期/未来时间，以及 MCP external 通道的 source/时间规则；加载 .vc-test。 |
| `tests/test_studio_semantics.cjs` | 207 | 1–206 | covered | 编译后的 studio-semantics：语义表合法性、链式延迟表、基础切换、一次性动作包络/权重单调、打断、帧率无关。 |
| `tests/test_studio_turn.cjs` | 175 | 1–174 | covered | 编译后的 studio-turn：预备反向蓄力、主转峰速/过冲/终点、角度分档、回正、重定向连续性、跨 ±π、帧率无关、cancel。 |
| `tests/test_text_barge.py` | 194 | 1–193 | covered | Session.cut 新轮恢复、文字输入进主会话、input=both、旧 play start 下语音恢复、文字抢占日志、引擎断开回合归位；固定端口 8796/8797 与 /tmp/text_barge_srv.log。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-T2-01 | P1 | `tests/test_console.py:248` | 控制台自测默认操作真实运行中的服务，并会改写/删除真实场次数据 | 已修（F-046，回归 tests/test_loop_manifest.py） |
| M4-T2-02 | P2 | `tests/test_director_client.py:21` | 只隔离 state，未隔离 sessions：DSH 调用账本会写入真实场次的 jobs.jsonl | 已修（tests/test_director_client.py） |
| M4-T2-03 | P2 | `tests/test_none_silent.py:41` | E2E 脚本固定端口且只探测 TCP 可连，端口被占时会连到别的服务 | 已修（tests/test_none_silent.py） |
| M4-T2-04 | P3 | `tests/test_console.py:72` | “每个按钮都接到东西上”的检查只是源文件子串匹配，不能回归按钮接线 | 接受（已知限制） |
| M4-T2-05 | P3 | `tests/test_flow.py:304` | test_memory_paths 恒真且读取真实场次，不能回归记忆写入路径 | 接受（已知限制） |
| M4-T2-06 | P3 | `tests/test_flow.py:321` | test_http 会附着本机运行中的真实服务；LIVE_TEST_WRITE=1 时写入真实准备记录且不清理 | 接受（已知限制） |
| M4-T2-07 | P3 | `tests/test_flow.py:523` | leader 门顺序靠源码注释定位，不能证明实际分支顺序 | 接受（已知限制） |
| M4-T2-08 | P3 | `tests/test_director_client.py:129` | 取消用例只断言 CancelledError，未验证契约里的杀子进程 | 接受（已知限制） |
| M4-T2-09 | P3 | `tests/test_studio_semantics.cjs:79` | “播完只在一帧报 done”的断言因循环遇 done 立即 break 而恒真 | 接受（已知限制） |
| M4-T2-10 | P3 | `tests/test_avatar_slot.cjs:30` | 形象清单只校验 URL 形状，未校验 GLB 实际存在 | 接受（已知限制） |
| M4-T2-11 | P3 | `tests/test_anim_state.cjs:67` | 缺骨写入检查直接 check(true)，未验证跳过语义 | 接受（已知限制） |

批次备注：逐行读完全部 26 个分配文件、当前工作树共 4205 行（全部 covered，无 partial/未覆盖）。分配表中的行号与当前文件有少量偏差，test_flow.py 实际 593 行（分配表 571），已按当前全文覆盖；test_delegate_detach.py 等 1 行偏差来自尾行计数口径。重点核对了测试与 docs/architecture.md / docs/milestones.md 的契约、隔离性、真实数据/端口污染、mock/fake 与生产的偏差以及脆弱断言；未重复 F-001..F-044 已知项。最严重的是 test_console.py 的非隔离实服务操作与真实场次数据改写/删除（P1）。

### T3 · 测试

清单 28 文件 / 4,206 行；结果发现 12 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `tests/__init__.py` | 1 | — | covered | 空包标记文件，0 行。 |
| `tests/e2e/__init__.py` | 1 | — | covered | 空包标记文件，0 行。 |
| `tests/e2e/client.py` | 178 | 1–177 | covered | 虚拟舞台客户端：WS 连接与 config 握手、20ms 上行帧（v1/v2 帧头）、丢帧/重帧、play start/end 回执、事件与下行 PCM 收集，供 e2e 场景使用。 |
| `tests/test_ambient.js` | 170 | 1–169 | covered | node 沙箱运行 voice-client.js，断言环境声在安静/大声/断线/关麦下的行为，以及环境声与 upLevels 同口径、访问器/快照长度。 |
| `tests/test_assist_pull.py` | 162 | 1–161 | covered | assist.pull 端到端四种 mock 场景（摘要、fetch、早到 fetch、显式取消），检查协商特性、mock 输出、delegations.jsonl 索引与回答文本。 |
| `tests/test_audio_clock.py` | 137 | 1–136 | covered | 全场时钟 E2E：v2 帧头采集时刻、/__health 上行的 mic_hdr/mic_cap_ms、/__state.clock、speech.jsonl 段落与 audio.jsonl user.said 对轴。 |
| `tests/test_busy.py` | 51 | 1–50 | covered | 用 cassette_busy 场景跑 run_case，断言 busy finish 后常开流未建立、日志包含 busy 与“本页停止自动重连”、无 ERROR。 |
| `tests/test_cassette.py` | 187 | 1–186 | covered | RTC cassette 自测：mock 起服务、record 代理录制一轮、cassette 落盘与 meta 去 token、replay 收到 response.created/done、fault 注入 finish(replaced)。 |
| `tests/test_clock.py` | 109 | 1–108 | covered | show/clock 纯逻辑：原点/单调/时间戳换算、rel/stamp 格式、帧采集时刻首帧对齐与偏移、换场重置、无场次与 live_ms。 |
| `tests/test_conversation.py` | 167 | 1–166 | covered | mock 在 configure 后断链，验证重连使用同一 conversation_id、第一次非 resumed/第二次 resumed、meta 存档 id、日志“会话续接”与不再补 prompt。 |
| `tests/test_cross_repo_contract.py` | 248 | 1–247 | covered | 静态比对云端 xknot_tools_api 的 /rtc 事件常量、finish code、MODES/TRANSLATE_STYLES、握手 schema 必填字段、mock 网关配置字段与 Live protocol。 |
| `tests/test_hotwords.py` | 201 | 1–200 | covered | show/pack 热词抽取 schema/variants/权重/排序、落盘读回、归一、旧格式兼容、简报编译/预研/发布回退、手动增删墓碑与开播冻结清单。 |
| `tests/test_lanes.py` | 241 | 1–240 | covered | listen lane 身份与刷新续接（-listen 后缀、resumed、/__health.lanes）、mode=transcribe/translate 的 configure 字段、切换翻译重启聆听会话与日志。 |
| `tests/test_mode_rtc.py` | 427 | 1–426 | covered | _plan_mode 纯函数；mock 网关 E2E 验证 transcribe/translate/conversation/repeat、老网关降级 bypass_llm、服务端默认 bypass_llm、逐句翻译不丢译文。 |
| `tests/test_opus_rtc.py` | 354 | 1–353 | covered | Opus 编解码/半帧/非法帧长/协商回显与不一致拒绝/服务端拒绝后退 PCM；mock 网关 E2E 验证包数、时长、带宽、下行采样率与静音检测。 |
| `tests/test_research.py` | 69 | 1–68 | covered | show/research：空库不拼块、写入/空结果丢弃、旧到新顺序、耗时落盘、block 新资料在前与可引用文案、独立文件路径。 |
| `tests/test_reuse_e2e.py` | 71 | 1–70 | covered | mock 引擎每轮发同一 assist 委托；两轮都等 ai_done，并断言日志有首轮“导演查得/DSH[delegate]”与第二轮“同问复用”。 |
| `tests/test_rtc_api_v6.py` | 132 | 1–131 | covered | FakeWS 上验证 v6 handshake 能力/limits、configure/inject/cancel 自动生成并保留 client_event_id、session.ready 回执关联与不匹配报错、非 v6 拒绝。 |
| `tests/test_studio_command.cjs` | 81 | 1–80 | covered | studio-command 策略：各来源放行/拒绝、排练与 ready 原因、阶段不参与判定、command gate 执行与上下文更新、拒绝文案。 |
| `tests/test_studio_geometry_contract.cjs` | 121 | 1–120 | covered | 编译后的 studio-capabilities.js 与 Python capabilities 导出逐字段比对：房间/屏幕标量、targets、走道中心和若干弧长点。 |
| `tests/test_studio_head.cjs` | 101 | 1–100 | covered | studio-head 一阶跟随：阶跃单帧限幅/不过冲/到位、帧率无关、0.7Hz 点头增益、卡帧与非法 lambda、reset、默认 lambda。 |
| `tests/test_studio_ik.cjs` | 99 | 1–98 | covered | 两骨 IK 纯逻辑：可达范围、余弦定理解角度与夹取、摆腿后脚踝落点误差、膝盖朝前、向量叉乘/旋转/归一化/摆动。 |
| `tests/test_studio_preset_legacy.cjs` | 88 | 1–87 | covered | legacy localStorage 迁移：有效/坏机位、墙面 yaw 归一、world 前缀、画框 DataURL/站内地址、坏 JSON、截断/上限、完成标记与 storage 抛错。 |
| `tests/test_studio_ual.cjs` | 126 | 1–125 | covered | 解析 frontend/public/avatars/ual-clips.bin 与 ual2-clips.bin：clip 数/骨骼/帧率/来源、四元数单位长度、髋骨有限值、时间轴、循环标记、前缀与坏输入抛错。 |
| `tests/test_vad.py` | 156 | 1–155 | covered | VAD：energy 后端静音/触发/呼吸/端点、rms、build_detector 降级、resolve_backend、回滞阈值、32ms hop 帧数换算与事件、已有 onnxruntime 时 Silero cadence。 |
| `tests/test_voice.py` | 260 | 1–259 | covered | 外部 /rtc 网关一致性：healthz、v6 握手、FULL/ASR/TTS/cancel（带与不带 played_ms）、会话复用与断线重拨、错误令牌、local TTS/ASR 降级。 |
| `tests/test_voice_e2e.py` | 211 | 1–210 | covered | 独立起 mock+server：F-007 /__restart 拒绝无场次；语音→文字/音频/委托结果、/__health 导演账本；刷新复用引擎会话；直播中重开换场、流重建与日志清空。 |
| `tests/test_watchdog.py` | 57 | 1–56 | covered | stall_reason 纯函数：正常/音频停/用户插话/等委托或等引擎/未出声与 delta 计时/阈值边界/ last_audio 回退 first_audio。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-T3-01 | P2 | `tests/test_cassette.py:136` | 回放/fault/token 检查把布尔结果放进 detail，ok() 恒记通过 | 已修（tests/test_cassette.py） |
| M4-T3-02 | P2 | `tests/test_conversation.py:152` | 负向断言检查源码中已不存在的日志，“续接后不再补 prompt”未被验证 | 已修（tests/test_conversation.py） |
| M4-T3-03 | P3 | `tests/test_voice_e2e.py:20` | 测试写死端口并写到固定 /tmp 日志，未按隔离规则运行 | 接受（已知限制） |
| M4-T3-04 | P3 | `tests/test_assist_pull.py:85` | 清理的是未使用的 outdir，Services 真实沙盒留在 /tmp | 接受（已知限制） |
| M4-T3-05 | P3 | `tests/test_hotwords.py:40` | pack-* 临时目录创建后从未删除 | 接受（已知限制） |
| M4-T3-06 | P3 | `tests/test_busy.py:38` | keep=True 让 Services 沙盒永久保留，同时产物目录被删除 | 接受（已知限制） |
| M4-T3-07 | P3 | `tests/test_cassette.py:104` | record/replay 启动失败或中途异常时 mock 子进程与临时目录泄漏 | 接受（已知限制） |
| M4-T3-08 | P3 | `tests/test_ambient.js:18` | 环境声回归只跑探针副本 voice-client.js，生产客户端 TS 的同一契约未被测试 | 接受（已知限制） |
| M4-T3-09 | P3 | `tests/test_opus_rtc.py:11` | docstring 第4条“下行坏包只丢一包”没有任何用例覆盖 | 接受（已知限制） |
| M4-T3-10 | P3 | `tests/test_opus_rtc.py:106` | created_codec 夹具的 PCM 采样率与生产 capabilities 不一致，采样率也未被断言 | 接受（已知限制） |
| M4-T3-11 | P3 | `tests/test_studio_head.cjs:46` | “0.5s 内基本到位”的检查实际跑了 1.0s | 接受（已知限制） |
| M4-T3-12 | P3 | `tests/test_cross_repo_contract.py:106` | 事件常量只扫 session.py/routers/rtc.py，与 docstring 声称的范围不符且空集合会静默通过 | 接受（已知限制） |

批次备注：逐文件用 read 分段读完全部 28 个文件；按仓库实际行数共 4178 行（分配清单按每文件 +1 计为 4206，含两个 0 行空文件）。严格只读，未修改任何文件、未启动/停止服务、未运行测试、未访问 8765、未读 .env/.private。已对照 docs/milestones.md 的 F-001..F-044 与 docs/architecture.md，未重复已知发现；本次新发现 12 项（P1 0 / P2 2 / P3 10），无 P0。重点为四处恒过的 cassette 断言、失效的 conversation 负向日志断言、隔离端口/固定日志，以及 Services 沙盒与临时目录清理缺口；另有生产客户端覆盖、Opus 坏包/采样率夹具与跨仓扫描范围三处测试覆盖缺口。

### T4 · 测试

清单 27 文件 / 4,241 行；结果发现 14 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `tests/e2e/oracles.py` | 100 | 1–99 | covered | E2E 场景断言：回合/转写/音频/事件/延迟/连接态/日志检查；延迟配对与事件缺失时的检查省略见 findings。 |
| `tests/test_anim_golden.py` | 246 | 1–245 | covered | 浏览器 golden 姿态快照：驱动 6 个状态采骨骼四元数均值，逐骨均值/最大阈值；golden 出处与缺骨判定问题见 findings。 |
| `tests/test_anim_locomotion.cjs` | 51 | 1–50 | covered | locomotion 纯计算：相位推进、瞬移守卫、转身垫步恒等式。 |
| `tests/test_anim_pose.cjs` | 359 | 1–358 | covered | 姿态缓冲、四元数代数、骨骼遮罩、层求值、单写者/预算、offset 语义、求值顺序与夹角。 |
| `tests/test_anim_tuning.cjs` | 87 | 1–86 | covered | 调参表单位/出处/标定与消费方默认值一致性。 |
| `tests/test_clock_live_real.py` | 158 | 1–157 | covered | clock/hold 真网关全链路（opt-in）：源码静态检查 + 沙盒真实 ASR/回答/speech.jsonl；features 参数与清理路径见 findings。 |
| `tests/test_cues.py` | 189 | 1–202 | covered | 自动翻图规则（命中/前进/人工接管/手动）与 slides.prepare、Chrome 缺失回归；假渲染器偏离生产命名见 findings。 |
| `tests/test_engine.py` | 122 | 1–161 | covered | 引擎协议静态契约、握手超时、握手前 finish 保留 finish_code/retry_after_ms、可选真连一轮。 |
| `tests/test_enhance.py` | 171 | 1–170 | covered | 上行前处理：帧长/累计不漂移、逐样本透传、人声保真、门控、AGC、满幅输入。 |
| `tests/test_gate.py` | 98 | 1–97 | covered | NoiseGate 回滞/拖尾/等长/统计。 |
| `tests/test_holo_export.py` | 212 | 1–211 | covered | 假 Blender 导出队列：参数安全、状态、清单、失败重试、配置与路径校验；未隔离真实世界库见 findings。 |
| `tests/test_holo_worlds.py` | 273 | 1–272 | covered | 世界库校验/CRUD/墓碑/预设回落/HTTP/MCP/快照 rev；真实资产夹具与状态隔离见 findings。 |
| `tests/test_identity.py` | 179 | 1–178 | covered | 准备阶段 /__identity 的标题/人设/PATCH/阶段门/日志留痕沙盒服务测试；固定端口归属检查见 findings。 |
| `tests/test_idle_turn.py` | 165 | 1–164 | covered | 慢回合期间不得主动续期的 mock 引擎服务测试；日志断言与端口见 findings。 |
| `tests/test_jobs.py` | 80 | 1–79 | covered | 任务账本落账/分位/坏行容错；200 字截断断言未见真截断见 findings。 |
| `tests/test_mic.py` | 221 | 1–220 | covered | MicIngest 帧协议/拆帧/丢帧/零率/告警回滞/离线体检。 |
| `tests/test_motion.py` | 416 | 1–437 | covered | 动作导演/MCP/HTTP/SSE/wait/pending/spawn 契约回归（含 M4 新加的 F-009/F-018/F-042 回归）。 |
| `tests/test_persona_apply.py` | 169 | 1–168 | covered | 人设卡绑定端到端：保存/开播落盘/换默认/拒绝坏值/删除；真实人设目录未隔离见 findings。 |
| `tests/test_stage_lane.py` | 57 | 1–56 | covered | 沿墙走道几何与 cue 上限。 |
| `tests/test_state_cache.py` | 64 | 1–63 | covered | state.cached 副本/写后即见/ttl=0/显式失效。 |
| `tests/test_studio_backdrop.cjs` | 71 | 1–70 | covered | 墙面氛围贴图 UV 几何与 yaw 归一。 |
| `tests/test_studio_performance.cjs` | 115 | 1–114 | covered | 演播室表演执行器：走位/沿墙/焦点/语义动作/失败路径。 |
| `tests/test_studio_presets.cjs` | 133 | 1–132 | covered | 客户端预设清洗/校验/快照/取用纯逻辑。 |
| `tests/test_studio_presets.py` | 202 | 1–201 | covered | 服务端预设库 CRUD/直播锁/HTTP 形状；缺 LIVE_IN_PROCESS 会外发 /__touch 见 findings。 |
| `tests/test_studio_rehearsal.cjs` | 124 | 1–123 | covered | 排练目录/全动作演练可执行性与互斥规划。 |
| `tests/test_studio_rig.cjs` | 138 | 1–138 | covered | 骨骼契约：欧拉→四元数、bind 相对、接管、轴向核对、契约表自身。 |
| `tests/test_studio_window.cjs` | 41 | 1–40 | covered | 窗口捕获 containRect 与标题归一。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-T4-01 | P2 | `tests/test_persona_apply.py:94` | 人设探针写进真实仓库 prompts/personas，测试没有隔离生产人设库 | 已修（tests/test_persona_apply.py） |
| M4-T4-02 | P2 | `tests/test_holo_export.py:49` | 导出测试未隔离 holo_worlds，成功的每次导出都会把世界写进真实 .private/holo-worlds.json | 已修（tests/test_holo_export.py） |
| M4-T4-03 | P3 | `tests/test_studio_presets.py:132` | 状态写入未设 LIVE_IN_PROCESS，测试会向真实舞台端口外发 /__touch | 接受（已知限制） |
| M4-T4-04 | P3 | `tests/test_holo_worlds.py:264` | 世界库测试收尾的状态写入未设 LIVE_IN_PROCESS，会 POST 到真实舞台端口 | 接受（已知限制） |
| M4-T4-05 | P3 | `tests/test_holo_worlds.py:64` | 模型夹具直接写进 frontend/public/models/holo，且只在正常结束时删除 | 接受（已知限制） |
| M4-T4-06 | P3 | `tests/test_cues.py:87` | 假渲染器写出的文件名与生产不一致，注册的媒体 URL 实际指向不存在的文件 | 接受（已知限制） |
| M4-T4-07 | P3 | `tests/test_jobs.py:60` | “正文只留前 200 字”的断言实际没有覆盖截断 | 接受（已知限制） |
| M4-T4-08 | P3 | `tests/test_idle_turn.py:148` | “回合期间没有主动续期”的断言依赖中文日志标记，标记缺失时静默通过 | 接受（已知限制） |
| M4-T4-09 | P3 | `tests/test_clock_live_real.py:150` | 清理删掉的是测试自建的 outdir，Services 实际使用的 svc.sandbox 一直残留 | 接受（已知限制） |
| M4-T4-10 | P3 | `tests/test_clock_live_real.py:100` | features 作为第二个参数传给 start_session，实际变成副标题，clock/hold 协商从未被请求 | 接受（已知限制） |
| M4-T4-11 | P3 | `tests/test_anim_golden.py:8` | 注释声称 golden 基准采自重构前 ccf4b4f，与 fixture 和架构文档的实际出处不符 | 已修（tests/test_anim_golden.py） |
| M4-T4-12 | P3 | `tests/test_anim_golden.py:226` | 逐骨比对静默跳过当前缺失的骨骼，骨骼被删除或改名仍可能算通过 | 接受（已知限制） |
| M4-T4-13 | P3 | `tests/e2e/oracles.py:68` | 延迟断言把首个 turn 事件与首个定稿配对，多回合会算错；事件缺失时整条检查被静默省略 | 接受（已知限制） |
| M4-T4-14 | P3 | `tests/test_identity.py:79` | 固定端口 8898 只探测监听不验证进程归属，端口占用时会操作别的服务 | 接受（已知限制） |

批次备注：27 个分配文件全部按当前工作树用 read 分段逐行读完（含所有行），实际合计 4291 行；assignments 中的 lines 是旧快照：多数文件比实际多 1，test_cues/test_engine/test_motion 已被 M4 回归补丁加长（实际 202/161/437 行），本结果按实际行号记录。未修改生产/测试/文档，未启动/停止服务，未运行测试或应用，未访问 8765，未读 .env/.private。已避开 F-001..F-044 已有项。无 P0/P1；新发现 14 条（P2×2，P3×12）。

### U1 · tools

清单 16 文件 / 2,832 行；结果发现 16 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `tools/rocketbox/rebake_bind.py` | 618 | 1–617 | covered | 离线 GLB 工具：20 根契约骨重定向、重烘 inverseBindMatrix、按骨骼权重重摆几何。核对了 GLB 读写、稀疏 accessor、矩阵/四元数运算与拓扑遍历；在当前 Rocketbox 资产结构（单 mesh 多 primitive、JOINTS_0=UNSIGNED_SHORT、WEIGHTS_0=float、无 TANGENT、无非均匀缩放）下成立。 |
| `tools/rtc_cassette.py` | 319 | 1–318 | covered | RTC 录制/回放代理：核对 record 连接生命周期、meta 凭据过滤、replay 帧时序与 fault 注入、命令 id 重绑。 |
| `tools/opt_loop.py` | 284 | 1–283 | covered | 优化 loop 裁判：门禁清单、基准采样/统计、噪声地板与接受判定；核对了与模块头声明的规则一致性。 |
| `tools/rtc_probe.py` | 224 | 1–223 | covered | 真实引擎协议探针：live_is_busy 防护、握手/configure、收帧、golden JSONL 落盘与 --diff 对比。 |
| `tools/lint_gate.py` | 180 | 1–179 | covered | 结构护栏：文件/函数行数冻结、except: pass 计数、导入边界扫描与基线比较；核对了基线更新与未在基线文件的判定。 |
| `tools/probe_enhance.py` | 170 | 1–169 | covered | 离线音频增强评测：分后端耗时、人声/静音段电平与相关性、透传和叠噪复测；未发现需要单列的正确性问题。 |
| `tools/soak.py` | 164 | 1–163 | covered | 短时压测：模拟引擎+沙盒 server、N 轮回合、混沌重启、延迟/RSS/错误统计；核对了端口与子进程生命周期。 |
| `tools/measure_latency.py` | 145 | 1–144 | covered | 真实引擎延迟测量：say+ffmpeg 造语料、推流、trigger 到首帧/说完到首帧；核对凭据与会话占用防护。 |
| `tools/bench_hotpath.py` | 135 | 1–134 | covered | 音频热路径基准：MicIngest→VoiceChain→NoiseGate，异或打补丁 state.read/虚拟时钟以统计 state 读次数；核对补丁恢复与被测 API 契约，未发现新问题。 |
| `tools/vision_worker.py` | 133 | 1–132 | covered | Cactus Mirage 本地视觉微服务：/health、/describe、串行化推理、base64/大小校验与 mask 剥离；核对了与 app/vision 客户端的契约。 |
| `tools/rocketbox/run.py` | 92 | 1–91 | covered | CDP 驱动 convert3.html 导出 GLB：Chrome 启动、目标发现、轮询 window.__state、返回结果。 |
| `tools/cue_replay.py` | 91 | 1–90 | covered | 离线 cue 回放：临时沙盒复制 slides.json、设环境变量后驱动 show.cues；核对了真实场次隔离与自动翻图开关。 |
| `tools/probe_asr_lang.py` | 87 | 1–86 | covered | 同一录音按 en/zh/auto 走真实 ASR，比较转写：核对凭据读取、会话开关与等待时长。 |
| `tools/manual_gates.sh` | 67 | 1–66 | covered | 手动门禁：沙盒端口起 server.py，跑 UI/控制台/浏览器音频三个测试；核对了端口、环境隔离与清理。 |
| `tools/audio_e2e.py` | 63 | 1–62 | covered | 音频 E2E 入口：mock/real/cassette 分层、--case 过滤、--preflight；核对真实引擎模式的占用风险。 |
| `tools/rocketbox/prep.py` | 60 | 1–59 | covered | Rocketbox zip 抽取 Export/Textures、TGA 转 JPEG、写 manifest；核对了路径拼接与清理逻辑。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-U1-01 | P2 | `tools/rtc_probe.py:164` | --diff 对整个 JSONL 调 json.loads，无法对比本工具写出的 golden | 已修（tools 自检（rtc_probe --diff）） |
| M4-U1-02 | P3 | `tools/rtc_probe.py:105` | 文档称返回音频“只落文件”，实际二进制帧只记长度、音频字节未保存 | 接受（已知限制） |
| M4-U1-03 | P2 | `tools/rtc_cassette.py:173` | Recorder 在每个连接收尾 close，重连/并发连接会让下次 add 以 w 重开并截断 cassette | 已修（tests/test_cassette.py） |
| M4-U1-04 | P3 | `tools/rtc_cassette.py:114` | CASSETTE_DEBUG 打印的 upstream URL 含查询 token，绕开 meta 的凭据过滤 | 接受（已知限制） |
| M4-U1-05 | P3 | `tools/probe_asr_lang.py:47` | 连续开真实引擎会话做 ASR 对比，没有直播占用检查或提示 | 接受（已知限制） |
| M4-U1-06 | P3 | `tools/measure_latency.py:101` | 真实引擎延迟测量没有直播/占用防护，文档只靠人工先停 server | 接受（已知限制） |
| M4-U1-07 | P3 | `tools/audio_e2e.py:30` | --engine real / --preflight 入口没有在播检查，可能占用正在直播的 token 会话 | 接受（已知限制） |
| M4-U1-08 | P3 | `tools/lint_gate.py:113` | 新文件（不在基线）一律因行数从 0 增长失败，和“新文件 >900 才失败”的规则不一致 | 接受（已知限制） |
| M4-U1-09 | P3 | `tools/lint_gate.py:82` | from app import turn 能绕过 show→app.turn 导入边界（F-006 修正的残留） | 接受（已知限制） |
| M4-U1-10 | P3 | `tools/opt_loop.py:213` | evaluate 用 reads_gain≥30% 直接接受，绕过噪声地板/最小收益；与文档门禁口径不一致 | 接受（已知限制） |
| M4-U1-11 | P3 | `tools/vision_worker.py:127` | 20MB 图片上限对实际请求无效：aiohttp 默认 client_max_size 1MB，较大帧在 handler 前 413 | 接受（已知限制） |
| M4-U1-12 | P3 | `tools/rocketbox/run.py:75` | 导出成功判定退回到 _out 文件存在性，页面不校验 /write 响应，可能把旧 GLB 报成新产物 | 接受（已知限制） |
| M4-U1-13 | P3 | `tools/manual_gates.sh:40` | 沙盒端口被占用时只做 TCP 可连探测，会把 live.py/测试指向已有服务 | 接受（已知限制） |
| M4-U1-14 | P3 | `tools/soak.py:53` | 固定 8792/8793 且忽略 mock/server wait_port 结果，压测可能连到其他服务 | 接受（已知限制） |
| M4-U1-15 | P3 | `tools/rocketbox/prep.py:27` | zip 条目相对路径未经规范化就拼到目标目录，存在越界写出（zip-slip） | 接受（已知限制） |
| M4-U1-16 | P3 | `tools/cue_replay.py:60` | 回放沙盒未强制 LIVE_AUTOCUE=1，真实 .env 关闭自动翻图时回放永远不命中 | 接受（已知限制） |

批次备注：按当前工作树用 read 逐行读完 U1 的 16 个文件，实际合计 2816 行（分配清单 2832 行是每文件多 1 行的计数口径，与 B 批一致），全部 covered。只读审查：未修改生产/测试/文档，未启动服务或运行测试，未访问 8765，未读取 .env/.private。已对照 docs/milestones.md，未重复 F-001..F-045 已知项；新发现 16 条，编号 U1-01..U1-16（等待并入全局 F 编号）。

### U2 · tools

清单 16 文件 / 2,817 行；结果发现 17 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `tools/rtc_clock_probe.py` | 462 | 1–461 | covered | 真实 /rtc 探针：features/clock.hello/clock.ping/键盘轮/语音轮/hold 快照核对。重点核对 v6 契约、凭据与直播占用防护、websockets 兼容性、hold 协商前提。 |
| `tools/probe_mic.py` | 381 | 1–380 | covered | 无头 Chrome + 虚拟麦克风的上行采集探针：aiohttp 抓包、帧头剥离、电平/零帧分析、报告输出。核对了 voice-client 注入与约束覆盖链路、伪设备参数、退出码与临时文件清理。 |
| `tools/blender/make_pyramid.py` | 285 | 1–284 | covered | Blender 参数化金字塔场景生成（阶梯塔、狮身人面像、方尖碑、棕榈、沙地高度场）。核对了几何尺寸、集合归属、材料与保存路径。 |
| `tools/live_hold_check.py` | 272 | 1–271 | covered | 真实舞台 leader 探针：推两段语音触发 hold/打断，轮询网关快照并据日志判定。核对了阶段副作用、事件等待、快照接口字段、日志证据与生产默认特性的一致性。 |
| `tools/rocketbox/patch.py` | 186 | 1–185 | covered | GLB 贴图插入 + morph 稀疏化 + bufferView 压缩。核对了 GLB 容器读写、accessor/sparse 合法性、morph target 计数、材质 alpha 处理与压实引用关系。 |
| `tools/blender/make_chip.py` | 172 | 1–171 | covered | Blender 参数化多层芯片工程生成：基板、金属层、过孔、走线、die、BGA、顶部框架。核对了层间位置、尺寸、集合归属和保存路径。 |
| `tools/ui_longrun.py` | 166 | 1–165 | covered | 沙盒前端长场次压测：起 mock/server/Chrome，驱动 leader 注入 40 回合，采 DOM 与 JS 堆。核对进程/端口隔离、页面断言、CDP 取值与清理。 |
| `tools/blender/export_holo.py` | 152 | 1–151 | covered | Blender 导出全息 GLB：按集合/对象/帧选择、应用修改器、导出参数与包围盒摘要。核对了对象选择、祖先关系、集合解析和导出边界。 |
| `tools/bench_turns.py` | 137 | 1–136 | covered | L2 回合指标基线：盘点 sessions/*/audio.jsonl 与 agentic-rtc.log，统计 ttfb/打断/延迟与 dropped，可选写 .private 基线。核对了字段、日志正则与分位数。 |
| `tools/probe_vad_endpoint.py` | 133 | 1–132 | covered | 真实人声 VAD 端点 A/B：拼句→停顿→半句→长静音，比较 min_silence 550/400 的切句与尾延迟。核对了切段构造、事件时序、后端选择与输出。 |
| `tools/rocketbox/convert3.html` | 129 | 1–129 | covered | 浏览器端 FBX→GLB 转换页：three FBXLoader、骨名/表情白名单、材质替换、GLTFExporter 与 POST 上传。核对了资源加载、异常状态、morph 映射与与 patch.py 的接口。 |
| `tools/probe_vad_timing.py` | 91 | 1–90 | covered | wav VAD 端点时序测量：采样率换算、640 字节帧进给、事件时间戳与尾延迟。核对了帧边界、后端 hop 与实际值计算。 |
| `tools/make_audio_fixtures.py` | 85 | 1–84 | covered | 用 macOS say + ffmpeg 生成 16k 单声道测试语料与 manifest。核对了参数、失败处理、文件写入与 manifest 一致性。 |
| `tools/rocketbox/batch.py` | 66 | 1–65 | covered | Rocketbox 批量转换编排：zip 枚举、4 线程并发、prep/run/patch 子进程与结果统计。核对了路径、端口分配、输出判定和异常传播。 |
| `tools/slides.py` | 63 | 1–62 | covered | 本场配图 CLI：解析当前场次/slides.json，调用 show.render_slides 渲 PNG/HTML 并打印上屏命令。核对了路径、only/html 参数与生产 prepare/render 契约。 |
| `tools/rocketbox/serve.py` | 37 | 1–36 | covered | 转换页静态服务 + POST /write 收集 GLB。核对了监听地址、文件名净化、写入范围与 Content-Length 处理。 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-U2-01 | P2 | `tools/ui_longrun.py:145` | 长场次 HTML 断言使用的 .ai-body 已不存在，seen 恒为 None，页面正常也必然判失败 | 已修（tools 自检（ui_longrun CDP）） |
| M4-U2-02 | P2 | `tools/rtc_clock_probe.py:191` | 读取 session.created 顶层 features，v6 契约的能力在 capabilities.clock.*，clock/hold 回显检查必然误报 | 已修（tools 自检（rtc_clock_probe）） |
| M4-U2-03 | P3 | `tools/rtc_clock_probe.py:147` | 探针经 _with_features 继承生产默认的 VOICE_FEATURES_REMOVE=hold，整段 hold 验证默认必败 | 接受（已知限制） |
| M4-U2-04 | P3 | `tools/rtc_clock_probe.py:155` | 直接用 additional_headers，requirements 允许的 websockets 12 会 TypeError | 接受（已知限制） |
| M4-U2-05 | P3 | `tools/live_hold_check.py:150` | 把 hold 作为硬前提，但 Live 默认 VOICE_FEATURES_REMOVE=hold，默认配置下必然失败 | 接受（已知限制） |
| M4-U2-06 | P3 | `tools/live_hold_check.py:237` | 打断证据从 .private/server.log 末尾 20KB 做子串匹配，无运行界标且依赖启动方式 | 接受（已知限制） |
| M4-U2-07 | P2 | `tools/blender/export_holo.py:90` | 导出前未清空已有选择集，use_selection 会导出 .blend 里原本选中的额外对象 | 已修（tools 自检（fake bpy 选择集）） |
| M4-U2-08 | P2 | `tools/rocketbox/batch.py:41` | 批量转换仍在使用已漂移的旧路径（prep.py cwd、rbwork/_work、/tmp/avatar-check/out、out/_out），按 README 必然跑不通 | 已修（tools 自检（batch 路径 mock）） |
| M4-U2-09 | P2 | `tools/rocketbox/batch.py:57` | 并发端口按提交索引取模分配而非按占用的 worker，任务重叠时会共用 Chrome 调试端口 | 已修（tools 自检（batch 并发端口）） |
| M4-U2-10 | P3 | `tools/rocketbox/patch.py:78` | 全零 morph target 被改成 count=0 的 accessor，违反 glTF accessor 与 morph target 计数约束 | 接受（已知限制） |
| M4-U2-11 | P3 | `tools/rocketbox/patch.py:173` | opacity 材质设为 alphaMode=MASK，但贴图是 JPEG（无 alpha），切图实际不生效 | 接受（已知限制） |
| M4-U2-12 | P3 | `tools/rocketbox/convert3.html:54` | 在 try 之外加载仓库未提供的 /walking.fbx（且 srcRest 未使用），失败时 __state 永不置位，run.py 空等 240 秒 | 接受（已知限制） |
| M4-U2-13 | P3 | `tools/bench_turns.py:35` | 分位数下标用 int(q*len)，p90/p99 系统性偏高，小样本 p99 恒为最大值 | 接受（已知限制） |
| M4-U2-14 | P3 | `tools/probe_vad_timing.py:67` | 尾延迟以最后一个有声帧的起点为基准，显示值恒定偏大 20ms | 接受（已知限制） |
| M4-U2-15 | P3 | `tools/probe_vad_endpoint.py:67` | build_detector 可能静默降级为 energy，工具却不输出实际后端，A/B 结论可能与配置的 VAD 不符 | 接受（已知限制） |
| M4-U2-16 | P3 | `tools/make_audio_fixtures.py:78` | 生成失败时仍无条件重写 manifest，已有语料条目会被覆盖成 partial/空 | 接受（已知限制） |
| M4-U2-17 | P3 | `tools/ui_longrun.py:31` | 固定占用 8797/8798/9794 且 wait_port 只看 TCP 可连，残留进程占端口时会静默连到旧服务 | 接受（已知限制） |

批次备注：按当前工作树用 read 逐行读完 U2 的 16 个文件，实际合计 2802 行（清单 2817 行是每个 .py 多 1 行的计数口径，与 B1/U1 一致），全部 covered。只读审查：未修改生产/测试/文档，未启动/停止服务，未运行测试或应用，未访问 8765，未读取 .env/.private。已对照 docs/milestones.md，未重复 F-001..F-045；也核对了 app/config.py、agentic_rtc/v6.py、agentic_rtc/adapters/xknot_rtc.py、tests/e2e/client.py、show/render_slides.py、frontend 演播室 DOM、相邻 xknot_tools_api 的 v6 schema 与当前生成资产，用于确认工具与生产契约的偏差。新发现 17 条（P2 5 条、P3 12 条），待统一编号。

### D1 · docs/prompts/config/CI

清单 41 文件 / 3,855 行；结果发现 18 条。

| 文件 | 行数 | 覆盖范围 | 状态 | 检查要点 |
|---|---:|---|---|---|
| `.github/workflows/ci.yml` | 167 | 1–166 | covered | CI 步骤：audit/lint/manifest/geometry/跨仓/Python 测试组/音频 E2E/前端构建与 test:client；核对测试覆盖与步骤描述 |
| `docs/animation-architecture.md` | 518 | 1–517 | covered | 动画层栈设计、不变量、验收阈值；核对函数/模块/阈值与当前代码及 fixture |
| `docs/architecture.md` | 477 | 1–476 | covered | 系统架构、目录、状态机、lane、动作与上下文契约；核对实现细节与 prompt 注入 |
| `docs/audio-e2e.md` | 166 | 1–165 | covered | 音频 E2E 场景与 CI 口径；核对 tests/e2e/scenarios 与 runner |
| `docs/audio-pipeline.md` | 145 | 1–144 | covered | 上下行链路、前处理、配置默认与自测命令；核对 app/config、mic/enhance/vad |
| `docs/avatar-onboarding.md` | 103 | 1–102 | covered | 模型接入契约、分级、身高归一与验证脚本；核对 avatar-contract/presets/studio-avatar |
| `docs/prep-pack.md` | 127 | 1–126 | covered | 本场包文件、开播顺序、prompt 模块、热词与页面入口；核对 pack/distill/compose/hotwords 与前端 |
| `docs/rtc-protocol.md` | 511 | 1–510 | covered | v6 协议事件、模式、委托 pull、clock 与编码协商；核对 config/protocol/adapters |
| `frontend/README.md` | 32 | 1–31 | covered | 三页入口、dev/build/test 命令与目录说明；核对 package.json、vite 配置与入口文件 |
| `frontend/package.json` | 28 | 1–27 | covered | scripts/依赖；核对 test:client 脚本与 29 个 .cjs 测试 |
| `frontend/tsconfig.app.json` | 18 | 1–17 | covered | 应用 TS 配置与 include 范围 |
| `frontend/tsconfig.client.json` | 66 | 1–65 | covered | 纯逻辑测试编译清单；核对测试 require 的模块均可由 files/依赖链编译 |
| `frontend/tsconfig.json` | 8 | 1–7 | covered | project references |
| `frontend/tsconfig.node.json` | 24 | 1–23 | covered | vite 配置的 TS 设置 |
| `frontend/vite.config.ts` | 50 | 1–49 | covered | 三页 MPA 入口与 /ws、/__、/media、/static 代理；与 README 对齐 |
| `prompts/personas/README.md` | 53 | 1–52 | covered | 人设接入、_persona_path 约定、_bindings 机器字段；核对 compose.clean_binding 与前端套用按钮 |
| `prompts/personas/dazui.md` | 75 | 1–74 | covered | 大嘴人设 system prompt；核对固定小节与 voice_hint |
| `prompts/personas/laogeng.md` | 75 | 1–74 | covered | 老耿人设 system prompt；核对固定小节与 voice_hint |
| `prompts/personas/laosuan.md` | 75 | 1–74 | covered | 老算人设 system prompt；核对固定小节与 voice_hint |
| `prompts/personas/wenshu.md` | 75 | 1–74 | covered | 文叔人设 system prompt；核对固定小节与 voice_hint |
| `prompts/personas/xiaonao.md` | 75 | 1–74 | covered | 小闹人设 system prompt；核对固定小节与 voice_hint |
| `prompts/roles/director.md` | 37 | 1–36 | covered | 导演 system prompt；核对知识库/只答不问等约束与 director.py 注入 |
| `prompts/roles/host.md` | 71 | 1–70 | covered | 王哥档案 prompt；核对 load_roles 边界替换 |
| `prompts/roles/persona.md` | 104 | 1–103 | covered | 半拍人设 system prompt；核对小节与 skills/hotwords 注入面的关系 |
| `prompts/skills/listen.md` | 10 | 1–9 | covered | 聆听 skill prompt；核对 skills_for 谓词 |
| `prompts/skills/muted.md` | 4 | 1–3 | covered | 静音 skill prompt |
| `prompts/skills/translate.md` | 4 | 1–3 | covered | 翻译 skill prompt；对照新 listen/translate lane 的提示词来源 |
| `prompts/skills/watching.md` | 4 | 1–3 | covered | 观看 skill prompt |
| `prompts/tasks/director_answer.md` | 34 | 1–33 | covered | 导演暗线任务 prompt；核对 {task}/{kb}/{context} 与知识库标签 |
| `prompts/tasks/director_describe_image.md` | 5 | 1–4 | covered | 图片描述任务 prompt；核对占位符注入 |
| `prompts/tasks/director_motion.md` | 52 | 1–51 | covered | 动作导演 prompt；核对 cue 契约、wait/face/focus 与 motion.normalize_cue |
| `prompts/tasks/director_prep.md` | 44 | 1–43 | covered | 准备阶段导演 prompt；核对四节模板、热词三段格式与 pack 解析器 |
| `prompts/tasks/distill_brief.md` | 49 | 1–48 | covered | 开播前 brief 八节模板；核对 pack.split_all 与 prepared.parse_lines |
| `prompts/tasks/distill_summary.md` | 19 | 1–18 | covered | 下播总结四节模板；核对 distill.summarize_show |
| `prompts/tasks/translate.md` | 6 | 1–5 | covered | 老网关翻译兜底 prompt；核对 _translate_prompt 占位符 |
| `requirements.txt` | 19 | 1–18 | covered | 核心/可选依赖与 libopus 说明；对照 CI 安装项与代码启用条件 |
| `reset.sh` | 78 | 1–77 | covered | reset 清理范围、launcher 重启与 pid 兜底；核对头注释 |
| `shared/capabilities.json` | 17 | 1–16 | covered | 前端/后端共享几何与 cue 上限；核对 app/turn/capabilities、studio-capabilities、geometry 测试 |
| `tools/lint-baseline.json` | 233 | 1–232 | covered | lint_gate 冻结基线；只读比对当前文件/函数/except-pass 均未超基线 |
| `tools/rocketbox/README.md` | 67 | 1–66 | covered | Rocketbox 转换流水线、分级与限制；核对 convert3.html、仓库 GLB 与 avatar-onboarding 文档 |
| `tools/rocketbox/convert3.html` | 130 | 1–129 | covered | FBX→GLB 页面脚本；核对 BONES/MORPHS、根节点 Armature/0.01 缩放与 avatar-onboarding 契约 |

| 编号 | 严重度 | 位置 | 摘要 | 处置 |
|---|---:|---|---|---|
| M4-D1-01 | P2 | `docs/rtc-protocol.md:237` | 文档仍称 Live 默认请求 features 含 hold，实际配置默认显式移除 hold | 已修（文档/配置对齐） |
| M4-D1-02 | P2 | `prompts/personas/README.md:36` | 人设卡绑定格式仍声明体型/肤色/服装，代码只接收 avatar.model | 已修（文档/配置对齐） |
| M4-D1-03 | P2 | `docs/rtc-protocol.md:268` | 120s 超时后「发 assist.canceled、DSH 继续跑并写回 research」与 pull 契约及当前处理矛盾 | 已修（文档/配置对齐） |
| M4-D1-04 | P3 | `docs/prep-pack.md:104` | 准备页 / 的热词条 UI 描述已过期：当前前端没有任何 /__hotwords 调用 | 已修（文档/配置对齐） |
| M4-D1-05 | P3 | `docs/prep-pack.md:70` | prompt 模块表把 knowledge 与 research 混成【本轮资料】且预算写成 1.8k | 已修（文档/配置对齐） |
| M4-D1-06 | P3 | `docs/prep-pack.md:36` | pack.json 示例与文件表漏掉 prepared/tradeoffs 两个当前字段/产物 | 已修（文档/配置对齐） |
| M4-D1-07 | P3 | `docs/audio-e2e.md:139` | 缺口仍写丢帧/重帧，场景表漏 engine_stall，L1 实际 10 条而非 9 条 | 已修（文档/配置对齐） |
| M4-D1-08 | P3 | `docs/audio-pipeline.md:140` | VAD 自测命令缺少必填 --wav，照文档执行会直接 argparse 报错 | 已修（文档/配置对齐） |
| M4-D1-09 | P3 | `docs/architecture.md:439` | 引用的 _PULL_MAX=8 在当前代码中不存在 | 已修（文档/配置对齐） |
| M4-D1-10 | P3 | `docs/architecture.md:84` | 重连补报 done 漏了「尚未被 fetch 取回」条件 | 已修（文档/配置对齐） |
| M4-D1-11 | P3 | `docs/architecture.md:194` | 动作拒绝条件不全：没有舞台/控制台接收方时也会 503 no-client | 已修（文档/配置对齐） |
| M4-D1-12 | P3 | `docs/architecture.md:300` | 端到端链路仍写 WS 帧 640B / 音频 24k，与当前 v2 帧头和默认 Opus 不符 | 已修（文档/配置对齐） |
| M4-D1-13 | P3 | `docs/animation-architecture.md:483` | clipcal 标定仍写成待办 S5，实际已落地并在运行期使用 | 已修（文档/配置对齐） |
| M4-D1-14 | P3 | `docs/animation-architecture.md:417` | golden 快照文档实测均值区间与 fixture 不一致 | 已修（文档/配置对齐） |
| M4-D1-15 | P3 | `tools/rocketbox/README.md:13` | README 正文混入 10\|/20\|/30\| 行号前缀，命令示例被污染 | 已修（文档/配置对齐） |
| M4-D1-16 | P3 | `tools/rocketbox/README.md:4` | 「产物不入库」与仓库现状不符：110 个 Rocketbox GLB 已被跟踪 | 已修（文档/配置对齐） |
| M4-D1-17 | P3 | `prompts/tasks/director_prep.md:17` | 热词输出格式缺权重字段，与解析器/文档 schema 不一致 | 已修（文档/配置对齐） |
| M4-D1-18 | P3 | `.github/workflows/ci.yml:117` | CI 步骤名写 mock 9 场景，实际 mock/l1 有 10 个场景 | 已修（文档/配置对齐） |

批次备注：严格只读：未修改任何生产/测试/文档文件，未运行测试或应用，未访问 8765，未读 .env/.private。41 个分配文件全部用 read 逐行读完，实际合计 3814 行（分配单每项行数均为实际 +1，疑为计数口径，本结果按实际行号/总行数记录）。已先读 docs/milestones.md 并对照 F-001..F-045，未重复已有项；本批未发现 P0/P1。CI 审计：test_loop_manifest 显示 69 个 test_*.py 中 63 个进 CI、6 个按理由豁免；M4 列出的 P1 回归（test_motion/test_engine/test_flow/test_studio_route/test_client.cjs 等）都在 CI 中，未发现必需测试缺门。补充观察：CI 未安装 libopus/onnxruntime，test_opus_rtc 的编码用例与 test_vad 的 silero cadence 按自身逻辑跳过（属于现有显式降级路径，未计为 finding）；lint-baseline 与当前源码的文件/函数/except-pass 基线比对无新增违约。docs/architecture.md:378「turn_state 只有三个值」与 B2 已报的 awaiting 行为发现重叠，未在本批重复记 finding。

