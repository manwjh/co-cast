#!/usr/bin/env python3
"""把 Rocketbox GLB 的 bind 朝向重定向到 RPM 约定（以 brunette 为参考），并重烘 inverseBindMatrix。

做三件事：
  1. 把 20 根契约骨骼的世界旋转对齐到参考（brunette）骨架的同名骨骼，世界位置保持不变；
  2. 按新 bind 重算 skin.inverseBindMatrix（IBM'_j = newWorld_j⁻¹·meshWorld）；
  3. 把网格顶点按骨骼权重混合的 oldWorld→newWorld 变换重摆（几何从 T 字摆成 A 字），
     法线与 morph 位移量按线性部分旋转。

不碰贴图 / 材质 / 骨骼以外的节点。位置保持原样（Rocketbox 髋高偏低是
身高差异，运行时已做等比归一，不需要在这里拉齐）。

用法:
  python3 tools/rocketbox/rebake_bind.py \
      --ref frontend/public/avatars/brunette.glb \
      --in  frontend/public/avatars/rocketbox/rb-male-adult-09.glb \
      --out /tmp/rebaked.glb
"""
import argparse
import json
import math
import struct

# ---------------------------------------------------------------------------
# GLB 读写
# ---------------------------------------------------------------------------

CT = {5120: ('b', 1), 5121: ('B', 1), 5122: ('h', 2), 5123: ('H', 2), 5125: ('I', 4), 5126: ('f', 4)}
NC = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16, 'MAT3': 9}


def load_glb(path):
    with open(path, 'rb') as f:
        data = f.read()
    magic, _ver, _length = struct.unpack_from('<4sII', data, 0)
    if magic != b'glTF':
        raise SystemExit('不是 glb：' + path)
    off = 12
    js = None
    bin_ = b''
    while off < len(data):
        clen, ctype = struct.unpack_from('<II', data, off)
        chunk = data[off + 8:off + 8 + clen]
        if ctype == 0x4E4F534A:
            js = json.loads(chunk.decode('utf-8'))
        elif ctype == 0x004E4942:
            bin_ = chunk
        off += 8 + clen
    return js, bin_


