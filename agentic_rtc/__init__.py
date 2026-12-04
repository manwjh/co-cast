"""/rtc 智能对话引擎的可替换实现层（agentic RTC）。

`/rtc` 不是纯语音引擎，而是把 ASR→LLM→TTS 编排成「听—想—说」的
**云端端到端智能语音服务**（组合虚拟模型，LLM 是决策核心）。

应用层只依赖两个纯接口模块，永远不 import 厂商 SDK：
  - `agentic_rtc.ports`     引擎端口协议（VoiceEngine / Mode / Capabilities / 事件流）
  - `agentic_rtc.protocol`  /rtc wire 协议真源（事件名 / finish code / features / 相位）

换模型 = 新写一个 adapter + 改一行配置（`agentic_rtc/registry.py`），上层不动。

纯本地音频 DSP（上行前处理 / VAD / 波形）不属于 RTC agent 抽象，
已经收进 `app/audio/`（enhance / mic / vad / peaks / pushtap / dsp）。
"""
