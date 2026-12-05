"""量一遍：降噪接主链路吃得消吗，效果在哪。

实时链路每 20ms 一帧，所以单帧耗时必须远低于 20ms（还留余量给 ASR/网络）。
只看"能不能跑"不够，还要证明它对**人声**没破坏 —— 谱减最容易犯的错
就是把说话声也啃掉一块，那 ASR 反而更差。

  python3 tools/probe_enhance.py [wav]
"""
import time
import wave
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.audio.enhance import EnhanceConfig, VoiceChain

WAV = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / ".private" / "last-mic.wav")
HOP = 320
HOP_BYTES = HOP * 2


def load(path):
    with wave.open(path, "rb") as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def rms(a):
    a = a.astype(np.float32) / 32768
    return float(np.sqrt((a * a).mean()))


def db(x):
    return 20 * np.log10(max(x, 1e-12))


def bench(backend):
    pcm = load(WAV)
    chain = VoiceChain(EnhanceConfig(), backend=backend)
    frames = [pcm[i:i + HOP] for i in range(0, len(pcm) - HOP + 1, HOP)]
    out, times = [], []
    t0 = time.perf_counter()
    for f in frames:
        t = time.perf_counter()
        out.append(chain.process(f.tobytes()))
        times.append((time.perf_counter() - t) * 1000)
    total = time.perf_counter() - t0
    y = np.frombuffer(b"".join(out), dtype=np.int16)
    x = pcm[:len(y)]
    # 这条链**固定延迟一帧**（320 样本）：输出第 n 帧 = 输入第 n-1 帧。
    # 不对齐就直接比，相关性会掉到地板上。
    if len(y) > HOP:
        x = np.concatenate([np.zeros(HOP, dtype=np.int16), x[:-(HOP)]])
    times = np.array(times)
    audio_s = len(frames) * 0.02
    print("  后端 %-7s 单帧 p50=%.2fms p99=%.2fms 最慢=%.2fms | "
          "总 %d 帧 %.2fs 音频用 %.2fs (%.0f× 实时)"
          % (backend, np.median(times), np.percentile(times, 99), times.max(),
             len(frames), total, audio_s, audio_s / total))
    return x, y, chain.stats


def ab(x, y):
    """分人声/静音段比：底噪压掉多少、人声保住多少。"""
    n = min(len(x), len(y)) // HOP
    xs = x[:n * HOP].reshape(n, HOP).astype(np.float32) / 32768
    ys = y[:n * HOP].reshape(n, HOP).astype(np.float32) / 32768
    ex = 10 * np.log10((xs ** 2).sum(1) + 1e-20)
    loud = ex > np.percentile(ex, 70)      # 人声段
    quiet = ex < np.percentile(ex, 30)     # 静音段
    print("  人声段  电平变化 %+5.1f dB | 相关性 %.4f（1.0 = 完全没动）"
          % (db(rms(ys[loud].ravel() * 32768)) - db(rms(xs[loud].ravel() * 32768)),
             float(np.corrcoef(xs[loud].ravel(), ys[loud].ravel())[0, 1])))
    print("  静音段  电平变化 %+5.1f dB（这就要压得狠）"
          % (db(rms(ys[quiet].ravel() * 32768)) - db(rms(xs[quiet].ravel() * 32768))))
    snr_x = (10 * np.log10((xs[loud] ** 2).sum(1).mean())) - (10 * np.log10((xs[quiet] ** 2).sum(1).mean()))
    snr_y = (10 * np.log10((ys[loud] ** 2).sum(1).mean())) - (10 * np.log10((ys[quiet] ** 2).sum(1).mean()))
    print("  SNR     %5.1f → %5.1f dB  (%+.1f)" % (snr_x, snr_y, snr_y - snr_x))


