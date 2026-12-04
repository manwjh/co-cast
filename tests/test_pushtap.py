# -*- coding: utf-8 -*-
"""推送环（PushTap）的单测：来源标记 / WAV / JSONL / 容量。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.audio.pushtap import PushTap


def check(name, ok, detail=""):
    print(("  ✓ " if ok else "  ✗ ") + name + ("  " + detail if detail else ""))
    return ok


def main():
    ok = True
    print("推送环（PushTap）")
    t = PushTap(seconds=1.0)
    t.add(bytes(640), "gate_zero", raw_db=-50.0, out_db=-120.0)
    t.add(bytes(640), "audio", raw_db=-30.0, out_db=-28.0)
    t.add(bytes(640), "client_zero", raw_db=-120.0, out_db=-120.0)
    st = t.stats
    ok &= check("帧计数", st["frames"] == 3, str(st))
    ok &= check("来源计数", st["kinds"] == {"gate_zero": 1, "audio": 1, "client_zero": 1},
                str(st["kinds"]))
    ok &= check("字节数", st["bytes"] == 640 * 3, str(st["bytes"]))
    wav = t.wav()
    ok &= check("WAV 头", wav[:4] == b"RIFF" and wav[8:12] == b"WAVE")
    rows = [json.loads(x) for x in t.jsonl().splitlines()]
    ok &= check("JSONL 行数", len(rows) == 3, str(len(rows)))
    ok &= check("JSONL 带 kind", rows[0]["kind"] == "gate_zero", str(rows[0]))
    # 容量：只留最近 1 秒
    t2 = PushTap(seconds=1.0)
    for _ in range(100):
        t2.add(bytes(640), "audio")
    ok &= check("环有上限", len(t2.wav()) <= (16000 * 2 + 44) + 640, str(len(t2.wav())))
    print("----------------------------------------------")
    print("通过" if ok else "不通过")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
