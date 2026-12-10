#!/usr/bin/env python3
"""把 Quaternius Universal Animation Library（UAL1_Standard.glb，CC0）的片段重定向到本项目数字人骨架，
烘焙成紧凑二进制 ual-clips.bin，前端按需构造成 THREE.AnimationClip 注册进基础层。

用法：
  python3 frontend/scripts/bake_ual_clips.py \
      --source .vc-test/quaternius/UAL1_Standard.glb \
      --target frontend/public/avatars/brunette.glb \
      --out frontend/public/avatars/ual-clips.bin [--probe] [--only Idle_Loop,Walk_Loop]

重定向方法（世界空间搬运，不依赖两套骨架的局部轴约定）：
  1. 参考姿态：源骨架的静止姿态（UAL 是 T 字）。目标骨架的 bind 是 A 字，所以按层级顺序
     把目标每根骨骼「最短弧摆动」到与源参考骨骼同向，得到目标参考姿态 Nt（只改摆动，保留自身扭转）。
  2. 逐帧：源骨骼世界旋转 Rs(t)，相对源参考姿态的世界增量 D(t) = Rs(t) · Ns⁻¹；
     目标世界旋转 Rt(t) = D(t) · Nt，再换算成目标局部旋转 = Rt_parent(t)⁻¹ · Rt(t)。
  3. 髋部位移：源骨盆世界位移按「腿长比」缩放后加到目标髋骨 bind 位置上（父节点是单位变换）；
     每个片段再整体加一个竖直常量，让全片段最低的接触点（脚踝 / 前脚掌）正好落在 bind 的地面高度，
     这样既不穿地也不悬空，源片段自身的起伏（走路的颠、跳跃的弧线）保持不变。
  4. 手指不烘焙：手指由前端程序化层（逐指时序 + 手势）负责，避免与片段手指叠加成双倍弯曲。

输出格式：
  'UALC' | uint32 version | uint32 headerLen | header JSON（4 字节对齐）| payload
  payload 每个片段：int16 四元数 [帧 × 骨骼 × 4]（量化到 1/32767）+ float32 髋骨位置 [帧 × 3]
"""
import argparse
import json
import math
import struct
import sys

# ---------------------------------------------------------------------------
# GLB 读取
# ---------------------------------------------------------------------------

CT = {5120: ('b', 1), 5121: ('B', 1), 5122: ('h', 2), 5123: ('H', 2), 5125: ('I', 4), 5126: ('f', 4)}
NC = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}


def load_glb(path):
    with open(path, 'rb') as f:
        data = f.read()
    magic, _ver, length = struct.unpack_from('<4sII', data, 0)
    if magic != b'glTF':
        raise SystemExit('不是 glb：' + path)
    off = 12
    js = None
    bin_ = b''
    while off < length:
        clen, ctype = struct.unpack_from('<II', data, off)
        chunk = data[off + 8:off + 8 + clen]
        if ctype == 0x4E4F534A:
            js = json.loads(chunk.decode('utf-8'))
        elif ctype == 0x004E4942:
            bin_ = chunk
        off += 8 + clen
    return js, bin_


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


# ---------------------------------------------------------------------------
# 四元数 / 向量（x, y, z, w）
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
    return (q[0] / l, q[1] / l, q[2] / l, q[3] / l)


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


def qdot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]


