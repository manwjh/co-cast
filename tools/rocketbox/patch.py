#!/usr/bin/env python3
"""把 JPEG 贴图塞进浏览器导出的 GLB，并按材质名挂到 baseColorTexture。

用法: patch.py <in.glb> <out.glb> <贴图目录> <manifest.json>
"""
import json
import os
import struct
import sys

MIME = 'image/jpeg'


def read_glb(path):
    data = open(path, 'rb').read()
    magic, version, length = struct.unpack_from('<III', data, 0)
    assert magic == 0x46546C67, 'not a GLB'
    off = 12
    json_len, json_type = struct.unpack_from('<II', data, off)
    j = json.loads(data[off + 8: off + 8 + json_len])
    off += 8 + json_len
    bin_len, bin_type = struct.unpack_from('<II', data, off)
    b = data[off + 8: off + 8 + bin_len]
    return j, b


def write_glb(path, j, b):
    js = json.dumps(j, separators=(',', ':')).encode()
    js += b' ' * ((4 - len(js) % 4) % 4)
    b = b + b'\x00' * ((4 - len(b) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(b)
    with open(path, 'wb') as f:
        f.write(struct.pack('<III', 0x46546C67, 2, total))
        f.write(struct.pack('<II', len(js), 0x4E4F534A))
        f.write(js)
        f.write(struct.pack('<II', len(b), 0x004E4942))
        f.write(b)



def sparsify(j, buf):
    """把稠密的 morph target 改成 sparse：只存真正移动的顶点，通常小一个数量级。"""
    def read_acc(i):
        a = j['accessors'][i]
        bv = j['bufferViews'][a['bufferView']]
        off = bv.get('byteOffset', 0) + a.get('byteOffset', 0)
        n = a['count']
        return a, off, n

    def add_bv(data, stride):
        while len(buf) % 4:
            buf.append(0)
        off = len(buf)
        buf.extend(data)
        j['bufferViews'].append({'buffer': 0, 'byteOffset': off, 'byteLength': len(data),
                                 'byteStride': stride} if stride else {'buffer': 0, 'byteOffset': off, 'byteLength': len(data)})
        return len(j['bufferViews']) - 1

    for mesh in j.get('meshes', []):
        for pr in mesh.get('primitives', []):
            for t in pr.get('targets', []):
                ai = t.get('POSITION')
                if ai is None:
                    continue
                a = j['accessors'][ai]
                if 'sparse' in a or a.get('bufferView') is None:
                    continue
                _, off, n = read_acc(ai)
                vals = bytes(buf[off: off + n * 12])
                import struct as _s
                idx, out = [], bytearray()
                for v in range(n):
                    x, y, z = _s.unpack_from('<fff', vals, v * 12)
                    if abs(x) > 1e-6 or abs(y) > 1e-6 or abs(z) > 1e-6:
                        idx.append(v)
                        out.extend(_s.pack('<fff', x, y, z))
                if not idx:
                    a['count'] = 0
                    a.pop('bufferView', None)
                    continue
                ib = bytearray()
                for v in idx:
                    ib.extend(_s.pack('<I', v))
                iv = add_bv(bytes(ib), 0)
                vv = add_bv(bytes(out), 0)
                a.clear()
                a.update({
                    'componentType': 5126, 'count': n, 'type': 'VEC3',
                    'sparse': {
                        'count': len(idx),
                        'indices': {'bufferView': iv, 'byteOffset': 0, 'componentType': 5125},
                        'values': {'bufferView': vv, 'byteOffset': 0},
                    },
                })


def compact(j, buf):
    """丢掉没有任何 accessor/image 引用的 bufferView（稀疏化之后原来的稠密数据就没用了）。"""
    used = []
    for a in j.get('accessors', []):
        if 'bufferView' in a:
            used.append(a['bufferView'])
        sp = a.get('sparse')
        if sp:
            used.append(sp['indices']['bufferView'])
            used.append(sp['values']['bufferView'])
    for im in j.get('images', []):
        if 'bufferView' in im:
            used.append(im['bufferView'])
    order = sorted(set(used))
    newbuf = bytearray()
    views = j.get('bufferViews', [])
    for i in order:
        bv = views[i]
        start = bv.get('byteOffset', 0)
        ln = bv['byteLength']
        while len(newbuf) % 4:
            newbuf.append(0)
        bv['byteOffset'] = len(newbuf)
        bv['buffer'] = 0
        newbuf.extend(buf[start:start + ln])
    j['bufferViews'] = [views[i] for i in order]
    remap = {old: new for new, old in enumerate(order)}
    for a in j.get('accessors', []):
        if 'bufferView' in a:
            a['bufferView'] = remap[a['bufferView']]
        sp = a.get('sparse')
        if sp:
            sp['indices']['bufferView'] = remap[sp['indices']['bufferView']]
            sp['values']['bufferView'] = remap[sp['values']['bufferView']]
    for im in j.get('images', []):
        if 'bufferView' in im:
            im['bufferView'] = remap[im['bufferView']]
    j['buffers'][0]['byteLength'] = len(newbuf)
    return newbuf

def main():
    src, dst, tex_dir, manifest_path = sys.argv[1:5]
    j, b = read_glb(src)
    manifest = json.load(open(manifest_path))['materials']
    buf = bytearray(b)
    buffers = j.setdefault('buffers', [{'byteLength': 0}])
    assert len(buffers) == 1, buffers
    j.setdefault('bufferViews', [])
    j.setdefault('images', [])
    j.setdefault('textures', [])
    j.setdefault('samplers', [])
    sampler = 0
    if not j['samplers']:
        j['samplers'].append({'magFilter': 9729, 'minFilter': 9987, 'wrapS': 33071, 'wrapT': 33071})

    def add_image(jpg):
        data = open(os.path.join(tex_dir, jpg), 'rb').read()
        while len(buf) % 4:
            buf.append(0)
        offset = len(buf)
        buf.extend(data)
        j['bufferViews'].append({'buffer': 0, 'byteOffset': offset, 'byteLength': len(data)})
        j['images'].append({'bufferView': len(j['bufferViews']) - 1, 'mimeType': MIME})
        j['textures'].append({'sampler': sampler, 'source': len(j['images']) - 1})
        return len(j['textures']) - 1

    for mat in j.get('materials', []):
        jpg = manifest.get(mat.get('name'))
        if not jpg:
            continue
        tex = add_image(jpg)
        pbr = mat.setdefault('pbrMetallicRoughness', {})
        pbr['baseColorTexture'] = {'index': tex, 'texCoord': 0}
        pbr.setdefault('baseColorFactor', [1, 1, 1, 1])
        pbr['metallicFactor'] = 0.0
        pbr['roughnessFactor'] = 0.8
        if mat.get('name', '').endswith('opacity'):
            mat['alphaMode'] = 'MASK'
            mat['alphaCutoff'] = 0.5
            mat['doubleSided'] = True
    if os.environ.get('SPARSE', '1') == '1':
        sparsify(j, buf)
    buf = compact(j, buf)
    write_glb(dst, j, bytes(buf))
    print(f'{dst}: {len(buf)/1024/1024:.1f} MB, textures {len(j["images"])}')


if __name__ == '__main__':
    main()
