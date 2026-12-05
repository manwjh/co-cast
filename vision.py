# -*- coding: utf-8 -*-
"""
本地视觉：只用本机 OpenCV，画面不出这台机器。

已停用：摄像头 → 画面描述链路已从生产链路拆除，本模块只保留给离线工具和
tests/test_vision.py 使用，生产代码不得 import。

原则——**只说确定的事**。
人脸在不在、在画面哪个位置、离镜头远近、有没有正对镜头、画面动没动。
不做情绪、年龄、性别、衣着，那些靠不住，而且一旦说错，当场就露馅。

模型是 OpenCV 自带的 Haar 级联，不下载、不联网、一帧约 10ms。

输出分两层：
- 结构化 dict（observe 返回）：字段用英文枚举，给程序/模型用。
- 中文文本（render / lines / render_delta）：给人看、给日志。
"""

from __future__ import annotations

import time

import cv2
import numpy as np

_FACE = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
_EYE = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_eye.xml")

EMPTY = {"ok": False, "faces": 0, "desc": "没有画面"}

# 枚举 → 中文（渲染层专用，程序侧一律用英文 key）
_DIST_CN = {"far": "远", "mid": "中", "near": "近", "very_near": "很近"}
_HX_CN = {"left": "左", "center": "中", "right": "右"}
_VY_CN = {"top": "上", "center": "中", "bottom": "下"}
_DIST_ORDER = {"far": 0, "mid": 1, "near": 2, "very_near": 3}


def _pos(x, y, w, h, W, H) -> tuple[str, str, str]:
    cx, cy = x + w / 2, y + h / 2
    hx = "left" if cx < W * 0.36 else "right" if cx > W * 0.64 else "center"
    vy = "top" if cy < H * 0.36 else "bottom" if cy > H * 0.64 else "center"
    ratio = w / W
    dist = "very_near" if ratio > 0.45 else "near" if ratio > 0.28 else "mid" if ratio > 0.16 else "far"
    return hx, vy, dist


def _where_cn(p: dict) -> str:
    """横向+纵向拼中文，center+center 收敛成「中间」，避免「中中」。"""
    if p["hx"] == "center" and p["vy"] == "center":
        return "中间"
    return _HX_CN[p["hx"]] + _VY_CN[p["vy"]]


