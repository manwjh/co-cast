# -*- coding: utf-8 -*-
"""委托结果库（assist.pull）：正文留本地，/rtc 只拿摘要、按需来拉。

旧的委托契约是「查完把正文回给 /rtc」（`assist.result`）。pull 契约反过来：

    /rtc 发 assist.request(result_mode="pull")
    端侧查完 → 落库 → 只报 assist.done {summary, size_bytes, expires_at}
    /rtc 摘要不够 → 发 assist.fetch → 端侧回一段有界切片 assist.content

所以这里只需要三件事：**写得进、查得到、切得准**。

存储（都是 sessions/<场次>/ 下的磁盘真源，不引入数据库）：
  delegations.jsonl      索引：一条委托一行（id / 摘要 / 大小 / TTL / revision）
  delegations/<id>.txt   正文：完整结果，只在 fetch 时读

为什么不上 SQLite：一场直播的委托是「几条、几 KB 文本」，JSONL + 文件
和现有 sessions/ 目录的读法一致，也能直接被 grep/复盘；等真到了成千上万
条、要按字段检索时再换不迟。

隐私边界（契约 §12）：正文只在本地，日志只打 id/status/大小；本模块
不打印正文，`read()` 的返回由调用方决定怎么用。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from .recorder import SESSIONS, current_id

TTL = 24 * 3600                 # 契约建议 24h（≥ /rtc conversation TTL 1h）
MAX_CONTENT = 4 * 1024 * 1024   # 单份正文上限：再大就不该走委托回包
MAX_CHUNK = 8192                # 未指定 max_bytes 时的默认切片
SUMMARY_MAX = 200

_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


def _sid(sid: str = "") -> str:
    return (sid or current_id() or "").strip()


def _dir(sid: str) -> Path:
    return SESSIONS / sid / "delegations"


def _index(sid: str) -> Path:
    return SESSIONS / sid / "delegations.jsonl"


def _fname(did: str) -> str:
    """id 里的 `:` 在某些文件系统上不友好，落盘用安全名，索引里保留原 id。"""
    return _SAFE.sub("_", did) + ".txt"


def _rows(sid: str) -> list[dict]:
    p = _index(sid)
    if not p.exists():
        return []
    out = []
    for line in p.read_text("utf-8", errors="replace").splitlines():
        try:
            r = json.loads(line)
        except Exception:
            continue
        if isinstance(r, dict) and r.get("id"):
            out.append(r)
    return out


def _latest(sid: str, did: str) -> dict | None:
    """同一 id 取 revision 最大的一行（后写的覆盖先写的）。"""
    best = None
    for r in _rows(sid):
        if r.get("id") != did:
            continue
        if best is None or int(r.get("revision") or 0) >= int(best.get("revision") or 0):
            best = r
    return best


def summary_of(text: str, limit: int = SUMMARY_MAX) -> str:
    """正文 → 有界事实摘要：压空白、尽量断在句末，不添话术。"""
    s = " ".join((text or "").split())
    if len(s) <= limit:
        return s
    cut = s[:limit]
    for sep in ("。", "；", "！", "？", ".", ";", "，", ","):
        i = cut.rfind(sep)
        if i >= limit // 2:
            return cut[:i + 1]
    return cut


# ---------------------------------------------------------------- 写

def put(did: str, *, task: str = "", status: str = "ok",
        summary: str = "", content: str = "",
        content_type: str = "text/plain", encoding: str = "utf-8",
        conversation_id: str = "", revision: int = 1,
        ttl: float = TTL, sid: str = "") -> dict | None:
    """落一份委托结果。写文件成功后才写索引（索引就是「可取」的提交点）。"""
    sid = _sid(sid)
    if not sid or not _ID_RE.match(did or ""):
        return None
    if status not in ("ok", "error", "canceled"):
        status = "error"
    now = time.time()
    data = (content or "").encode("utf-8")[:MAX_CONTENT]
    rel = ""
    try:
        d = _dir(sid)
        d.mkdir(parents=True, exist_ok=True)
        if data:
            name = _fname(did)
            tmp = d / (name + ".tmp")
            tmp.write_bytes(data)
            try:
                os.chmod(tmp, 0o600)    # 正文只给本用户读（契约 §12）
            except Exception:
                pass
            tmp.replace(d / name)       # 原子替换：别让 fetch 读到半份
            rel = "delegations/" + name
    except Exception:
        return None
    row = {
        "type": "delegation",
        "id": did,
        "conversation_id": (conversation_id or "").strip()[:80],
        "task": (task or "").strip()[:500],
        "status": status,
        "summary": summary_of(summary or content),
        "content_type": content_type or "text/plain",
        "encoding": encoding or "utf-8",
        "size_bytes": len(data),
        "path": rel,
        "revision": max(1, int(revision or 1)),
        "created_at": now,
        "updated_at": now,
        "expires_at": now + max(1.0, float(ttl or TTL)),
    }
    try:
        p = _index(sid)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        return None
    return row


def exists(did: str, *, sid: str = "") -> bool:
    """这个 id 有没有留下过任何一行（含已取消/过期）。"""
    sid = _sid(sid)
    return bool(sid and did and _latest(sid, did))


def cancel(did: str, *, sid: str = "") -> dict | None:
    """显式取消：标记终态并删正文（fetch 之后回 not_found）。返回新行。"""
    sid = _sid(sid)
    row = _latest(sid, did) if sid else None
    if row is None:
        return None
    try:
        p = Path(SESSIONS) / sid / (row.get("path") or "")
        if row.get("path") and p.is_file():
            p.unlink()
    except Exception:
        pass
    now = time.time()
    new = dict(row)
    new.update({"status": "canceled", "summary": "已取消", "size_bytes": 0,
                "path": "", "updated_at": now,
                "revision": int(row.get("revision") or 1) + 1})
    try:
        with open(_index(sid), "a", encoding="utf-8") as f:
            f.write(json.dumps(new, ensure_ascii=False) + "\n")
    except Exception:
        return None
    return new


# ---------------------------------------------------------------- 读

def get(did: str, *, sid: str = "") -> dict | None:
    """取一份未过期、可用的结果元信息；过期/不存在/非 ok 都返回 None。"""
    sid = _sid(sid)
    if not sid or not did:
        return None
    row = _latest(sid, did)
    if not row:
        return None
    if row.get("status") != "ok":
        return None
    if float(row.get("expires_at") or 0) <= time.time():
        return None
    return row


def read(did: str, offset: int = 0, max_bytes: int = MAX_CHUNK,
         *, sid: str = "") -> dict:
    """按 fetch 的语义切一段正文。返回 ``{ok, ...}``，失败带 reason。"""
    sid = _sid(sid)
    if not sid or not did:
        return {"ok": False, "reason": "not_found"}
    row = _latest(sid, did)
    if not row:
        return {"ok": False, "reason": "not_found"}
    if row.get("status") != "ok":
        return {"ok": False, "reason": "not_found"}
    if float(row.get("expires_at") or 0) <= time.time():
        return {"ok": False, "reason": "expired"}
    if not row.get("path"):
        return {"ok": False, "reason": "not_found"}
    try:
        raw = (SESSIONS / sid / row["path"]).read_bytes()
    except Exception:
        return {"ok": False, "reason": "not_found"}
    try:
        off = max(0, int(offset or 0))
    except Exception:
        off = 0
    try:
        cap = max(1, min(int(max_bytes or MAX_CHUNK), 1024 * 1024))
    except Exception:
        cap = MAX_CHUNK
    chunk = raw[off:off + cap]
    # 不切坏多字节字符：让解码器丢掉尾部残字节，再按实际字节数算 next_offset
    text = chunk.decode("utf-8", errors="ignore")
    used = len(text.encode("utf-8"))
    end = off + used
    truncated = end < len(raw)
    return {
        "ok": True,
        "content": text,
        "content_type": row.get("content_type") or "text/plain",
        "encoding": "utf-8",
        "total_bytes": len(raw),
        "truncated": truncated,
        "next_offset": end if truncated else None,
    }


def recent(seconds: float = 600, *, sid: str = "", conversation_id: str = "",
           limit: int = 20) -> list[dict]:
    """重连补报用：最近 N 秒内、未过期、可取的 done（每个 id 一条）。"""
    sid = _sid(sid)
    if not sid:
        return []
    cut = time.time() - max(1.0, float(seconds))
    # 先按 id 收敛到最新一版，再按状态/时效过滤：
    # 否则「取消前一版是 ok」的旧行会被当成未取回的结果重报出去。
    latest: dict[str, dict] = {}
    for r in _rows(sid):
        old = latest.get(r["id"])
        if old is None or int(r.get("revision") or 0) >= int(old.get("revision") or 0):
            latest[r["id"]] = r
    out = []
    for r in latest.values():
        if r.get("status") != "ok":
            continue
        if r.get("fetched_at"):
            continue          # 已经取回过：/rtc 拿它表达过，不再补报（契约 §5.3.5）
        if float(r.get("expires_at") or 0) <= time.time():
            continue
        if float(r.get("created_at") or 0) < cut:
            continue
        if conversation_id and (r.get("conversation_id") or "") != conversation_id:
            continue
        out.append(r)
    rows = sorted(out, key=lambda r: float(r.get("created_at") or 0))
    return rows[-max(1, int(limit)):]


def touch_fetched(did: str, *, sid: str = "") -> bool:
    """记一笔「这份结果被 fetch 过」，重连补报就不再重发它。

    只追加一行同 revision 的副本：`_latest` 取后写的，内容字段不动。
    """
    sid = _sid(sid)
    row = _latest(sid, did) if sid else None
    if row is None:
        return False
    now = time.time()
    new = dict(row)
    new["fetched_at"] = now
    new["updated_at"] = now
    try:
        with open(_index(sid), "a", encoding="utf-8") as f:
            f.write(json.dumps(new, ensure_ascii=False) + "\n")
    except Exception:
        return False
    return True


def count(sid: str = "") -> int:
    sid = _sid(sid)
    return len(_rows(sid)) if sid else 0


def sweep(sid: str = "", now: float | None = None) -> int:
    """清掉过期正文（行保留，只删文件），返回清理数量。"""
    sid = _sid(sid)
    if not sid:
        return 0
    now = time.time() if now is None else float(now)
    n = 0
    for r in _rows(sid):
        if float(r.get("expires_at") or 0) > now or not r.get("path"):
            continue
        try:
            p = SESSIONS / sid / r["path"]
            if p.is_file():
                p.unlink()
                n += 1
        except Exception:
            continue
    return n