def vadd(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def vsub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def vscale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def vlen(a):
    return math.sqrt(sum(c * c for c in a))


def vnorm(a):
    l = vlen(a) or 1.0
    return (a[0] / l, a[1] / l, a[2] / l)


def vcross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def vdot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def angle_between(a, b):
    a = vnorm(a)
    b = vnorm(b)
    return math.degrees(math.acos(max(-1.0, min(1.0, vdot(a, b)))))


def shortest_arc(a, b):
    """把单位向量 a 转到 b 的最短弧四元数。"""
    a = vnorm(a)
    b = vnorm(b)
    c = vdot(a, b)
    if c < -1 + 1e-9:
        # 180°：任取一条垂直轴
        axis = vcross(a, (1.0, 0.0, 0.0))
        if vlen(axis) < 1e-6:
            axis = vcross(a, (0.0, 1.0, 0.0))
        axis = vnorm(axis)
        return (axis[0], axis[1], axis[2], 0.0)
    v = vcross(a, b)
    s = math.sqrt((1 + c) * 2)
    return qnorm((v[0] / s, v[1] / s, v[2] / s, s / 2))


# ---------------------------------------------------------------------------
# 骨架
# ---------------------------------------------------------------------------

class Skel:
    def __init__(self, path):
        self.path = path
        self.g, self.bin = load_glb(path)
        self._init_nodes(self.g['nodes'])

    def _init_nodes(self, nodes):
        self.nodes = nodes
        self.parent = {}
        for i, n in enumerate(self.nodes):
            for c in n.get('children', []):
                self.parent[c] = i
        self.name2i = {n.get('name'): i for i, n in enumerate(self.nodes)}
        self.rest_local = {}
        for i, n in enumerate(self.nodes):
            self.rest_local[i] = (
                tuple(n.get('translation', [0, 0, 0])),
                qnorm(tuple(n.get('rotation', [0, 0, 0, 1]))),
                tuple(n.get('scale', [1, 1, 1])),
            )
        bad = [(self.nodes[i].get('name'), s) for i, (_t, _r, s) in self.rest_local.items()
               if max(abs(c - 1) for c in s) > 1e-4]
        if bad:
            raise SystemExit('静止姿态里出现非单位缩放：%s' % bad[:5])
        self.roots = [i for i in range(len(self.nodes)) if i not in self.parent]
        self.order = []
        self._topo()

    def _topo(self):
        seen = set()

        def rec(i):
            if i in seen:
                return
            seen.add(i)
            self.order.append(i)
            for c in self.nodes[i].get('children', []):
                rec(c)

        for r in self.roots:
            rec(r)

    def world(self, local=None):
        """返回 {节点: (世界位置, 世界旋转)}；local 覆盖静止局部 TRS。"""
        local = local or {}
        out = {}

        def rec(i, ppos, prot):
            t, r, _s = local.get(i, self.rest_local[i])
            pos = vadd(ppos, qrot(prot, t))
            rot = qnorm(qmul(prot, r))
            out[i] = (pos, rot)
            for c in self.nodes[i].get('children', []):
                rec(c, pos, rot)

        for r in self.roots:
            rec(r, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0))
        return out

    def clip_names(self):
        return [a.get('name') for a in self.g.get('animations', [])]

    def clip_tracks(self, anim_name):
        anim = next(a for a in self.g['animations'] if a.get('name') == anim_name)
        tracks = {}
        for ch in anim['channels']:
            node = ch['target']['node']
            path = ch['target']['path']
            if path == 'scale':
                continue
            s = anim['samplers'][ch['sampler']]
            times = [v[0] for v in read_accessor(self.g, self.bin, s['input'])]
            vals = read_accessor(self.g, self.bin, s['output'])
            tracks[(node, path)] = (times, vals)
        return tracks

    def sample(self, tracks, t):
        """按时间 t 取每根骨骼的局部平移 / 旋转（线性插值，四元数走最短路径）。"""
        local = {}
        for (node, path), (times, vals) in tracks.items():
            if t <= times[0]:
                v = vals[0]
            elif t >= times[-1]:
                v = vals[-1]
            else:
                k = 0
                while k + 1 < len(times) and times[k + 1] < t:
                    k += 1
                span = times[k + 1] - times[k]
                u = (t - times[k]) / span if span > 0 else 0.0
                a, b = vals[k], vals[k + 1]
                if path == 'rotation':
                    if qdot(a, b) < 0:
                        b = tuple(-c for c in b)
                    v = qnorm(tuple(a[j] + (b[j] - a[j]) * u for j in range(4)))
                else:
                    v = tuple(a[j] + (b[j] - a[j]) * u for j in range(3))
            t0, r0, s0 = local.get(node, self.rest_local[node])
            local[node] = (v, r0, s0) if path == 'translation' else (t0, v, s0)
        return local


