# -*- coding: utf-8 -*-
"""生成「多层芯片」工程：一个能被 holos 管线自动导出成 GLB 的 .blend。

    blender -b --factory-startup --python tools/blender/make_chip.py -- holo-src/chip.blend

模型是参数化的结构示意：基板 + 四层金属/介质层堆叠 + 层间过孔 + 走线 + 芯片颗粒 + 底部焊球 + 顶部框架。
每层用不同底色区分，全息着色器只读 base color，颜色就是层级。

不依赖外部资源：随机性用固定 seed，重复生成结果一致。
"""

from __future__ import annotations

import math
import os
import sys

import bpy

# 每层：名称、中心高度、厚度、长宽、底色
LAYERS = [
    ("metal-1", 0.42, 0.16, (5.5, 3.6), "#b87333"),
    ("metal-2", 0.86, 0.16, (5.0, 3.2), "#caa24a"),
    ("metal-3", 1.30, 0.16, (4.6, 2.9), "#7fc7d9"),
    ("metal-4", 1.74, 0.16, (4.2, 2.6), "#b87333"),
]

SUBSTRATE = ("substrate", 0.14, 0.28, (6.0, 4.0), "#27364a")
BGA = ("bga", -0.06, 0.10, 0.075, "#9aa7b8")
VIA = ("via", 1.11, 1.62, 0.05, "#d9e6f2")
TRACE = ("trace", 0.05, 0.07, "#f2f7ff")
DIE_A = ("die-a", (1.6, 1.2, 0.22), "#c04a4a")
DIE_B = ("die-b", (1.0, 0.9, 0.20), "#4ac06a")
FRAME = ("frame", "#2f4a5a")


def hex_rgb(h: str) -> tuple[float, float, float]:
    h = h.lstrip("#")
    out = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255.0
        # sRGB → 线性（Blender 的 base color 是线性的）
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return tuple(out)


def material(name: str, hexcolor: str):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    r, g, b = hex_rgb(hexcolor)
    bsdf.inputs["Base Color"].default_value = (r, g, b, 1.0)
    mat.diffuse_color = (r, g, b, 1.0)
    return mat


def init_scene():
    # 清掉 factory-startup 的默认物体与多余集合
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for coll in list(bpy.data.collections):
        bpy.data.collections.remove(coll)
    chip = bpy.data.collections.new("chip")
    bpy.context.scene.collection.children.link(chip)
    layer_coll = bpy.context.view_layer.layer_collection.children["chip"]
    bpy.context.view_layer.active_layer_collection = layer_coll
    return chip


def box(name: str, size, loc, mat):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.data.materials.append(mat)
    return obj


def cylinder(name: str, radius: float, depth: float, loc, mat):
    bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=radius, depth=depth, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.data.materials.append(mat)
    return obj


def build(out_path: str):
    init_scene()
    mats = {}

    def mat(color: str):
        if color not in mats:
            mats[color] = material("mat-" + color.strip("#"), color)
        return mats[color]

    # 基板
    name, z, thickness, (w, d), color = SUBSTRATE
    box(name, (w, d, thickness), (0, 0, z), mat(color))

    # 底部焊球（BGA）：7×5 网格
    _, z, radius, _, color = BGA
    for ix in range(7):
        for iy in range(5):
            x = (ix - 3) * 0.78
            y = (iy - 2) * 0.72
            cylinder("bga-%d-%d" % (ix, iy), radius, 0.10, (x, y, z), mat(color))

    # 四层金属/介质层
    for name, z, thickness, (w, d), color in LAYERS:
        box(name, (w, d, thickness), (0, 0, z), mat(color))

    # 层间过孔：贯穿 substrate 到第四层顶
    _, z, depth, radius, color = VIA
    for x in (-1.8, -0.6, 0.6, 1.8):
        for y in (-1.0, 0.0, 1.0):
            cylinder("via-%g-%g" % (x, y), radius, depth, (x, y, z), mat(color))

    # 每层上表面走线（两横两纵）+ 一层小芯片颗粒
    for idx, (name, z, thickness, (w, d), color) in enumerate(LAYERS):
        top = z + thickness / 2 + TRACE[1] / 2
        bar_w = w * 0.78
        bar_d = d * 0.78
        for i, t in enumerate((-0.28, 0.28)):
            box("trace-%s-h%d" % (name, i), (bar_w, TRACE[1], TRACE[2]),
                (0, t * d * 0.5, top), mat(TRACE[3]))
        for i, t in enumerate((-0.30, 0.30)):
            box("trace-%s-v%d" % (name, i), (TRACE[1], bar_d, TRACE[2]),
                (t * w * 0.5, 0, top), mat(TRACE[3]))

    # 芯片颗粒：第二层一颗大的，第三层两颗小的
    _, (w, d, h), color = DIE_A
    box("die-a", (w, d, h), (-1.05, 0.15, 0.86 + 0.08 + h / 2 + 0.02), mat(color))
    _, (w, d, h), color = DIE_B
    box("die-b1", (w, d, h), (1.25, -0.45, 1.30 + 0.08 + h / 2 + 0.02), mat(color))
    box("die-b2", (w * 0.8, d * 0.8, h), (1.05, 0.55, 1.30 + 0.08 + h * 0.8 / 2 + 0.02), mat(color))

    # 顶部框架：四根立柱 + 一圈顶框（不遮住中间，能看到层叠）
    _, color = FRAME
    frame_z = 2.05
    for x in (-2.0, 2.0):
        for y in (-1.2, 1.2):
            box("post-%g-%g" % (x, y), (0.16, 0.16, 0.55), (x, y, frame_z), mat(color))
    box("frame-n", (4.16, 0.16, 0.16), (0, 1.2, frame_z + 0.30), mat(color))
    box("frame-s", (4.16, 0.16, 0.16), (0, -1.2, frame_z + 0.30), mat(color))
    box("frame-w", (0.16, 2.56, 0.16), (-2.0, 0, frame_z + 0.30), mat(color))
    box("frame-e", (0.16, 2.56, 0.16), (2.0, 0, frame_z + 0.30), mat(color))

    # 所有物体归到 chip 集合（导出时按集合选）
    coll = bpy.data.collections.get("chip")
    for obj in list(bpy.data.objects):
        for c in list(obj.users_collection):
            if c is not coll:
                c.objects.unlink(obj)
        if coll not in obj.users_collection:
            coll.objects.link(obj)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(out_path))


def main():
    argv = sys.argv
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    out = argv[0] if argv else "holo-src/chip.blend"
    build(out)
    print("saved", out)


if __name__ == "__main__":
    main()
