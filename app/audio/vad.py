# -*- coding: utf-8 -*-
"""
语音端点检测（VAD）：把 PCM 流变成「说没说完」的判定。

解耦成两层，换模型只换第一层，端点语义不变：

  FrameVad      —— 逐帧判定「这一帧是不是人声」
                   · SileroVad（onnxruntime 神经网络，主）
                   · EnergyVad（numpy RMS + 噪声底追踪，无 onnxruntime 时的兜底）
  TurnDetector  —— 把人声帧流变成端点事件（speech_started / speech_stopped）

音频是**实时透传**的，VAD 不缓冲、不重放，只负责在静音超过
``min_silence_ms`` 时给出「说完」信号。端点事件由上层决定怎么用（扣扳机 /
兜底断句），这里不掺和任何引擎或协议。
"""

from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass, replace
from typing import List, Optional, Protocol, runtime_checkable

import numpy as np

# 处理帧长 20ms：16kHz 下 320 样本（energy 用的就是它）。但 silero 原生
# 512 样本 = 32ms，所以迟滞必须按各后端的 hop_ms 换算，不能一律按 20ms。
FRAME_MS = 20
SR = 16000
FRAME_SAMPLES = SR * FRAME_MS // 1000  # 320

# Silero ONNX 模型默认缓存位置，以及官方下载地址。
_MODEL_DIR = os.path.expanduser("~/.cache/silero-vad")
_MODEL_URL = (
    "https://github.com/snakers4/silero-vad/raw/master/"
    "src/silero_vad/data/silero_vad.onnx"
)
# 模型实际约 2MB；给足余量，但拒绝无限大的响应体。
_MODEL_MAX_BYTES = 20 * 1024 * 1024


@dataclass
class VadConfig:
    """端点判定参数。

    `hop_ms` 是**当前 FrameVad 每个布尔判决覆盖的毫秒数**：energy 20ms、
    silero 32ms（512 样本）。`min_*_frames` 必须按这个 hop 换算，不能
    一律按 20ms 算 —— 否则 silero 路径的 550ms 实际会变成 896ms。
    `TurnDetector` 会按 frame_vad.hop_ms 自动覆盖这个字段。
    """

    threshold: float = 0.5           # 语音概率阈值（Silero 用；Energy 忽略）
    min_speech_ms: int = 100         # 连续多少毫秒判语音才 speech_started
    min_silence_ms: int = 550        # 连续多少毫秒静音才 speech_stopped
    max_speech_s: float = 20.0       # 单段语音上限，超过强制断句
    hop_ms: int = FRAME_MS           # 每个布尔判决的时长；由实际后端决定

    @property
    def min_speech_frames(self) -> int:
        return max(1, math.ceil(self.min_speech_ms / self.hop_ms))

    @property
    def min_silence_frames(self) -> int:
        return max(1, math.ceil(self.min_silence_ms / self.hop_ms))

    @property
    def max_speech_frames(self) -> int:
        return max(1, int(round(self.max_speech_s * 1000 / self.hop_ms)))


def rms(x: np.ndarray) -> float:
    """归一化 RMS（0~1）。int16 先除以 32768，否则阈值全错。"""
    if x.size == 0:
        return 0.0
    v = x.astype(np.float32)
    if x.dtype == np.int16:
        v /= 32768.0
    return float(np.sqrt(np.mean(np.square(v)) + 1e-12))


@runtime_checkable
class FrameVad(Protocol):
    """逐帧判定。feed 一段 PCM，返回这一段里每个 hop_ms 帧是否为语音。"""

    hop_ms: int

    def feed(self, pcm: bytes, sr: int = SR) -> List[bool]: ...
    def reset(self) -> None: ...


class EnergyVad(FrameVad):
    """RMS 能量 VAD，带电平回滞和慢速噪声底。

    Silero（onnxruntime）不可用时的降级方案。判定：
      · 关闭态：帧 RMS 超过噪声底的 ``attack_ratio`` 倍才开；
      · 打开态：要跌破 ``release_ratio`` 倍才关（避免阈值附近逐帧翻转）。
    噪声底只在**非语音帧**慢速双向跟随；数字静音不训练，并保留可测电平下限。
    已知边界：房间突然变吵时，如果噪声已经被判成语音，底噪不会上抬；
    这时它更适合当兜底，而不是主 VAD。

    ``name``/``hop_ms`` 是给 /__health 和日志用的**实际后端**：配置写
    silero 不等于真的跑上了 silero（onnxruntime/模型缺失会降级）。
    """

    name = "energy"
    hop_ms = FRAME_MS

    def __init__(self, attack_ratio: float = 2.5, release_ratio: float = 1.5,
                 noise_floor: float = 0.0008) -> None:
        self._attack = attack_ratio
        self._release = release_ratio
        self._floor = float(noise_floor)
        self._floor0 = float(noise_floor)   # reset 回到构造时的底噪，不是写死的默认值
        self._speech = False
        self._buf = bytearray()
        self._frame_bytes = FRAME_SAMPLES * 2

    def feed(self, pcm: bytes, sr: int = SR) -> List[bool]:
        if sr != SR:
            pcm = _resample(pcm, sr, SR)
        self._buf.extend(pcm)
        out: List[bool] = []
        while len(self._buf) >= self._frame_bytes:
            raw = bytes(self._buf[: self._frame_bytes])
            del self._buf[: self._frame_bytes]
            a = np.frombuffer(raw, dtype=np.int16)
            level = rms(a)
            # 打开态用更低的 release 阈值，关闭态用 attack：
            # 这就是 release_ratio 真正生效的地方。
            th = self._release if self._speech else self._attack
            speech = level > self._floor * th
            self._speech = speech
            if not speech and level > self._floor0 * 0.1:
                # 非语音帧慢速跟随（可升可降）；数字静音不训练，并留底噪下限。
                self._floor = max(self._floor0 * 0.1, 0.95 * self._floor + 0.05 * level)
            out.append(speech)
        return out

    def reset(self) -> None:
        self._buf.clear()
        self._floor = self._floor0
        self._speech = False


