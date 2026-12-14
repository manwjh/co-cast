# -*- coding: utf-8 -*-
"""内层全息世界的 GLB 自动导出：holo-src/ 里的 .blend → GLB → 登记进世界库。

用法：把工程文件放进仓库根的 holo-src/（不进版本控制），后端每几秒扫一遍，
发现新的或改过的 .blend 就用 Blender 无头导出一份 GLB，落在
frontend/public/models/holo/auto/；导出成功后自动登记/更新世界库里同 url 那条（删掉的世界记
在 suppressed 里，重导不会自动复活；世界库是「内层世界」的唯一列表）。

每个 .blend 可以配一个同名 .json（导出参数 + 世界字段），例如：

    holo-src/yuanmingyuan.blend
    holo-src/yuanmingyuan.json
    {
      "name": "圆明园 · 远瀛观",
      "hint": "长春园西洋楼",
      "place": "right",
      "edge": "#ffd9a0",
      "collection": ["远瀛观与大水法"]
    }

不给 json 就导出整个场景、名字用文件名。世界字段（name / hint / place / edge / maxHeight /
clips）写进世界库记录；导出字段（collection / object / frames / apply / keepUv / keepImages）
转给 tools/blender/export_holo.py。
安全口径（.blend 里可以带脚本）：
  * 一律 --disable-autoexec + --factory-startup，工程里的脚本不执行；
  * 只读打开，全程不保存用户的工程文件；
  * 只扫 holo-src/ 这一层，不递归，文件名要过白名单；
  * 先导到临时文件再原子改名，导一半的 GLB 不会被前端加载。

直播中（phase=live）不开新的导出：Blender 很吃 CPU，会抢直播的算力。
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import re
import shutil
import signal
import time
from pathlib import Path

from app.config import ROOT

SRC_DIR = Path(os.environ.get("LIVE_HOLO_SRC") or (ROOT / "holo-src"))
OUT_DIR = Path(os.environ.get("LIVE_HOLO_OUT")
               or (ROOT / "frontend" / "public" / "models" / "holo" / "auto"))
STATE_DIR = Path(os.environ.get("LIVE_HOLO_STATE") or (ROOT / ".private" / "holo-export"))
SCRIPT = ROOT / "tools" / "blender" / "export_holo.py"
URL_PREFIX = "/models/holo/auto/"

SCAN_INTERVAL = 3.0
EXPORT_TIMEOUT = float(os.environ.get("LIVE_HOLO_TIMEOUT") or 900)
# 天花板 8.55 米：影像别顶穿。
MAX_HEIGHT_LIMIT = 8.5

_STEM_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_EDGE_RE = re.compile(r"#[0-9a-fA-F]{6}\Z")
_FRAMES_RE = re.compile(r"\d+(-\d+)?\Z")
_PLACES = ("center", "left", "right")
_BLENDER_CANDIDATES = (
    "/opt/homebrew/bin/blender",
    "/usr/local/bin/blender",
    "/Applications/Blender.app/Contents/MacOS/Blender",
)

# 正在导出的工程（一次只跑一个）：stem -> {"state": "running"}
_JOBS: dict[str, dict] = {}
_WAKE: asyncio.Event | None = None
_WARNED: set[str] = set()


def _log(msg: str) -> None:
    print("[holo] %s" % msg, flush=True)


def _log_once(key: str, msg: str) -> None:
    if key in _WARNED:
        return
    _WARNED.add(key)
    _log(msg)


def find_blender() -> str | None:
    """Blender 可执行文件；找不到返回 None（不抛：没装 Blender 只是不自动导出）。"""
    env = (os.environ.get("LIVE_HOLO_BLENDER") or "").strip()
    if env:
        return env if Path(env).is_file() else shutil.which(env)
    for cand in _BLENDER_CANDIDATES:
        if Path(cand).is_file():
            return cand
    return shutil.which("blender")


def _sig(path: Path) -> list[int]:
    """文件指纹：改了时间或大小就算变了。"""
    try:
        st = path.stat()
    except OSError:
        return [0, 0]
    return [int(st.st_mtime), int(st.st_size)]


def source_signature(blend: Path, cfg: Path) -> dict:
    return {"blend": _sig(blend), "cfg": _sig(cfg)}


def load_sidecar(path: Path) -> tuple[dict, str]:
    """同名 .json 配置；没有就空 dict，读不了就把原因带回去。"""
    if not path.is_file():
        return {}, ""
    try:
        data = json.loads(path.read_text("utf-8"))
    except Exception as e:
        return {}, "配置 %s 读不了：%s" % (path.name, e)
    if not isinstance(data, dict):
        return {}, "配置 %s 不是一个对象" % path.name
    return data, ""


def clean_entry(stem: str, cfg: dict) -> tuple[dict | None, str]:
    """一条世界的规格（登记进世界库用）；配置里有不合规的字段就整条不认，免得带着错值进库。"""
    name = cfg.get("name")
    name = name.strip() if isinstance(name, str) else ""
    hint = cfg.get("hint")
    hint = hint.strip() if isinstance(hint, str) else ""
    entry: dict = {
        "id": "glb:auto-" + stem,
        "name": (name or stem)[:40],
        "hint": (hint or ("由 holo-src/%s.blend 自动导出" % stem))[:80],
        "url": URL_PREFIX + stem + ".glb",
    }
    place = cfg.get("place")
    if place is not None:
        if place not in _PLACES:
            return None, "place 只能是 center / left / right"
        entry["place"] = place
    edge = cfg.get("edge")
    if edge is not None:
        if not isinstance(edge, str) or not _EDGE_RE.match(edge):
            return None, "edge 要是 #rrggbb"
        entry["edge"] = edge
    max_height = cfg.get("maxHeight")
    if max_height is not None:
        if (isinstance(max_height, bool) or not isinstance(max_height, (int, float))
                or not (0 < float(max_height) <= MAX_HEIGHT_LIMIT)):
            return None, "maxHeight 要在 0 ~ %.1f 米之间" % MAX_HEIGHT_LIMIT
        entry["maxHeight"] = float(max_height)
    clips = cfg.get("clips")
    if clips is not None:
        if (not isinstance(clips, list) or len(clips) > 8
                or not all(isinstance(c, str) and c.strip() for c in clips)):
            return None, "clips 要是动画片段名的数组（最多 8 段）"
        entry["clips"] = [c.strip() for c in clips]
    return entry, ""


def export_options(cfg: dict) -> tuple[dict | None, str]:
    """导出参数（转给 export_holo.py 的命令行）。"""
    def names(key: str) -> list[str]:
        raw = cfg.get(key)
        if raw is None:
            return []
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list) or not all(isinstance(x, str) and x.strip() for x in raw):
            raise ValueError("%s 要是名字或名字数组" % key)
        return [x.strip() for x in raw]

    try:
        opts: dict = {"collection": names("collection"), "object": names("object")}
    except ValueError as e:
        return None, str(e)
    frames = cfg.get("frames")
    if frames is None:
        opts["frames"] = ""
    elif isinstance(frames, str) and _FRAMES_RE.match(frames.strip()):
        opts["frames"] = frames.strip()
    else:
        return None, "frames 要是「起始帧-结束帧」，例如 1-120"
    for key, default in (("apply", True), ("keepUv", False), ("keepImages", False)):
        raw = cfg.get(key)
        if raw is None:
            opts[key] = default
        elif isinstance(raw, bool):
            opts[key] = raw
        else:
            return None, "%s 要是 true / false" % key
    return opts, ""


def build_argv(blender: str, blend: Path, out: Path, opts: dict) -> list[str]:
    """Blender 命令行。--factory-startup 必须在工程文件之前：不读用户偏好里的脚本。"""
    argv = [blender, "--factory-startup", "--disable-autoexec", "-b", str(blend),
            "--python-exit-code", "1", "--python", str(SCRIPT), "--", "--out", str(out)]
    for name in opts.get("collection") or []:
        argv += ["--collection", name]
    for name in opts.get("object") or []:
        argv += ["--object", name]
    if opts.get("frames"):
        argv += ["--frames", opts["frames"]]
    if not opts.get("apply", True):
        argv.append("--no-apply")
    if opts.get("keepUv"):
        argv.append("--keep-uv")
    if opts.get("keepImages"):
        argv.append("--keep-images")
    return argv


def _stamp_path(stem: str) -> Path:
    return STATE_DIR / (stem + ".stamp.json")


def load_stamp(stem: str) -> dict:
    try:
        data = json.loads(_stamp_path(stem).read_text("utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def write_stamp(stem: str, sig: dict, ok: bool, error: str = "", size: int = 0) -> None:
    """记下「这份源文件导过了、结果如何」：重启不重导，改了源文件才重导。"""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    _stamp_path(stem).write_text(json.dumps({
        "sig": sig, "ok": ok, "error": error, "bytes": size, "finished": time.time(),
    }, ensure_ascii=False), "utf-8")


def scan() -> list[dict]:
    """扫一遍 holo-src/，给出每个工程的世界规格与导出状态。"""
    items: list[dict] = []
    try:
        blends = sorted(p for p in SRC_DIR.iterdir()
                        if p.is_file() and p.suffix.lower() == ".blend")
    except OSError:
        return items
    for blend in blends:
        stem = blend.stem
        item = {"stem": stem, "id": "glb:auto-" + stem, "name": stem, "state": "pending",
                "error": "", "bytes": 0, "finished": 0.0, "entry": None}
        items.append(item)
        if not _STEM_RE.fullmatch(stem):
            item.update(state="failed",
                        error="文件名只能用字母、数字和 . _ -（且以字母数字开头）")
            continue
        cfg_path = SRC_DIR / (stem + ".json")
        cfg, cfg_err = load_sidecar(cfg_path)
        entry, entry_err = clean_entry(stem, cfg)
        _, opts_err = export_options(cfg)
        if entry:
            item["name"] = entry["name"]
        if (_JOBS.get(stem) or {}).get("state") == "running":
            item.update(state="running")
            continue
        err = cfg_err or entry_err or opts_err
        if err:
            item.update(state="failed", error=err)
            continue
        stamp = load_stamp(stem)
        out = OUT_DIR / (stem + ".glb")
        if stamp.get("sig") != source_signature(blend, cfg_path):
            continue  # 还没导、或源文件改过：排队
        if not stamp.get("ok"):
            # 失败要等源文件变了（或手动重导）才再试：失败时本来就没有产物文件，
            # 不能因为「文件不在」就当成没导过，否则会一遍遍重试。
            item.update(state="failed", error=str(stamp.get("error") or "导出失败"))
        elif not out.is_file():
            continue  # 导出成功过，但产物被删了：重新排队
        else:
            try:
                size = out.stat().st_size
            except OSError:
                continue
            item.update(state="ready", entry=entry, bytes=size,
                        finished=float(stamp.get("finished") or 0.0))
    return items


def snapshot() -> dict:
    """给外部的导出状态：就绪的世界规格 + 每个工程的状态；paused 说明直播中暂停了 Blender。"""
    items = scan()
    return {
        "ok": True,
        "blender": bool(find_blender()),
        "paused": _is_live(),
        "src": str(SRC_DIR),
        "entries": [i["entry"] for i in items if i["state"] == "ready" and i["entry"]],
        "jobs": [{k: i[k] for k in ("id", "stem", "name", "state", "error", "bytes", "finished")}
                 for i in items],
    }


def request_export(stem: str | None = None) -> tuple[bool, str]:
    """手动重导某个工程（删掉印记，下一轮扫描重新排队）；不给名字只是催一次扫描。"""
    if not stem:
        return True, ""
    if not _STEM_RE.fullmatch(stem) or not (SRC_DIR / (stem + ".blend")).is_file():
        return False, "holo-src 里没有 %s.blend" % stem
    try:
        _stamp_path(stem).unlink(missing_ok=True)
    except OSError as e:
        return False, "清不掉导出印记：%s" % e
    return True, ""


def model_path(name: str) -> Path | None:
    """/models/holo/auto/ 下的 GLB 文件；越界、不是 .glb、隐藏文件一律不给。"""
    if (not name or "/" in name or "\\" in name or name.startswith(".")
            or not name.endswith(".glb")):
        return None
    try:
        root = OUT_DIR.resolve()
        target = (root / name).resolve()
    except OSError:
        return None
    if root not in target.parents or not target.is_file():
        return None
    return target


def _is_live() -> bool:
    try:
        from app import state as _st
        return _st.read().get("phase") == "live"
    except Exception:
        return False


def _tail(text: str, lines: int = 6) -> str:
    rows = [r.strip() for r in text.splitlines() if r.strip()]
    return " / ".join(rows[-lines:])[:400]


def _kill(proc) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _register_world(stem: str, cfg: dict) -> None:
    """导出成功 → 世界库里对应上一条记录（没有就建，有就更新）。

    世界库是唯一来源：导出的 GLB 不进库就选不到。同一个 url 视为同一个世界，
    重导只更新参数，不会越积越多。
    """
    entry, why = clean_entry(stem, cfg)
    if entry is None:
        _log("导出成功但世界配置不合法（%s）：不登记世界" % why)
        return
    try:
        from app import holo_worlds as hw
        if hw.is_suppressed(entry["url"]):
            return   # 用户删过这个世界：重导不再自动把它加回来（手动写进库会取消墓碑）
        params = {"url": entry["url"]}
        for key in ("place", "maxHeight", "clips"):
            if entry.get(key) is not None:
                params[key] = entry[key]
        spec = {"name": entry["name"], "hint": entry["hint"], "kind": "glb", "params": params}
        if entry.get("edge"):
            spec["palette"] = {"edge": entry["edge"]}
        for world in hw.list_worlds():
            if world.get("kind") == "glb" and (world.get("params") or {}).get("url") == entry["url"]:
                hw.update(world["id"], spec)
                return
        hw.create(spec)
    except Exception as e:  # 登记失败不该把导出也判成失败
        _log("登记世界失败 %s：%s" % (stem, e))


async def _run_export(item: dict, blender: str) -> None:
    stem = item["stem"]
    blend = SRC_DIR / (stem + ".blend")
    cfg_path = SRC_DIR / (stem + ".json")
    cfg, _ = load_sidecar(cfg_path)
    opts, err = export_options(cfg)
    sig = source_signature(blend, cfg_path)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    # 先导到隐藏的临时文件，成功了再原子改名：前端永远拿不到导了一半的 GLB。
    tmp = OUT_DIR / (".%s.%d.glb" % (stem, os.getpid()))
    final = OUT_DIR / (stem + ".glb")
    _JOBS[stem] = {"state": "running"}
    started = time.time()
    text = ""
    try:
        if opts is None:
            raise RuntimeError(err or "导出参数读不了")
        proc = await asyncio.create_subprocess_exec(
            *build_argv(blender, blend, tmp, opts),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            cwd=str(ROOT), start_new_session=True)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=EXPORT_TIMEOUT)
        except asyncio.TimeoutError:
            _kill(proc)
            try:
                await asyncio.wait_for(proc.wait(), timeout=5)
            except Exception:
                pass
            raise RuntimeError("导出超过 %d 秒，已中止" % EXPORT_TIMEOUT)
        text = (out or b"").decode("utf-8", "replace")
        if proc.returncode != 0:
            raise RuntimeError(_tail(text) or ("Blender 退出码 %s" % proc.returncode))
        if not tmp.is_file() or tmp.stat().st_size == 0:
            raise RuntimeError("Blender 没写出 GLB")
        os.replace(tmp, final)
    except Exception as e:
        tmp.unlink(missing_ok=True)
        write_stamp(stem, sig, ok=False, error=str(e))
        _log("导出失败 %s：%s" % (stem, e))
        if text:
            (STATE_DIR / (stem + ".log")).write_text(text, "utf-8")
    else:
        size = final.stat().st_size
        write_stamp(stem, sig, ok=True, size=size)
        (STATE_DIR / (stem + ".log")).write_text(text, "utf-8")
        _log("导出完成 %s（%.1f MB，%.0f 秒）" % (stem, size / 1048576, time.time() - started))
        # 世界库是唯一列表：导出成功顺手登记，导完就能在下拉里选。
        cfg_now, _ = load_sidecar(SRC_DIR / (stem + ".json"))
        _register_world(stem, cfg_now)
    finally:
        _JOBS.pop(stem, None)


def _try_export_lock():
    """跨进程导出互斥：偶发的双 server 实例不能同时跑 Blender（会重复导出/抢登记）。"""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    fh = open(STATE_DIR / "export.lock", "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


async def _tick() -> None:
    if _JOBS:
        return  # 一次只跑一个：Blender 很吃 CPU
    pending = [i for i in scan() if i["state"] == "pending"]
    if not pending:
        return
    blender = find_blender()
    if not blender:
        _log_once("no-blender", "找不到 Blender：%s 里的 .blend 不会自动导出"
                  "（装 Blender，或用 LIVE_HOLO_BLENDER 指定路径）" % SRC_DIR)
        return
    if _is_live():
        return  # 直播中不开新的导出，等这一场结束
    lock = _try_export_lock()
    if lock is None:
        return  # 另一个进程正在导
    try:
        await _run_export(pending[0], blender)
    finally:
        try:
            fcntl.flock(lock, fcntl.LOCK_UN)
        finally:
            lock.close()


def wake() -> None:
    """催 watcher 立刻扫一遍（手动重导后用）。"""
    if _WAKE is not None:
        _WAKE.set()


async def watch_loop() -> None:
    """后台循环：扫目录 → 排队导出。"""
    global _WAKE
    _WAKE = asyncio.Event()
    while True:
        try:
            await _tick()
        except Exception as e:
            _log("扫描失败：%s" % e)
        try:
            await asyncio.wait_for(_WAKE.wait(), timeout=SCAN_INTERVAL)
        except asyncio.TimeoutError:
            pass
        _WAKE.clear()