def observe(jpeg: bytes) -> dict:
    global _FACE
    arr = np.frombuffer(jpeg, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return dict(EMPTY)

    H, W = img.shape[:2]
    g = cv2.equalizeHist(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    try:
        faces = _FACE.detectMultiScale(g, scaleFactor=1.1, minNeighbors=6, minSize=(56, 56))
    except Exception:
        # OpenCV cascade 偶发失效（scaleIdx 断言），重载一次再试
        try:
            _FACE = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
            faces = _FACE.detectMultiScale(g, scaleFactor=1.1, minNeighbors=6, minSize=(56, 56))
        except Exception as e:
            return {"ok": False, "faces": 0, "desc": "视觉暂不可用：%s" % e, "w": W, "h": H}

    out = {
        "ok": True,
        "ts": time.time(),
        "w": W, "h": H,
        "faces": int(len(faces)),          # 人数，等于 len(persons)
        "scene": {"caption": None, "motion": None, "people": int(len(faces))},
        "persons": [],                     # 每张脸一个对象，按面积降序
        "focus": None,                     # 主脸在 persons 里的下标（最靠前那张）
    }

    if len(faces) == 0:
        out["desc"] = render(out)
        return out

    for x, y, w, h in sorted(faces, key=lambda f: f[2] * f[3], reverse=True):
        hx, vy, dist = _pos(x, y, w, h, W, H)

        # 正对镜头：在检测到的人脸区域里还能找到眼睛
        roi = g[y:y + h, x:x + w]
        eyes = _EYE.detectMultiScale(roi, 1.1, 6, minSize=(max(10, w // 10),) * 2)
        facing = "toward" if len(eyes) >= 1 else "away"

        out["persons"].append({
            "box": [round(x / W, 3), round(y / H, 3), round(w / W, 3), round(h / H, 3)],
            "hx": hx,
            "vy": vy,
            "dist": dist,
            "facing": facing,
            "gaze": "unknown",             # 预留字段，未实现（MediaPipe / VLM）
            "expression": {"label": None, "conf": 0.0},  # 预留字段，未实现
        })

    out["focus"] = 0                       # persons 已按面积降序，0 号即主脸
    out["desc"] = render(out)
    return out


def render(o: dict) -> str:
    """一句话中文，给人看 / 前端 / 日志。"""
    if not o.get("ok"):
        return o.get("desc", "没有画面")
    n = o.get("faces", 0)
    if n == 0:
        return "画面里没有看到人脸"
    p = o["persons"][o["focus"]]
    parts = [f"画面里有 {n} 张脸" if n > 1 else "画面里有一个人"]
    parts.append("在画面" + _where_cn(p) + "，离镜头" + _DIST_CN[p["dist"]])
    parts.append("正对镜头" if p["facing"] == "toward" else "没有正对镜头（可能侧着头或低头）")
    return "，".join(parts)


def lines(o: dict) -> list[str]:
    """给 LLM 读的结构化事实行（分点，便于模型准确取用）。"""
    if not o.get("ok"):
        return ["没有画面"]
    n = o.get("faces", 0)
    if n == 0:
        return ["画面里没有人"]
    p = o["persons"][o["focus"]]
    out = [f"人脸 {n} 张"]
    out.append(f"主脸在画面{_where_cn(p)}，离镜头{_DIST_CN[p['dist']]}")
    out.append("主脸" + ("正对镜头" if p["facing"] == "toward" else "没有正对镜头（侧头或低头）"))
    cap = (o.get("scene") or {}).get("caption")
    if cap:
        out.append("环境：" + cap)
    return out


def _sig(o: dict):
    """稳定签名：只取「有人/无人 + 距离档 + 正对档」，用于去抖比较。

    Haar 检测的单帧抖动集中在 facing（眼睛检测边缘敏感）和 dist
    （ratio 在阈值附近来回跳），所以签名只含这三项，不含位置/盒框。
    """
    if not o.get("ok"):
        return None
    if not o.get("persons"):
        return ("empty",)
    p = o["persons"][o["focus"]]
    return ("face", p["dist"], p["facing"])


def _diff(prev_sig, new_sig) -> dict | None:
    """两个稳定签名之间的结构化 diff（仅当确认变化时调用）。"""
    if prev_sig == ("empty",) and new_sig != ("empty",):
        return {"kind": "entered"}
    if prev_sig != ("empty",) and new_sig == ("empty",):
        return {"kind": "left"}
    if prev_sig == ("empty",) or new_sig == ("empty",):
        return None
    p_dist, p_facing = prev_sig[1], prev_sig[2]
    n_dist, n_facing = new_sig[1], new_sig[2]
    if p_dist != n_dist:
        return {"kind": "dist", "from": p_dist, "to": n_dist}
    if p_facing != n_facing:
        return {"kind": "facing", "from": p_facing, "to": n_facing}
    return None


class VisionState:
    """带迟滞的稳定状态机：连续 n 帧一致才确认变化，吞掉单帧抖动。

    非对称去抖：Haar 在远距离/侧头/低头时极易漏检（误报「没人」），
    而「有人」的检测更可靠。所以：
      - 判「离开」（新签名是 empty）要 n_leave 帧，宁可慢几秒也不误报
      - 判「回来/变化」（新签名是 face）用 n 帧，快速响应
    每个连接（Session）持有一个实例，状态不跨页共享。update(obs) 返回
    确认的变化 diff（dict）或 None —— 这是喂给 LLM 的「事件」，不是每帧快照。
    """

    def __init__(self, n: int = 3, n_leave: int = 5):
        self.n = n
        self.n_leave = n_leave
        self.confirmed = None   # 上次确认的稳定签名
        self.pending = None     # 候选签名
        self.count = 0          # 候选已连续出现的帧数

    def update(self, obs: dict) -> dict | None:
        if not obs.get("ok"):
            return None
        sig = _sig(obs)
        if self.confirmed is None:
            # 首次：直接设为锚点，不报变化（没有「之前」可比较）
            self.confirmed = sig
            self.pending = None
            self.count = 0
            return None
        if sig == self.confirmed:
            # 回到锚点：清空候选，抖动到此为止
            self.pending = None
            self.count = 0
            return None
        if self.pending == sig:
            self.count += 1
        else:
            self.pending = sig
            self.count = 1
        # 判「离开」用更保守的帧数，杀 Haar 远距漏检造成的误报
        need = self.n_leave if sig == ("empty",) else self.n
        if self.count >= need:
            diff = _diff(self.confirmed, sig)
            self.confirmed = sig
            self.pending = None
            self.count = 0
            return diff
        return None


def delta(a: dict | None, b: dict) -> dict | None:
    """
    无迟滞的即时 diff（给测试/简单场景）。带迟滞去抖的版本是
    VisionState.update。程序侧拿 kind/from/to 做判断，中文交给 render_delta。
    """
    if not b.get("ok"):
        return None
    if a is None:
        return None

    a_focus, b_focus = a.get("focus"), b.get("focus")
    if a_focus is None and b_focus is not None:
        return {"kind": "entered"}
    if a_focus is not None and b_focus is None:
        return {"kind": "left"}
    if a_focus is None and b_focus is None:
        return None

    pa = a["persons"][a_focus]
    pb = b["persons"][b_focus]
    if pa["dist"] != pb["dist"]:
        return {"kind": "dist", "from": pa["dist"], "to": pb["dist"]}
    if pa["facing"] != pb["facing"]:
        return {"kind": "facing", "from": pa["facing"], "to": pb["facing"]}
    return None


def render_delta(d: dict | None) -> str:
    """把结构化 diff 转中文，给人看 / 日志 / 前端。"""
    if not d:
        return ""
    k = d.get("kind")
    if k == "entered":
        return "有人回到画面里了"
    if k == "left":
        return "人离开了画面"
    if k == "dist":
        newer = _DIST_ORDER.get(d.get("to"), 0) > _DIST_ORDER.get(d.get("from"), 0)
        return "离镜头比刚才" + ("近了" if newer else "远了")
    if k == "facing":
        return "刚才把头转开了" if d.get("to") == "away" else "刚才把头转回来了"
    return ""
