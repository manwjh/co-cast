# -*- coding: utf-8 -*-
"""
麦克风前处理：人声检测 + 人声剥离，把干净的声音交给 ASR。

一条链、两件事，逐 20ms 帧流式跑，**完整帧进出严格等长**（不足一帧的
尾巴留在内部 buffer，下一次调用补齐；不是任意字节数立刻等长）：

    人声检测（app.audio.vad 的 TurnDetector）  决定「这会儿该不该让人声过去」
    人声剥离（谱域 Wiener 抑制）            把稳态噪声/持续背景音压下去

为什么不是 Demucs / MDX 那类分离模型：ASR 这条链路是实时透传的 ——
浏览器 20ms 一帧推上来，就 20ms 一帧推给引擎。离线分离模型一轮要
几百毫秒到几秒，插不进这条管道，插进去就是整场延迟多一个数量级。
本地实时能跑的路子只有「谱域抑制 + 门控」这一档：

  · 稳态噪声（风扇、空调、电流声、房间底噪）→ 压得最狠
  · 持续背景音乐 → 谱减能抠掉一部分，抠不干净
  · 突然的旁人说话 → 无解，只能靠闭麦/打断（这不是降噪问题，是分离问题）

三条硬约束：
  1 检测看**原始信号**。如果看处理后的，门一关静音更静，VAD 更确认静音，
    自我强化就再也开不回来。
  2 完整 20ms 帧必须一进一出相等，否则引擎的实时节奏被打乱；不足一帧的
    尾巴由内部 buffer 补齐，不能假设任意输入都立刻等长。
  3 起音不能等 VAD。VAD 判到「说了 100ms」才敢开门，头一个字就被削了；
    所以在链里加一道「能量陡升」的即时预判，起音当帧就开门。

默认开：`AUDIO_ENHANCE=spectral`；设成 `off` 只关这一层（谱减/AGC/门控），
帧级静音门（`NOISE_GATE_DB`）仍会生效 —— 要彻底透传得把它也设到 -120。

离线跑一遍同一套算法（拿 .private/last-mic.wav 做 A/B）：

    python3 -m app.audio.enhance --in .private/last-mic.wav --out /tmp/clean.wav
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Optional

import numpy as np

from app.audio.vad import FRAME_MS, SR, build_detector, rms

HOP = SR * FRAME_MS // 1000        # 320 样本 = 20ms，和上行帧严格对齐
HOP_BYTES = HOP * 2

# 起手取噪声底的帧数（15 帧 = 300ms）。这期间取逐 bin 最小值，
# 避免"一开麦就说话"时把人声固化成噪声底。
INIT_FRAMES = 15


@dataclass
class EnhanceConfig:
    """前处理参数。默认值偏保守：宁可少压，不可削掉人声。"""

    spectral: bool = True        # 谱域抑制（人声剥离）
    gate: bool = True            # 门控：非人声段整体压低
    silence_gain: float = 0.15   # 非人声段保留多少（-16dB）。0 会出咔哒声
    over_sub: float = 1.6        # 过减因子。越大越干净，也越容易伤人声
    gain_floor: float = 0.08     # 谱域增益下限（-22dB），防音乐噪声
    noise_adapt: float = 0.06    # 噪声底跟随速度（非人声帧）
    smooth: float = 0.7          # 增益跨帧平滑，压「水声」
    rise_ratio: float = 3.5      # 能量陡升判据：高于噪声底多少倍算起音
    hangover_ms: int = 200       # 人声结束后门再开多久，别削尾音
    min_speech_ms: int = 100     # 和 VAD 同一套语义
    min_silence_ms: int = 550
    agc: bool = True             # 上行软件 AGC（VAD 后、谱减前）。关掉 = 原样透传增益


class Agc:
    """上行软件 AGC（移植自浏览器 voice-client 的 makeAgc）。

    只在「VAD 判为人声」时抬增益、静音时缓慢回落——这就是
    「VAD 放 AGC 前」：底噪永远不会被放大成人声。增益只放大（≥1）、
    上限 30 dB、限速滑动，和目标电平 -20 dBFS 保持同一套语义。

    参数和浏览器版逐字对齐（AGC_TARGET/MAX/FLOOR/STEP），换位置
    不换行为，方便对照。
    """

    TARGET = 0.1     # -20 dBFS
    MAX_GAIN = 31.6  # 30 dB
    FLOOR = 0.0018   # 约 -55 dBFS
    # 线性增益步进/帧。unity 处约 0.07 dB/帧；增益越高，同样的线性步进
    # 对应的 dB 越小（1→10 在 -40dBFS 下约 1126 帧 = 22.5s）。
    STEP = 0.008

    def __init__(self) -> None:
        self.env = 0.0
        self.gain = 1.0

    def apply(self, x: np.ndarray, speech: bool) -> np.ndarray:
        """x：HOP 个 float32 样本（-1~1）。返回放大后的副本，不就地改。"""
        level = float(np.sqrt(np.mean(np.square(x)) + 1e-12))
        if speech:
            # 人声：正常跟踪包络、逼近目标增益。
            self.env = level if level > self.env else self.env * 0.995 + level * 0.005
            if self.env > self.FLOOR:
                want = min(self.MAX_GAIN, max(1.0, self.TARGET / self.env))
                d = want - self.gain
                self.gain += min(d, self.STEP) if d > 0 else max(d, -self.STEP)
                if self.gain < 1.0:
                    self.gain = 1.0
                elif self.gain > self.MAX_GAIN:
                    self.gain = self.MAX_GAIN
        else:
            # 静音：增益缓慢回落，别把房间底噪长期放大成「人声」。
            self.gain = max(1.0, self.gain * 0.999)
            self.env = self.env * 0.99
        if self.gain <= 1.0:
            return x
        return x * self.gain

    @property
    def db(self) -> float:
        return 20.0 * math.log10(self.gain)

    def reset(self) -> None:
        self.env = 0.0
        self.gain = 1.0


class SpectralGate:
    """逐 20ms 帧的谱域抑制 + 门控，50% 重叠 OLA，延迟固定一帧。

    窗口 640 = 2×HOP，Hann 在 50% 重叠下相加为 1，所以增益全 1 时能逐样本
    还原（实测误差 < 1e-3）。这里再除一次解析归一化向量，把对称 Hann 的
    那点涟漪也消掉，保证「不处理就是透传」这条底线真的成立。
    """

    def __init__(self, config: Optional[EnhanceConfig] = None) -> None:
        self._cfg = config or EnhanceConfig()
        self._win = np.hanning(HOP * 2).astype(np.float32)   # 640 点
        # 输出第 n 个样本由「本帧前半窗」+「上一帧后半窗」叠加而成
        self._norm = (self._win[:HOP] + self._win[HOP:]).astype(np.float32)
        self._norm = np.maximum(self._norm, 1e-3)
        self._prev = np.zeros(HOP, dtype=np.float32)         # 上一帧原始音频
        self._tail = np.zeros(HOP, dtype=np.float32)         # 上一帧后半段输出
        self._noise: Optional[np.ndarray] = None
        self._init_left = 0                                       # 起手取最小值还剩几帧
        self._gain = np.ones(HOP + 1, dtype=np.float32)      # rfft(640) → 321 点
        self._gate_level = self._cfg.silence_gain if self._cfg.gate else 1.0
        hop_ms = FRAME_MS
        self._attack = 1.0 - float(np.exp(-hop_ms / 10.0))
        self._release = 1.0 - float(np.exp(-hop_ms / 120.0))
        self._silence_target = self._cfg.silence_gain if self._cfg.gate else 1.0

    def process(self, x: np.ndarray, speech: bool) -> np.ndarray:
        """x：HOP 个 float32 样本（-1~1）。speech：这一段算不算人声。"""
        cfg = self._cfg
        frame = np.concatenate([self._prev, x]) * self._win
        spec = np.fft.rfft(frame)
        power = (spec.real * spec.real + spec.imag * spec.imag).astype(np.float32)

        if self._noise is None:
            # 第一帧就当噪声底：刚开麦那一下不能凭一帧"人声"把底定死
            self._noise = power.copy()
            self._init_left = INIT_FRAMES
        elif self._init_left > 0:
            # 起手期间只取**逐 bin 最小值**，不跟随均值。
            # 否则"一开麦就说话"时，那人声的第一帧会被固化成噪声底，
            # 接下来整句都被当成噪声压掉（实测 -7.8 dB，人声明显发闷）。
            self._init_left -= 1
            self._noise = np.minimum(self._noise, power)
        elif not speech:
            a = cfg.noise_adapt
            self._noise = (1.0 - a) * self._noise + a * power
        else:
            # 人声段：噪声底只许极慢上抬，且绝不超过当前功率，
            # 避免一句长话把底噪永久抬高（那会把人声也削掉）
            self._noise = np.minimum(self._noise * 1.002, power)

        if cfg.spectral:
            snr = power / (self._noise + 1e-9)
            g = 1.0 - cfg.over_sub / np.maximum(snr, 1e-3)
            g = np.clip(g, cfg.gain_floor, 1.0)
            # 频率方向三点平滑 + 跨帧平滑，压掉「音乐噪声」
            g = 0.25 * np.roll(g, 1) + 0.5 * g + 0.25 * np.roll(g, -1)
            self._gain = cfg.smooth * self._gain + (1.0 - cfg.smooth) * g
        gain = self._gain if cfg.spectral else 1.0

        target = 1.0 if speech else self._silence_target
        coef = self._attack if target > self._gate_level else self._release
        self._gate_level += coef * (target - self._gate_level)

        y = np.fft.irfft(spec * gain * self._gate_level, HOP * 2).astype(np.float32)
        out = (y[:HOP] + self._tail) / self._norm
        self._tail = y[HOP:]
        self._prev = x
        return out

    def reset(self) -> None:
        self._prev = np.zeros(HOP, dtype=np.float32)
        self._tail = np.zeros(HOP, dtype=np.float32)
        self._noise = None
        self._init_left = 0
        self._gain = np.ones(HOP + 1, dtype=np.float32)
        self._gate_level = self._silence_target


class VoiceChain:
    """人声检测 + 人声剥离的流式前处理链。

    `process()` 收 16k 单声道 int16 PCM。**完整 20ms 帧**按帧 1:1 输出；
    不足一帧的尾巴留在内部 buffer，下一次调用补齐。首帧就有输出（左半窗
    补零），所以不会因为"等一帧"让引擎少收一帧。

    检测器是独立实例，不和端点判定那个共用状态：端点要快（谁是主判），
    这里要稳（宁漏不误杀），两套迟滞参数本来就该分开。
    """

    def __init__(self, config: Optional[EnhanceConfig] = None,
                 backend: Optional[str] = None) -> None:
        self._cfg = config or EnhanceConfig()
        from app.audio.vad import VadConfig
        vc = VadConfig(min_speech_ms=self._cfg.min_speech_ms,
                       min_silence_ms=self._cfg.min_silence_ms)
        self._det = build_detector(vc, backend=backend)
        self._gate = SpectralGate(self._cfg)
        self._agc = Agc() if self._cfg.agc else None
        self._agc_on = self._cfg.agc
        self._buf = bytearray()
        self._floor = 0.004              # 噪声底（RMS），起手给个房间底噪量级
        self._hang = 0
        self._frames = 0
        self._gated = 0
        # 输出电平：最近 5 帧（100ms）前处理后 RMS，观测台看「送到引擎的最终电平」。
        # 100ms 窗口（而非 200ms）才能露出音节级包络和门控瞬态。
        self._out_ring: list[float] = []
        self._out_n = 5
        # 最近 5 帧「有没有被门控压掉」：给 SSE 画瞬时占空比。
        # 累计 gated_ratio 只能看趋势，画在 100ms 曲线上是一条几乎不动的斜线。
        self._pass_ring: list[float] = []
        self._pass_n = 5

    @property
    def backend(self) -> str:
        """实际在跑的 VAD 后端（silero / energy），给 /__health 归因用。"""
        return self._det.backend

    @property
    def hop_ms(self) -> int:
        """实际 VAD 每个判决覆盖的毫秒数（silero 32 / energy 20）。"""
        return self._det.hop_ms

    def set_agc(self, on: bool) -> None:
        """运行时切 AGC（控制台开关）。关掉时把增益归 1，下次开重新爬。"""
        self._agc_on = bool(on) and self._agc is not None
        if not self._agc_on and self._agc is not None:
            self._agc.reset()

    @property
    def agc_on(self) -> bool:
        return self._agc_on

    def process(self, pcm: bytes) -> bytes:
        self._buf.extend(pcm)
        out = bytearray()
        cfg = self._cfg
        while len(self._buf) >= HOP_BYTES:
            raw = bytes(self._buf[:HOP_BYTES])
            del self._buf[:HOP_BYTES]
            x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0

            # 端点检测看原始信号：链的输出已经被压过，拿它判会自我强化
            self._det.feed(raw)
            speaking = self._det.in_speech

            level = rms(x)
            if not speaking:
                # 只在非人声帧跟随噪声底，跟随得慢，免得一句话把它抬起来
                self._floor = 0.97 * self._floor + 0.03 * level
            # 起音即时预判：VAD 要攒 100ms 才开口，头一个字等不起
            rise = level > max(self._floor * cfg.rise_ratio, 0.004)

            # 软件 AGC 放在 VAD 之后、谱减之前：用「原始信号上的人声判定」
            # gate 增益（VAD 放 AGC 前）。speaking 是 silero/energy 的端点态，
            # rise 补上句首 100ms 的起音迟滞，二者缺一不可。
            if self._agc_on and self._agc is not None:
                x = self._agc.apply(x, speaking or rise)

            if speaking or rise:
                self._hang = max(1, cfg.hangover_ms // FRAME_MS)
            elif self._hang > 0:
                self._hang -= 1
            passed = speaking or rise or self._hang > 0
            self._pass_ring.append(1.0 if passed else 0.0)
            if len(self._pass_ring) > self._pass_n:
                self._pass_ring.pop(0)

            y = self._gate.process(x, passed)
            out_pcm = np.clip(y * 32768.0, -32768, 32767).astype(np.int16)
            out.extend(out_pcm.tobytes())
            # 前处理后送到引擎的最终电平：和收包电平一比，就知道前处理压掉了多少
            self._out_ring.append(float(rms(out_pcm.astype(np.float32) / 32768.0)))
            if len(self._out_ring) > self._out_n:
                self._out_ring.pop(0)
            self._frames += 1
            if not passed:
                self._gated += 1
        return bytes(out)

    def reset(self) -> None:
        self._gate.reset()
        self._det.reset()
        if self._agc is not None:
            self._agc.reset()
        self._buf.clear()
        self._floor = 0.004
        self._hang = 0
        self._frames = 0
        self._gated = 0
        self._out_ring = []
        self._pass_ring = []

    @property
    def stats(self) -> dict:
        """给 /__health 和日志看：前处理到底压掉了多少帧。"""
        n = max(1, self._frames)
        out = {"frames": self._frames, "gated": self._gated,
               "gated_ratio": round(self._gated / n, 3),
               "floor": round(self._floor, 4),
               "vad": self._det.backend,
               "hop_ms": self._det.hop_ms}
        if self._pass_ring:
            out["gate_now"] = round(1.0 - sum(self._pass_ring) / len(self._pass_ring), 3)
        if self._agc is not None:
            out["agc_db"] = round(self._agc.db, 1)
            out["agc_on"] = self._agc_on
        if self._out_ring:
            r = float(np.mean(self._out_ring))
            out["out_dbfs_now"] = round(20.0 * float(np.log10(max(r, 1e-8))), 1)
        return out


# ---------------------------------------------------------------- 离线 A/B
#
# 保留：要判断"降噪到底有没有用"，只能拿真实录音做 A/B 和看 ASR 结果。

def enhance_pcm(pcm: bytes, config: Optional[EnhanceConfig] = None) -> bytes:
    """把一段 16k 单声道 int16 PCM 整段跑一遍（离线/测试/对比用）。"""
    chain = VoiceChain(config)
    return chain.process(pcm)


def _wav_read(path: str) -> tuple[np.ndarray, int]:
    import wave
    with wave.open(path, "rb") as w:
        sr, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError("只支持 16bit PCM，%s 是 %dbit" % (path, width * 8))
    a = np.frombuffer(raw, dtype=np.int16)
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1).astype(np.int16)
    return a, sr


def _wav_write(path: str, pcm: bytes, sr: int = SR) -> None:
    import wave
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm)


def _resample(a: np.ndarray, src: int, dst: int) -> np.ndarray:
    if src == dst or a.size == 0:
        return a
    n = int(round(len(a) * dst / src))
    idx = np.linspace(0, len(a) - 1, n)
    return np.interp(idx, np.arange(len(a)), a.astype(np.float32)).astype(np.int16)


def main(argv: Optional[list] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(
        prog="app.audio.enhance",
        description="离线跑一遍麦克风前处理（人声检测 + 人声剥离），用来做 A/B")
    ap.add_argument("--in", dest="src", required=True, help="输入 wav（任意采样率）")
    ap.add_argument("--out", dest="dst", required=True, help="输出 wav（16k 单声道）")
    ap.add_argument("--gate", dest="gate", type=int, default=1,
                    help="1=门控开（默认），0=只做谱域抑制")
    ap.add_argument("--silence-gain", dest="silence_gain", type=float, default=0.15,
                    help="非人声段保留比例，默认 0.15（-16dB）")
    ap.add_argument("--over-sub", dest="over_sub", type=float, default=1.6,
                    help="过减因子，默认 1.6；越大越干净也越容易伤人声")
    a = ap.parse_args(argv)

    pcm, sr = _wav_read(a.src)
    pcm = _resample(pcm, sr, SR).tobytes()
    cfg = EnhanceConfig(gate=bool(a.gate), silence_gain=a.silence_gain,
                        over_sub=a.over_sub)
    out = enhance_pcm(pcm, cfg)
    _wav_write(a.dst, out)
    n = len(pcm) / 2 / SR
    print("输入  %s  %0.2fs  %0.1f dBFS" % (a.src, n, _dbfs(pcm)))
    print("输出  %s  %0.2fs  %0.1f dBFS" % (a.dst, n, _dbfs(out)))
    print("差异  %+0.1f dB" % (_dbfs(out) - _dbfs(pcm)))
    return 0


def _dbfs(pcm: bytes) -> float:
    a = np.frombuffer(pcm, dtype=np.int16)
    return 20.0 * float(np.log10(max(rms(a), 1e-6)))


if __name__ == "__main__":
    raise SystemExit(main())
