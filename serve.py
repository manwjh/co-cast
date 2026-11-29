#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
同台 · 本地服务
  1. 静态文件（带 no-store，改完刷新就生效）
  2. /__state 状态中转：让「不同浏览器 / 不同设备」之间也能同步

用法：python3 serve.py [端口]      默认 8765
"""

import json
import os
import queue
import threading
import socket
import time
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from show import recorder

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)

LOCK = threading.Lock()
# rev 必须**跨重启单调**：页面记着自己见过的 rev，服务从上一次 0 重新开始的话，
# 页面会认为所有新状态都比自己的旧，全部丢掉 —— 表现就是"每次切阶段都要刷新"。
STATE = {"rev": int(time.time()) % 100000000, "cid": "", "state": {}, "ts": 0.0, "last_get": 0.0}

REC = recorder.get("stage", "serve")
PREV = {"state": None}



def record(state):
    """
    每次状态变更落一条。只记**变化**，不记重复 POST，
    所以 transcript 里的时间轴是干净的。
    """
    prev = PREV["state"]
    PREV["state"] = state
    if prev is None:
        REC.emit("show.start", scene=state.get("scene"))
        return
    if state.get("scene") != prev.get("scene"):
        REC.emit("scene", to=state.get("scene"), prev=prev.get("scene"))
    if state.get("cardIndex") != prev.get("cardIndex"):
        REC.emit("card", index=state.get("cardIndex"))
    new_ai = state.get("ai") or {}
    old_ai = prev.get("ai") or {}
    if new_ai.get("status") != old_ai.get("status"):
        # 从 thinking 跳出去，就是这一轮想了多久
        if old_ai.get("status") == "thinking" and old_ai.get("since"):
            REC.emit("ai.think", ms=max(0, int(time.time() * 1000 - old_ai["since"])))
        REC.emit("ai.status", to=new_ai.get("status"))
    if (new_ai.get("text") or "") != (old_ai.get("text") or ""):
        REC.emit("ai.text", text=new_ai.get("text") or "",
                 status=new_ai.get("status"))


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


# ---------------------------------------------------------------- 推送总线
#
# 以前三个东西各自轮询：状态 400ms、工作条 1.2s、准备记录 1.5s。
# 轮询的代价不是流量，是**副本**：页面手里有一份状态，服务端有一份，
# 谁的新？今晚一半的 bug 都是这么来的（切阶段不动、场景被旧值覆盖）。
#
# 现在反过来：服务端盯文件，变了就推一行 SSE。客户端没有副本要对账。

SUBSCRIBERS = []
SUB_LOCK = threading.Lock()
_WATCH = {"rev": -1, "prep": -1, "work": ""}


def _snapshot() -> dict:
    """当前状态 + 准备记录条数 + 工作条，一次取齐。"""
    from show import state as _st
    with LOCK:
        body = dict(STATE["state"])
    try:
        ss = _st.read()
        body.update({k: ss[k] for k in ("phase", "muted", "work", "title") if k in ss})
        if not body.get("scene"):
            body["scene"] = ss.get("scene")
        rev = max(int(STATE["rev"]), int(ss.get("rev") or 0))
    except Exception:
        rev = int(STATE["rev"])
    try:
        nprep = len(_prep_rows())
    except Exception:
        nprep = 0
    body["rev"] = rev
    body["prep_count"] = nprep
    try:
        from show.version import VERSION
        body["version"] = VERSION
    except Exception:
        pass
    return body


def _publish(ev: str, payload: dict) -> None:
    with SUB_LOCK:
        dead = []
        for q in SUBSCRIBERS:
            try:
                if q.full():
                    q.get_nowait()      # 落后的直接丢一帧，不阻塞
                q.put_nowait((ev, payload))
            except Exception:
                dead.append(q)
        for q in dead:
            try:
                SUBSCRIBERS.remove(q)
            except Exception:
                pass


def _watch_loop() -> None:
    """服务端唯一的轮询。变了才推。"""
    while True:
        try:
            snap = _snapshot()
            if snap["rev"] != _WATCH["rev"]:
                _WATCH["rev"] = snap["rev"]
                _publish("state", snap)
            if snap["prep_count"] != _WATCH["prep"]:
                _WATCH["prep"] = snap["prep_count"]
                _publish("prep", {"count": snap["prep_count"]})
        except Exception:
            pass
        time.sleep(0.25)


class Handler(SimpleHTTPRequestHandler):
    server_version = "Tongtai/1.0"

    def end_headers(self):
        self.send_header("Cache-Control", "no-store, max-age=0, must-revalidate")
        super().end_headers()

    def log_message(self, fmt, *args):
        # 只在出错时说话，静默掉正常请求
        try:
            code = int(args[1])
        except Exception:
            code = 200
        if code >= 400:
            super().log_message(fmt, *args)

    # ---------- /__state ----------
    def _prep_rows(self):
        try:
            from show import prep as _pp
            return _pp.read()
        except Exception:
            return []

    def _prep_dir(self, body):
        """导演（主 agent）往准备记录里写一行。"""
        return self._prep_append({"who": "导演",
                                  "text": body.get("text", ""),
                                  "kind": body.get("kind", "text")})

    def _prep_append(self, body):
        """准备记录：王哥/导演/后台 三类行，都走 show.prep。"""
        from show import prep as _pp
        n = _pp.append(body.get("who", "王哥"),
                       body.get("text") or "",
                       body.get("kind", "text"),
                       name=body.get("name"), note=body.get("note"),
                       done=body.get("done"))
        return {"ok": True, "count": n}

    def _upload(self, body):
        """附件：图片走本地视觉描述，文本直接取前段。"""
        import base64 as _b64
        import time as _t
        from show.recorder import current_session
        sid = current_session()["id"]
        d = recorder.SESSIONS / sid / "files"
        d.mkdir(parents=True, exist_ok=True)
        name = (body.get("name") or "file").replace("/", "_")[:80]
        raw = _b64.b64decode(body.get("data", "") or "")
        (d / name).write_bytes(raw)

        kind = body.get("kind", "file")
        summary = ""
        if kind == "image":
            try:
                import cv2
                import numpy as np
                from vision import observe
                img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
                if img is not None:
                    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
                    v = observe(buf.tobytes())
                    summary = "图片：%s" % (v.get("desc") or "看不清")
                else:
                    summary = "图片打不开"
            except Exception as e:
                summary = "图片解析失败：%s" % e
        else:
            summary = self._read_doc(name, raw)

        self._prep_append({"who": "王哥", "kind": "file", "name": name,
                           "text": summary, "note": "上传于 %s" % _t.strftime("%H:%M")})
        return {"ok": True, "name": name, "kind": kind, "summary": summary}

    @staticmethod
    def _read_doc(name: str, raw: bytes) -> str:
        """
        附件怎么读：PDF / Word / Excel / 纯文本。
        读不出来就直说，不要假装读到了。
        """
        low = name.lower()
        try:
            if low.endswith(".pdf"):
                import fitz                        # pymupdf
                import io
                doc = fitz.open(stream=raw, filetype="pdf")
                pages = [p.get_text() for p in doc[:20]]
                doc.close()
                text = "\n".join(pages).strip()
                return ("PDF %d 页：\n%s" % (len(pages), text[:1200])) if text else "PDF 里没提取到文字（可能是扫描件）"

            if low.endswith(".docx"):
                import io
                import docx
                d = docx.Document(io.BytesIO(raw))
                text = "\n".join(p.text for p in d.paragraphs if p.text.strip())
                return ("Word %d 段：\n%s" % (len(d.paragraphs), text[:1200])) if text else "Word 里没有正文"

            if low.endswith(".xlsx"):
                import io
                import openpyxl
                wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
                out = []
                for ws in wb.worksheets[:3]:
                    out.append("［%s］" % ws.title)
                    for row in list(ws.iter_rows(values_only=True))[:40]:
                        cells = [str(c) for c in row if c is not None]
                        if cells:
                            out.append(" | ".join(cells))
                wb.close()
                text = "\n".join(out)
                return ("表格 %d 行：\n%s" % (len(out), text[:1200])) if text.strip() else "表格是空的"

            text = raw.decode("utf-8", errors="replace")
            return text[:900]
        except Exception as e:
            return "这个文件读不了（%s）：%.1f KB" % (e, len(raw) / 1024.0)

    def _link(self, body):
        """链接：抓标题和正文，压成一段给模型看。"""
        import re
        import urllib.request as _ur
        url = (body.get("url") or "").strip()
        if not re.match(r"^https?://", url):
            return {"ok": False, "why": "不是 http(s) 链接"}
        try:
            req = _ur.Request(url, headers={"User-Agent": "Mozilla/5.0 (Macintosh)"})
            with _ur.urlopen(req, timeout=8) as r:
                html = r.read(400_000).decode("utf-8", errors="replace")
        except Exception as e:
            return {"ok": False, "why": "抓取失败：%s" % e}

        title = ""
        m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
        if m:
            title = re.sub(r"\s+", " ", m.group(1)).strip()[:120]
        body_txt = re.sub(r"(?is)<(script|style|nav|footer)[^>]*>.*?</\1>", " ", html)
        body_txt = re.sub(r"(?s)<[^>]+>", " ", body_txt)
        body_txt = re.sub(r"\s+", " ", body_txt).strip()[:1200]
        summary = ("%s\n%s" % (title, body_txt)).strip()

        self._prep_append({"who": "王哥", "kind": "link", "name": title or url,
                           "text": summary, "note": url})
        return {"ok": True, "title": title or url, "summary": summary[:600]}

    def _summary(self):
        """本场结束页用的材料：标题、时长、可滚动的对白、引流卡片。"""
        try:
            from show.brief import cards_for
            from show.recorder import current_session
            import json as _j
            sid = current_session()["id"]
            rows = []
            f = recorder.SESSIONS / sid / "audio.jsonl"
            if f.exists():
                for line in f.read_text("utf-8", errors="replace").splitlines():
                    try:
                        rows.append(_j.loads(line))
                    except Exception:
                        continue
            # 有总结就滚总结；没有才退回对白原文
            lines = []
            sm = recorder.SESSIONS / sid / "summary.md"
            if sm.exists():
                for raw in sm.read_text("utf-8", errors="replace").splitlines():
                    t = raw.strip()
                    if not t:
                        continue
                    if t.startswith("## "):
                        lines.append({"who": "○", "text": t[3:].strip(), "head": True})
                    elif t.startswith("- "):
                        lines.append({"who": "·", "text": t[2:].strip()})
                    else:
                        lines.append({"who": "", "text": t})
            if not lines:
                for r in rows:
                    t = (r.get("text") or "").strip()
                    if not t:
                        continue
                    if r.get("type") == "user.said":
                        lines.append({"who": "王哥", "text": t[:60]})
                    elif r.get("type") == "ai.said":
                        lines.append({"who": "半拍", "text": t[:60]})
            dur = int(rows[-1]["t"]) if rows else 0
            return {"title": current_session().get("title", ""),
                    "minutes": dur // 60, "lines": lines[-40:],
                    "cards": cards_for(sid),
                    "summarized": sm.exists()}
        except Exception as e:
            return {"title": "", "minutes": 0, "lines": [], "cards": [], "error": str(e)}

    def do_GET(self):
        if self.path.split("?")[0] == "/__work":
            from show import state as _st
            self._json(dict(_st.work(), now=time.time()))
            return
        if self.path.split("?")[0] == "/__prep":
            try:
                from show.recorder import current_session
                _m = current_session()
                sid, title = _m["id"], _m.get("title", "")
                sub = _m.get("subtitle", "")
                tps = _m.get("topics") or []
                cat = _m.get("category") or ""
            except Exception:
                sid, title = "", ""
            rows = self._prep_rows()
            since = 0.0
            if "since=" in self.path:
                try:
                    since = float(self.path.split("since=")[1].split("&")[0])
                except ValueError:
                    since = 0.0
            if since:
                rows = [r for r in rows if float(r.get("t") or 0) > since]
            last = max([float(r.get("t") or 0) for r in self._prep_rows()] or [0])
            self._json({"sid": sid, "title": title, "subtitle": sub,
                        "topics": tps, "category": cat,
                        "rows": rows, "last": last})
            return
        if self.path.split("?")[0] == "/__summary":
            sid = ""
            if "sid=" in self.path:
                sid = self.path.split("sid=")[1].split("&")[0]
            if sid:
                # 历史场次：只回总结正文，够导演回顾用
                from show.recorder import SESSIONS as _S
                f = _S / sid / "summary.md"
                mf = _S / sid / "meta.json"
                try:
                    import json as _j
                    meta = _j.loads(mf.read_text("utf-8"))
                except Exception:
                    meta = {"id": sid}
                self._json({"sid": sid, "meta": meta,
                            "summary": f.read_text("utf-8") if f.exists() else ""})
                return
            self._json(self._summary())
            return
        if self.path.split("?")[0] == "/__cards":
            try:
                from show import brief as _b
                from show.recorder import current_session
                self._json({"cards": _b.cards_for(current_session()["id"])})
            except Exception:
                self._json({"cards": []})
            return
        if self.path.split("?")[0] == "/__meta":
            with LOCK:
                body = {"last_get": STATE["last_get"], "ts": STATE["ts"], "rev": STATE["rev"]}
            self._json(body)
            return
        if self.path.split("?")[0] == "/__state":
            with LOCK:
                STATE["last_get"] = time.time()
            since = 0
            if "since=" in self.path:
                try:
                    since = int(self.path.split("since=")[1].split("&")[0])
                except ValueError:
                    since = 0
            with LOCK:
                body = {"rev": STATE["rev"], "cid": STATE["cid"],
                        "state": dict(STATE["state"]), "ts": STATE["ts"]}
            # 版本号必须把 show.state 的也算进来：
            # 阶段/静音/工作条现在都存在那边，改它们不会碰这里的 rev ——
            # 不算进来，页面就会一直以为"没变化"，切阶段不刷新。
            try:
                from show import state as _st0
                _s0 = _st0.read()
                body["rev"] = max(int(body["rev"]), int(_s0.get("rev") or 0))
                if not body.get("ts"):
                    body["ts"] = _s0.get("ts") or 0.0
            except Exception:
                pass
            # 阶段/静音/后台进度以 show.state 为准，页面状态只是渲染用的
            try:
                from show import state as _st
                ss = _st.read()
                body["state"]["phase"] = ss["phase"]
                if not body["state"].get("scene"):
                    body["state"]["scene"] = ss["scene"]
                body["state"]["muted"] = ss["muted"]
                body["state"]["work"] = ss["work"]
                body["state"]["title"] = ss["title"]
                from show.version import VERSION as _V
                body["state"]["version"] = _V
                body["state"]["subtitle"] = ss["subtitle"]
            except Exception:
                pass
            # rev=0 表示舞台服务刚重启、还没有任何状态。
            # 这时候也要回 JSON（空 state），不能 204：
            # 客户端和 CLI 都把它当"没内容"，一解析就炸。
            if body["rev"] <= since:
                self.send_response(204)
                self.end_headers()
                return
            self._json(body)
            return
        if self.path.split("?")[0] in ("/console", "/console/"):
            body = open(os.path.join(ROOT, "console.html"), "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.split("?")[0] == "/__events":
            q = queue.Queue(maxsize=32)
            with SUB_LOCK:
                SUBSCRIBERS.append(q)
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                # 先给一份当前快照 —— 连上就有东西，不用等第一次变化
                snap = _snapshot()
                self.wfile.write(("event: state\ndata: %s\n\n"
                                  % json.dumps(snap, ensure_ascii=False)).encode())
                self.wfile.flush()
                _WATCH["rev"] = snap["rev"]
                while True:
                    try:
                        ev, payload = q.get(timeout=15)
                        chunk = "event: %s\ndata: %s\n\n" % (
                            ev, json.dumps(payload, ensure_ascii=False))
                    except queue.Empty:
                        chunk = ": ping\n\n"        # 心跳，防代理掐断
                    self.wfile.write(chunk.encode())
                    self.wfile.flush()
            except Exception:
                pass
            finally:
                with SUB_LOCK:
                    try:
                        SUBSCRIBERS.remove(q)
                    except Exception:
                        pass
            return

        if self.path.split("?")[0] == "/__sessions":
            from show.recorder import list_sessions, current_session
            try:
                cur = current_session()["id"]
            except Exception:
                cur = ""
            from show import schema as _sc
            rows = list_sessions(30)
            for m in rows:
                m["problems"] = _sc.problems(m)
            self._json({"current": cur, "sessions": rows})
            return
        super().do_GET()

    def do_POST(self):
        path = self.path.split("?")[0]
        n = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
        except Exception:
            self.send_error(400)
            return

        if path in ("/__interrupt", "/__phase", "/__mute", "/__mic", "/__subtitle"):
            # 转给语音服务。控制台和舞台同源，就不必折腾 CORS。
            import urllib.request as _ur
            body = json.dumps(data).encode()
            req = _ur.Request("http://127.0.0.1:8766" + path, data=body,
                              headers={"Content-Type": "application/json"})
            try:
                with _ur.urlopen(req, timeout=20) as r:
                    out = json.loads(r.read().decode() or "{}")
                self._json(out)
            except Exception as e:
                self._json({"ok": False, "why": str(e)[:80]})
            return

        if path == "/__touch":
            # 状态刚被写过，立刻推 —— 不等 watcher 那一轮
            try:
                snap = _snapshot()
                if snap["rev"] != _WATCH["rev"]:
                    _WATCH["rev"] = snap["rev"]
                    _publish("state", snap)
            except Exception:
                pass
            self._json({"ok": True})
            return

        if path == "/__work":
            from show import state as _st
            label = (data.get("label") or "").strip()
            if data.get("done") or (not label and not data.get("step")):
                _st.set_work()
            else:
                _st.set_work(label=label, step=(data.get("step") or "").strip())
            self._json({"ok": True})
            return

        if path in ("/__interrupt", "/__phase", "/__mute", "/__mic", "/__subtitle"):
            # 转给语音服务。控制台和舞台同源，就不必折腾 CORS。
            import urllib.request as _ur
            body = json.dumps(data).encode()
            req = _ur.Request("http://127.0.0.1:8766" + path, data=body,
                              headers={"Content-Type": "application/json"})
            try:
                with _ur.urlopen(req, timeout=20) as r:
                    out = json.loads(r.read().decode() or "{}")
                self._json(out)
            except Exception as e:
                self._json({"ok": False, "why": str(e)[:80]})
            return

        if path == "/__prep":
            self._json(self._prep_append(data))
            return
        if path == "/__reply":
            self._json(self._prep_dir(data))
            return
        if path == "/__upload":
            try:
                self._json(self._upload(data))
            except Exception as e:
                self._json({"ok": False, "why": str(e)})
            return
        if path == "/__link":
            try:
                self._json(self._link(data))
            except Exception as e:
                self._json({"ok": False, "why": str(e)})
            return
        if path != "/__state":
            self.send_error(404)
            return
        try:
            if data.get("state", {}).get("phase"):
                from show import state as _st
                _st.set_phase(data["state"]["phase"], data["state"].get("scene"))
        except Exception:
            pass
        with LOCK:
            STATE["rev"] += 1
            STATE["cid"] = data.get("cid", "")
            STATE["state"] = data.get("state", {})
            STATE["ts"] = time.time()
            rev = STATE["rev"]
        try:
            record(STATE["state"])
        except Exception:
            pass          # 记不下来也不能影响推流
        self._json({"rev": rev})

    def _json(self, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    ip = lan_ip()

    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    srv.daemon_threads = True
    _start_watcher()          # 唯一的轮询：盯文件，变了就推给页面

    line = "─" * 52
    print(line)
    from show.version import VERSION
    print("  co-cast v%s · 直播前台已启动" % VERSION)
    print(line)
    print("  舞台（共享这个窗口）")
    print("    http://localhost:%d/" % port)
    print("    http://%s:%d/" % (ip, port))
    print()
    print("  控制台（自己看，别共享）")
    print("    http://localhost:%d/?control=1" % port)
    print("    http://%s:%d/?control=1" % (ip, port))
    print()
    print("  手机遥控（同一 WiFi）")
    print("    http://%s:%d/?control=1" % (ip, port))
    print(line)
    print("  舞台和控制台可以用不同浏览器、不同设备；同步走本服务")
    print("  本场记录：%s" % (recorder.session_dir()))
    print("  Ctrl+C 停止")
    print(line, flush=True)

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


def _start_watcher():
    t = threading.Thread(target=_watch_loop, name="watch", daemon=True)
    t.start()


if __name__ == "__main__":
    main()
