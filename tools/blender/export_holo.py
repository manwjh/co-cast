# -*- coding: utf-8 -*-
"""把 .blend 工程导出成内层全息世界用的 GLB。

用法（在仓库根目录）：

    blender -b 工程.blend --disable-autoexec --python tools/blender/export_holo.py -- \
        --out frontend/public/models/holo/xxx.glb --collection "长春园 · 远瀛观与大水法"

只导出选中的东西（很大的工程别整份导）：
    --collection 名字   导出这个集合里的全部物体（可重复）
    --object 名字       只导出这几个物体（可重复）
    都不给就导出整个场景。

其它：
    --frames 1-120      导出这段动画；不给就不导动画（几分钟的时间线全导出来会非常大）
    --no-apply          不应用修改器（默认应用，几何节点生成的网格才带得出来）
    --keep-uv           保留 UV（默认不导，全息着色器用不到）
    --keep-images       导出贴图（默认不导，全息着色器只读底色）

导出参数对着全息加载器的口径：材质一律换成全息着色器，只有 base color 会被读来调底色；
不用 Draco（加载器只挂了 meshopt 解码器）；Y-up；按包围盒自动缩放、贴地、摆位，
所以模型原点和大小不用管。

.blend 里可以带 Python 脚本，调用时务必带 --disable-autoexec。
"""

import argparse
import os
import sys

import bpy


def parse_args():
    argv = sys.argv
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    parser = argparse.ArgumentParser(prog="export_holo.py")
    parser.add_argument("--out", required=True, help="输出的 .glb 路径")
    parser.add_argument("--collection", action="append", default=[])
    parser.add_argument("--object", action="append", default=[])
    parser.add_argument("--frames", default="", help="起始帧-结束帧，例如 1-120")
    parser.add_argument("--no-apply", action="store_true")
    parser.add_argument("--keep-uv", action="store_true")
    parser.add_argument("--keep-images", action="store_true")
    return parser.parse_args(argv)


def resolve(name, pool, kind):
    """按全名取；取不到就按子串找，唯一命中才算数（名字常带编号前缀）。"""
    item = pool.get(name)
    if item is not None:
        return item
    hits = [i for i in pool if name in i.name]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise SystemExit("找不到%s：%s" % (kind, name))
    raise SystemExit("%s「%s」不唯一，命中 %d 个：%s" % (
        kind, name, len(hits), ", ".join(i.name for i in hits[:6])))


def pick_objects(args):
    """选中的物体 + 它们的祖先（祖先不带上，层级丢了位置会错）。"""
    if not args.collection and not args.object:
        return [o for o in bpy.data.objects if o.type in {"MESH", "EMPTY", "ARMATURE"}]
    picked = set()
    for name in args.collection:
        picked.update(resolve(name, bpy.data.collections, "集合").all_objects)
    for name in args.object:
        picked.add(resolve(name, bpy.data.objects, "物体"))
    for obj in list(picked):
        parent = obj.parent
        while parent is not None:
            picked.add(parent)
            parent = parent.parent
    return sorted(picked, key=lambda o: o.name)


def main():
    args = parse_args()
    objects = pick_objects(args)
    meshes = [o for o in objects if o.type == "MESH"]
    if not meshes:
        raise SystemExit("没有选中任何网格")

    # 先清空 .blend 原有选择集；use_selection 只导选中的物体，不在视图层的选不上，报出来。
    for old in list(bpy.context.selected_objects):
        old.select_set(False)
    view_layer = bpy.context.view_layer
    selected, skipped = 0, []
    for obj in objects:
        try:
            obj.select_set(True)
            selected += 1
        except RuntimeError:
            skipped.append(obj.name)
    view_layer.objects.active = meshes[0]

    animations, scene = bool(args.frames), bpy.context.scene
    if animations:
        start, _, end = args.frames.partition("-")
        scene.frame_start = int(start)
        scene.frame_end = int(end or start)

    out = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=out,
        export_format="GLB",
        use_selection=True,
        export_apply=not args.no_apply,
        export_yup=True,
        export_animations=animations,
        export_frame_range=animations,
        export_image_format="AUTO" if args.keep_images else "NONE",
        export_materials="EXPORT",
        export_normals=True,
        export_texcoords=args.keep_uv,
        export_tangents=False,
        export_skins=True,
        export_morph=False,
        export_cameras=False,
        export_lights=False,
        export_extras=False,
        export_vertex_color="NONE",
        export_attributes=False,
        export_draco_mesh_compression_enable=False,
    )

    # 原始尺寸（世界坐标包围盒）：全息层按包围盒等比缩放，看一眼才知道会被缩成多大。
    lo = [float("inf")] * 3
    hi = [float("-inf")] * 3
    for obj in meshes:
        for corner in obj.bound_box:
            world = obj.matrix_world @ __import__("mathutils").Vector(corner)
            for axis in range(3):
                lo[axis] = min(lo[axis], world[axis])
                hi[axis] = max(hi[axis], world[axis])

    size = os.path.getsize(out)
    print("导出完成 %s" % out)
    print("  原始尺寸 %.1f × %.1f × %.1f 米（x / y / z）" % tuple(hi[i] - lo[i] for i in range(3)))
    print("  物体 %d 个（网格 %d 个），原始顶点 %d" % (
        len(objects), len(meshes), sum(len(o.data.vertices) for o in meshes)))
    print("  动画 %s" % (("帧 %d-%d" % (scene.frame_start, scene.frame_end)) if animations else "未导出"))
    print("  文件 %.1f MB" % (size / 1024 / 1024))
    if skipped:
        print("  [warn] 选不上（不在视图层）%d 个：%s" % (len(skipped), ", ".join(skipped[:5])))


main()