def write_glb(path, js, bin_):
    json_bytes = json.dumps(js, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    pad = (-len(json_bytes)) % 4
    json_bytes += b' ' * pad
    total = 12 + 8 + len(json_bytes) + 8 + len(bin_)
    with open(path, 'wb') as f:
        f.write(b'glTF')
        f.write(struct.pack('<II', 2, total))
        f.write(struct.pack('<II', len(json_bytes), 0x4E4F534A))
        f.write(json_bytes)
        f.write(struct.pack('<II', len(bin_), 0x004E4942))
        f.write(bin_)


def read_accessor(g, bin_, idx):
    acc = g['accessors'][idx]
    bv = g['bufferViews'][acc['bufferView']]
    fmt, size = CT[acc['componentType']]
    n = NC[acc['type']]
    start = bv.get('byteOffset', 0) + acc.get('byteOffset', 0)
    stride = bv.get('byteStride', 0) or size * n
    out = []
    for i in range(acc['count']):
        vals = struct.unpack_from('<' + fmt * n, bin_, start + i * stride)
        if fmt == 'h':
            vals = tuple(v / 32767.0 for v in vals)
        elif fmt == 'B':
            vals = tuple(v / 255.0 for v in vals)
        out.append(vals)
    return out


def write_accessor(g, bin_, idx, values):
    """values: list of tuples；按 accessor 的 componentType/type 写回原处。"""
    acc = g['accessors'][idx]
    bv = g['bufferViews'][acc['bufferView']]
    fmt, size = CT[acc['componentType']]
    n = NC[acc['type']]
    start = bv.get('byteOffset', 0) + acc.get('byteOffset', 0)
    stride = bv.get('byteStride', 0) or size * n
    out = bytearray(bin_)
    for i, vals in enumerate(values):
        if fmt == 'h':
            vals = tuple(int(round(v * 32767.0)) for v in vals)
        elif fmt == 'B':
            vals = tuple(int(round(v * 255.0)) for v in vals)
        struct.pack_into('<' + fmt * n, out, start + i * stride, *vals)
    return bytes(out)


def _norm(vals, fmt):
    if fmt == 'h':
        return tuple(v / 32767.0 for v in vals)
    if fmt == 'B':
        return tuple(v / 255.0 for v in vals)
    return vals


def read_accessor_sparse(g, bin_, idx):
    """读 accessor（含 sparse）为稠密 list[tuple]，缺省项为 0。"""
    acc = g['accessors'][idx]
    n = NC[acc['type']]
    count = acc['count']
    out = [tuple([0.0] * n) for _ in range(count)]
    if 'bufferView' in acc:
        bv = g['bufferViews'][acc['bufferView']]
        fmt, size = CT[acc['componentType']]
        start = bv.get('byteOffset', 0) + acc.get('byteOffset', 0)
        stride = bv.get('byteStride', 0) or size * n
        for i in range(count):
            out[i] = _norm(struct.unpack_from('<' + fmt * n, bin_, start + i * stride), fmt)
    sp = acc.get('sparse')
    if sp:
        ib = g['bufferViews'][sp['indices']['bufferView']]
        ifmt, isize = CT[sp['indices']['componentType']]
        istart = ib.get('byteOffset', 0) + sp['indices'].get('byteOffset', 0)
        vb = g['bufferViews'][sp['values']['bufferView']]
        vfmt, vsize = CT[acc['componentType']]
        vstart = vb.get('byteOffset', 0) + sp['values'].get('byteOffset', 0)
        vstride = vb.get('byteStride', 0) or vsize * n
        for k in range(sp['count']):
            (ix,) = struct.unpack_from('<' + ifmt, bin_, istart + k * isize)
            out[ix] = _norm(struct.unpack_from('<' + vfmt * n, bin_, vstart + k * vstride), vfmt)
    return out


def write_accessor_sparse(g, bin_, idx, values):
    """把稠密 values 写回稀疏 accessor：只改 sparse.values 的 bufferView（保持稀疏结构）。"""
    acc = g['accessors'][idx]
    sp = acc.get('sparse')
    if not sp:
        return write_accessor(g, bin_, idx, values)
    n = NC[acc['type']]
    ib = g['bufferViews'][sp['indices']['bufferView']]
    ifmt, isize = CT[sp['indices']['componentType']]
    istart = ib.get('byteOffset', 0) + sp['indices'].get('byteOffset', 0)
    vb = g['bufferViews'][sp['values']['bufferView']]
    vfmt, vsize = CT[acc['componentType']]
    vstart = vb.get('byteOffset', 0) + sp['values'].get('byteOffset', 0)
    vstride = vb.get('byteStride', 0) or vsize * n
    out = bytearray(bin_)
    for k in range(sp['count']):
        (ix,) = struct.unpack_from('<' + ifmt, out, istart + k * isize)
        vals = values[ix]
        if vfmt == 'h':
            vals = tuple(int(round(v * 32767.0)) for v in vals)
        elif vfmt == 'B':
            vals = tuple(int(round(v * 255.0)) for v in vals)
        struct.pack_into('<' + vfmt * n, out, vstart + k * vstride, *vals)
    return bytes(out)


def set_accessor_bounds(js, idx, values):
    """给 VEC3 访问器重算 min/max（重摆后几何变了，原 bounds 会失真 / 缺失）。"""
    acc = js['accessors'][idx]
    if NC.get(acc['type']) != 3:
        return
    mn = [float('inf')] * 3
    mx = [float('-inf')] * 3
    for v in values:
        for k in range(3):
            if v[k] < mn[k]:
                mn[k] = v[k]
            if v[k] > mx[k]:
                mx[k] = v[k]
    acc['min'] = mn
    acc['max'] = mx


# ---------------------------------------------------------------------------
# 四元数 / 矩阵
# ---------------------------------------------------------------------------

def qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz)


def qconj(q):
    return (-q[0], -q[1], -q[2], q[3])


def qnorm(q):
    l = math.sqrt(sum(c * c for c in q)) or 1.0
    return tuple(c / l for c in q)


def qrot(q, v):
    x, y, z, w = q
    vx, vy, vz = v
    ix = w * vx + y * vz - z * vy
    iy = w * vy + z * vx - x * vz
    iz = w * vz + x * vy - y * vx
    iw = -x * vx - y * vy - z * vz
    return (ix * w + iw * -x + iy * -z - iz * -y,
            iy * w + iw * -y + iz * -x - ix * -z,
            iz * w + iw * -z + ix * -y - iy * -x)


def qangle(a, b):
    d = abs(a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3])
    return math.degrees(2 * math.acos(min(1.0, d)))