class SileroVad(FrameVad):
    """Silero VAD v5（ONNX，16kHz，512 样本/帧）的流式封装。

    512 样本 = **32ms**，所以每个布尔判决覆盖 32ms；`TurnDetector` 必须
    按 `hop_ms=32` 换算 `min_speech/min_silence`，不能按 20ms 算。
    依赖 onnxruntime + 模型文件，由 ``ensure_silero_model()`` 提供路径。
    """

    name = "silero"
    hop_ms = 32

    def __init__(self, model_path: str, threshold: float = 0.5) -> None:
        import onnxruntime as ort  # 延迟 import：没有它就该降级 energy

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        self._session = ort.InferenceSession(
            model_path, providers=["CPUExecutionProvider"], sess_options=opts
        )
        self._threshold = threshold
        self._buf = bytearray()
        # Silero 状态：state (2,1,128)，context 保留上一帧末尾 64 样本。
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._ctx = np.zeros((1, 64), dtype=np.float32)

    def feed(self, pcm: bytes, sr: int = SR) -> List[bool]:
        if sr != SR:
            pcm = _resample(pcm, sr, SR)
        self._buf.extend(pcm)
        out: List[bool] = []
        chunk_bytes = 512 * 2
        while len(self._buf) >= chunk_bytes:
            raw = bytes(self._buf[:chunk_bytes])
            del self._buf[:chunk_bytes]
            chunk = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            x = np.concatenate([self._ctx, chunk.reshape(1, -1)], axis=1)
            prob, self._state = self._session.run(
                None,
                # onnxruntime 1.16+ 不再接受 numpy 标量（np.int64 会报
                # "Unable to handle object of type numpy.int64"），sr 要传成数组。
                {"input": x, "state": self._state,
                 "sr": np.array(SR, dtype=np.int64)},
            )
            self._ctx = x[:, -64:]
            out.append(float(prob[0][0]) >= self._threshold)
        return out

    def reset(self) -> None:
        self._buf.clear()
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._ctx = np.zeros((1, 64), dtype=np.float32)


def _resample(pcm: bytes, src: int, dst: int) -> bytes:
    """轻量重采样（numpy 线性插值），不依赖 scipy。非整数倍也能用。"""
    if src == dst or not pcm:
        return pcm
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32)
    n = int(round(len(a) * dst / src))
    if n <= 0:
        return b""
    idx = np.linspace(0, len(a) - 1, n)
    y = np.interp(idx, np.arange(len(a)), a)
    return y.astype(np.int16).tobytes()


class TurnDetector:
    """把人声帧流变成端点事件。

    状态机（带迟滞）：
      静默 ──连续 min_speech_frames 帧语音──▶ 说话（发 speech_started）
      说话 ──连续 min_silence_frames 帧静音──▶ 静默（发 speech_stopped）
    两段连续语音之间不足一个静默窗口，不会误判成两句；一次呼吸也不会切碎。
    """

    def __init__(self, frame_vad: FrameVad, config: Optional[VadConfig] = None) -> None:
        self._vad = frame_vad
        cfg = config or VadConfig()
        # 以实际 FrameVad 的 hop 为准：silero 32ms / energy 20ms。
        # 不覆盖的话，550ms 在 silero 路径会变成 28×32=896ms。
        hop = int(getattr(frame_vad, "hop_ms", cfg.hop_ms) or cfg.hop_ms)
        if hop != cfg.hop_ms:
            cfg = replace(cfg, hop_ms=hop)
        self._cfg = cfg
        self._speech = False
        self._speech_run = 0
        self._silence_run = 0
        self._total_speech = 0

    @property
    def hop_ms(self) -> int:
        return self._cfg.hop_ms

    @property
    def min_speech_frames(self) -> int:
        return self._cfg.min_speech_frames

    @property
    def min_silence_frames(self) -> int:
        return self._cfg.min_silence_frames

    @property
    def max_speech_frames(self) -> int:
        return self._cfg.max_speech_frames

    def feed(self, pcm: bytes, sr: int = SR) -> List[str]:
        events: List[str] = []
        for is_speech in self._vad.feed(pcm, sr):
            if is_speech:
                self._speech_run += 1
                self._silence_run = 0
                if self._speech:
                    self._total_speech += 1
            else:
                self._silence_run += 1
                self._speech_run = 0

            if not self._speech:
                if self._speech_run >= self._cfg.min_speech_frames:
                    self._speech = True
                    self._silence_run = 0
                    self._total_speech = 0
                    events.append("speech_started")
            else:
                # 超长强制断句：连续说不停也要给上层一个边界。
                if self._total_speech >= self._cfg.max_speech_frames:
                    self._speech = False
                    self._speech_run = 0
                    self._silence_run = 0
                    self._total_speech = 0
                    events.append("speech_stopped")
                elif self._silence_run >= self._cfg.min_silence_frames:
                    self._speech = False
                    self._speech_run = 0
                    self._total_speech = 0
                    events.append("speech_stopped")
        return events

    @property
    def in_speech(self) -> bool:
        return self._speech

    @property
    def backend(self) -> str:
        """实际在跑的后端（silero / energy），不是配置里写的那个。"""
        return getattr(self._vad, "name", "energy")

    def reset(self) -> None:
        self._vad.reset()
        self._speech = False
        self._speech_run = 0
        self._silence_run = 0
        self._total_speech = 0


