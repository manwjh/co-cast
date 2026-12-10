# -*- coding: utf-8 -*-
"""生成环形墙的 3 张 2:1 全景氛围图（纯代码，可复现）。

墙贴图只用到全景垂直方向中间约 21% 的一条（地平线附近），
所以画面重心放在 Y=0.33–0.54：天空在上、地平线在 0.5、地面只露一条。

    python frontend/scripts/make_wall_backdrops.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

W, H = 4096, 2048
OUT = Path(__file__).resolve().parents[1] / "public" / "studio" / "backdrops"
RNG = np.random.default_rng(20261210)

Y = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None]  # 0 = 图顶（天顶方向），1 = 图底
U = np.linspace(0.0, 1.0, W, dtype=np.float32)[None, :]  # 横向一圈
TAU = np.pi * 2


def rgb(value: str) -> np.ndarray:
    value = value.lstrip("#")
    return np.array([int(value[i : i + 2], 16) / 255.0 for i in (0, 2, 4)], dtype=np.float32)


def ramp(stops: list[tuple[float, str]]) -> np.ndarray:
    """纵向多段渐变，stops 按 Y 从小到大；区间左闭右开，避免边界被叠两次。"""
    out = np.zeros((H, W, 3), dtype=np.float32)
    last = len(stops) - 2
    for i in range(len(stops) - 1):
        a_pos, a_color = stops[i]
        b_pos, b_color = stops[i + 1]
        mask = (Y >= a_pos) & (Y <= b_pos if i == last else Y < b_pos)
        t = np.clip((Y - a_pos) / max(1e-6, b_pos - a_pos), 0.0, 1.0)
        value = rgb(a_color) + (rgb(b_color) - rgb(a_color)) * t  # (H, 3)
        rows = mask[:, 0]
        out[rows] = value[rows][:, None, :]
    return out


def add_glow(base: np.ndarray, u0: float, v0: float, sigma: float, color: str, strength: float) -> None:
    du = np.abs(U - u0)
    du = np.minimum(du, 1.0 - du) * 2.0  # 2:1 图上横向 1 单位 = 纵向 2 单位，保证光晕是圆的
    dv = Y - v0
    d2 = du * du + dv * dv
    base += np.exp(-d2 / (2 * sigma * sigma))[..., None] * rgb(color) * strength


def mix(base: np.ndarray, color: str, mask: np.ndarray) -> None:
    base += (rgb(color) - base) * mask[..., None]


def grain(base: np.ndarray, amount: float = 0.0035) -> None:
    base += RNG.normal(0.0, amount, (H, W, 1)).astype(np.float32)


def save(base: np.ndarray, name: str) -> None:
    image = Image.fromarray(np.clip(base * 255.0, 0, 255).astype(np.uint8), "RGB")
    image.save(OUT / f"{name}.webp", "WEBP", quality=88, method=6)
    image.resize((480, 240), Image.LANCZOS).save(OUT / f"{name}-thumb.webp", "WEBP", quality=80, method=6)
    print(f"{name}: {W}x{H}")


def dusk() -> None:
    base = ramp(
        [
            (0.00, "#070a14"),
            (0.26, "#1b1d3a"),
            (0.42, "#4a3550"),
            (0.472, "#a55f57"),
            (0.494, "#f0a878"),
            (0.500, "#f8c795"),
            (0.515, "#7a4a4e"),
            (0.550, "#2a1e28"),
            (0.640, "#151119"),
            (1.00, "#08070c"),
        ]
    )
    add_glow(base, 0.63, 0.497, 0.032, "#ffd9a0", 1.0)
    add_glow(base, 0.63, 0.497, 0.150, "#ff8a4c", 0.20)
    # 横向拉长的云带：整数频率 → 左右接缝连续。
    cloud = (
        0.52
        + 0.30 * np.sin(TAU * (2 * U) + 1.1)
        + 0.18 * np.sin(TAU * (3 * U) + 0.2)
        + 0.12 * np.sin(TAU * (5 * U) + 2.3)
    )
    band = np.exp(-(((Y - 0.44) / 0.045) ** 2))
    base += (band * np.clip(cloud, 0, 1) ** 2)[..., None] * rgb("#ffb27a") * 0.30
    # 高空一层薄暗云，压住暖色，别让整面墙发橙。
    band2 = np.exp(-(((Y - 0.36) / 0.06) ** 2))
    base += (band2 * (0.5 + 0.5 * np.sin(TAU * (1 * U) + 2.6)))[..., None] * rgb("#2a2440") * 0.35
    grain(base)
    save(base, "dusk")


def night() -> None:
    base = ramp(
        [
            (0.00, "#02030a"),
            (0.26, "#070d1c"),
            (0.42, "#0d1630"),
            (0.492, "#182646"),
            (0.505, "#111a2c"),
            (0.560, "#070a12"),
            (1.00, "#03040a"),
        ]
    )
    center = 0.455 + 0.022 * np.sin(TAU * (U - 0.10))
    milky = np.exp(-(((Y - center) / 0.030) ** 2)) * (0.55 + 0.45 * np.sin(TAU * (2 * U) + 0.7))
    base += np.clip(milky, 0, 1)[..., None] * rgb("#5d6f9e") * 0.22
    add_glow(base, 0.18, 0.47, 0.09, "#3f5f8a", 0.14)

    # 星点：避开左右接缝（横向 2% 边距），用一张浮点遮罩做柔光。
    stars = np.zeros((H, W), dtype=np.float32)
    for _ in range(2200):
        u = float(RNG.uniform(0.02, 0.98))
        y = float(RNG.uniform(0.30, 0.492))
        radius = float(RNG.uniform(0.8, 2.8))
        brightness = float(RNG.uniform(0.25, 1.0)) ** 2
        x = int(u * (W - 1))
        row = int(y * (H - 1))
        r = max(1, int(round(radius)))
        y0, y1 = max(0, row - r), min(H, row + r + 1)
        x0, x1 = max(0, x - r), min(W, x + r + 1)
        yy, xx = np.mgrid[y0:y1, x0:x1]
        falloff = np.exp(-(((xx - x) ** 2 + (yy - row) ** 2) / (2 * (radius * 0.7) ** 2)))
        stars[y0:y1, x0:x1] = np.maximum(stars[y0:y1, x0:x1], falloff * brightness)
    base += stars[..., None] * np.array([0.95, 0.97, 1.0], dtype=np.float32) * 0.95
    grain(base, 0.0025)
    save(base, "night")


def ridge() -> None:
    base = ramp(
        [
            (0.00, "#aebfc9"),
            (0.30, "#cbd6d9"),
            (0.44, "#e9e2d5"),
            (0.494, "#f5e7d4"),
            (0.505, "#e9ddce"),
            (0.560, "#d5cfc4"),
            (1.00, "#bdb8ae"),
        ]
    )
    add_glow(base, 0.58, 0.498, 0.11, "#ffd9a8", 0.24)

    layers = [
        (0.448, 0.019, "#9aa8b2", 1.0),
        (0.466, 0.016, "#778793", 0.95),
        (0.483, 0.013, "#4f5d6a", 0.9),
    ]
    for index, (base_v, amp, color, opacity) in enumerate(layers):
        profile = (
            base_v
            + amp * 0.45 * np.sin(TAU * (3 * U) + 1.2 + index)
            + amp * 0.30 * np.sin(TAU * (7 * U) + 0.4 + index * 2.1)
            + amp * 0.22 * np.sin(TAU * (11 * U) + 2.4 + index * 0.7)
        )
        # 山体在轮廓线以下、地平线以上；山脚用雾化过渡，避免一条硬边。
        body = np.clip((Y - profile) / 0.006, 0.0, 1.0) * np.clip((0.5 - Y) / 0.01, 0.0, 1.0)
        mix(base, color, body * opacity)
        mist = np.exp(-(((Y - 0.492) / 0.014) ** 2)) * 0.55
        mix(base, "#e3ded4", mist * opacity)

    # 地平线以下：墙脚只露 1.6 米，给一层贴近地面的暖雾。
    ground = np.clip((Y - 0.5) / 0.012, 0.0, 1.0)
    mix(base, "#c7c1b6", ground * 0.85)
    grain(base)
    save(base, "ridge")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    dusk()
    night()
    ridge()


if __name__ == "__main__":
    main()
