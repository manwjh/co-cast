"""用同一段真实录音，对比不同 ASR 语言设置的结果。

聆听会话的 ASR 语言取的是 `VOICE_LANGUAGE`（默认 auto）。如果被钉死在
某种语言上，说话人换一种语言就会一个字都转不出来，现象和"音频坏了"
完全一样 —— 这个脚本把这两种原因分开证实。

  python3 tools/probe_asr_lang.py [wav]
"""
import asyncio
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import cfg
from agentic_rtc.adapters.xknot_rtc import XknotRTC
from agentic_rtc.protocol import MODE_TRANSCRIBE

WAV = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / ".private" / "last-mic.wav")
FRAME = 640          # 20ms @16k


def load(path):
    with wave.open(path, "rb") as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1
        return w.readframes(w.getnframes())


def endpoint():
    """按服务进程同一套规则取 (uri, token)：VOICE_URI 优先，其次 VOICE_ENGINE。"""
    uri, tok = cfg.uri, cfg.token_or()
    if not uri and cfg.engine.startswith("xknot://"):
        uri = cfg.engine.split("://", 1)[1].split("?", 1)[0]
    if not uri:
        base, tok2 = cfg._rtc_file()
        uri, tok = base, tok or tok2
    return uri, tok


async def run(lang, pcm):
    uri, tok = endpoint()
    eng = XknotRTC(uri, tok, language=lang)
    texts, others = [], []
    try:
        await eng.open_stream(output="text", mode=MODE_TRANSCRIBE)
        for i in range(0, len(pcm) - FRAME + 1, FRAME):
            await eng.push_audio(pcm[i:i + FRAME])
            await asyncio.sleep(0.02)          # 按实时节奏推
        await eng.trigger()
        for _ in range(40):                    # 最多等 4 秒
            ev = await eng.recv_event(0.1)
            if not isinstance(ev, dict):
                continue
            name = ev.get("event", "")
            if name in ("text", "finish_text"):
                t = (ev.get("text") or "").strip()
                if t:
                    texts.append(t)
            else:
                others.append(name)
            if name in ("response.done", "done") and texts:
                break
    except Exception as e:
        others.append("ERR:%s" % e)
    finally:
        try:
            await eng.close()
        except Exception:
            pass
    return texts, others


async def main():
    pcm = load(WAV)
    print("录音 %s  时长 %.1fs\n" % (WAV, len(pcm) / 32000))
    for lang in ("en", "zh", "auto"):
        texts, others = await run(lang, pcm)
        joined = "".join(texts)
        print("language=%-5s → 转写 %d 字：%r" % (lang, len(joined), joined[:80]))
        print("%-14s 其他事件：%s\n" % ("", others[:6]))


if __name__ == "__main__":
    asyncio.run(main())
