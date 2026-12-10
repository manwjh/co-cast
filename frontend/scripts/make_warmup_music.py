#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合成两段暖场 BGM（快 128 BPM / 慢 96 BPM，各 30 秒），输出到 frontend/public/music/。

    python3 frontend/scripts/make_warmup_music.py

节拍网格从 t=0 起（第一拍就是 0 秒），所以舞蹈只需要抵消 mp3 编码延迟。
纯 numpy 合成，不需要外部素材；改旋律/和弦改这里再重跑即可。
"""
import subprocess
import wave
from pathlib import Path

import numpy as np

SR = 44100
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "frontend" / "public" / "music"


def hz(midi):
    return 440.0 * 2 ** ((midi - 69) / 12)


def kick(length=0.32, punch=1.6):
    n = int(length * SR)
    t = np.arange(n) / SR
    freq = 45 + 110 * np.exp(-t / 0.035)
    body = np.sin(2 * np.pi * np.cumsum(freq) / SR) * np.exp(-t / 0.12)
    click = np.random.default_rng(1).standard_normal(n) * np.exp(-t / 0.004) * 0.25
    return np.tanh((body + click) * punch)


def snare(length=0.22):
    n = int(length * SR)
    t = np.arange(n) / SR
    noise = np.random.default_rng(2).standard_normal(n) * np.exp(-t / 0.06)
    tone = np.sin(2 * np.pi * 190 * t) * np.exp(-t / 0.05)
    return highpass(noise, 900) * 0.6 + tone * 0.5


def hat(length=0.05, decay=0.015):
    n = int(length * SR)
    t = np.arange(n) / SR
    noise = np.random.default_rng(3).standard_normal(n)
    return highpass(noise, 7000) * np.exp(-t / decay) * 0.5


def tone(freq, dur, kind="saw", attack=0.005, release=0.08):
    n = max(1, int(dur * SR))
    t = np.arange(n) / SR
    if kind == "saw":
        wave_ = 2 * ((t * freq) % 1) - 1
    elif kind == "square":
        wave_ = np.sign(np.sin(2 * np.pi * freq * t))
    elif kind == "triangle":
        wave_ = 2 * np.abs(2 * ((t * freq) % 1) - 1) - 1
    else:
        wave_ = np.sin(2 * np.pi * freq * t)
    env = np.minimum(1, t / attack) * np.minimum(1, np.maximum(0, (dur - t) / release))
    return wave_ * env


def bell(freq, dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    body = np.sin(2 * np.pi * freq * t) + 0.35 * np.sin(2 * np.pi * freq * 2 * t)
    return body * np.exp(-t / (dur * 0.45)) * np.minimum(1, t / 0.004)


def lowpass(x, cutoff):
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), 1 / SR)
    return np.fft.irfft(spec / (1 + (freqs / cutoff) ** 4), len(x))


def highpass(x, cutoff):
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), 1 / SR)
    return np.fft.irfft(spec * (1 - 1 / (1 + (freqs / cutoff) ** 4)), len(x))


class Track:
    def __init__(self, seconds):
        self.n = int(round(seconds * SR))
        self.buf = np.zeros(self.n)

    def add(self, sound, at, gain=1.0):
        i = int(round(at * SR))
        if i >= self.n or i < 0:
            return
        j = min(self.n, i + len(sound))
        self.buf[i:j] += sound[: j - i] * gain

    def master(self, fade_out=0.12):
        peak = float(np.max(np.abs(self.buf))) or 1.0
        out = np.tanh(self.buf / peak * 1.4)
        out = out / (float(np.max(np.abs(out))) or 1.0) * 0.89
        tail = int(fade_out * SR)
        if tail and tail < self.n:
            out[-tail:] *= np.linspace(1, 0, tail)
        return out


def melody(track, notes, t0, step, sound, gain):
    """notes 是 MIDI 列表，None 表示休止；每个音占一个 step。"""
    for i, midi in enumerate(notes):
        if midi is None:
            continue
        track.add(sound(hz(midi), step * 1.6), t0 + i * step, gain)


def make_fast():
    bpm, bars = 128, 16
    beat = 60 / bpm
    track = Track(bars * 4 * beat)  # 30.0 s
    chords = [(57, 60, 64), (53, 57, 60), (48, 52, 55), (55, 59, 62)]  # Am F C G
    for bar in range(bars):
        notes = chords[bar % 4]
        t0 = bar * 4 * beat
        intro, brk, last = bar < 2, 8 <= bar < 10, bar == bars - 1
        for b in range(4):
            tb = t0 + b * beat
            if not brk and not (last and b == 3):
                track.add(kick(), tb, 0.9)
                if bar >= 4 and b in (1, 3):
                    track.add(kick(), tb + beat / 2, 0.45)
            if not intro and not brk and b in (1, 3):
                track.add(snare(), tb, 0.5)
            if not brk:
                for k in range(2):
                    track.add(hat(0.05, 0.012) if k == 0 else hat(0.1, 0.035), tb + k * beat / 2, 0.2 if k == 0 else 0.28)
            if not brk:
                root = notes[0] - 12
                for k in range(2):
                    f = hz(root + (12 if k == 1 else 0))
                    track.add(lowpass(tone(f, beat * 0.45, "saw", 0.004, 0.05), 520), tb + k * beat / 2, 0.42)
        if not intro:
            for b in (1, 3):
                for midi in notes:
                    track.add(lowpass(tone(hz(midi), beat * 0.42, "saw", 0.004, 0.1), 2400), t0 + b * beat + beat / 2, 0.1)
    # 主旋律：间奏之后进来，最后一小节收在主和弦上。
    lead = [
        [69, None, 72, 74, 76, None, 74, 72],
        [69, None, 72, None, 77, None, 76, 74],
        [72, None, 76, None, 79, None, 76, 72],
        [74, None, 79, None, 83, 81, 79, 74],
        [76, 74, 72, 74, 76, None, 81, None],
        [77, None, 76, 74, 72, None, 69, None],
    ]
    for i, notes in enumerate(lead):
        bar = 10 + i
        melody(track, notes, bar * 4 * beat, beat / 2, lambda f, d: lowpass(tone(f, d, "square", 0.004, 0.06), 3200), 0.14)
    end = (bars - 1) * 4 * beat + 3 * beat
    track.add(kick(), end, 0.95)
    for midi in chords[0]:
        track.add(lowpass(tone(hz(midi), beat * 0.9, "saw", 0.004, 0.3), 2600), end, 0.14)
    return track.master(0.1), bpm


def make_slow():
    bpm, bars = 96, 12
    beat = 60 / bpm
    track = Track(bars * 4 * beat)  # 30.0 s
    chords = [(48, 52, 55), (43, 47, 50), (45, 48, 52), (41, 45, 48)]  # C G Am F
    for bar in range(bars):
        notes = chords[bar % 4]
        t0 = bar * 4 * beat
        last = bar == bars - 1
        for midi in notes:
            pad = lowpass(tone(hz(midi), 4 * beat, "saw", 0.45, 0.6), 900)
            track.add(pad, t0, 0.075)
        bass = tone(hz(notes[0] - 12), 4 * beat, "triangle", 0.05, 0.5)
        track.add(bass, t0, 0.26)
        for b in range(4):
            tb = t0 + b * beat
            if b in (0, 2) and not (last and b == 2):
                track.add(kick(0.3, 1.1), tb, 0.45)
            if b in (1, 3) and not last:
                track.add(highpass(snare(0.12), 2500), tb, 0.16)
            if not last:
                for k in range(2):
                    track.add(hat(0.04, 0.01), tb + k * beat / 2, 0.07)
    bells = [
        [72, None, 76, None, 79, None, 76, None],
        [74, None, 79, None, 83, None, 79, None],
        [72, None, 76, None, 81, None, 76, None],
        [69, None, 72, None, 77, None, 72, None],
        [76, None, 79, None, 84, None, 79, None],
        [74, None, 79, None, 83, None, 79, 74],
        [72, None, 76, None, 81, None, 76, None],
        [69, None, 72, 74, 77, None, 72, None],
    ]
    for i, notes in enumerate(bells):
        bar = 2 + i
        melody(track, notes, bar * 4 * beat, beat / 2, bell, 0.16)
    end = (bars - 1) * 4 * beat
    for midi in chords[0]:
        track.add(bell(hz(midi + 12), 2.2), end, 0.14)
    return track.master(1.2), bpm


def write_wav(path, mono):
    pcm = (np.clip(mono, -1, 1) * 32767).astype("<i2")
    stereo = np.repeat(pcm[:, None], 2, axis=1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(stereo.tobytes())


def read_wav(path):
    with wave.open(str(path), "rb") as w:
        raw = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
        return raw.reshape(-1, w.getnchannels())[:, 0].astype(np.float64) / 32768.0


def encode_and_measure(wav_path, mp3_path, source):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path),
                    "-codec:a", "libmp3lame", "-b:a", "128k", str(mp3_path)], check=True)
    decoded_path = wav_path.with_suffix(".decoded.wav")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp3_path),
                    "-ac", "1", "-ar", str(SR), str(decoded_path)], check=True)
    decoded = read_wav(decoded_path)
    decoded_path.unlink()
    n = min(len(source), len(decoded), SR)
    size = 1 << int(np.ceil(np.log2(2 * n)))
    corr = np.fft.irfft(np.fft.rfft(decoded[:n], size) * np.conj(np.fft.rfft(source[:n], size)), size)
    lag = int(np.argmax(corr[: int(0.25 * SR)]))
    return lag / SR, len(decoded) / SR


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, maker in (("warmup-fast", make_fast), ("warmup-slow", make_slow)):
        audio, bpm = maker()
        wav_path = OUT / (name + ".wav")
        mp3_path = OUT / (name + ".mp3")
        write_wav(wav_path, audio)
        delay, seconds = encode_and_measure(wav_path, mp3_path, audio)
        wav_path.unlink()
        print("%s: %d BPM, %.2f s, 编码延迟 %.3f s -> %s" % (name, bpm, seconds, delay, mp3_path))


if __name__ == "__main__":
    main()