def mat_from_trs(t, r, s):
    """TRS → 列主序 4x4（glTF 约定）。"""
    x, y, z, w = r
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    m0 = 1 - 2 * (yy + zz)
    m4 = 2 * (xy - wz)
    m8 = 2 * (xz + wy)
    m1 = 2 * (xy + wz)
    m5 = 1 - 2 * (xx + zz)
    m9 = 2 * (yz - wx)
    m2 = 2 * (xz - wy)
    m6 = 2 * (yz + wx)
    m10 = 1 - 2 * (xx + yy)
    sx, sy, sz = s
    return (m0 * sx, m1 * sx, m2 * sx, 0.0,
            m4 * sy, m5 * sy, m6 * sy, 0.0,
            m8 * sz, m9 * sz, m10 * sz, 0.0,
            t[0], t[1], t[2], 1.0)


def mat_mul4(a, b):
    o = [0.0] * 16
    for c in range(4):
        for r in range(4):
            s = 0.0
            for k in range(4):
                s += a[k * 4 + r] * b[c * 4 + k]
            o[c * 4 + r] = s
    return tuple(o)


def mat_inv4(m):
    """通用 4x4 逆（伴随矩阵 / 行列式）。"""
    def det4(a):
        return (a[0] * (a[5] * (a[10] * a[15] - a[11] * a[14]) - a[6] * (a[9] * a[15] - a[11] * a[13]) + a[7] * (a[9] * a[14] - a[10] * a[13]))
                - a[1] * (a[4] * (a[10] * a[15] - a[11] * a[14]) - a[6] * (a[8] * a[15] - a[11] * a[12]) + a[7] * (a[8] * a[14] - a[10] * a[12]))
                + a[2] * (a[4] * (a[9] * a[15] - a[11] * a[13]) - a[5] * (a[8] * a[15] - a[11] * a[12]) + a[7] * (a[8] * a[13] - a[9] * a[12]))
                - a[3] * (a[4] * (a[9] * a[14] - a[10] * a[13]) - a[5] * (a[8] * a[14] - a[10] * a[12]) + a[6] * (a[8] * a[13] - a[9] * a[12])))

    def minor(a, r, c):
        return [a[i * 4 + j] for i in range(4) if i != r for j in range(4) if j != c]

    def det3(a):
        return (a[0] * (a[4] * a[8] - a[5] * a[7])
                - a[1] * (a[3] * a[8] - a[5] * a[6])
                + a[2] * (a[3] * a[7] - a[4] * a[6]))

    d = det4(m)
    if abs(d) < 1e-12:
        raise SystemExit('矩阵不可逆')
    inv = [0.0] * 16
    for i in range(4):
        for j in range(4):
            sign = 1 if (i + j) % 2 == 0 else -1
            inv[j * 4 + i] = sign * det3(minor(m, i, j)) / d
    return tuple(inv)


def mat_linear(m):
    """4x4 列主序 → 上三角 3x3（线性部分，列主序 9 元组）。"""
    return (m[0], m[1], m[2], m[4], m[5], m[6], m[8], m[9], m[10])


def mat_apply4(m, v):
    """4x4 作用于点 (x,y,z)。"""
    x, y, z = v
    return (m[0] * x + m[4] * y + m[8] * z + m[12],
            m[1] * x + m[5] * y + m[9] * z + m[13],
            m[2] * x + m[6] * y + m[10] * z + m[14])


def mat_apply_linear(L, v):
    """3x3（列主序）作用于向量。"""
    x, y, z = v
    return (L[0] * x + L[3] * y + L[6] * z,
            L[1] * x + L[4] * y + L[7] * z,
            L[2] * x + L[5] * y + L[8] * z)


