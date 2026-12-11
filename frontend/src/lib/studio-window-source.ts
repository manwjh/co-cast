// 任意应用窗口 → 大屏/右屏的某个分区（窗口接入槽位）。
//
// 采集层只认「一个窗口」，不区分应用：PPT、IDE、会议软件、游戏都走同一条路。
// 浏览器给的是原始窗口流（尺寸/比例都不固定），这里统一合成到与目标分区同宽高比的画布
// （4:3 分区用 1280×960、16:9 分区用 1280×720）：内容按比例居中、上下或左右留黑边
// （contain），场景只接收一张固定尺寸的画布纹理。
//
// 不取声音：窗口音轨在 macOS 上基本拿不到，而且直播音频有自己的一条链路。
// 也不做「记住上次选择」：getDisplayMedia 不允许持久授权，每次都要人工选。

export interface ContainRect {
  x: number
  y: number
  width: number
  height: number
}

/** 把 srcW×srcH 的内容按比例居中放进 dstW×dstH（contain），返回绘制矩形。 */
export function containRect(srcW: number, srcH: number, dstW: number, dstH: number): ContainRect {
  if (!(srcW > 0) || !(srcH > 0) || !(dstW > 0) || !(dstH > 0)) {
    return { x: 0, y: 0, width: Math.max(0, Math.round(dstW)), height: Math.max(0, Math.round(dstH)) }
  }
  const scale = Math.min(dstW / srcW, dstH / srcH)
  const width = Math.max(1, Math.round(srcW * scale))
  const height = Math.max(1, Math.round(srcH * scale))
  return {
    x: Math.round((dstW - width) / 2),
    y: Math.round((dstH - height) / 2),
    width,
    height,
  }
}

/** 窗口轨道的 label 在不同浏览器/版本里格式不一，归一成一句可读标题。 */
export function normalizeCaptureLabel(raw: string): string {
  const text = String(raw || '').trim().replace(/^(window|tab|screen|entire screen)\s*[:：-]?\s*/i, '').trim()
  if (!text || /^\d+$/.test(text)) return '应用窗口'
  // 采集轨道有时给的是随机 token 或纯编号；只接受像窗口标题的文本（含空格/中文/标点）。
  if (!/[\s\u4e00-\u9fff·|:：\-–—()（）[\]【】]/.test(text)) return '应用窗口'
  return Array.from(text).slice(0, 24).join('')
}

export interface WindowCaptureOptions {
  /** 合成画布尺寸，默认 1280×960（4:3，与右区一致）。 */
  width?: number
  height?: number
  /** 每画完一帧回调，用来通知场景纹理上传。 */
  onFrame?: () => void
  /** 用户从浏览器「停止共享」或窗口关闭导致轨道结束时回调。 */
  onEnd?: () => void
}

export interface WindowCaptureHandle {
  readonly canvas: HTMLCanvasElement
  readonly active: boolean
  start: (video: HTMLVideoElement) => Promise<{ label: string }>
  stop: () => void
}

export function createWindowCapture(options: WindowCaptureOptions = {}): WindowCaptureHandle {
  const width = Math.max(320, Math.round(options.width ?? 1280))
  const height = Math.max(240, Math.round(options.height ?? 960))
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  const ctx = canvas.getContext('2d', { alpha: false })

  let video: HTMLVideoElement | null = null
  let stream: MediaStream | null = null
  let track: MediaStreamTrack | null = null
  let active = false
  let frameHandle: number | null = null
  let timer: number | null = null

  const cancelFrame = () => {
    if (frameHandle !== null) {
      video?.cancelVideoFrameCallback?.(frameHandle)
      frameHandle = null
    }
    if (timer !== null) {
      clearTimeout(timer)
      timer = null
    }
  }

  function schedule() {
    if (!active || !video) return
    if (typeof video.requestVideoFrameCallback === 'function') {
      // 只在新帧到达时重画：窗口最小化/静止时不空转，也不反复上传同一张图。
      frameHandle = video.requestVideoFrameCallback(() => draw())
    } else {
      timer = window.setTimeout(draw, 1000 / 30)
    }
  }

  function draw() {
    frameHandle = null
    timer = null
    if (!active || !video || !ctx) return
    ctx.fillStyle = '#000'
    ctx.fillRect(0, 0, width, height)
    if (video.videoWidth > 0 && video.videoHeight > 0) {
      const rect = containRect(video.videoWidth, video.videoHeight, width, height)
      ctx.drawImage(video, rect.x, rect.y, rect.width, rect.height)
      options.onFrame?.()
    }
    schedule()
  }

  function release() {
    active = false
    cancelFrame()
    if (track) {
      track.removeEventListener('ended', handleEnded)
      track.stop()
      track = null
    }
    stream?.getTracks().forEach((item) => item.stop())
    stream = null
    if (video) {
      video.pause()
      video.srcObject = null
    }
  }

  function handleEnded() {
    if (!active) return
    release()
    options.onEnd?.()
  }

  const start = async (element: HTMLVideoElement): Promise<{ label: string }> => {
    release()
    if (!window.isSecureContext) throw new Error('窗口采集需要 localhost 或 HTTPS')
    if (!navigator.mediaDevices?.getDisplayMedia) throw new Error('当前浏览器不支持窗口采集')
    video = element
    video.muted = true
    video.playsInline = true
    const next = await navigator.mediaDevices.getDisplayMedia({
      video: {
        displaySurface: 'window',
        width: { ideal: 1920, max: 2560 },
        height: { ideal: 1080, max: 1440 },
        frameRate: { ideal: 30, max: 30 },
      },
      audio: false,
    })
    const nextTrack = next.getVideoTracks()[0]
    if (!nextTrack) {
      next.getTracks().forEach((item) => item.stop())
      throw new Error('没有拿到窗口画面')
    }
    stream = next
    track = nextTrack
    // 文字优先：窗口内容大多是静态界面，别为了流畅把分辨率降下去。
    nextTrack.contentHint = 'detail'
    nextTrack.addEventListener('ended', handleEnded)
    video.srcObject = next
    try {
      await video.play()
    } catch (cause) {
      release()
      throw cause
    }
    active = true
    draw()
    return { label: normalizeCaptureLabel(nextTrack.label) }
  }

  return {
    canvas,
    get active() {
      return active
    },
    start,
    stop: release,
  }
}
