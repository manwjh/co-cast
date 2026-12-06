# -*- coding: utf-8 -*-
"""
一条连接的回合状态与上行缓冲。

这里只放「状态 + 门控判定」，不放引擎 / 网络 / 状态文件逻辑。
"""

from __future__ import annotations

import asyncio
import time

from app.audio.mic import MicIngest
from app.audio.peaks import PeakRing
from app.audio.pushtap import PushTap


class Session:
    """一条连接的状态。

    门控只靠一个事实：她说话时麦克风不听（所以不需要回声消除）。
    想插话按控制台上的「打断」，由服务端 cancel 事件终止。
    信号处理不参与判断，只有一个布尔量。
    """

    def __init__(self):
        self.cid = 0                 # 连接号：日志和 /__health 用它区分是哪一页
        self.speaking = False        # 她正在出声（v5 全双工：不等同于闭麦）
        self.cut = False             # 刚被打断：这一轮剩下的音频全部丢弃
        # 播放时钟：给 cancel.played_ms 用。
        # play_started_at = 本轮第一次出声；play_deadline = 客户端报的队尾。
        self.play_started_at = 0.0
        self.play_deadline = 0.0
        # 最近一次算得出来的播放位置。客户端回报播放结束/这一轮结束时，
        # 播放时钟会被清零；cancel 仍然要带一个「听到了哪里」的数，
        # 否则服务端只能按 server_sent 截断（会把没播出的也算进去）。
        self.last_played_ms = 0
        # 一轮的显式状态：listening → waiting（已发 finish_audio）→
        # responding（response.created/音频）→ listening。
        # 麦克风只在 listening 收；trigger 的 owner 也由这个状态机保证唯一。
        self.turn_state = "listening"
        # protocol v2 答案生命周期（/__health 和日志用）
        self.audio_started_at = 0.0
        self.audio_end_ms = 0
        self.dropped_input_ms = 0
        # 最近一次 cancel 的服务端回执（response.canceled 字段）
        self.cancel_requested_ms = None
        self.cancel_estimate_ms = None
        self.cancel_buffered_ms = None
        self.cancel_clamped = False
        self.rtc_q = None            # 常开流的送音队列
        self.rtc_stop = False        # 被 replaced 接管：本页不再自动重连
        self.tr_q = None             # 翻译会话的送音队列（转录/翻译模式）
        self.tr_engine = None        # 翻译会话
        self._send_lock = None            # 常开流和别的写手共用同一个 socket（惰性建）
        self.engine = None           # 当前正在回答的引擎；打断时要 cancel 它
        self.mode = "talk"           # talk / external / silent
        self.subtitle_ext = True     # 外部音源的字幕
        # 上行的唯一入口：拆帧头、体检、留证。按连接隔离，不跨页共享 ——
        # 共享的环会被第二个标签页/重连重叠污染，证据不可信。
        self.mic = MicIngest()
        # 下行波形环：每发出去一块音频就记 20ms 峰值，观测台画「她在说什么」。
        # 和上行分开存 —— 两条流同时有声音才是异常（回声），混在一起就看不出来。
        self.down_peaks = PeakRing(12.0)
        # 最近 30 秒真正入队送给引擎的 PCM + 逐帧来源（gate_zero 等）。
        self.push_tap = PushTap(30.0)
        self.session_phase = ""
        self.pending_tools = 0
        # 直播阶段的文字输入：ws 收到后入队，由 rtc_loop 串行执行
        # “cancel → 切 text → text+finish_text → 切回 audio”。
        self._text_q = None               # 文字输入队列（惰性建）
        self.mic_device = ""          # 浏览器报上来的麦克风设备名（查虚拟声卡用）
        self.mic_gain_db = None       # 客户端增益级当前倍率（dB），诊断电平问题用
        # 客户端电平链路观测（dBFS）：raw=采集（48k，已过浏览器 AEC/NS）、
        # up=降采样后的 16k、spk=下行播放；都不含服务端 AGC。
        # 观测台靠这三条 + 服务端收包/前处理后电平做全链路对照。
        self.client_raw_dbfs = None
        self.client_up_dbfs = None
        self.spk_dbfs = None
        # 上行送引擎的账本：收到多少帧、送出去多少、丢了多少、门掉多少。
        # 「没转写」时先看这几个数，才能分清是没送到还是引擎没回话。
        self.up_pushed = 0            # 真正 push 给引擎的帧数
        self.up_drops = 0             # 队列满被丢的帧数（静默丢帧最难查）
        self.up_gated = 0             # 她说话时按设计丢掉的帧（不是故障）
        self.up_gated_noise = 0       # 静音门控填零的帧数（底噪被压掉，防「幽灵」）
        self.up_last_push = 0.0       # 最后一次 push 的时刻（monotonic）
        self.last_voice = 0.0         # 最后一次检测到人声/有效声音的时刻（monotonic）。
                                      # 用于「主动续期」：空闲超时且无人声才重连，
                                      # 绝不在说话瞬间断流。
        self.eng_events = 0           # 引擎回的事件总数（含超时以外的任何事件）
        self.eng_last_name = ""       # 最近一个事件名
        self.eng_last_at = 0.0        # 最近一个事件的时刻
        # 上行前处理（默认开）。**必须每条连接一个实例**：它自带噪声底和
        # 增益历史，跨连接共用等于把别人的房间噪声当自己的。
        self.enhancer = None
        # 浏览器标签页的稳定 id：同一页重连时接管 leader，而不是当第二页静音。
        self.client_id = ""
        self.client_caps = {}         # 浏览器实际授予的 AEC/NS/AGC
        self.vad_requested = ""       # 配置里写的 VAD 后端
        self.vad_actual = "energy"    # 本进程实际跑的后端（/__health 归因）
        self.vad_hop_ms = None        # 实际 VAD 每个判决的毫秒数（32/20）
        # 帧级静音门：和谱域门控分开记账，按连接隔离。
        self.noise_gate = None

    # --- 惰性 asyncio 原语 ---
    # asyncio.Lock / Queue 在 Python 3.9 构造时就绑定当前事件循环，在事件
    # 循环外（比如纯逻辑自测直接 `Session()`）创建会抛 RuntimeError。改成
    # 首次访问时才在调用方的运行循环里创建，Session 本身不再要求事件循环。
    @property
    def send_lock(self) -> asyncio.Lock:
        lock = self._send_lock
        if lock is None:
            lock = asyncio.Lock()
            self._send_lock = lock
        return lock

    @property
    def text_q(self) -> asyncio.Queue:
        q = self._text_q
        if q is None:
            q = asyncio.Queue()
            self._text_q = q
        return q

    # --- 门控 ---
    #
    # 两个布尔量：
    #   speaking  她正在说话 → 麦克风不听
    #   cut       刚被打断 → 这一轮剩下的下行音频全部丢弃
    def begin_turn(self):
        """服务端开轮（session.state responding / response.created）：进入 waiting。

        新轮开始必须关掉上一轮的「丢尾音」闸门。``cut`` 只用来挡住客户端
        自己发起 cancel 之后、服务端确认之前仍在路上的旧轮音频；服务端既然
        已经开了新的一轮，之后到达的音频就都是新轮的。忘了复位会让新轮的
        每个 AudioChunk 被 rtc_loop 当旧轮尾音丢掉 —— 页面上有字、没有声音。
        """
        self.turn_state = "waiting"
        self.speaking = False
        self.cut = False
        self.last_played_ms = 0

    def mark_responding(self):
        """引擎确认 response.created / 开始出音频。"""
        self.turn_state = "responding"

    def end_turn(self):
        """响应终止（done/canceled/超时/打断）：回到 listening。"""
        p = self.played_ms()
        if p is not None:
            self.last_played_ms = p
        self.turn_state = "listening"
        self.speaking = False
        self.play_started_at = 0.0
        self.play_deadline = 0.0

    def busy(self):
        """引擎侧是否还占着这一轮（waiting/responding）。"""
        return self.turn_state != "listening"

    def play_start(self, ms=None):
        now = time.monotonic()
        if not self.speaking:
            # 第一次出声才记起点；后续每 300ms 的心跳只刷新队尾。
            self.play_started_at = now
        self.speaking = True
        try:
            ms = int(ms or 0)
        except (TypeError, ValueError):
            ms = 0
        if ms > 0:
            self.play_deadline = now + ms / 1000.0

    def play_end(self):
        """本轮播放结束（正常收尾、打断或异常）：立刻清零播放时钟。"""
        p = self.played_ms()
        if p is not None:
            self.last_played_ms = p
        self.speaking = False
        self.play_started_at = 0.0
        self.play_deadline = 0.0

    def played_ms(self):
        """本轮已实际播放的毫秒数（估算）；没有可靠起点时返回 None。

        played = 从第一次出声到现在 - 客户端报的队尾剩余。
        服务端只在拿不到浏览器上报值时用这个兜底；protocol v2 的
        `cancel.played_ms` 优先用浏览器自己的播放时钟。
        """
        if not self.play_started_at:
            return None
        now = time.monotonic()
        remaining = max(0.0, self.play_deadline - now)
        played = max(0.0, (now - self.play_started_at) - remaining)
        return int(round(played * 1000.0))

    def played_or_last(self):
        """cancel 用的播放位置：算不出来时退回最后的已知值。

        服务端对 played_ms 的语义是「用户真正听到了多少」；没有可靠起点时
        返回 0 比省略更强：省略会让服务端按 server_sent 截断，把还没播出的
        部分也算进已播。
        """
        p = self.played_ms()
        if p is not None:
            self.last_played_ms = p
            return p
        return int(self.last_played_ms or 0)

    def gated(self):
        """麦克风是否应被闭住（她正在出声）。"""
        return getattr(self, "speaking", False)
