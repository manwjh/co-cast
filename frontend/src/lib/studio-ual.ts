// UAL 片段二进制（frontend/scripts/bake_ual_clips.py 烘焙）的解析。
// 纯逻辑、零运行时依赖：单测编译后直接跑；studio-avatar.ts 拿到数据后再造成 THREE.AnimationClip。
//
// 文件格式：
//   'UALC' | uint32 版本 | uint32 头长度 | 头 JSON（4 字节对齐）| payload
//   payload 每个片段：int16 四元数 [帧 × 骨骼 × 4]（量化到 1/32767）+ float32 髋骨位置 [帧 × 3]
//
// 片段来自 Quaternius Universal Animation Library [Standard]（CC0 1.0），
// 已经按「世界空间增量」重定向到本项目数字人骨架：每条轨道是骨骼的绝对局部旋转，
// 髋骨位置是髋骨父节点的局部单位（与 idle / walk 片段同一套约定）。

export interface UalClipData {
  name: string
  duration: number
  frames: number
  /** 循环片段（源片段名以 _Loop 结尾）。 */
  loop: boolean
  /** [帧 × 骨骼 × 4]，已反量化并归一化。 */
  quaternions: Float32Array
  /** [帧 × 3]，髋骨位置（父节点局部单位）。 */
  hipsPositions: Float32Array
}

export interface UalClipSet {
  /** 注册进基础层时的名字前缀（区分不同来源里重名的片段，例如 UAL1 / UAL2 都有 A_TPose）。 */
  prefix: string
  fps: number
  /** 轨道顺序与 quaternions 的骨骼维一致。 */
  bones: string[]
  hips: string
  source: string
  clips: UalClipData[]
}

interface UalHeaderClip {
  name: string
  duration: number
  frames: number
  loop: boolean
  quaternionOffset: number
  positionOffset: number
}

interface UalHeader {
  version: number
  fps: number
  prefix?: string
  bones: string[]
  hips: string
  quaternionScale: number
  source: string
  clips: UalHeaderClip[]
}

/** 片段在基础层注册表里的名字前缀（避免和 idle / walk 撞名）。 */
export const UAL_CLIP_PREFIX = 'ual:'

export function parseUalClips(buffer: ArrayBuffer): UalClipSet {
  if (buffer.byteLength < 12) throw new Error('ual-clips：文件太短')
  const magic = new Uint8Array(buffer, 0, 4)
  if (magic[0] !== 0x55 || magic[1] !== 0x41 || magic[2] !== 0x4c || magic[3] !== 0x43) {
    throw new Error('ual-clips：文件头不是 UALC')
  }
  const view = new DataView(buffer)
  const version = view.getUint32(4, true)
  if (version !== 1) throw new Error('ual-clips：不支持的版本 ' + version)
  const headerLength = view.getUint32(8, true)
  const payloadStart = 12 + headerLength
  if (payloadStart > buffer.byteLength) throw new Error('ual-clips：文件头越界')
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 12, headerLength))) as UalHeader
  if (!Array.isArray(header.bones) || !header.bones.length) throw new Error('ual-clips：头里没有骨骼表')
  if (!Array.isArray(header.clips) || !header.clips.length) throw new Error('ual-clips：头里没有片段')
  if (!(header.fps > 0)) throw new Error('ual-clips：帧率无效')

  const boneCount = header.bones.length
  const scale = header.quaternionScale > 0 ? header.quaternionScale : 1 / 32767
  const clips: UalClipData[] = []
  for (const clip of header.clips) {
    if (!(clip.frames >= 2)) throw new Error('ual-clips：片段帧数无效 ' + clip.name)
    if (!(clip.duration > 0)) throw new Error('ual-clips：片段时长无效 ' + clip.name)
    const quaternionLength = clip.frames * boneCount * 4
    const quaternionStart = payloadStart + clip.quaternionOffset
    const positionStart = payloadStart + clip.positionOffset
    if (quaternionStart % 2 !== 0 || positionStart % 4 !== 0) throw new Error('ual-clips：数据未对齐 ' + clip.name)
    if (quaternionStart + quaternionLength * 2 > buffer.byteLength) throw new Error('ual-clips：四元数越界 ' + clip.name)
    if (positionStart + clip.frames * 12 > buffer.byteLength) throw new Error('ual-clips：髋骨位置越界 ' + clip.name)

    const raw = new Int16Array(buffer, quaternionStart, quaternionLength)
    const quaternions = new Float32Array(quaternionLength)
    for (let i = 0; i < quaternionLength; i += 4) {
      const x = raw[i] * scale
      const y = raw[i + 1] * scale
      const z = raw[i + 2] * scale
      const w = raw[i + 3] * scale
      const length = Math.hypot(x, y, z, w)
      if (!(length > 0.5)) throw new Error('ual-clips：四元数退化 ' + clip.name)
      quaternions[i] = x / length
      quaternions[i + 1] = y / length
      quaternions[i + 2] = z / length
      quaternions[i + 3] = w / length
    }
    const hipsPositions = new Float32Array(buffer.slice(positionStart, positionStart + clip.frames * 12))
    clips.push({
      name: clip.name,
      duration: clip.duration,
      frames: clip.frames,
      loop: !!clip.loop,
      quaternions,
      hipsPositions,
    })
  }
  return {
    prefix: typeof header.prefix === 'string' && header.prefix ? header.prefix : UAL_CLIP_PREFIX,
    fps: header.fps,
    bones: header.bones,
    hips: header.hips || 'Hips',
    source: header.source || '',
    clips,
  }
}

/** 片段每帧的时间（秒）。烘焙按源片段的等间隔关键帧采样，所以直接用帧号除以帧率。 */
export function ualClipTimes(clip: UalClipData, fps: number): Float32Array {
  const times = new Float32Array(clip.frames)
  for (let i = 0; i < clip.frames; i += 1) times[i] = i / fps
  return times
}

/** 取某根骨骼在片段里的四元数轨道（[帧 × 4]）。骨骼不在片段里返回 null。 */
export function ualBoneTrack(set: UalClipSet, clip: UalClipData, bone: string): Float32Array | null {
  const index = set.bones.indexOf(bone)
  if (index < 0) return null
  const out = new Float32Array(clip.frames * 4)
  const boneCount = set.bones.length
  for (let frame = 0; frame < clip.frames; frame += 1) {
    const src = (frame * boneCount + index) * 4
    out[frame * 4] = clip.quaternions[src]
    out[frame * 4 + 1] = clip.quaternions[src + 1]
    out[frame * 4 + 2] = clip.quaternions[src + 2]
    out[frame * 4 + 3] = clip.quaternions[src + 3]
  }
  return out
}
