// 演播室预设：类型口径、校验、直播锁。服务端同一套口径（tests/test_studio_presets.py）。
const path = require('path')
const {
  MAX_PRESETS,
  MAX_SHOTS,
  MAX_ART,
  MAX_NAME,
  LIVE_SAFE_SECTIONS,
  isLivePhase,
  isLiveLocked,
  isArtUrl,
  sanitizeShotView,
  sanitizeShot,
  sanitizePreset,
  sanitizeSnapshot,
  findPreset,
  activePresetOf,
  isPresetUntouched,
  samePreset,
} = require(path.resolve(__dirname, '..', '.vc-test', 'lib', 'studio-presets.js'))

let pass = 0
let fail = 0
function check(name, ok) {
  if (ok) { pass++; console.log('  ✓ ' + name) }
  else { fail++; console.log('  ✗ ' + name) }
}

const view = { position: [0, 5.6, 11.2], target: [0, 2.4, -4.8], fov: 42 }
const shot = { id: 'custom-1', name: '特写', view }
const preset = {
  id: 'preset-a',
  name: '暖场',
  light: 'warm',
  wall: { id: 'dusk', yaw: 0.25 },
  holo: 'world:neon-rain',
  shots: [shot],
  art: { 'art.portrait': '/media/a.png' },
}
const snap = { rev: 7, presets: [preset], selected: 'preset-a', live: false, holoWorlds: [] }

console.log('上限与直播锁')
check('上限常量', MAX_PRESETS === 24 && MAX_SHOTS === 32 && MAX_ART === 16 && MAX_NAME === 24)
check('直播中只放行内层世界与主播形象', LIVE_SAFE_SECTIONS.join(',') === 'holo,avatar')
check('直播与暂停都算直播中', isLivePhase('live') && isLivePhase('pause'))
check('准备与结束不算', !isLivePhase('prep') && !isLivePhase('end') && !isLivePhase('demo') && !isLivePhase(null))
check('直播中灯光锁住', isLiveLocked('live', 'light') && isLiveLocked('pause', 'wall') && isLiveLocked('live', 'shots') && isLiveLocked('live', 'art'))
check('直播中内层世界与形象放行', !isLiveLocked('live', 'holo') && !isLiveLocked('pause', 'avatar'))
check('非直播一律不锁', !isLiveLocked('prep', 'light') && !isLiveLocked('end', 'wall'))

console.log('图片地址')
check('站内与 http(s) 收', isArtUrl('/media/a.png') && isArtUrl('http://x/a.png') && isArtUrl('https://x/a.png'))
check('脚本与相对路径不收', !isArtUrl('javascript:alert(1)') && !isArtUrl('a.png') && !isArtUrl('data:image/png;base64,AA') && !isArtUrl('') && !isArtUrl(null))

console.log('机位')
check('好视角原样过', JSON.stringify(sanitizeShotView(view)) === JSON.stringify(view))
check('视角是拷贝不是引用', sanitizeShotView(view).position !== view.position)
check('少一维不收', sanitizeShotView({ position: [0, 0], target: [0, 0, 0], fov: 40 }) === null)
check('NaN 不收', sanitizeShotView({ position: [0, NaN, 0], target: [0, 0, 0], fov: 40 }) === null)
check('视场角越界不收', sanitizeShotView({ ...view, fov: 4 }) === null && sanitizeShotView({ ...view, fov: 151 }) === null)
check('好机位过', JSON.stringify(sanitizeShot(shot)) === JSON.stringify(shot))
check('名字截到 24', sanitizeShot({ ...shot, name: '名'.repeat(40) }).name.length === MAX_NAME)
check('空名字不收', sanitizeShot({ ...shot, name: '  ' }) === null)
check('id 不合法不收', sanitizeShot({ ...shot, id: 'a b' }) === null && sanitizeShot({ ...shot, id: '' }) === null)
check('custom-<uuid> 长 id 能过', sanitizeShot({ ...shot, id: 'custom-0123456789abcdef0123456789abcdef-abcd' }).id.length === 44)
check('超长 id 不收', sanitizeShot({ ...shot, id: 'c'.repeat(65) }) === null)

