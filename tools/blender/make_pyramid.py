# -*- coding: utf-8 -*-
"""生成「金字塔」工程：吉萨式三座阶梯金字塔 + 狮身人面像 + 方尖碑 + 棕榈 + 沙地。

    blender -b --factory-startup --python tools/blender/make_pyramid.py -- holo-src/pyramid.blend

结构示意（全息着色器只读 base color，所以用不同沙色区分层与物体的职责）：
  * 阶梯金字塔：每层一块方板，逐层收分；颜色在三种砂岩色里按层轮换；
  * 主塔正面（-Y，GLB 里对应观众方向）有门洞 + 石阶通道；
  * 狮身人面像：躯干 + 头 + 前爪；
  * 两座小塔、方尖碑、沙丘与棕榈点缀。

全在 `pyramid` 集合里，导出时按集合选。固定参数，重复生成结果一致。
"""

from __future__ import annotations

import math
import os
import sys

import bpy

SAND = "#c9963c"
SAND_LIGHT = "#e0b45c"
SAND_DARK = "#9c7229"
STONE = "#bb8a36"
STONE_DARK = "#7a5a22"
DOOR = "#2e2110"
SPHINX = "#c4963e"
SPHINX_DARK = "#96702b"
TRUNK = "#5c3f20"
LEAF = "#345e2a"

# (名称, 底边, 高, 层数, 中心 x, 中心 y)
PYRAMIDS = [
    ("great", 6.4, 3.6, 18, 0.0, 0.0),
    ("west", 3.0, 1.8, 10, -4.6, 0.9),
    ("east", 2.4, 1.5, 9, 4.0, 2.0),
]


def hex_rgb(h: str) -> tuple[float, float, float]:
    h = h.lstrip("#")
    out = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255.0
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return tuple(out)


def init_scene():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for coll in list(bpy.data.collections):
        bpy.data.collections.remove(coll)
    coll = bpy.data.collections.new("pyramid")
    bpy.context.scene.collection.children.link(coll)
    bpy.context.view_layer.active_layer_collection = \
        bpy.context.view_layer.layer_collection.children["pyramid"]
    return coll


MATS: dict = {}


def mat(color: str):
    if color in MATS:
        return MATS[color]
    m = bpy.data.materials.new("mat-" + color.strip("#"))
    m.use_nodes = True
    bsdf = m.node_tree.nodes.get("Principled BSDF")
    r, g, b = hex_rgb(color)
    bsdf.inputs["Base Color"].default_value = (r, g, b, 1.0)
    m.diffuse_color = (r, g, b, 1.0)
    MATS[color] = m
    return m


