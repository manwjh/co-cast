// 媒体 URL / 类型判断的纯函数（无 DOM、无状态），从 app.js 一比一迁移。
// 供舞台页（主画面 / 卡片）和素材带共用。

export function mediaKindOf(url: string): string {
  const low = String(url || '').toLowerCase().split('?')[0].split('#')[0]
  if (/\.(mp4|webm|mov|m4v)$/.test(low)) return 'video'
  if (/\.(png|jpe?g|gif|webp|avif)$/.test(low)) return 'image'
  return 'embed'
}

/** 把常见站点链接转成可嵌入的播放地址（YouTube / Bilibili）。 */
export function embedUrl(url: string, sound: boolean): string {
  try {
    const u = new URL(url)
    const host = u.hostname.replace(/^www\./, '')
    if (host === 'youtu.be') {
      const id = u.pathname.split('/').filter(Boolean)[0]
      if (id) return `https://www.youtube.com/embed/${id}?autoplay=1&mute=${sound ? '0' : '1'}&rel=0&playsinline=1`
    }
    if (host.endsWith('youtube.com')) {
      let id = u.searchParams.get('v')
      if (!id) {
        const m = u.pathname.match(/\/(?:shorts|embed)\/([\w-]+)/)
        if (m) id = m[1]
      }
      if (id) return `https://www.youtube.com/embed/${id}?autoplay=1&mute=${sound ? '0' : '1'}&rel=0&playsinline=1`
    }
    if (host.endsWith('bilibili.com')) {
      const m = u.pathname.match(/\/video\/(BV[0-9A-Za-z]+)/)
      if (m) return `https://player.bilibili.com/player.html?bvid=${m[1]}&autoplay=1&high_quality=1&danmaku=0`
    }
  } catch {
    /* ignore */
  }
  return url
}
