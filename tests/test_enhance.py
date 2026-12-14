"""上行前处理的接线测试。

这个链接在主链路里，接错的表现不是报错，而是「音频错位/丢帧/延迟漂移」——
那种故障很难从现象倒推回来，所以这里逐条钉死：

  · 一帧进必须一帧出（640 字节 → 640 字节），否则引擎的实时节奏会漂
  · 关掉处理后必须逐样本还原（不能"偷偷动一下"）
  · 人声段不能被啃掉（相关性、电平）
  · 门控只该在非人声段动手
  · 长跑不漂移（几千帧之后仍然 1:1）
"""
import numpy as np
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.audio.enhance import EnhanceConfig, VoiceChain

HOP = 320
FRAME_BYTES = HOP * 2


def check(name, ok, detail=""):
    print(("  ✓ " if ok else "  ✗ ") + name + ("  " + detail if detail else ""))
    return ok


def tone(n=HOP, amp=0.2, f=440.0, sr=16000, phase=0):
    i = np.arange(n) + phase
    return np.rint(np.sin(2 * np.pi * f * i / sr) * amp * 32768).astype(np.int16)


def rms(a):
    a = np.asarray(a, dtype=np.float32) / 32768
    return float(np.sqrt((a * a).mean()))


def speech_like(n_frames, sr=16000, f0=120.0):
    """造一段**像人声**的信号：谐波 + 音节包络。

    不能用恒定纯音冒充人声 —— 纯音对 VAD 和谱减来说就是"稳态噪声"，
    被压掉是算法正确的行为。拿它测"人声保真"测的其实不是人声。
    """
    n = n_frames * HOP
    t = np.arange(n) / sr
    # 音节包络：约 4Hz，起伏明显（真人说话的功率起伏就是这么来的）
    env = 0.5 + 0.5 * np.sin(2 * np.pi * 4.0 * t) ** 4
    # f0 缓慢摆动 ±15%，避免被当成稳态音
    f0t = f0 * (1 + 0.15 * np.sin(2 * np.pi * 0.7 * t))
    phase = 2 * np.pi * np.cumsum(f0t) / sr
    sig = np.zeros(n)
    for k in range(1, 12):                      # 12 次谐波
        sig += (1.0 / k) * np.sin(k * phase)
    sig = sig / np.abs(sig).max() * 0.45
    return np.rint(sig * env * 32768).astype(np.int16)