class JsonSkel(Skel):
    """fbx_dump.mjs 产出的 JSON 源：节点局部 TRS + 逐帧采样（FBX 经 three FBXLoader 解析）。

    和 GLB 源不同的地方有两处：
      1. FBX 里每根骨骼在节点表里出现两次（真骨骼 + 一个同名的叶子标记），这里只保留真骨骼；
      2. 动画的 root 轨道带一个恒定的「Z 朝上 → Y 朝上」换算，静止姿态里没有，所以把根节点的
         静止局部变换换成片段第 0 帧的值，参考姿态和动画帧才落在同一套轴向里。
    局限：一个文件里有多个片段且 root 换算不一致时，只按第一个片段处理。
    """

    def __init__(self, path):
        self.path = path
        with open(path, 'r') as f:
            doc = json.load(f)
        self.fps = float(doc.get('fps', 30))
        raw = doc['nodes']
        total = len(raw)
        has_child = set(nd['parent'] for nd in raw if nd['parent'] >= 0)
        keep = [i for i, nd in enumerate(raw)
                if not (nd['parent'] >= 0 and raw[nd['parent']]['name'] == nd['name']
                        and i not in has_child)]
        remap = {oi: k for k, oi in enumerate(keep)}
        nodes = []
        for oi in keep:
            nd = raw[oi]
            nodes.append({
                'name': nd['name'],
                'children': [remap[c] for c in range(total) if raw[c]['parent'] == oi and c in remap],
                'translation': [float(c) for c in nd['t']],
                'rotation': [float(c) for c in nd['r']],
                'scale': [float(c) for c in nd['s']],
            })
        self._init_nodes(nodes)
        if not doc.get('clips'):
            raise SystemExit('JSON 源里没有片段：%s' % path)
        self.clips = {}
        for clip in doc['clips']:
            frames = int(clip['frames'])
            times = [f / self.fps for f in range(frames)]
            rot = clip['rot']
            pos = clip['pos']
            tracks = {}
            for k, oi in enumerate(keep):
                tracks[(k, 'rotation')] = (times, [
                    qnorm(tuple(rot[(f * total + oi) * 4:(f * total + oi) * 4 + 4]))
                    for f in range(frames)])
                tracks[(k, 'translation')] = (times, [
                    tuple(pos[(f * total + oi) * 3:(f * total + oi) * 3 + 3])
                    for f in range(frames)])
            self.clips[clip['name']] = tracks
        first = doc['clips'][0]
        for r in self.roots:
            oi = keep[r]
            q0 = qnorm(tuple(first['rot'][oi * 4:oi * 4 + 4]))
            p0 = tuple(first['pos'][oi * 3:oi * 3 + 3])
            self.rest_local[r] = (p0, q0, self.rest_local[r][2])

    def clip_names(self):
        return list(self.clips.keys())

    def clip_tracks(self, anim_name):
        return self.clips[anim_name]


# ---------------------------------------------------------------------------
# 骨骼映射：源骨骼 → 目标骨骼，以及各自的「参考方向」子骨骼
# ---------------------------------------------------------------------------

def build_map():
    rows = [
        ('pelvis', 'Hips', 'spine_01', 'Spine'),
        ('spine_01', 'Spine', 'spine_02', 'Spine1'),
        ('spine_02', 'Spine1', 'spine_03', 'Spine2'),
        ('spine_03', 'Spine2', 'neck_01', 'Neck'),
        ('neck_01', 'Neck', 'Head', 'Head'),
        ('Head', 'Head', None, None),
    ]
    for s, t in (('l', 'Left'), ('r', 'Right')):
        rows += [
            ('clavicle_' + s, t + 'Shoulder', 'upperarm_' + s, t + 'Arm'),
            ('upperarm_' + s, t + 'Arm', 'lowerarm_' + s, t + 'ForeArm'),
            ('lowerarm_' + s, t + 'ForeArm', 'hand_' + s, t + 'Hand'),
            ('hand_' + s, t + 'Hand', 'middle_01_' + s, t + 'HandMiddle1'),
            ('thigh_' + s, t + 'UpLeg', 'calf_' + s, t + 'Leg'),
            ('calf_' + s, t + 'Leg', 'foot_' + s, t + 'Foot'),
            ('foot_' + s, t + 'Foot', 'ball_' + s, t + 'ToeBase'),
            ('ball_' + s, t + 'ToeBase', 'ball_leaf_' + s, t + 'Toe_End'),
        ]
    return rows


def build_map_mocap():
    """动捕包 03 的 UE5 Manny 骨架 → 目标骨架。

    源有 5 节脊柱 / 2 节颈，目标只有 3 / 1：跳过的中间骨骼不用单独映射——重定向搬的是
    「世界旋转增量」，子骨骼的世界旋转已经包含祖先的旋转，跳过只少一段参考方向。
    头骨没有参考子骨骼，用「父骨骼→本骨骼」方向（不依赖骨骼自身局部轴约定）。
    脚趾不映射：目标脚趾保持 bind，随脚掌一起动。
    """
    rows = [
        ('pelvis', 'Hips', 'spine_01', 'Spine'),
        ('spine_01', 'Spine', 'spine_03', 'Spine1'),
        ('spine_03', 'Spine1', 'spine_05', 'Spine2'),
        ('spine_05', 'Spine2', 'neck_01', 'Neck'),
        ('neck_01', 'Neck', 'head', 'Head'),
        ('head', 'Head', PARENT_DIR, PARENT_DIR),
    ]
    for s, t in (('l', 'Left'), ('r', 'Right')):
        rows += [
            ('clavicle_' + s, t + 'Shoulder', 'upperarm_' + s, t + 'Arm'),
            ('upperarm_' + s, t + 'Arm', 'lowerarm_' + s, t + 'ForeArm'),
            ('lowerarm_' + s, t + 'ForeArm', 'hand_' + s, t + 'Hand'),
            ('hand_' + s, t + 'Hand', 'middle_01_' + s, t + 'HandMiddle1'),
            ('thigh_' + s, t + 'UpLeg', 'calf_' + s, t + 'Leg'),
            ('calf_' + s, t + 'Leg', 'foot_' + s, t + 'Foot'),
            ('foot_' + s, t + 'Foot', 'ball_' + s, t + 'ToeBase'),
        ]
    return rows


