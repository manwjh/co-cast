"""用同一段真实录音，对比不同 ASR 语言设置的结果。

背景：聆听会话把 `language` 设成翻译的**源语言**（en2zh → "en"），
说话人说的是中文。如果 ASR 被钉在英文上，就会一个字都转不出来，
而现象和"音频坏了"完全一样 —— 所以必须把这两件事分开证实。
"""
import asyncio
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import cfg
from agentic_rtc.adapters.xknot_rtc import XknotRTC

WAV = sys.argv[1] if len(sys.argv) > 1 else "/tmp/now-mic.wav"
FRAME = 640          # 20ms @16k


def load(path):
    with wave.open(path, "rb") as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1
        return w.readframes(w.getnframes())


async def run(lang, pcm):
    # 裸脚本跑时要自己拼 URI：cfg.uri 只在服务进程里由 ENGINE 填过。
    uri, tok = cfg.uri, cfg.token
    if not uri:
        base, tok2 = cfg._rtc_file()
        uri = base
        tok = tok or tok2
    eng = XknotRTC(uri, tok, language=lang)
    texts, others = [], []
    try:
        await eng.open_stream(prompt=None, output="text", bypass_llm=True)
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