def main():
    ok = True
    print("上行前处理（谱减 + 门控）")

    # 1 等长：每一帧出去都必须是同一帧数，长跑也不漂
    chain = VoiceChain(EnhanceConfig(), backend="energy")
    lens = set()
    for k in range(3000):
        x = tone(phase=k * HOP)
        lens.add(len(chain.process(x.tobytes())))
    ok &= check("3000 帧逐帧 1:1，不漂移", lens == {FRAME_BYTES}, "输出长度集合 %s" % lens)

    # 2 任意长度输入：累计输出绝不能多于累计输入
    #（单次比较是错的：上一帧剩下的零头会在下一次调用里吐出来）
    chain = VoiceChain(EnhanceConfig(), backend="energy")
    fed = got_total = 0
    for n in (0, 100, 319, 320, 321, 640, 641, 1000):
        fed += n * 2
        got_total += len(chain.process(bytes(n * 2)))
    ok &= check("累计输出不多于输入", got_total <= fed, "%d ≤ %d" % (got_total, fed))

    # 3 透传：关掉谱减、门控、AGC，对齐一帧延迟后必须逐样本还原
    rng = np.random.default_rng(3)
    x = (rng.standard_normal(HOP * 300) * 2000).astype(np.int16)
    chain = VoiceChain(EnhanceConfig(spectral=False, gate=False, agc=False), backend="energy")
    out = np.frombuffer(chain.process(x.tobytes()), dtype=np.int16)
    a, b = out[HOP:], x[:len(out) - HOP]
    err = int(np.abs(a.astype(np.int32) - b.astype(np.int32)).max())
    ok &= check("关掉处理就逐样本透传", err <= 2, "最大误差 %d" % err)

    # 4 人声段不许被啃掉 —— 谱减最怕这个
    # 注意这条链**固定延迟一帧**：输出第 n 帧 = 输入第 n-1 帧。比较前必须对齐，
    # 否则相关性会掉到地板上，看起来像"人声被毁了"，其实只是错开 20ms。
    # 关 AGC：这条只测谱减门控的保真，AGC 的增益另测（下面第 8 项）。
    chain = VoiceChain(EnhanceConfig(agc=False), backend="energy")
    speech = speech_like(80)
    outs = [np.frombuffer(chain.process(speech[i * HOP:(i + 1) * HOP].tobytes()),
                          dtype=np.int16) for i in range(80)]
    y = np.concatenate(outs)[HOP:]      # 对齐：丢掉第一帧（左半窗补零）
    seg = slice(HOP * 30, HOP * 79)
    corr = float(np.corrcoef(y[seg], speech[seg])[0, 1])
    dlev = 20 * np.log10(max(rms(y[seg]), 1e-9) / max(rms(speech[seg]), 1e-9))
    ok &= check("人声电平不被压掉", abs(dlev) < 1.5, "变化 %+.2f dB" % dlev)
    ok &= check("人声波形保持", corr > 0.98, "相关性 %.4f" % corr)

    # 4b 一开麦就说话（最容易被固化成噪声底的场景）
    chain = VoiceChain(EnhanceConfig(agc=False), backend="energy")
    outs = [np.frombuffer(chain.process(speech[i * HOP:(i + 1) * HOP].tobytes()),
                          dtype=np.int16) for i in range(80)]
    y = np.concatenate(outs)[HOP:]
    seg = slice(0, HOP * 40)            # 从第一帧就开始算
    dlev = 20 * np.log10(max(rms(y[seg]), 1e-9) / max(rms(speech[seg]), 1e-9))
    corr = float(np.corrcoef(y[seg], speech[seg])[0, 1])
    ok &= check("一开麦就说话也不被压", dlev > -3.0,
                "开头 0.8s 变化 %+.2f dB，相关性 %.3f" % (dlev, corr))

    # 5 门控只动非人声段
    chain = VoiceChain(EnhanceConfig(gate=True, silence_gain=0.15, agc=False), backend="energy")
    quiet_in = np.full(HOP, 3, dtype=np.int16)   # 别用绝对零，会被当"没数据"
    for _ in range(40):                          # 让释放包络走完
        out = np.frombuffer(chain.process(quiet_in.tobytes()), dtype=np.int16)
    ok &= check("非人声段被压低", rms(out) < rms(quiet_in) * 0.9,
                "%.2e → %.2e" % (rms(quiet_in), rms(out)))

    # 6 stats 可读（接 /__health 用），且能说清「实际在跑哪个 VAD」
    st = chain.stats
    ok &= check("stats 可读", set(("frames", "gated", "gated_ratio")) <= set(st), str(st))
    ok &= check("stats 带实际 VAD 后端", st.get("vad") == "energy", str(st.get("vad")))
    ok &= check("stats 带 VAD hop", st.get("hop_ms") == 20, str(st.get("hop_ms")))
    ok &= check("stats 带瞬时门控占空比", 0.0 <= st.get("gate_now", -1) <= 1.0,
                str(st.get("gate_now")))

    # 7 满幅输入不许越界
    chain = VoiceChain(EnhanceConfig(), backend="energy")
    hot = np.clip(tone(amp=0.95) * 30, -32768, 32767).astype(np.int16)
    peak = 0
    for _ in range(30):
        peak = max(peak, int(np.abs(np.frombuffer(chain.process(hot.tobytes()),
                                                  dtype=np.int16)).max()))
    ok &= check("满幅输入不越界", peak <= 32767, "峰值 %d" % peak)

    # 8 AGC：只在人声段抬增益，静音段回落（VAD 放 AGC 前的核心语义）
    from app.audio.enhance import Agc
    agc = Agc()
    # 静音帧（底噪量级）不给增益：gain 应保持 1，且回落不放大
    quiet = (np.random.default_rng(1).standard_normal(HOP) * 20).astype(np.float32)
    g0 = agc.gain
    for _ in range(100):
        agc.apply(quiet, speech=False)
    ok &= check("AGC 静音不放大", agc.gain <= 1.001, "gain=%.4f" % agc.gain)
    # 人声帧（-40 dBFS 量级，远低于 -20 目标）应逐步抬增益
    soft = (np.random.default_rng(2).standard_normal(HOP) * 0.02).astype(np.float32)
    for _ in range(200):
        agc.apply(soft, speech=True)
    ok &= check("AGC 人声抬增益", agc.gain > 1.0, "gain=%.2f (%.1f dB)" % (agc.gain, agc.db))
    ok &= check("AGC 增益有上限", agc.gain <= 31.6 + 1e-6, "gain=%.2f" % agc.gain)

    # 8b attack 要快：一句话的起音（600ms）就得有明显增益。
    # 旧线性步进（0.008/帧）这里只能到 1.24，等于没开；一阶平滑 60ms 应接近目标。
    agc2 = Agc()
    for _ in range(30):   # 30 帧 = 600ms
        agc2.apply(soft, speech=True)
    ok &= check("AGC attack 快（600ms 明显抬）", agc2.gain >= 2.0,
                "gain=%.2f (%.1f dB)" % (agc2.gain, agc2.db))

    print("----------------------------------------------")
    print("通过" if ok else "不通过")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