MAPS = {'ual': build_map, 'ue5mocap': build_map_mocap}
DEFAULT_LABELS = {
    'ual': 'Quaternius Universal Animation Library [Standard] (CC0 1.0)',
    'ue5mocap': 'Anderson Rohr / Third Move Studios Mocap Pack 03, UE5 Manny 变体',
}

# 参考方向写 '@parent' 时表示「父骨骼 → 本骨骼」：头骨这类没有可用子骨骼、
# 又不能依赖骨骼自身局部轴约定的骨骼用它。
PARENT_DIR = '@parent'


def resolve_ref(skel, by_name, child):
    if child == PARENT_DIR:
        return PARENT_DIR
    return by_name[child] if child else None


def ref_dir(skel, world, bone, child):
    """骨骼参考方向：默认「骨骼→子骨骼」；'@parent' 是「父骨骼→骨骼」；都没有就用骨骼自身 +Y 轴。"""
    pos, rot = world[bone]
    if child is None:
        return vnorm(qrot(rot, (0.0, 1.0, 0.0)))
    if child == PARENT_DIR:
        p = skel.parent.get(bone)
        if p is None:
            return vnorm(qrot(rot, (0.0, 1.0, 0.0)))
        return vnorm(vsub(pos, world[p][0]))
    return vnorm(vsub(world[child][0], pos))

def compute_target_neutral(tgt, rows, src_rest_world):
    """把目标骨架摆到与源参考姿态同向：按层级顺序做最短弧摆动，只改摆动、不动扭转。"""
    src_i = {r[0]: tgt_i for r, tgt_i in zip(rows, [None] * len(rows))}  # 占位，下面按名字取
    want = {}
    for s_bone, t_bone, s_child, t_child in rows:
        want[tgt.name2i[t_bone]] = (
            ref_dir(src_i_placeholder(src_rest_world, s_bone, s_child) if False else None, None)
        )
    return None  # 见下方实现


def src_i_placeholder(*_args):
    return None


def neutral(tgt, rows, src):
    src_rest = src.world()
    src_by_name = {n.get('name'): i for i, n in enumerate(src.nodes)}
    tgt_by_name = {n.get('name'): i for i, n in enumerate(tgt.nodes)}
    want_dir = {}
    ref_child = {}
    for s_bone, t_bone, s_child, t_child in rows:
        sb = src_by_name[s_bone]
        want_dir[tgt_by_name[t_bone]] = ref_dir(src, src_rest, sb, resolve_ref(src, src_by_name, s_child))
        ref_child[tgt_by_name[t_bone]] = resolve_ref(tgt, tgt_by_name, t_child)

    # 手骨：摆动对齐之后，再绕自身轴补一个扭转，让掌心法线与源参考姿态一致。
    # 手指不参与烘焙，掌心法线是唯一能独立量出「手绕自身轴转了多少」的证据。
    palm_fix = {}
    for s_bone, t_bone, _s_child, _t_child in rows:
        if not s_bone.startswith('hand_'):
            continue
        side = s_bone[-1]
        t_side = 'Left' if side == 'l' else 'Right'
        s_hand = src_by_name['hand_' + side]
        s_n = vcross(vsub(src_rest[src_by_name['index_01_' + side]][0], src_rest[s_hand][0]),
                     vsub(src_rest[src_by_name['pinky_01_' + side]][0], src_rest[s_hand][0]))
        t_hand = tgt_by_name[t_bone]
        t_i1 = tgt_by_name[t_side + 'HandIndex1']
        t_p1 = tgt_by_name[t_side + 'HandPinky1']
        palm_fix[t_hand] = (s_n, t_i1, t_p1)

    nt_rot = {}
    nt_pos = {}
    for i in tgt.order:
        p = tgt.parent.get(i)
        if p is None:
            nt_rot[i] = tgt.rest_local[i][1]
            nt_pos[i] = tgt.rest_local[i][0]
            continue
        t, r, _s = tgt.rest_local[i]
        rot = qnorm(qmul(nt_rot[p], r))
        pos = vadd(nt_pos[p], qrot(nt_rot[p], t))
        if i in want_dir:
            child = ref_child[i]
            if child is None:
                cur = vnorm(qrot(rot, (0.0, 1.0, 0.0)))
            elif child == PARENT_DIR:
                cur = vnorm(vsub(pos, nt_pos[p]))
            else:
                ct = tgt.rest_local[child][0]
                cur = vnorm(qrot(rot, ct))
            rot = qnorm(qmul(shortest_arc(cur, want_dir[i]), rot))
            if i in palm_fix:
                s_n, t_i1, t_p1 = palm_fix[i]
                axis = want_dir[i]
                t_n = vcross(qrot(rot, tgt.rest_local[t_i1][0]), qrot(rot, tgt.rest_local[t_p1][0]))
                t_n = vsub(t_n, vscale(axis, vdot(t_n, axis)))
                s_n = vsub(s_n, vscale(axis, vdot(s_n, axis)))
                if vlen(t_n) > 1e-6 and vlen(s_n) > 1e-6:
                    t_n = vnorm(t_n)
                    s_n = vnorm(s_n)
                    ang = math.atan2(vdot(vcross(t_n, s_n), axis), vdot(t_n, s_n))
                    half = ang / 2
                    rot = qnorm(qmul((axis[0] * math.sin(half), axis[1] * math.sin(half),
                                      axis[2] * math.sin(half), math.cos(half)), rot))
        nt_rot[i] = rot
        nt_pos[i] = pos
    return nt_rot, nt_pos, src_rest


