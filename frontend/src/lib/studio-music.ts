// 演播室声音接口：BGM 播放 + 节拍时钟。
// 节拍以音频时钟为准（audio.currentTime），自动播放被拦时退回内部时钟，舞蹈照常能跳。

export interface MusicTrack {
  url: string
  bpm: number
  /** 首拍相对音频起点的偏移（秒），抵消编码延迟。 */
  offset: number
}

export function createStudioMusic() {
  const audio = typeof Audio === 'undefined' ? null : new Audio()
  if (audio) audio.preload = 'auto'
  let track: MusicTrack | null = null
  let volume = 0.7
  let clockStart = 0
  let usingAudio = false

  return {
    /** 载入曲目，等可以播放（或加载失败）为止。 */
    async load(next: MusicTrack): Promise<void> {
      track = next
      usingAudio = false
      if (!audio) return
      audio.src = next.url
      audio.load()
      if (audio.readyState >= 3) return
      await new Promise<void>((resolve) => {
        const done = () => {
          audio.removeEventListener('canplaythrough', done)
          audio.removeEventListener('error', done)
          resolve()
        }
        audio.addEventListener('canplaythrough', done)
        audio.addEventListener('error', done)
      })
    },
    /** 从头播放。必须在用户手势里调用，否则自动播放策略会拦。 */
    async play(): Promise<void> {
      clockStart = performance.now()
      usingAudio = false
      if (!audio) return
      try {
        audio.currentTime = 0
        audio.volume = volume
        await audio.play()
        usingAudio = true
      } catch {
        // 被拦或解码失败：退回内部时钟，舞蹈不卡死，只是没声音。
        clockStart = performance.now()
      }
    },
    stop(): void {
      usingAudio = false
      if (!audio) return
      audio.pause()
      audio.currentTime = 0
    },
    /** 当前拍数（连续值，1 = 一拍）。没载入曲目时恒为 0。 */
    beat(): number {
      if (!track) return 0
      const seconds = usingAudio && audio ? audio.currentTime : (performance.now() - clockStart) / 1000
      return Math.max(0, ((seconds - track.offset) * track.bpm) / 60)
    },
    get audible(): boolean {
      return !!audio && usingAudio && !audio.paused
    },
    get ended(): boolean {
      return !!audio && usingAudio && audio.ended
    },
    get volume(): number {
      return volume
    },
    setVolume(value: number): void {
      volume = Math.max(0, Math.min(1, value))
      if (audio) audio.volume = volume
    },
  }
}

export type StudioMusic = ReturnType<typeof createStudioMusic>
