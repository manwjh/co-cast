# -*- coding: utf-8 -*-
"""
每场直播的现场记录。

原则：
  1. **append-only JSONL**。直播中途断电也只丢最后一行，不丢整场。
  2. **每个生产者写自己的流**（舞台写 stage.jsonl，音频写 audio.jsonl），
     不在进程之间抢同一把锁 —— 这是上一轮解耦思路的延续。
  3. 写盘失败不许影响直播。录音记不下来是小事，直播断了是大事。

目录：
  sessions/.current.json          当前场次指针（8 小时自动换场）
  sessions/.counter               场次编号（递增，不从日期推）
  sessions/<no>/stage.jsonl       场景 / 文本 / 卡片
  sessions/<id>/audio.jsonl       断句 / 合成 / 打断 / ERLE
  sessions/<id>/transcript.md     由 transcript.py 生成
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
from app.config import cfg
SESSIONS = cfg.sessions_dir
POINTER = SESSIONS / ".current.json"


def _write_meta(meta: dict) -> None:
    """把这一场的身份写进它自己的目录。

    指针 .current.json 只有一个，开新场次就覆盖了 ——
    历史场次的标题就是这么丢的。
    """
    try:
        d = SESSIONS / meta["id"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
    except Exception:
        pass


def prune_empty(keep: str = "") -> list[str]:
    """删掉空场次：没有任何对话、没有准备记录、没有总结。

    它们是怎么来的：`current_session()` 在被读的时候顺手创建了一个。
    读一次就多一场 —— 一晚上能攒出十几个"未命名直播"。
    """
    import shutil
    gone = []
    try:
        dirs = [d for d in SESSIONS.iterdir() if d.is_dir() and d.name.isdigit()]
    except Exception:
        return gone
    for d in dirs:
        if d.name == keep:
            continue
        try:
            if (d / "audio.jsonl").exists() and (d / "audio.jsonl").stat().st_size > 0:
                continue
            if (d / "prep.jsonl").exists() and (d / "prep.jsonl").stat().st_size > 0:
                continue
            if (d / "summary.md").exists():
                continue
            shutil.rmtree(d)
            gone.append(d.name)
        except Exception:
            pass
    return gone


def list_sessions(limit: int = 20) -> list[dict]:
    """所有场次，新的在前。读各自的 meta.json，没有就退回目录名。"""
    out = []
    try:
        dirs = sorted([d for d in SESSIONS.iterdir()
                       if d.is_dir() and d.name.isdigit()], reverse=True)
    except Exception:
        return []
    for d in dirs[:limit]:
        meta = {"id": d.name, "no": int(d.name), "title": "", "started_at": ""}
        try:
            m = json.loads((d / "meta.json").read_text("utf-8"))
            meta.update({k: m.get(k) for k in
                         ("title", "subtitle", "started_at", "no", "topics", "persona")})
        except Exception:
            pass
        # 统计：几轮对白、有没有总结
        try:
            rows = (d / "audio.jsonl").read_text("utf-8", errors="replace").splitlines()
            kinds = [json.loads(r).get("type") for r in rows if r.strip()]
            meta["turns"] = kinds.count("ai.said")
        except Exception:
            meta["turns"] = 0
        if not meta.get("started_at"):
            try:
                files = [f.stat().st_mtime for f in d.iterdir() if f.is_file()]
                if files:
                    meta["started_at"] = datetime.fromtimestamp(min(files)).isoformat(
                        timespec="seconds")
            except Exception:
                pass
        meta["has_summary"] = (d / "summary.md").exists()
        meta["size"] = sum(f.stat().st_size for f in d.iterdir() if f.is_file())
        out.append(meta)
    return out


_lock = threading.Lock()
_recorders: dict[str, "Recorder"] = {}


COUNTER = SESSIONS / ".counter"


def _next_no() -> int:
    """
    场次编号：递增，不看日期。

    日期做 id 有三个毛病：同一天开两场会撞、跨零点的场次会被当成两场、
    看目录根本不知道"这是第几场"。所以用编号，日期只作为元信息。
    """
    n = 0
    try:
        n = int(COUNTER.read_text("utf-8").strip() or 0)
    except Exception:
        n = 0
    n += 1
    SESSIONS.mkdir(exist_ok=True)
    COUNTER.write_text(str(n), "utf-8")
    return n


def _new_id() -> str:
    return "%04d" % _next_no()


def label(meta: dict) -> str:
    """人看的那一行：第 3 场 · 标题"""
    no = meta.get("no")
    t = meta.get("title") or "未命名直播"
    return ("第 %s 场 · %s" % (no, t)) if no else t


NO_SESSION = {"id": "", "no": 0, "title": "", "subtitle": "",
              "started_at": "", "topics": [], "category": ""}


def current_session() -> dict:
    """当前场次的元信息。**只读，绝不创建。**

    只读调用（页面拉准备记录、委托、提炼）绝不能顺手建场次，
    否则会凭空多出"未命名直播"空场次。

    开新场次只有一个入口：start_session()。
    """
    SESSIONS.mkdir(exist_ok=True)
    meta = None
    try:
        meta = json.loads(POINTER.read_text("utf-8"))
        side = SESSIONS / meta["id"] / "meta.json"
        if side.exists():
            meta.update(json.loads(side.read_text("utf-8")))
    except Exception:
        meta = None
    if not meta or not meta.get("id"):
        return dict(NO_SESSION)
    return meta


def current_id() -> str:
    """当前场次 id；没有就是空串。只读。"""
    return current_session().get("id") or ""


def peek_current() -> dict | None:
    """只看当前指针，**不创建**。开新场次前取上一场用。"""
    try:
        return json.loads(POINTER.read_text("utf-8"))
    except Exception:
        return None


def set_taxonomy(topics: list[str] | None = None, category: str | None = None) -> dict:
    """话题与分类。平台靠这个分发。"""
    meta = peek_current() or current_session()
    if topics is not None:
        meta["topics"] = list(topics)[:6]
    if category is not None:
        meta["category"] = category
    POINTER.write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
    _write_meta(meta)
    return meta


def set_identity(title: str | None = None, subtitle: str | None = None,
                 persona: str | None = None) -> dict:
    """改当前场次的标题/副标题/人设（不用重开一场）。"""
    meta = peek_current() or current_session()
    if title:
        meta["title"] = title
    if subtitle is not None:
        meta["subtitle"] = subtitle
    if persona is not None:
        meta["persona"] = (persona or "").strip()
    POINTER.write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
    _write_meta(meta)
    return meta


def start_session(title: str, persona: str | None = None) -> dict:
    """强制开新一场（直播开始时调用）。编号递增，不按日期。"""
    SESSIONS.mkdir(exist_ok=True)
    nid = _new_id()
    meta = {
        "id": nid,
        "no": int(nid),
        "started": time.time(),
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "title": title,
        "subtitle": "",
        "persona": (persona or "").strip(),
        "topics": [],
        "category": "",
        # /rtc 的会话续接键：一场一个，断线/刷新后带回来就能接上历史。
        # 用 UUID 不用场次号：同一把 key 下知道 id 的实例可以接管会话。
        "conversation_id": uuid.uuid4().hex,
    }
    (SESSIONS / meta["id"]).mkdir(exist_ok=True)
    POINTER.write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
    _write_meta(meta)
    return meta


def ensure_conversation_id(meta: dict | None = None) -> str:
    """本场对话的续接键（/rtc 的 conversation_id）。

    新场次在 start_session 里就生成了；老的场次没有，这里现场补一个并写回
    meta —— 不能每次重连都换 id，否则服务端永远接不上历史。
    """
    m = dict(meta or current_session())
    cid = (m.get("conversation_id") or "").strip()
    if cid:
        return cid
    cid = uuid.uuid4().hex
    if m.get("id"):
        try:
            m["conversation_id"] = cid
            POINTER.write_text(json.dumps(m, ensure_ascii=False, indent=2), "utf-8")
            _write_meta(m)
        except Exception:
            pass
    return cid


def lane_conversation_id(lane: str = "talk") -> str:
    """一场直播里**每类会话**各自的续接键（/rtc §9.7）。

    主对话用场次 id 本身；聆听/翻译、计划、试听这些旁路用派生出来的
    固定后缀。为什么必须派生而不是各自 uuid：

      · 同一场里刷新多少次，每条 lane 都是同一个 conversation_id ——
        服务端才能续上 config/history，而不是每连一次建一个新会话；
      · 不同 lane 必须不同 id —— 同一个 id 只允许一条活连接，主对话和
        聆听会话共用一个 id 会互相接管（replaced / 4001）。

    /rtc 的 id 字符集是 [A-Za-z0-9_.:-]，用 `-` 拼后缀不会越界。
    """
    base = ensure_conversation_id()
    lane = (lane or "").strip()
    if not base or not lane or lane == "talk":
        return base
    return "%s-%s" % (base, lane)


class Recorder:
    """一条事件流。写失败就自动闭嘴，不抛异常。"""

    def __init__(self, stream: str, source: str):
        self.stream = stream
        self.source = source
        self.broken = False
        self.n = 0
        self._last_check = 0.0
        self.session_id = ""
        try:
            self._resolve()
        except Exception:
            self.broken = True
            self.path = Path(os.devnull)

    def _resolve(self) -> None:
        """重新指向当前场次。开新场时，正在跑的进程也要跟着换文件。"""
        meta = current_session()
        d = SESSIONS / meta["id"]
        d.mkdir(parents=True, exist_ok=True)
        self.path = d / f"{self.stream}.jsonl"
        # 时间原点必须**跨进程一致**：用场次开播时刻，不用各自启动时刻。
        # 否则两条流合并时时间轴会错位 —— 这个坑只有合并时才会暴露。
        self.t0 = meta["started"]
        self.session_id = meta["id"]

    def emit(self, type_: str, **fields) -> None:
        if self.broken:
            return
        now = time.time()
        if now - self._last_check > 2:        # 每 2 秒确认一次是否换了场次
            self._last_check = now
            try:
                self._resolve()
            except Exception:
                pass
        row = {
            "t": round(now - self.t0, 3),                   # 相对**场次开播**，跨进程可对齐
            "wall": datetime.now().isoformat(timespec="milliseconds"),
            "src": self.source,
            "type": type_,
            **fields,
        }
        line = json.dumps(row, ensure_ascii=False)
        try:
            with _lock:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
                self.n += 1
        except Exception:
            self.broken = True


def get(stream: str, source: str | None = None) -> Recorder:
    key = stream
    r = _recorders.get(key)
    if r is None:
        r = Recorder(stream, source or stream)
        _recorders[key] = r
    return r