def decompose(m):
    """列主序 4x4 → (t, r, s)。"""
    m0, m1, m2 = m[0], m[1], m[2]
    m4, m5, m6 = m[4], m[5], m[6]
    m8, m9, m10 = m[8], m[9], m[10]
    sx = math.hypot(m0, m1, m2)
    sy = math.hypot(m4, m5, m6)
    sz = math.hypot(m8, m9, m10)
    r00, r10, r20 = m0 / sx, m1 / sx, m2 / sx
    r01, r11, r21 = m4 / sy, m5 / sy, m6 / sy
    r02, r12, r22 = m8 / sz, m9 / sz, m10 / sz
    tr = r00 + r11 + r22
    if tr > 0:
        S = math.sqrt(tr + 1.0) * 2
        qw = 0.25 * S
        qx = (r21 - r12) / S
        qy = (r02 - r20) / S
        qz = (r10 - r01) / S
    elif r00 > r11 and r00 > r22:
        S = math.sqrt(1.0 + r00 - r11 - r22) * 2
        qw = (r21 - r12) / S
        qx = 0.25 * S
        qy = (r01 + r10) / S
        qz = (r02 + r20) / S
    elif r11 > r22:
        S = math.sqrt(1.0 + r11 - r00 - r22) * 2
        qw = (r02 - r20) / S
        qx = (r01 + r10) / S
        qy = 0.25 * S
        qz = (r12 + r21) / S
    else:
        S = math.sqrt(1.0 + r22 - r00 - r11) * 2
        qw = (r10 - r01) / S
        qx = (r02 + r20) / S
        qy = (r12 + r21) / S
        qz = 0.25 * S
    q = qnorm((qx, qy, qz, qw))
    return (m[12], m[13], m[14]), q, (sx, sy, sz)


def node_local(n):
    if 'matrix' in n:
        return decompose(tuple(n['matrix']))
    t = tuple(n.get('translation', [0, 0, 0]))
    r = qnorm(tuple(n.get('rotation', [0, 0, 0, 1])))
    s = tuple(n.get('scale', [1, 1, 1]))
    return t, r, s


def compose_world(parent_trs, local_trs):
    pt, pr, ps = parent_trs
    lt, lr, ls = local_trs
    t = qrot(pr, (lt[0] * ps[0], lt[1] * ps[1], lt[2] * ps[2]))
    t = (pt[0] + t[0], pt[1] + t[1], pt[2] + t[2])
    r = qnorm(qmul(pr, lr))
    s = (ps[0] * ls[0], ps[1] * ls[1], ps[2] * ls[2])
    return t, r, s


def local_from_parent(parent_trs, child_trs):
    """child_local = parent_world^{-1} · child_world（TRS 域）。"""
    pt, pr, ps = parent_trs
    ct, cr, cs = child_trs
    pri = qconj(pr)
    psi = (1.0 / ps[0], 1.0 / ps[1], 1.0 / ps[2])
    dt = (ct[0] - pt[0], ct[1] - pt[1], ct[2] - pt[2])
    lt = qrot(pri, dt)
    lt = (lt[0] * psi[0], lt[1] * psi[1], lt[2] * psi[2])
    lr = qnorm(qmul(pri, cr))
    ls = (cs[0] * psi[0], cs[1] * psi[1], cs[2] * psi[2])
    return lt, lr, ls


def topo_order(nodes):
    parent = {}
    for i, n in enumerate(nodes):
        for c in n.get('children', []):
            parent[c] = i
    roots = [i for i in range(len(nodes)) if i not in parent]
    order = []

    def rec(i):
        order.append(i)
        for c in nodes[i].get('children', []):
            rec(c)

    for r in roots:
        rec(r)
    return parent, order


def world_trs(nodes):
    """返回 (parent, {idx: (t,r,s)}, {name: idx})。"""
    parent, order = topo_order(nodes)
    local = {i: node_local(nodes[i]) for i in range(len(nodes))}
    world = {}
    for i in order:
        p = parent.get(i)
        world[i] = local[i] if p is None else compose_world(world[p], local[i])
    name2i = {nodes[i].get('name'): i for i in range(len(nodes))}
    return parent, world, name2i


BONES = [
    'Hips', 'Spine', 'Spine1', 'Spine2', 'Neck', 'Head',
    'LeftShoulder', 'LeftArm', 'LeftForeArm', 'LeftHand',
    'RightShoulder', 'RightArm', 'RightForeArm', 'RightHand',
    'LeftUpLeg', 'LeftLeg', 'LeftFoot',
    'RightUpLeg', 'RightLeg', 'RightFoot',
]


