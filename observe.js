/* 观测台：只读，不碰任何写接口。数据源三个：
   1. GET /__health  轮询 1s —— 音频数据流（上行帧/丢帧/门控/电平/增强）
   2. GET /__events  SSE —— 控制信号流（state/busy/directive/mic/subtitle…）
   3. GET /__tail    轮询 2s —— 实时日志（听到/vision/委托/告警） */
(function () {
  'use strict';
  const $ = (s) => document.querySelector(s);

  /* ---------------- 顶栏徽章 ---------------- */
  const badgeEl = $('#badges');
  function badge(id, key, val, kind) {
    let el = document.getElementById('b-' + id);
    if (!el) {
      el = document.createElement('span');
      el.className = 'badge';
      el.id = 'b-' + id;
      badgeEl.appendChild(el);
    }
    el.className = 'badge ' + (kind || '');
    el.innerHTML = '<span class="k">' + key + '</span> ' + val;
  }

  /* ---------------- 时钟 ---------------- */
  function tickClock() {
    const d = new Date();
    const p = (n) => String(n).padStart(2, '0');
    $('#clock').textContent = d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate())
      + ' ' + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }
  tickClock(); setInterval(tickClock, 1000);

  /* ---------------- 时序图（Chart.js） ---------------- */
  const COLORS = { ink: '#E3DACB', dim: '#8A857A', accent: '#D9FF43',
    cool: '#3FE0FF', warm: '#FF7A45', live: '#FF4D3D', ok: '#4ADE80' };
  const MAXP = 120;   // 保留最近 120 个采样点（2 分钟）
  const labels = [];

  function makeChart(id, datasets) {
    const ctx = $(id).getContext('2d');
    return new Chart(ctx, {
      type: 'line',
      data: { labels, datasets },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        interaction: { mode: 'index', intersect: false },
        scales: {
          x: { ticks: { color: COLORS.dim, maxTicksLimit: 8, font: { size: 10 } },
               grid: { color: 'rgba(227,218,203,.06)' } },
          y: { ticks: { color: COLORS.dim, font: { size: 10 } },
               grid: { color: 'rgba(227,218,203,.08)' } }
        },
        plugins: { legend: { labels: { color: COLORS.ink, boxWidth: 10, font: { size: 10 } } } }
      }
    });
  }

  const cUplink = makeChart('#cUplink', [
    { label: '上行帧/秒', data: [], borderColor: COLORS.cool, backgroundColor: 'rgba(63,224,255,.12)', fill: true, pointRadius: 0, tension: .3 },
    { label: '门控/秒', data: [], borderColor: COLORS.warm, backgroundColor: 'transparent', pointRadius: 0, tension: .3 },
    { label: '丢帧', data: [], borderColor: COLORS.live, backgroundColor: 'transparent', pointRadius: 0, tension: .3, yAxisID: 'y1' }
  ]);
  const cLevel = makeChart('#cLevel', [
    { label: '电平 dBFS', data: [], borderColor: COLORS.accent, backgroundColor: 'rgba(217,255,67,.10)', fill: true, pointRadius: 0, tension: .3 },
    { label: '门控比例', data: [], borderColor: COLORS.warm, backgroundColor: 'transparent', pointRadius: 0, tension: .3, yAxisID: 'y1' }
  ]);
  // 副轴：丢帧数 / 门控比例（0~1）
  cUplink.options.scales.y1 = { position: 'right', ticks: { color: COLORS.dim, font: { size: 10 } }, grid: { drawOnChartArea: false } };
  cLevel.options.scales.y1 = { position: 'right', min: 0, max: 1, ticks: { color: COLORS.dim, font: { size: 10 } }, grid: { drawOnChartArea: false } };

  /* ---------------- 指标条 ---------------- */
  const metricEl = $('#metrics');
  function metric(id, label, cls) {
    let el = document.getElementById('m-' + id);
    if (!el) {
      el = document.createElement('div');
      el.className = 'metric';
      el.id = 'm-' + id;
      el.innerHTML = '<div class="v"></div><div class="l">' + label + '</div>';
      metricEl.appendChild(el);
    }
    el.querySelector('.v').className = 'v ' + (cls || '');
    return el.querySelector('.v');
  }

  /* ---------------- 健康轮询：音频数据流 ---------------- */
  let prevPushed = null, prevGated = null;
  async function pollHealth() {
    try {
      const r = await fetch('/__health', { cache: 'no-store' });
      const h = await r.json();

      // 顶栏徽章
      const ph = h.phase || '?';
      badge('phase', 'phase', ph, ph === 'live' ? 'live' : (ph === 'end' ? 'err' : 'on'));
      badge('stream', 'stream', h.stream ? 'on' : 'OFF', h.stream ? 'on' : 'err');
      badge('leader', 'leader', h.leader ? '主' : '从', h.leader ? 'on' : '');
      badge('engine', '', h.engine || '?', 'on');
      badge('reconn', '重连', h.reconnects || 0, (h.reconnects || 0) > 0 ? 'err' : '');
      badge('ver', '', 'v' + (h.version || '?'), '');

      // 时序
      const now = new Date();
      const p = (n) => String(n).padStart(2, '0');
      labels.push(p(now.getHours()) + ':' + p(now.getMinutes()) + ':' + p(now.getSeconds()));
      if (labels.length > MAXP) labels.shift();

      const up = h.uplink || {};
      const fps = prevPushed == null ? 0 : Math.max(0, (up.pushed || 0) - prevPushed);
      const gps = prevGated == null ? 0 : Math.max(0, (up.gated || 0) - prevGated);
      prevPushed = up.pushed || 0; prevGated = up.gated || 0;

      push(cUplink, 0, fps);
      push(cUplink, 1, gps);
      push(cUplink, 2, up.drops || 0);

      const mic = h.mic || {};
      const enh = h.enhance || {};
      push(cLevel, 0, mic.dbfs_median != null ? mic.dbfs_median : null);
      push(cLevel, 1, enh.gated_ratio != null ? enh.gated_ratio : null);

      // 指标条
      metric('pushed', '上行帧', '').textContent = fmt(up.pushed || 0);
      metric('drops', '丢帧', (up.drops || 0) > 0 ? 'drop' : '').textContent = up.drops || 0;
      metric('gated', '门控帧', '').textContent = fmt(up.gated || 0);
      metric('evt', '引擎事件', 'acc').textContent = fmt(up.engine_events || 0);
      metric('dbfs', '电平 dBFS', '').textContent = mic.dbfs_median != null ? mic.dbfs_median : '—';
      metric('bytes', '下行 MB', '').textContent = ((h.audio_bytes_sent || 0) / 1048576).toFixed(1);
    } catch (e) { /* 服务重启瞬间会失败，忽略，下一轮重试 */ }
  }
  function push(chart, idx, val) {
    chart.data.datasets[idx].data.push(val);
    if (chart.data.datasets[idx].data.length > MAXP) chart.data.datasets[idx].data.shift();
    chart.update('none');
  }
  function fmt(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }

  /* ---------------- 控制信号流（SSE） ---------------- */
  const sigEl = $('#signals');
  function appendSignal(tag, text, cls) {
    const d = new Date();
    const p = (n) => String(n).padStart(2, '0');
    const row = document.createElement('div');
    row.className = 'row';
    row.innerHTML = '<span class="t">' + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds())
      + '</span><span class="tag ' + cls + '">' + tag + '</span><span class="msg">' + esc(text) + '</span>';
    sigEl.appendChild(row);
    while (sigEl.children.length > 200) sigEl.removeChild(sigEl.firstChild);
    sigEl.scrollTop = sigEl.scrollHeight;
  }
  function connectSSE() {
    const es = new EventSource('/__events');
    es.onopen = () => appendSignal('SSE', '事件流已连接', 'sig');
    es.onerror = () => { /* 浏览器会自动重连 */ };
    // 各类事件都落到信号流
    const KNOWN = { state: 'state', prep: 'prep', busy: 'busy', directive: 'directive',
      mic: 'mic', subtitle: 'subtitle', stop_play: 'stop' };
    for (const [ev, tag] of Object.entries(KNOWN)) {
      es.addEventListener(ev, (e) => {
        let text = '';
        try {
          const d = JSON.parse(e.data);
          if (ev === 'state') {
            text = ['phase', 'scene', 'studio', 'muted', 'director']
              .filter((k) => d[k] != null).map((k) => k + '=' + d[k]).join(' ');
          } else if (ev === 'prep') {
            text = 'count=' + (d.count != null ? d.count : '?');
          } else if (ev === 'directive') {
            text = (d.name || '') + (d.payload != null ? ' ' + JSON.stringify(d.payload) : '');
          } else {
            text = JSON.stringify(d);
          }
        } catch (err) { text = e.data; }
        appendSignal(tag, text, ev === 'state' ? 'state' : 'sig');
      });
    }
  }

  /* ---------------- 实时日志流（/__tail） ---------------- */
  const logEl = $('#logs');
  const LOG_RE = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3})\s+(\w+)\s+\w+\s+(.*)$/;
  let logAnchor = null;
  function appendLog(line) {
    const m = LOG_RE.exec(line);
    const row = document.createElement('div');
    row.className = 'row';
    if (m) {
      const t = m[1].slice(11);       // HH:MM:SS.mmm
      const lvl = m[2];
      const msg = m[3];
      let tag = 'log', cls = '';
      if (msg.startsWith('听到')) { tag = '听到'; cls = 'heard'; }
      else if (msg.startsWith('vision')) { tag = 'vision'; cls = 'sig'; }
      else if (msg.startsWith('!!') || msg.startsWith('委托')) { tag = '告警'; cls = 'warn'; }
      else if (msg.startsWith('上行电平过低')) { tag = '告警'; cls = 'err'; }
      else if (lvl === 'WARN' || lvl === 'ERROR') { tag = lvl; cls = 'err'; }
      row.innerHTML = '<span class="t">' + t + '</span><span class="tag ' + cls + '">' + tag
        + '</span><span class="msg">' + esc(msg) + '</span>';
    } else {
      row.innerHTML = '<span class="msg dim">' + esc(line) + '</span>';
    }
    logEl.appendChild(row);
    while (logEl.children.length > 500) logEl.removeChild(logEl.firstChild);
    logEl.scrollTop = logEl.scrollHeight;
  }
  async function pollLogs() {
    try {
      const r = await fetch('/__tail?n=200', { cache: 'no-store' });
      const d = await r.json();
      const lines = d.lines || [];
      if (!lines.length) return;
      let start = 0;
      if (logAnchor != null) {
        const i = lines.lastIndexOf(logAnchor);
        if (i >= 0) start = i + 1;   // 找到锚点，只追加新的
        else start = 0;               // 日志轮转，全量重放
      }
      for (let k = start; k < lines.length; k++) appendLog(lines[k]);
      logAnchor = lines[lines.length - 1];
    } catch (e) { /* 忽略 */ }
  }

  function esc(s) {
    return String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  }

  /* ---------------- 启动 ---------------- */
  pollHealth(); setInterval(pollHealth, 1000);
  pollLogs(); setInterval(pollLogs, 2000);
  connectSSE();
})();