def ensure_silero_model() -> Optional[str]:
    """返回本地 silero_vad.onnx 路径；没有就下载，失败返回 None。

    不会抛异常：上层拿到 None 就降级 EnergyVad。下载写临时文件、校验大小后
    再原子改名，中途失败不会留下半截模型被当成可用文件。

    模型未缓存时这里是同步下载（最长约 5s）。调用点都在事件循环里，由
    server.py 启动阶段用 run_in_executor 预热 resolve_backend()，第一条
    连接时命中已解析结果或本地文件。失败负缓存 30 分钟，避免每个新会话
    都重试一次（阻塞的）下载。
    """
    import tempfile
    try:
        os.makedirs(_MODEL_DIR, exist_ok=True)
        path = os.path.join(_MODEL_DIR, "silero_vad.onnx")
        if os.path.exists(path) and os.path.getsize(path) > 1024:
            return path
        stamp = os.path.join(_MODEL_DIR, ".unavailable")
        if os.path.exists(stamp) and time.time() - os.path.getmtime(stamp) < 1800.0:
            return None
        import urllib.request

        req = urllib.request.Request(_MODEL_URL, headers={"User-Agent": "xknot"})
        fd, tmp = tempfile.mkstemp(dir=_MODEL_DIR, suffix=".part")
        os.close(fd)
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                data = resp.read(_MODEL_MAX_BYTES + 1)
            if len(data) > _MODEL_MAX_BYTES:
                raise ValueError("silero 模型超过 %d 字节" % _MODEL_MAX_BYTES)
            if len(data) <= 1024:
                raise ValueError("模型文件不完整")
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
            return path
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    except Exception:
        try:
            with open(os.path.join(_MODEL_DIR, ".unavailable"), "w") as f:
                f.write("unavailable")
        except Exception:
            pass
        return None


# 本进程实际能用的后端。每条连接会建 1~2 个 VAD；如果每个实例各自尝试
# silero、各自降级，就会出现「门控用 silero、端点用 energy」的错位。
# 这里只解析一次，后面所有 build_detector 都用同一个结果。
_RESOLVED: dict = {}


def resolve_backend(requested: Optional[str]) -> str:
    """把请求的后端解析成本进程实际能用的后端（silero / energy），并缓存。"""
    name = (requested or "").strip().lower()
    if name != "silero":
        return "energy"
    if name in _RESOLVED:
        return _RESOLVED[name]
    model = ensure_silero_model()
    if not model:
        _RESOLVED[name] = "energy"
        return "energy"
    try:
        # 探一次构造：模型文件在、但 onnxruntime 不可用 / 模型版本不匹配时，
        # 只有真正建 session 才会暴露。探完的实例丢给 GC，真正用的再建。
        SileroVad(model)
        _RESOLVED[name] = "silero"
    except Exception:
        _RESOLVED[name] = "energy"
    return _RESOLVED[name]


def build_detector(config: Optional[VadConfig] = None,
                   backend: Optional[str] = None) -> TurnDetector:
    """按配置建一个端点检测器；backend 不是 silero（或不可用）就落到 energy。"""
    cfg = config or VadConfig()
    from app.config import cfg as _app_cfg
    requested = backend or _app_cfg.vad_backend
    actual = resolve_backend(requested)
    frame_vad: Optional[FrameVad] = None
    if actual == "silero":
        model = ensure_silero_model()
        if model:
            try:
                frame_vad = SileroVad(model, threshold=cfg.threshold)
            except Exception:
                _RESOLVED["silero"] = "energy"
                frame_vad = None
    if frame_vad is None:
        frame_vad = EnergyVad()
    return TurnDetector(frame_vad, cfg)
