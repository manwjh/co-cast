# -*- coding: utf-8 -*-
"""
本地视觉：只用本机 OpenCV，画面不出这台机器。

原则——**只说确定的事**。
人脸在不在、在画面哪个位置、离镜头远近、有没有正对镜头、画面动没动。
不做情绪、年龄、性别、衣着，那些靠不住，而且一旦说错，当场就露馅。

模型是 OpenCV 自带的 Haar 级联，不下载、不联网、一帧约 10ms。
"""

from __future__ import annotations

import cv2
import numpy as np

_FACE = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
_EYE = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_eye.xml")

EMPTY = {"ok": False, "faces": 0, "desc": "没有画面"}


def _pos(x, y, w, h, W, H) -> tuple[str, str, str]:
    cx, cy = x + w / 2, y + h / 2
    hx = "左" if cx < W * 0.36 else "右" if cx > W * 0.64 else "中"
    hy = "上" if cy < H * 0.36 else "下" if cy > H * 0.64 else "中"
    ratio = w / W
    dist = "很近" if ratio > 0.45 else "近" if ratio > 0.28 else "中" if ratio > 0.16 else "远"
    return hx, hy, dist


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

    if len(faces) == 0:
        return {"ok": True, "faces": 0, "desc": "画面里没有看到人脸", "w": W, "h": H}

    # 取最大的一张（最近的人）
    x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
    hx, hy, dist = _pos(x, y, w, h, W, H)

    # 正对镜头：在检测到的人脸区域里还能找到眼睛
    roi = g[y:y + h, x:x + w]
    eyes = _EYE.detectMultiScale(roi, 1.1, 6, minSize=(max(10, w // 10),) * 2)
    looking = len(eyes) >= 1

    parts = [f"画面里有 {len(faces)} 张脸" if len(faces) > 1 else "画面里有一个人"]
    parts.append(f"在画面{hx}{hy}，离镜头{dist}")
    parts.append("正对镜头" if looking else "没有正对镜头（可能侧着头或低头）")

    return {
        "ok": True,
        "faces": int(len(faces)),
        "where": f"{hx}{hy}",
        "dist": dist,
        "looking": bool(looking),
        "desc": "，".join(parts),
        "w": W, "h": H,
    }


def delta(a: dict | None, b: dict) -> str | None:
    """
    只在"变化"时给一句话 —— 每两秒播报一次画面状态会烦死人。
    返回 None 表示没什么值得说的。
    """
    if not b.get("ok"):
        return None
    if a is None:
        return None
    if a.get("faces") and not b.get("faces"):
        return "人离开了画面"
    if not a.get("faces") and b.get("faces"):
        return "有人回到画面里了"
    if a.get("dist") != b.get("dist"):
        return f"离镜头比刚才{dist_cn(b.get('dist'), a.get('dist'))}"
    if a.get("looking") and not b.get("looking"):
        return "刚才把头转开了"
    return None


def dist_cn(new: str, old: str) -> str:
    order = {"远": 0, "中": 1, "近": 2, "很近": 3}
    return "近了" if order.get(new, 0) > order.get(old, 0) else "远了"
