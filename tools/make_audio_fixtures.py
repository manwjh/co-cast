#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用系统 TTS（macOS say）+ ffmpeg 生成 16k 单声道测试语料。

  python3 tools/make_audio_fixtures.py --list
  python3 tools/make_audio_fixtures.py            # 生成到 tests/e2e/fixtures/audio
  python3 tools/make_audio_fixtures.py --out /tmp/audio

生成物不进版本库（真人/合成语料按需生成）；L1 用内置合成音，不需要本工具。
真实引擎场景（tier=real）需要先跑一次本脚本。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "tests" / "e2e" / "fixtures" / "audio"

# id → (文本, 语音, 语速)
FIXTURES = {
    "clean_question": ("今天天气怎么样？", "Meijia", 180),
    "self_intro": ("请用一句话介绍一下你自己。", "Meijia", 180),
    "ai_jobs": ("你觉得人工智能会取代人的工作吗？", "Meijia", 180),
    "barge_question": ("等一下，我想插一句，那你觉得呢？", "Meijia", 190),
    "filler": ("嗯……哦……嗯嗯", "Meijia", 170),
    "english_question": ("What do you think about remote work?", "Samantha", 175),
}


def _say(text: str, voice: str, rate: int, out: Path) -> None:
    if not shutil.which("say"):
        raise RuntimeError("没有 say（仅 macOS）")
    if not shutil.which("ffmpeg"):
        raise RuntimeError("没有 ffmpeg")
    with tempfile.TemporaryDirectory() as d:
        aiff = Path(d) / "a.aiff"
        subprocess.run(["say", "-v", voice, "-r", str(rate), "-o", str(aiff), text],
                       check=True, capture_output=True)
        subprocess.run(
            ["ffmpeg", "-v", "quiet", "-y", "-i", str(aiff),
             "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out)],
            check=True, capture_output=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="生成 16k 单声道测试语料")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    if a.list:
        for k, (text, voice, rate) in FIXTURES.items():
            print("%-18s %-4s %s" % (k, voice, text))
        return 0
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for name, (text, voice, rate) in FIXTURES.items():
        p = out / (name + ".wav")
        try:
            _say(text, voice, rate, p)
        except Exception as e:
            print("✗ %s：%s" % (name, e))
            continue
        with wave.open(str(p), "rb") as w:
            manifest[name] = {
                "file": p.name, "text": text, "voice": voice, "rate": rate,
                "sr": w.getframerate(), "channels": w.getnchannels(),
                "seconds": round(w.getnframes() / w.getframerate(), 2),
            }
        print("✓ %s  %.1fs  %s" % (name, manifest[name]["seconds"], p))
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
    return 0 if manifest else 1


if __name__ == "__main__":
    raise SystemExit(main())