def reposes_mesh(js, bin_, old_world, new_world, mesh_idx):
    """把网格几何从旧 bind 姿态重摆到新 bind 姿态（跟随重烘后的骨骼朝向）。

    骨骼重定向后，静止时蒙皮会把网格带到 A 字姿态（手臂下垂、身体立正），
    但网格原始几何仍是 T 字（手臂水平）。这里对每个顶点按骨骼权重混合各关节的
    oldWorld→newWorld 变换，把几何本身也摆过去，与新 bind 对齐；IBM 不变
    （IBM'_j = newWorld_j⁻¹·meshWorld），静止时蒙皮结果 == 重摆后的几何。
    """
    skin = js['skins'][0]
    joints = skin['joints']
    mesh_world = mat_from_trs(*old_world[mesh_idx])
    mesh_world_inv = mat_inv4(mesh_world)
    M_mesh = mat_linear(mesh_world)
    M_mesh_inv = mat_linear(mesh_world_inv)

    Rj = {}
    Tj = {}
    for j in joints:
        c = mat_mul4(mat_from_trs(*new_world[j]), mat_inv4(mat_from_trs(*old_world[j])))
        Rj[j] = mat_linear(c)
        Tj[j] = (c[12], c[13], c[14])

    pos_accs, nor_accs, morph_accs = set(), set(), set()
    for mesh in js['meshes']:
        for prim in mesh.get('primitives', []):
            a = prim['attributes']
            if 'POSITION' in a:
                pos_accs.add(a['POSITION'])
            if 'NORMAL' in a:
                nor_accs.add(a['NORMAL'])
            for t in prim.get('targets', []):
                if 'POSITION' in t:
                    morph_accs.add(t['POSITION'])
                if 'NORMAL' in t:
                    morph_accs.add(t['NORMAL'])

    jt_acc = wi_acc = None
    for mesh in js['meshes']:
        for prim in mesh.get('primitives', []):
            a = prim['attributes']
            jt_acc = a.get('JOINTS_0')
            wi_acc = a.get('WEIGHTS_0')
            if jt_acc is not None and wi_acc is not None:
                break
        if jt_acc is not None and wi_acc is not None:
            break
    if jt_acc is None or wi_acc is None:
        raise SystemExit('找不到 JOINTS_0 / WEIGHTS_0')

    joints_data = read_accessor(js, bin_, jt_acc)
    weights_data = read_accessor(js, bin_, wi_acc)
    nverts = len(joints_data)

    Mi = [None] * nverts
    Ti = [None] * nverts
    for i in range(nverts):
        ji = joints_data[i]
        wi = weights_data[i]
        m = [0.0] * 9
        t = [0.0] * 3
        for k in range(4):
            w = wi[k]
            R = Rj[joints[ji[k]]]
            T = Tj[joints[ji[k]]]
            for c in range(9):
                m[c] += w * R[c]
            t[0] += w * T[0]
            t[1] += w * T[1]
            t[2] += w * T[2]
        Mi[i] = m
        Ti[i] = t

    def _blend(M, T, v):
        return (M[0] * v[0] + M[3] * v[1] + M[6] * v[2] + T[0],
                M[1] * v[0] + M[4] * v[1] + M[7] * v[2] + T[1],
                M[2] * v[0] + M[5] * v[1] + M[8] * v[2] + T[2])

    for acc in pos_accs:
        positions = read_accessor(js, bin_, acc)
        new_positions = [None] * nverts
        for i in range(nverts):
            p_world = mat_apply4(mesh_world, positions[i])
            new_positions[i] = mat_apply4(mesh_world_inv, _blend(Mi[i], Ti[i], p_world))
        bin_ = write_accessor(js, bin_, acc, new_positions)
        set_accessor_bounds(js, acc, new_positions)

    for acc in nor_accs:
        normals = read_accessor(js, bin_, acc)
        new_normals = [None] * nverts
        for i in range(nverts):
            n_world = qnorm(mat_apply_linear(M_mesh, normals[i]))
            n_new = qnorm(mat_apply_linear(M_mesh_inv, _blend(Mi[i], (0.0, 0.0, 0.0), n_world)))
            new_normals[i] = n_new
        bin_ = write_accessor(js, bin_, acc, new_normals)
        set_accessor_bounds(js, acc, new_normals)

    for acc in morph_accs:
        deltas = read_accessor_sparse(js, bin_, acc)
        new_deltas = [None] * nverts
        for i in range(nverts):
            d_world = mat_apply_linear(M_mesh, deltas[i])
            new_deltas[i] = mat_apply_linear(M_mesh_inv, _blend(Mi[i], (0.0, 0.0, 0.0), d_world))
        bin_ = write_accessor_sparse(js, bin_, acc, new_deltas)
        set_accessor_bounds(js, acc, new_deltas)

    return bin_


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--ref', required=True)
    ap.add_argument('--in', dest='inp', required=True)
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    ref_js, _ = load_glb(args.ref)
    _rp, ref_world, ref_name2i = world_trs(ref_js['nodes'])
    ref_rot = {}
    missing = [b for b in BONES if b not in ref_name2i]
    if missing:
        raise SystemExit('参考骨架缺骨骼：%s' % missing)
    for b in BONES:
        ref_rot[b] = ref_world[ref_name2i[b]][1]

    js, bin_ = load_glb(args.inp)
    nodes = js['nodes']
    parent, order = topo_order(nodes)
    old_world = world_trs(nodes)[1]
    name2i = {nodes[i].get('name'): i for i in range(len(nodes))}

    miss = [b for b in BONES if b not in name2i]
    if miss:
        raise SystemExit('输入缺骨骼：%s' % miss)

    # 找 mesh 节点（带 'mesh' 键的那个）
    mesh_idx = next((i for i, n in enumerate(nodes) if 'mesh' in n), None)
    if mesh_idx is None:
        raise SystemExit('找不到 mesh 节点')

    # 自顶向下：契约骨骼的世界 TRS 对齐到参考（brunette）骨架——旋转取参考、位置取参考（等比缩放到
    # 输入的髋高并对齐髋部）。这样既纠正了 Biped 的 Z-up / T 字轴向，也把骨长比例统一到 RPM 约定，
    # 局部平移会自然变成「+Y 沿骨长」的 RPM 布局。运行时身高归一会再做一次等比缩放，比例不受影响。
    ref_hips_pos = ref_world[ref_name2i['Hips']][0]
    old_hips_pos = old_world[name2i['Hips']][0]
    scale_h = old_hips_pos[1] / (ref_hips_pos[1] or 1.0)

    new_world = {}
    new_local = {}
    for i in order:
        name = nodes[i].get('name')
        p = parent.get(i)
        if name in BONES:
            rt = ref_world[ref_name2i[name]][0]
            tp = (
                scale_h * (rt[0] - ref_hips_pos[0]) + old_hips_pos[0],
                scale_h * (rt[1] - ref_hips_pos[1]) + old_hips_pos[1],
                scale_h * (rt[2] - ref_hips_pos[2]) + old_hips_pos[2],
            )
            target = (tp, ref_rot[name], old_world[i][2])
            new_world[i] = target
            new_local[i] = target if p is None else local_from_parent(new_world[p], target)
        else:
            loc = node_local(nodes[i])
            new_world[i] = loc if p is None else compose_world(new_world[p], loc)

    # 写回契约骨骼的局部变换
    for i, (t, r, s) in new_local.items():
        nodes[i]['matrix'] = list(mat_from_trs(t, r, s))
        for key in ('translation', 'rotation', 'scale'):
            nodes[i].pop(key, None)

    # 重烘 IBM：IBM'_j = newWorld_j^{-1} · meshWorld
    mesh_world = mat_from_trs(*old_world[mesh_idx])
    skin = js['skins'][0]
    ibm_acc_idx = skin['inverseBindMatrices']
    old_ibm = read_accessor(js, bin_, ibm_acc_idx)
    new_ibm = []
    for joint in skin['joints']:
        jw = mat_from_trs(*new_world[joint])
        new_ibm.append(mat_mul4(mat_inv4(jw), mesh_world))

    # 校验：重烘前后 mesh 变换应逐关节相等（bindWorld·IBM 不变）
    max_err = 0.0
    for joint, oibm, nibm in zip(skin['joints'], old_ibm, new_ibm):
        old_bind = mat_mul4(mat_from_trs(*old_world[joint]), oibm)
        new_bind = mat_mul4(mat_from_trs(*new_world[joint]), nibm)
        err = max(abs(a - b) for a, b in zip(old_bind, new_bind))
        max_err = max(max_err, err)
    print('mesh 一致校验 max err = %.3e' % max_err)

    bin_ = write_accessor(js, bin_, ibm_acc_idx, new_ibm)
    bin_ = reposes_mesh(js, bin_, old_world, new_world, mesh_idx)
    write_glb(args.out, js, bin_)

    # 打印每根骨的修正角
    print('骨骼修正角（旧世界旋转 → 参考）：')
    for b in BONES:
        i = name2i[b]
        ang = qangle(old_world[i][1], ref_rot[b])
        print('  %-14s %.1f°' % (b, ang))
    print('写出 %s' % args.out)


if __name__ == '__main__':
    main()
