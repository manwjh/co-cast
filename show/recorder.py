# -*- coding: utf-8 -*-
"""
每场直播的现场记录。

原则：
  1. **append-only JSONL**。直播中途断电也只丢最后一行，不丢整场。
  2. **每个生产者写自己的流**（舞台写 stage.jsonl，音频写 audio.jsonl），
     不在进程之间抢同一把锁。
  3. 写盘失败不许影响直播。录音记不下来是小事，直播断了是大事。

目录：
  sessions/.current.json          当前场次指针（只有 start_session 会换它）
  sessions/.counter               场次编号（递增，不从日期推）
  sessions/<id>/stage.jsonl       场景 / 文本 / 卡片
  sessions/<id>/audio.jsonl       断句 / 合成 / 打断 / ERLE
  sessions/<id>/transcript.md     由 transcript.py 生成
"""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
from app.config import cfg
SESSIONS = cfg.sessions_dir
POINTER = SESSIONS / ".current.json"


def tail_jsonl(path, limit: int = 80):
    """读 JSONL 尾部最多 `limit` 行，不整读文件。

    从文件尾往前提块读，最多读够 limit 行；行很长或文件很短时退化为
    全读也不超过整个文件。返回原始行（str，未解析），坏行由调用方跳过。
    """
    limit = max(1, int(limit))
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            buf = b""
            pos = size
            while pos > 0:
                take = min(64 * 1024, pos)
                pos -= take
                f.seek(pos)
                buf = f.read(take) + buf
                if buf.count(b"\n") >= limit + 1:
                    break
            lines = [ln for ln in buf.split(b"\n") if ln.strip()][-limit:]
            return [ln.decode("utf-8", errors="replace") for ln in lines]
    except OSError:
        return []


def _write_meta(meta: dict) -> None:
    """把这一场的身份写进它自己的目录。

    指针 .current.json 只有一个，开新场次就覆盖了；标题必须另存进本场目录，
    否则历史场次只剩一个编号。
    """
    try:
        d = SESSIONS / meta["id"]
        d.mkdir(parents=True, exist_ok=True)
        _write_json(d / "meta.json", meta)
    except Exception:
        pass


def _write_json(path: Path, data: dict) -> None:
    """读改写要原子：临时文件 + os.replace，读者不会看到半份 JSON。"""
    tmp = path.with_name("%s.%d.%d.tmp" % (path.name, os.getpid(), threading.get_ident()))
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, path)


def prune_empty(keep: str = "") -> list[str]:
    """删掉空场次：没有任何对话、没有准备记录、没有总结。

    空场次来自建场后没用上的目录（例如开播流程中断），清理时只碰编号目录。
    """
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


_TURNS_CACHE: dict[str, tuple] = {}


def _turns(path: Path) -> int:
    """数 ai.said 行。历史列表每 10s 轮询一次，长场次不能每次都整文件解析。"""
    try:
        st = path.stat()
    except OSError:
        return 0
    hit = _TURNS_CACHE.get(str(path))
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2]
    n = 0
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"type": "ai.said"' in line:
                    n += 1
    except OSError:
        return 0
    _TURNS_CACHE[str(path)] = (st.st_mtime, st.st_size, n)
    return n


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
            # 缺字段 / 旧 meta 不要覆盖掉目录名推出来的默认值。
            for k in ("title", "subtitle", "started_at", "no", "topics", "persona"):
                if m.get(k) is not None:
                    meta[k] = m[k]
        except Exception:
            pass
        # 统计：几轮对白（按文件 mtime/size 缓存，轮询不重复读长文件）
        meta["turns"] = _turns(d / "audio.jsonl")
        if not meta.get("started_at"):
            try:
                files = [f.stat().st_mtime for f in d.iterdir() if f.is_file()]
                if files:
                    meta["started_at"] = datetime.fromtimestamp(min(files)).isoformat(
                        timespec="seconds")
            except Exception:
                pass
        meta["has_summary"] = (d / "summary.md").exists()
        try:
            meta["size"] = sum(f.stat().st_size for f in d.iterdir() if f.is_file())
        except Exception:
            meta["size"] = 0
        out.append(meta)
    return out


_lock = threading.Lock()
_recorders: dict[str, "Recorder"] = {}


def delete_session(sid: str) -> bool:
    """删掉一整场（目录连内容）。**当前场不许删**：指针还指着它。

    返回 False = 没有这一场；当前场抛 ValueError，好让页面把原因说出来，
    而不是按钮点了没反应。删除不可恢复，二次确认由调用方负责。
    """
    sid = (sid or "").strip()
    # 只认编号目录：挡住 `../` 和 `.current.json` 这类非法目标。
    if not (sid.isascii() and sid.isdigit()):
        return False
    if sid == current_id():
        raise ValueError("当前场不能删，先开新一场再删")
    d = SESSIONS / sid
    if not d.is_dir():
        return False
    with _lock:                       # 和记录写入同一把锁：不删写到一半的文件
        shutil.rmtree(d)
        for k in [k for k in _TURNS_CACHE if k.startswith(str(d) + os.sep)]:
            _TURNS_CACHE.pop(k, None)
    return True


COUNTER = SESSIONS / ".counter"