def passthrough_check():
    """增益全 1 时必须逐样本还原 —— 「不处理就是透传」这条底线。

    对齐方式：输出比输入晚一帧（320 样本），首帧左半窗补零。
    所以要比的是 out[320:] 和 x[:-(320)]。
    """
    rng = np.random.default_rng(0)
    x = (rng.standard_normal(HOP * 200) * 3000).astype(np.int16)
    # 谱减、门控、AGC 全关才是透传；漏掉 AGC 会得到几百的误差。
    cfg = EnhanceConfig(spectral=False, gate=False, agc=False)
    chain = VoiceChain(cfg, backend="energy")
    out = np.frombuffer(chain.process(x.tobytes()), dtype=np.int16)
    a = out[HOP:]
    b = x[:len(a)]
    err = int(np.abs(a.astype(np.int32) - b.astype(np.int32)).max())
    print("  透传误差（对齐一帧延迟后）%d / 32767  %s"
          % (err, "✓" if err <= 2 else "✗"))
    return err


def noisy_check(backend="energy"):
    """在真实录音上叠噪声，看降噪在"真需要它"的时候到底救回多少。

    干净录音上它几乎不动（这是对的，不该乱改人声）。但如果连脏音频也救不回来，
    接进主链路就是纯风险 —— 所以必须在这里拿数说话。
    """
    src = load(WAV).astype(np.float32) / 32768
    rng = np.random.default_rng(7)
    n = len(src)
    sp = rms(np.rint(src * 32768).astype(np.int16))      # 语音 RMS

    def pink():
        w = rng.standard_normal(n)
        # 简单 1/f 整形：频域乘 1/sqrt(f)
        F = np.fft.rfft(w)
        f = np.arange(1, len(F) + 1)
        return np.fft.irfft(F / np.sqrt(f), n)

    cases = {
        "白噪声": rng.standard_normal(n),
        "粉红噪声(风扇)": pink(),
        "50Hz 工频": np.sin(2 * np.pi * 50 * np.arange(n) / 16000),
    }
    print("  %-16s %8s %8s %8s %8s" % ("噪声", "输入SNR", "输出SNR", "增益", "人声保真"))
    for name, noise in cases.items():
        noise = noise / (rms(np.rint(noise * 32768).astype(np.int16)) + 1e-12)
        for target_snr in (10, 5):
            mixed = src + noise * sp / (10 ** (target_snr / 20))
            mixed = np.clip(mixed, -1, 1)
            mi = np.rint(mixed * 32768).astype(np.int16)
            chain = VoiceChain(EnhanceConfig(), backend=backend)
            out = np.frombuffer(
                b"".join(chain.process(mi[i:i + HOP].tobytes())
                         for i in range(0, len(mi) - HOP + 1, HOP)),
                dtype=np.int16)
            o = out[HOP:].astype(np.float32) / 32768
            m = mi[:len(o)].astype(np.float32) / 32768
            ref = src[:len(o)]

            # 用「残留噪声」量：把输出减去对齐后的原声，剩下的就是噪声+失真
            res_in = rms(m - ref)
            res_out = rms(o - ref)
            # 人声保真：输出与原声的相关性（1.0 = 人声一点没动）
            corr = float(np.corrcoef(o, ref)[0, 1])
            print("  %-16s %7.1f dB %7.1f dB %+7.1f dB %8.4f"
                  % (name + ("@%d" % target_snr), target_snr,
                     target_snr - db(res_out / res_in) if res_out > 0 else 0,
                     db(res_in / res_out) if res_out > 0 else 0, corr))


if __name__ == "__main__":
    print("等长性：输入 %d 字节 → 输出必须相等" % (HOP_BYTES))
    for b in ("energy", "silero"):
        try:
            x, y, st = bench(b)
            print("  字节数 %d → %d  %s" % (len(x) * 2, len(y) * 2,
                                         "✓ 等长" if len(x) == len(y) else "✗ 不等长"))
            print("  门控 %s" % st)
            ab(x, y)
            print()
        except Exception as e:
            print("  后端 %s 失败：%s\n" % (b, e))
    passthrough_check()
    print("\n脏音频复测（叠加噪声）")
    noisy_check("energy")