console.log('预设')
check('好预设过', JSON.stringify(sanitizePreset(preset)) === JSON.stringify(preset))
check('画框 id 允许点号', sanitizePreset(preset).art['art.portrait'] === '/media/a.png')
check('画框 id 带斜杠不收', sanitizePreset({ ...preset, art: { 'a/b': '/media/a.png' } }) === null)
check('画框地址是脚本不收', sanitizePreset({ ...preset, art: { a: 'javascript:alert(1)' } }) === null)
check('画框超过上限不收', sanitizePreset({ ...preset, art: Object.fromEntries(Array.from({ length: MAX_ART + 1 }, (_, i) => ['a' + i, '/media/a.png'])) }) === null)
check('机位超过上限不收', sanitizePreset({ ...preset, shots: Array.from({ length: MAX_SHOTS + 1 }, (_, i) => ({ ...shot, id: 'c' + i })) }) === null)
check('机位 id 重复不收', sanitizePreset({ ...preset, shots: [shot, shot] }) === null)
check('墙面旋转越界不收', sanitizePreset({ ...preset, wall: { id: 'dusk', yaw: 1.5 } }) === null)
check('墙面自定义图收站内地址', sanitizePreset({ ...preset, wall: { id: 'custom', yaw: 0, url: '/media/w.jpg' } }).wall.url === '/media/w.jpg')
check('墙面图是脚本不收', sanitizePreset({ ...preset, wall: { id: 'custom', yaw: 0, url: 'javascript:alert(1)' } }) === null)
check('内层世界可关', sanitizePreset({ ...preset, holo: null }).holo === null && sanitizePreset({ ...preset, holo: '' }).holo === null)
check('内层世界只认世界库 id', sanitizePreset({ ...preset, holo: 'world:neon-rain' }).holo === 'world:neon-rain')
check('旧内置 id 清成关闭不拖垮预设', sanitizePreset({ ...preset, holo: 'city' }).holo === null)
check('大写非法世界 id 也清成关闭', sanitizePreset({ ...preset, holo: 'WORLD:X' }).holo === null)
check('内层世界可带作者世界', sanitizePreset({ ...preset, holo: 'world:neon-rain' }).holo === 'world:neon-rain')
check('作者世界 id 不合规清成关闭', sanitizePreset({ ...preset, holo: 'world:bad id' }).holo === null)
check('缺 shots / art 按空算', (() => { const p = sanitizePreset({ id: 'p', name: 'x', light: 'neutral', wall: { id: 'default', yaw: 0 }, holo: null }); return p && p.shots.length === 0 && Object.keys(p.art).length === 0 })())
check('名字为空不收', sanitizePreset({ ...preset, name: ' ' }) === null)

console.log('快照')
check('好快照过', JSON.stringify(sanitizeSnapshot(snap)) === JSON.stringify(snap))
check('空库不收', sanitizeSnapshot({ rev: 0, presets: [], selected: '' }) === null)
check('有一条坏预设整份不收', sanitizeSnapshot({ ...snap, presets: [preset, { ...preset, id: 'b', light: 'x y' }] }) === null)
check('选中项不在库里回第一套', sanitizeSnapshot({ ...snap, selected: 'nope' }).selected === 'preset-a')
check('live 字段', sanitizeSnapshot({ ...snap, live: true }).live === true && sanitizeSnapshot({ ...snap, live: 'yes' }).live === false)
const authorWorld = {
  id: 'world:neon-rain', name: '霓虹雨夜', hint: '高密度', kind: 'city',
  params: { seed: 7, maxHeight: 4.2 }, palette: { base: '#101a2a', edge: '#5ee7ff' },
}
check('快照带作者世界', (() => {
  const out = sanitizeSnapshot({ ...snap, holoWorlds: [authorWorld] })
  return out.holoWorlds.length === 1 && out.holoWorlds[0].id === 'world:neon-rain'
    && out.holoWorlds[0].params.maxHeight === 4.2 && out.holoWorlds[0].palette.edge === '#5ee7ff'
})())
check('glb 也是一种世界 kind', (() => {
  const out = sanitizeSnapshot({ ...snap, holoWorlds: [
    { id: 'world:my-model', name: '我的模型', kind: 'glb', params: { url: '/models/holo/demo.glb', place: 'right' } },
  ] })
  return out.holoWorlds.length === 1 && out.holoWorlds[0].kind === 'glb'
    && out.holoWorlds[0].params.url === '/models/holo/demo.glb'
})())
check('坏作者世界整条丢掉（不连累别的）', (() => {
  const out = sanitizeSnapshot({ ...snap, holoWorlds: [authorWorld, { id: 'city', kind: 'city', name: 'x' },
    { id: 'world:x', kind: 'space', name: 'x' }, { id: 'world:y', kind: 'city', name: '' }] })
  return out.holoWorlds.length === 1 && out.holoWorlds[0].id === 'world:neon-rain'
})())
check('旧快照没有 holoWorlds 也不会崩', sanitizeSnapshot({ rev: 7, presets: [preset], selected: 'preset-a' }).holoWorlds.length === 0)
check('palette 非法色值丢掉，其余保留', (() => {
  const out = sanitizeSnapshot({ ...snap, holoWorlds: [{ ...authorWorld, palette: { base: 'nope', edge: '#5ee7ff' } }] })
  return out.holoWorlds[0].palette.base === undefined && out.holoWorlds[0].palette.edge === '#5ee7ff'
})())

console.log('取用')
check('按 id 取', findPreset([preset], 'preset-a') === preset && findPreset([preset], 'nope') === null && findPreset([preset], null) === null)
check('场次选中的那套', samePreset(activePresetOf(sanitizeSnapshot(snap)), preset))
check('选中项失效回第一套', samePreset(activePresetOf(sanitizeSnapshot({ ...snap, selected: 'nope' })), preset))
check('没有快照就是空', activePresetOf(null) === null)
check('出厂状态', isPresetUntouched({ id: 'p', name: '默认', light: 'neutral', wall: { id: 'default', yaw: 0 }, holo: null, shots: [], art: {} }))
check('动过就不算出厂', !isPresetUntouched(preset) && !isPresetUntouched({ ...preset, shots: [], art: {}, holo: null, wall: { id: 'default', yaw: 0 }, light: 'warm' }))
check('同内容算同一套', samePreset(preset, sanitizePreset(preset)) && !samePreset(preset, { ...preset, light: 'cool' }) && !samePreset(preset, null) && !samePreset(null, preset))

console.log('')
console.log(pass + ' / ' + (pass + fail) + ' 通过')
process.exit(fail ? 1 : 0)