def box(name, size, loc, color, rot_z=0.0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if rot_z:
        obj.rotation_euler[2] = rot_z
    obj.data.materials.append(mat(color))
    return obj


def cylinder(name, radius, depth, loc, color, verts=16):
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=radius, depth=depth, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.data.materials.append(mat(color))
    return obj


def sphere(name, radius, loc, color, scale=(1.0, 1.0, 1.0)):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8, radius=radius, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.data.materials.append(mat(color))
    return obj


# 沙丘：中心 x/y、起伏高度、影响半径
DUNES = [
    (-5.6, -4.6, 0.55, 1.6),
    (5.8, -3.2, 0.42, 1.3),
    (2.8, 5.4, 0.62, 1.8),
    (-3.6, 3.4, 0.34, 1.5),
]


def sand_terrain():
    """一整块沙地高度场：外缘不规则、边缘收平到 0，没有圆盘和压扁的椭球。"""
    radius, rings, segs = 7.6, 26, 96

    def rim(theta):
        return radius * (0.95 + 0.04 * math.sin(3 * theta + 0.7) + 0.03 * math.sin(5 * theta + 2.1))

    def height(x, y):
        h = 0.0
        for cx, cy, amp, sig in DUNES:
            h += amp * math.exp(-((x - cx) ** 2 + (y - cy) ** 2) / (2 * sig * sig))
        h += 0.03 * math.sin(x * 2.2 + 0.4) * math.sin(y * 1.8 + 1.1)
        return h

    verts = [(0.0, 0.0, height(0.0, 0.0))]
    for i in range(1, rings + 1):
        t = i / rings
        taper = max(0.0, 1.0 - t ** 4)
        for j in range(segs):
            th = 2 * math.pi * j / segs
            r = rim(th) * t
            x, y = r * math.cos(th), r * math.sin(th)
            verts.append((x, y, height(x, y) * taper))

    faces = []
    # 中心扇形
    for j in range(segs):
        faces.append((0, 1 + j, 1 + (j + 1) % segs))
    # 环带
    for i in range(1, rings):
        b1 = 1 + (i - 1) * segs
        b2 = 1 + i * segs
        for j in range(segs):
            j1 = (j + 1) % segs
            faces.append((b1 + j, b2 + j, b2 + j1, b1 + j1))

    mesh = bpy.data.meshes.new("sand-terrain")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new("sand-terrain", mesh)
    bpy.context.collection.objects.link(obj)

    for color in (SAND_DARK, SAND, SAND_LIGHT):
        mesh.materials.append(mat(color))
    for poly in mesh.polygons:
        z = sum(verts[v][2] for v in poly.vertices) / len(poly.vertices)
        poly.material_index = 0 if z < 0.08 else (2 if z > 0.35 else 1)
        poly.use_smooth = True
    return obj


def rubble():
    # 散落的石块（从原 sand_base 里挪出来，地形改成高度场后仍保留）
    for i, (x, y) in enumerate(((-3.4, -2.6), (3.2, -3.4), (-1.6, -4.4), (4.8, 0.6), (-5.2, 2.6))):
        box("rubble-%d" % i, (0.34, 0.26, 0.22), (x, y, 0.11),
            STONE_DARK if i % 2 else STONE, rot_z=0.3 * i)


def stepped_pyramid(name, base, height, steps, cx, cy):
    step_h = height / steps
    for i in range(steps):
        side = base * (1 - i / steps)
        color = (SAND_LIGHT, STONE, SAND_DARK)[i % 3]
        box("%s-step-%02d" % (name, i), (side, side, step_h * 0.99),
            (cx, cy, i * step_h + step_h / 2), color)
    # 塔尖：小方锥（用两级小方板近似）
    top = steps * step_h
    tip = base / steps
    box(config_name(name, "cap-1"), (tip, tip, step_h * 0.9), (cx, cy, top + step_h * 0.4), SAND_LIGHT)
    box(config_name(name, "cap-2"), (tip * 0.5, tip * 0.5, step_h * 0.8),
        (cx, cy, top + step_h * 1.2), STONE)


def config_name(name, suffix):
    return "%s-%s" % (name, suffix)


def entrance(cx, cy, base):
    # 正面在 -Y：门洞（深色）+ 两侧石柱 + 门楣
    front_y = cy - base / 2
    box("door", (0.9, 0.16, 0.95), (cx, front_y - 0.06, 0.47), DOOR)
    for sx in (-0.62, 0.62):
        box("door-post-%s" % ("a" if sx < 0 else "b"), (0.2, 0.3, 1.15),
            (cx + sx, front_y - 0.12, 0.57), STONE)
    box("door-lintel", (1.55, 0.34, 0.2), (cx, front_y - 0.12, 1.22), STONE)
    # 石阶：由门口向外下三级
    for i in range(4):
        box("stair-%d" % i, (1.1, 0.42, 0.16), (cx, front_y - 0.45 - i * 0.42, 0.30 - i * 0.07),
            STONE if i % 2 else SAND_DARK)


def sphinx(x, y):
    # 躯干（沿 Y 轴伸展）、头、前爪
    box("sphinx-body", (1.0, 2.2, 0.5), (x, y, 0.30), SPHINX)
    box("sphinx-head", (0.72, 0.72, 0.72), (x, y - 0.95, 0.86), SPHINX)
    box("sphinx-nemes", (0.84, 0.18, 0.5), (x, y - 0.55, 0.80), SPHINX_DARK)
    for sx in (-0.30, 0.30):
        box("sphinx-paw-%s" % ("a" if sx < 0 else "b"), (0.26, 1.1, 0.22),
            (x + sx, y - 1.5, 0.11), SPHINX_DARK)


def obelisk(x, y):
    cylinder("obelisk-shaft", 0.13, 1.9, (x, y, 0.95), STONE_DARK, verts=8)
    box("obelisk-tip", (0.22, 0.22, 0.22), (x, y, 1.98), SAND_LIGHT, rot_z=math.pi / 4)


def palm(x, y, seed=0):
    # 树干略收分 + 两段下垂的棕榈叶（先斜出、叶尖再垂下），不再是平铺的圆盘
    cylinder("palm-trunk-%d" % seed, 0.07, 1.5, (x, y, 0.75), TRUNK, verts=8)
    top = 1.5
    for i in range(7):
        ang = i * 2 * math.pi / 7 + seed * 0.45
        tilt = math.radians(32 + (i % 2) * 10)
        length = 0.72 + (i % 3) * 0.06
        dx = math.cos(ang) * math.cos(tilt)
        dy = math.sin(ang) * math.cos(tilt)
        dz = -math.sin(tilt)
        leaf = box("palm-leaf-%d-%da" % (seed, i), (length, 0.17, 0.035),
                   (x + dx * length / 2, y + dy * length / 2, top + dz * length / 2), LEAF)
        leaf.rotation_euler = (0.0, tilt, ang)
        # 第二段：接在叶尖，垂得更陡
        tilt2 = math.radians(62)
        l2 = 0.48
        bx, by, bz = x + dx * length, y + dy * length, top + dz * length
        dx2, dy2, dz2 = (math.cos(ang) * math.cos(tilt2), math.sin(ang) * math.cos(tilt2),
                         -math.sin(tilt2))
        tip = box("palm-leaf-%d-%db" % (seed, i), (l2, 0.14, 0.03),
                  (bx + dx2 * l2 / 2, by + dy2 * l2 / 2, bz + dz2 * l2 / 2), LEAF)
        tip.rotation_euler = (0.0, tilt2, ang)


def build(out_path: str):
    init_scene()
    sand_terrain()
    rubble()
    for name, base, height, steps, cx, cy in PYRAMIDS:
        stepped_pyramid(name, base, height, steps, cx, cy)
    entrance(*PYRAMIDS[0][4:6], PYRAMIDS[0][1])
    sphinx(1.9, -5.3)
    obelisk(-2.4, -4.6)
    obelisk(-3.0, -4.4)
    palm(-5.9, -1.6, seed=0)
    palm(5.7, -1.2, seed=1)
    palm(5.2, 4.2, seed=2)

    coll = bpy.data.collections.get("pyramid")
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
    out = argv[0] if argv else "holo-src/pyramid.blend"
    build(out)
    print("saved", out)


if __name__ == "__main__":
    main()
