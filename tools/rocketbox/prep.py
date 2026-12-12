#!/usr/bin/env python3
"""从一个 Rocketbox 角色目录抽出 Export+Textures，转 JPEG，写 manifest。

用法: prep.py <zip> <Assets/Avatars/种类/角色名> <目标目录>
"""
import io
import json
import os
import sys
import zipfile

from PIL import Image


def main():
    zip_path, char_path, dest = sys.argv[1], sys.argv[2], sys.argv[3]
    z = zipfile.ZipFile(zip_path)
    base = f'Microsoft-Rocketbox-master/Assets/Avatars/{char_path}/'
    os.makedirs(dest, exist_ok=True)
    files = 0
    for info in z.infolist():
        if not info.filename.startswith(base) or info.is_dir():
            continue
        rel = info.filename[len(base):]
        if not (rel.startswith('Export/') or rel.startswith('Textures/')):
            continue
        out = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with z.open(info) as src, open(out, 'wb') as dst:
            dst.write(src.read())
        files += 1

    # TGA → JPEG（只留颜色图，1024 上限；法线/高光丢掉换体积）
    tex_dir = os.path.join(dest, 'Textures')
    materials = {}
    for fn in sorted(os.listdir(tex_dir)):
        if '.tga' not in fn or '_color' not in fn:
            continue
        stem = fn.split('_color')[0]
        with Image.open(os.path.join(tex_dir, fn)) as im:
            im = im.convert('RGB').transpose(Image.FLIP_TOP_BOTTOM)  # FBX/OpenGL 的 V 朝上，glTF 朝下
            if max(im.size) > 1024:
                im = im.resize((1024, int(1024 * im.height / im.width)), Image.LANCZOS)
            jpg = stem + '_color.jpg'
            im.save(os.path.join(dest, jpg), 'JPEG', quality=86, optimize=True)
            materials[stem] = jpg
            os.remove(os.path.join(tex_dir, fn))
    # 法线/高光：留着没用还占地方
    for fn in os.listdir(tex_dir):
        os.remove(os.path.join(tex_dir, fn))
    os.rmdir(tex_dir)

    with open(os.path.join(dest, 'manifest.json'), 'w') as f:
        json.dump({'materials': materials}, f)
    print(f'{char_path}: {files} files, textures {list(materials)}')


if __name__ == '__main__':
    main()