# ---------------------------------------------------------------------------
# 烘焙
# ---------------------------------------------------------------------------

def bake(src, tgt, rows, clip_name, fps=30):
    src_by_name = {n.get('name'): i for i, n in enumerate(src.nodes)}
    tgt_by_name = {n.get('name'): i for i, n in enumerate(tgt.nodes)}
    nt_rot, nt_pos, src_rest = neutral(tgt, rows, src)
    src_rest_rot = {i: src_rest[i][1] for i in src_rest}
    src_rest_pos = {i: src_rest[i][0] for i in src_rest}

    tracks = src.clip_tracks(clip_name)
    pelvis = src_by_name['pelvis']
    times = tracks[(pelvis, 'rotation')][0]
    duration = times[-1]
    frames = len(times)

    mapped = [(src_by_name[r[0]], tgt_by_name[r[1]], r[0], r[1]) for r in rows]
    tgt_parent = {tgt_by_name[r[1]]: tgt.parent.get(tgt_by_name[r[1]]) for r in rows}

    # 腿长比：髋部位移按它缩放（源是米，目标髋骨父空间是模型单位）
    def leg_len(skel, world, upleg, leg, foot):
        return vlen(vsub(world[skel.name2i[leg]][0], world[skel.name2i[upleg]][0])) + \
            vlen(vsub(world[skel.name2i[foot]][0], world[skel.name2i[leg]][0]))

    src_leg = leg_len(src, src_rest, 'thigh_l', 'calf_l', 'foot_l')
    tgt_rest = tgt.world()
    tgt_leg = leg_len(tgt, tgt_rest, 'LeftUpLeg', 'LeftLeg', 'LeftFoot')
    ratio = tgt_leg / src_leg

    hips_t = tgt_by_name['Hips']
    hips_bind = tgt.rest_local[hips_t][0]
    pelvis_rest_pos = src_rest_pos[pelvis]

    # 接触点（脚踝 / 前脚掌）在目标 bind 下的地面高度
    contacts = [tgt_by_name[n] for n in ('LeftFoot', 'RightFoot', 'LeftToeBase', 'RightToeBase')]
    contact_ground = {c: tgt_rest[c][0][1] for c in contacts}

    out_q = []          # [帧][骨骼] 局部四元数
    out_p = []          # [帧] 髋骨局部位置（未加落地常量）
    metrics = {'dir': [], 'palm': [], 'contact': [], 'elbow': [], 'knee': [], 'dir_by': {}}
    src_worlds = []
    tgt_worlds = []

    for fi, t in enumerate(times):
        local = src.sample(tracks, t)
        sw = src.world(local)
        src_worlds.append(sw)

        rt = {}
        for s_i, t_i, _sn, _tn in mapped:
            d = qmul(sw[s_i][1], qconj(src_rest_rot[s_i]))
            rt[t_i] = qnorm(qmul(d, nt_rot[t_i]))

        locals_ = {}
        for s_i, t_i, _sn, _tn in mapped:
            p = tgt_parent[t_i]
            parent_rot = rt[p] if p in rt else nt_rot[p]
            locals_[t_i] = qnorm(qmul(qconj(parent_rot), rt[t_i]))

        d = vsub(sw[pelvis][0], pelvis_rest_pos)
        hips_pos = vadd(hips_bind, vscale(d, ratio))
        out_p.append(hips_pos)
        out_q.append([locals_[t_i] for _s, t_i, _sn, _tn in mapped])

        # 目标世界位置：本帧局部旋转 + 静止局部平移，髋骨用本帧位移后的位置
        # （接触点高度、落地常量都依赖它，用 bind 髋高会算错）
        tw = {}
        for i in tgt.order:
            p = tgt.parent.get(i)
            t_loc, r_loc, _s = tgt.rest_local[i]
            if i == hips_t:
                t_loc = hips_pos
            r_loc = locals_.get(i, r_loc)
            if p is None:
                tw[i] = (t_loc, r_loc)
                continue
            tw[i] = (vadd(tw[p][0], qrot(tw[p][1], t_loc)), qnorm(qmul(tw[p][1], r_loc)))
        tgt_worlds.append(tw)

        # —— 指标 ——
        for s_i, t_i, s_name, t_name in mapped:
            s_child = next((r[2] for r in rows if r[0] == s_name), None)
            t_child = next((r[3] for r in rows if r[1] == t_name), None)
            sd = ref_dir(src, sw, s_i, resolve_ref(src, src_by_name, s_child))
            td = ref_dir(tgt, tw, t_i, resolve_ref(tgt, tgt_by_name, t_child))
            ang = angle_between(sd, td)
            metrics['dir'].append(ang)
            metrics['dir_by'].setdefault(t_name, []).append(ang)
        for side in ('l', 'r'):
            s_hand = src_by_name['hand_' + side]
            s_idx = src_by_name['index_01_' + side]
            s_pky = src_by_name['pinky_01_' + side]
            t_hand = tgt_by_name[('Left' if side == 'l' else 'Right') + 'Hand']
            t_idx = tgt_by_name[('Left' if side == 'l' else 'Right') + 'HandIndex1']
            t_pky = tgt_by_name[('Left' if side == 'l' else 'Right') + 'HandPinky1']
            sn = vcross(vsub(sw[s_idx][0], sw[s_hand][0]), vsub(sw[s_pky][0], sw[s_hand][0]))
            tn = vcross(vsub(tw[t_idx][0], tw[t_hand][0]), vsub(tw[t_pky][0], tw[t_hand][0]))
            metrics['palm'].append(angle_between(sn, tn))
        metrics['contact'].append(min(tw[c][0][1] - contact_ground[c] for c in contacts))
        # 屈曲轴（肘 / 膝）：两段方向叉乘，只有弯到一定程度才有意义
        for side, tside in (('l', 'Left'), ('r', 'Right')):
            for key, s_a, s_b, s_c, t_a, t_b, t_c in (
                ('elbow', 'upperarm_' + side, 'lowerarm_' + side, 'hand_' + side, tside + 'Arm', tside + 'ForeArm', tside + 'Hand'),
                ('knee', 'thigh_' + side, 'calf_' + side, 'foot_' + side, tside + 'UpLeg', tside + 'Leg', tside + 'Foot'),
            ):
                sa = vsub(sw[src_by_name[s_b]][0], sw[src_by_name[s_a]][0])
                sb = vsub(sw[src_by_name[s_c]][0], sw[src_by_name[s_b]][0])
                ta = vsub(tw[tgt_by_name[t_b]][0], tw[tgt_by_name[t_a]][0])
                tb = vsub(tw[tgt_by_name[t_c]][0], tw[tgt_by_name[t_b]][0])
                if angle_between(sa, sb) > 8.0:
                    metrics[key].append(angle_between(vcross(sa, sb), vcross(ta, tb)))

    # 落地常量：全片段最低接触点贴到 bind 地面高度
    offset_y = -min(metrics['contact'])
    out_p = [(p[0], p[1] + offset_y, p[2]) for p in out_p]

    # 循环片段首尾应当接上：首帧与末帧的局部旋转差
    seam = 0.0
    if clip_name.endswith('_Loop'):
        for b in range(len(mapped)):
            a = out_q[0][b]
            c = out_q[-1][b]
            seam = max(seam, math.degrees(2 * math.acos(min(1.0, abs(qdot(a, c))))))

    stats = {
        'name': clip_name,
        'seam': seam,
        'duration': duration,
        'frames': frames,
        'offsetY': offset_y,
        'ratio': ratio,
        'dirMax': max(metrics['dir']),
        'dirMean': sum(metrics['dir']) / len(metrics['dir']),
        'dirBy': {k: max(v) for k, v in metrics['dir_by'].items()},
        'palmMax': max(metrics['palm']),
        'palmMean': sum(metrics['palm']) / len(metrics['palm']),
        'elbowMax': max(metrics['elbow']) if metrics['elbow'] else 0.0,
        'elbowMean': (sum(metrics['elbow']) / len(metrics['elbow'])) if metrics['elbow'] else 0.0,
        'kneeMax': max(metrics['knee']) if metrics['knee'] else 0.0,
        'kneeMean': (sum(metrics['knee']) / len(metrics['knee'])) if metrics['knee'] else 0.0,
    }
    return out_q, out_p, stats, (src_worlds, tgt_worlds, nt_rot, src_rest)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--source', required=True)
    ap.add_argument('--target', required=True)
    ap.add_argument('--out')
    ap.add_argument('--only', default='')
    ap.add_argument('--probe', action='store_true')
    ap.add_argument('--fps', type=float, default=None,
                    help='写进产物头的帧率；缺省用源自己的采样帧率（JSON 源）或 30')
    ap.add_argument('--prefix', default='ual:', help='注册进基础层时的名字前缀（区分不同来源里重名的片段）')
    ap.add_argument('--map', default='ual', choices=sorted(MAPS.keys()), help='源骨架 → 目标骨架的骨骼映射')
    ap.add_argument('--rename', default='', help='单片段源时给输出片段改名（FBX 片段名常是 clip）')
    ap.add_argument('--source-label', default='', help='写进产物头的素材来源说明')
    args = ap.parse_args()

    src = JsonSkel(args.source) if args.source.lower().endswith('.json') else Skel(args.source)
    tgt = Skel(args.target)
    rows = MAPS[args.map]()
    fps = args.fps if args.fps else float(getattr(src, 'fps', 30.0))

    for s_bone, t_bone, s_child, t_child in rows:
        for name, skel in ((s_bone, src), (s_child, src), (t_bone, tgt), (t_child, tgt)):
            if name and name != PARENT_DIR and name not in skel.name2i:
                raise SystemExit('骨架里找不到骨骼：%s（%s）' % (name, skel.path))

    if args.probe:
        nt_rot, nt_pos, src_rest = neutral(tgt, rows, src)
        tgt_rest = tgt.world()
        print('== 参考姿态（目标摆到与源同向）==')
        for s_bone, t_bone, s_child, t_child in rows:
            sd = ref_dir(src, src_rest, src.name2i[s_bone], resolve_ref(src, src.name2i, s_child))
            td = ref_dir(tgt, tgt.world(), tgt.name2i[t_bone], resolve_ref(tgt, tgt.name2i, t_child))
            print('  %-14s bind 方向 (%6.3f,%6.3f,%6.3f)  源参考 (%6.3f,%6.3f,%6.3f)' % (
                t_bone, td[0], td[1], td[2], sd[0], sd[1], sd[2]))
        # 掌心法线在参考姿态下的夹角（扭转是否对齐）
        for side in ('l', 'r'):
            s_hand, s_idx, s_pky = (src.name2i['hand_' + side], src.name2i['index_01_' + side], src.name2i['pinky_01_' + side])
            t_hand = tgt.name2i[('Left' if side == 'l' else 'Right') + 'Hand']
            t_idx = tgt.name2i[('Left' if side == 'l' else 'Right') + 'HandIndex1']
            t_pky = tgt.name2i[('Left' if side == 'l' else 'Right') + 'HandPinky1']
            sn = vcross(vsub(src_rest[s_idx][0], src_rest[s_hand][0]), vsub(src_rest[s_pky][0], src_rest[s_hand][0]))
            tn_bind = vcross(vsub(tgt_rest[t_idx][0], tgt_rest[t_hand][0]), vsub(tgt_rest[t_pky][0], tgt_rest[t_hand][0]))
            # 参考姿态下的目标位置
            pos = {}
            for i in tgt.order:
                p = tgt.parent.get(i)
                if p is None:
                    pos[i] = tgt.rest_local[i][0]
                else:
                    pos[i] = vadd(pos[p], qrot(nt_rot[p], tgt.rest_local[i][0]))
            tn = vcross(vsub(pos[t_idx], pos[t_hand]), vsub(pos[t_pky], pos[t_hand]))
            print('  掌心法线 %s：bind 与源夹角 %6.1f°，参考姿态与源夹角 %6.1f°' % (
                side, angle_between(tn_bind, sn), angle_between(tn, sn)))
        ual_loops = ('Idle_Loop', 'Walk_Loop', 'Jog_Fwd_Loop', 'Sprint_Loop')
        if 'root' in src.name2i and all(c in src.clip_names() for c in ual_loops):
            print('== 根节点是否带位移（no root motion 变体应当恒定）==')
            root_i = src.name2i['root']
            for cname in ual_loops:
                tr = src.clip_tracks(cname)
                if (root_i, 'translation') not in tr:
                    print('  %-16s 根节点没有平移轨道' % cname)
                    continue
                ts, vs = tr[(root_i, 'translation')]
                rng = [max(v[k] for v in vs) - min(v[k] for v in vs) for k in range(3)]
                print('  %-16s 根平移变化量 (%.4f, %.4f, %.4f)' % (cname, rng[0], rng[1], rng[2]))
        print('== 骨盆局部平移变化量（源单位）==')
        pelvis_i = src.name2i[rows[0][0]]
        for cname in src.clip_names()[:4]:
            tr = src.clip_tracks(cname)
            if (pelvis_i, 'translation') not in tr:
                continue
            ts, vs = tr[(pelvis_i, 'translation')]
            rng = [max(v[k] for v in vs) - min(v[k] for v in vs) for k in range(3)]
            print('  %-24s (%.3f, %.3f, %.3f)' % (cname, rng[0], rng[1], rng[2]))
        print('== 片段指标 ==')
    names = [n for n in src.clip_names() if n]
    if args.only:
        wanted = [n.strip() for n in args.only.split(',') if n.strip()]
        names = [n for n in names if n in wanted]
    out_names = {n: n for n in names}
    if args.rename:
        if len(names) != 1:
            raise SystemExit('--rename 只用于单片段源，当前源里有 %d 个片段' % len(names))
        out_names[names[0]] = args.rename

    baked = []
    total_frames = 0
    for name in names:
        out_q, out_p, stats, _extra = bake(src, tgt, rows, name)
        baked.append((name, out_q, out_p, stats))
        total_frames += stats['frames']
        print('  %-24s %5.2fs %4d 帧  方向 %4.2f°  掌心 %5.1f°  肘轴 max %5.1f° / mean %5.1f°  膝轴 max %5.1f° / mean %5.1f°  落地 %+6.3f' % (
            out_names[name], stats['duration'], stats['frames'], stats['dirMax'],
            stats['palmMean'], stats['elbowMax'], stats['elbowMean'], stats['kneeMax'], stats['kneeMean'], stats['offsetY']))
        if stats['seam'] > 1.0:
            print('      ! 循环首尾不接：最大差 %.1f°' % stats['seam'])
        worst = sorted(((v, k) for k, v in stats['dirBy'].items() if v > 1.0), reverse=True)[:4]
        if worst:
            print('      方向偏差最大的骨骼：' + '  '.join('%s %.1f°' % (k, v) for v, k in worst))

    if not args.out:
        return
    bones = [r[1] for r in rows]
    header = {
        'version': 1,
        'fps': fps,
        'prefix': args.prefix,
        'bones': bones,
        'hips': 'Hips',
        'quaternionScale': 1.0 / 32767.0,
        'source': args.source_label or DEFAULT_LABELS[args.map],
        'clips': [],
    }
    payload = bytearray()
    for name, out_q, out_p, stats in baked:
        q_off = len(payload)
        for frame in out_q:
            for q in frame:
                for c in q:
                    payload += struct.pack('<h', max(-32767, min(32767, int(round(c * 32767.0)))))
        p_off = len(payload)
        for p in out_p:
            payload += struct.pack('<fff', p[0], p[1], p[2])
        header['clips'].append({
            'name': out_names[name],
            'duration': round(stats['duration'], 6),
            'frames': stats['frames'],
            'loop': out_names[name].endswith('_Loop'),
            'quaternionOffset': q_off,
            'positionOffset': p_off,
        })
    header_bytes = json.dumps(header, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    pad = (-len(header_bytes)) % 4
    header_bytes += b' ' * pad
    with open(args.out, 'wb') as f:
        f.write(b'UALC')
        f.write(struct.pack('<II', 1, len(header_bytes)))
        f.write(header_bytes)
        f.write(bytes(payload))
    print('写出 %s：%d 片段 / %d 帧 / %.1f KB' % (args.out, len(baked), total_frames, (12 + len(header_bytes) + len(payload)) / 1024.0))


if __name__ == '__main__':
    main()