def _next_no() -> int:
    """
    场次编号：递增，不看日期。

    日期做 id 有三个毛病：同一天开两场会撞、跨零点的场次会被当成两场、
    看目录根本不知道"这是第几场"。所以用编号，日期只作为元信息。
    """
    SESSIONS.mkdir(exist_ok=True)
    # 两个入口（/__newshow 与 live.py start）可能同时开新场：
    # 读 counter、扫目录、写 counter 必须在一把跨进程锁里完成。
    with open(SESSIONS / ".counter.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            n = 0
            try:
                n = int(COUNTER.read_text("utf-8").strip() or 0)
            except Exception:
                n = 0
            # counter 丢了 / 比目录旧时，不能让新场次复用已有目录 ——
            # 那会把上一场的事件继续追加进同一个 audio.jsonl。
            try:
                used = [int(d.name) for d in SESSIONS.iterdir()
                        if d.is_dir() and d.name.isdigit()]
                if used:
                    n = max([n] + used)
            except Exception:
                pass
            n += 1
            COUNTER.write_text(str(n), "utf-8")
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)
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
    except Exception:
        meta = None
    if not meta or not meta.get("id"):
        return dict(NO_SESSION)
    try:
        side = SESSIONS / meta["id"] / "meta.json"
        if side.exists():
            meta.update(json.loads(side.read_text("utf-8")))
    except Exception as e:
        _log("当前场 meta.json 损坏，按指针继续：%s", e, warn=True)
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


def _current_for_write() -> dict:
    """要改写的当前场次。没有就报错，绝不把空 id 写进指针。"""
    meta = peek_current() or current_session()
    if not (meta.get("id") or "").strip():
        raise ValueError("先 start 一场：还没有当前场次")
    return meta


def set_taxonomy(topics: list[str] | None = None, category: str | None = None) -> dict:
    """话题与分类。平台靠这个分发。没有当前场次时报错，不写空指针。"""
    meta = _current_for_write()
    if topics is not None:
        meta["topics"] = list(topics)[:6]
    if category is not None:
        meta["category"] = category
    _write_json(POINTER, meta)
    _write_meta(meta)
    return meta


def set_identity(title: str | None = None, subtitle: str | None = None,
                 persona: str | None = None) -> dict:
    """改当前场次的标题/副标题/人设（不用重开一场）。没有当前场次时报错。"""
    meta = _current_for_write()
    if title:
        meta["title"] = title
    if subtitle is not None:
        meta["subtitle"] = subtitle
    if persona is not None:
        meta["persona"] = (persona or "").strip()
    _write_json(POINTER, meta)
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
    _write_json(POINTER, meta)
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
            _write_json(POINTER, m)
            _write_meta(m)
        except Exception:
            pass
    return cid


def lane_conversation_id(lane: str = "talk") -> str:
    """一场直播里**每类会话**各自的续接键（/rtc §9.7）。

    主对话用本场 meta.conversation_id；聆听/翻译、计划、试听这些旁路
    用派生出来的固定后缀。为什么必须派生而不是各自 uuid：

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


BROKEN_RETRY_S = 30.0     # 写失败后隔这么久再试：磁盘临时满/权限抖动不该丢整场记录


def _log(msg: str, *a, warn: bool = False) -> None:
    try:
        from .logging_setup import get as _get
        lg = _get("agentic-rtc")
        (lg.warning if warn else lg.info)(msg, *a)
    except Exception:
        pass


class Recorder:
    """一条事件流。写失败不抛异常（不能打断直播），但必须留痕并自动重试。"""

    def __init__(self, stream: str, source: str):
        self.stream = stream
        self.source = source
        self.broken = False
        self._retry_at = 0.0
        self._warned = False
        self.n = 0
        self._last_check = 0.0
        self.session_id = ""
        self.path = Path(os.devnull)
        self.t0 = time.time()
        try:
            self._resolve()
        except Exception:
            # 还没有场次：不能就此永久闭嘴，emit 每 2 秒会再试一次。
            pass

    def _resolve(self) -> None:
        """重新指向当前场次。开新场时，正在跑的进程也要跟着换文件。"""
        meta = current_session()
        sid = meta.get("id") or ""
        if not sid:
            # 清掉旧场次身份：指针没了就不能继续往上一场的文件里追加。
            self.session_id = ""
            raise RuntimeError("还没有当前场次")
        d = SESSIONS / sid
        d.mkdir(parents=True, exist_ok=True)
        self.path = d / f"{self.stream}.jsonl"
        # 时间原点必须**跨进程一致**：用场次开播时刻，不用各自启动时刻。
        # 否则两条流合并时时间轴会错位 —— 这个坑只有合并时才会暴露。
        self.t0 = meta.get("started") or time.time()
        self.session_id = sid

    def emit(self, type_: str, **fields) -> None:
        now = time.time()
        # 写失败不是永久死亡：隔一会儿再试，否则磁盘/权限抖动一次就丢整场记录。
        if self.broken and now < self._retry_at:
            return
        if now - self._last_check > 2:        # 每 2 秒确认一次是否换了场次
            self._last_check = now
            try:
                self._resolve()
            except Exception:
                pass
        if not self.session_id:
            return                            # 还没开播：没有可写的场次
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
            if self.broken:
                self.broken = False
                self._warned = False
                _log("记录流已恢复：%s（%d 行）", self.stream, self.n)
        except Exception as e:
            self.broken = True
            self._retry_at = now + BROKEN_RETRY_S
            if not self._warned:
                self._warned = True
                _log("记录流写不进去（%s：%s）；每 %.0fs 重试一次，不影响直播",
                     self.stream, e, BROKEN_RETRY_S, warn=True)


def status() -> dict:
    """给 /__health：哪条记录流断了、写到第几行。"""
    return {k: {"broken": r.broken, "rows": r.n}
            for k, r in _recorders.items()}


def get(stream: str, source: str | None = None) -> Recorder:
    key = stream
    r = _recorders.get(key)
    if r is None:
        r = Recorder(stream, source or stream)
        _recorders[key] = r
    return r
