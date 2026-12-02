(function () {
  'use strict';

  const $ = (s, r) => (r || document).querySelector(s);
  const SHOW = window.SHOW || {};   // content.js 已删，这里只作兜底
  let CARDS = Array.isArray(SHOW.cards) ? SHOW.cards : [];

  const BC = ('BroadcastChannel' in window) ? new BroadcastChannel('dsh-live') : null;
  const P = new URLSearchParams(location.search);
  const isControl = P.get('control') === '1';
  const forcedOrient = P.get('ratio') === 'portrait' ? 'portrait'
                     : P.get('ratio') === 'landscape' ? 'landscape' : null;
  const camDisabled = P.get('cam') === 'none';
  const camHold = P.get('cam') === 'off';      // 不动摄像头，只留画面位

  if (isControl) document.body.classList.add('control');
  if (P.get('bg') === 'transparent') document.body.classList.add('transparent');
  if (forcedOrient) document.body.dataset.fit = forcedOrient;

  /* ---------------- 状态 ---------------- */
  const S = {
    scene: P.get('scene') || 'blank',
    media: { kind: 'none', url: '', title: '', sound: false },
    rundown: [],
    rundownIndex: -1,
    camVisible: !camDisabled,
    aiVisible: true,
    mirror: true,
    guides: false,
    cardIndex: 0,
    studio: 'talk',                 // talk / listen
    translate: true,                // 聆听时翻不翻
    floor: 'auto',                  // auto / human
    translateDir: 'en2zh',          // en2zh（默认）/ zh2en
    ai: { text: '', status: 'idle', since: 0 }
  };

  /* ---------------- 元素 ---------------- */
  const cam = $('#cam'), camSlot = $('#camSlot'), camPh = $('#camPh');
  const aiPanel = $('#aiPanel'), aiBody = $('#aiBody');
  const mediaMain = $('#mediaMain');
  const mediaScene = $('#mediaScene');
  const cardKicker = $('#cardKicker'), cardTitle = $('#cardTitle'), cardBody = $('#cardBody'),
        cardMedia = $('#cardMedia'), cardCount = $('#cardCount');
  const ctl = $('#ctl'), stat = $('#stat');

  /* ---------------- 她的脸（独立组件） ----------------
     face.js 自己管自己的帧和样子，这里只负责喂它两件事：现在什么状态、多大声。
     放大缩小：?face=1.2，或舞台上按 - / =。 */
  const face = (window.Face && $('#face'))
    ? window.Face.mount($('#face'), {
        name: (document.querySelector('#aiPanel .nameplate') || {}).textContent || '',
      })
    : null;
  let faceScale = Number(P.get('face')) || 1;
  if (face) face.setScale(faceScale);

  /* ---------------- 语音：采集 + 播放都在这一页 ----------------
     播放必须在这里，AEC 才有参考信号。别的进程出声 = 回声必炸。 */
  let liveText = '';        // 引擎实时吐出的文字，直接上屏，不等状态通道

  let micWant = null;
  const voice = isControl ? null : window.VoiceClient({
    wsUrl: (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws?role=stage',
    bargeEnabled: false,

    onAsr: (m) => {
      // 聆听：她的窗口变成转录窗。字是谁说的由服务端给（who/known），
      // 前端只许照抄，不许按"字在谁框里"补人名。
      if (S.studio === 'listen') {
        if (m.filler) return;     // 语气词（嗯/啊/呃）不进转录
        renderTranscript(m.text, m.final, m);
        return;
      }
      // 语气词（嗯/啊/呃）不上主播字幕：服务端已标 filler
      if (m.filler) return;
      // 他说的话，显示在他自己的方框里 —— 两个人的话都在各自的位置上
      const cap = $('#camCaption');
      if (!cap || !m.text) return;
      cap.textContent = m.text;
      cap.classList.add('on');
      cap.style.fontStyle = m.final ? 'normal' : 'normal';
      cap.style.opacity = m.final ? '1' : '0.65';
      clearTimeout(cap._t);
      clearTimeout(cap._tHide);
      if (m.final) {
        cap._t = setTimeout(() => { cap.style.opacity = '1'; }, 50);
        cap._tHide = setTimeout(() => {
          if (cap.textContent === m.text) cap.classList.remove('on');
        }, 5000);
      }
    },

    onTurn: (m) => {
      if (S.studio === 'listen') return;
      if (!m || m.state !== 'start') return;
      // 新的一轮开始：把上一轮的文字缓冲清掉（否则会一轮轮累加），
      // 但界面先保留上一句并压暗，观众知道它还在。
      liveText = '';
      aiPanel.classList.add('thinking');
      Wave.setMode('think');
    },

    onTranslation: (m) => {
      const line = transcript[transcript.length - 1];
      if (!line) return;
      line.dir = S.translateDir || 'en2zh';
      if (m.final) {
        line.tr = (line.tr || '').trim();
        line.trPending = false;
      } else {
        line.tr = (line.tr || '') + (m.text || '');
      }
      paintTranscript();
    },

    onAiText: (m) => {
      if (mutedNow() || S.studio === 'listen') return;   // 聆听不上屏
      if ((S.phase || 'prep') === 'prep') {
        // 边到边显示：不能等 ai_done —— 连接一断，ai_done 永远不来，
        // 音频已经放出去了，字却还压在缓冲里，会造成音字不同步。
        prepAiBuf += m.text || '';
        prepStream(m.text || '');
        return;
      }
      liveText += m.text;
      lastText = liveText;
      aiBody.textContent = liveText;
      aiBody.classList.remove('empty', 'idle-ph');
      aiBody.scrollTop = aiBody.scrollHeight;
      aiPanel.classList.remove('thinking');
      Wave.setMode('speak');
      Wave.pulse();
    },

    onBusy: (m) => {
      const v = $('#busyVeil'), t = $('#busyText');
      if (!v) return;
      if (m.on) {
        if (t) t.textContent = m.text || '正在准备';
        v.hidden = false;
      } else {
        v.hidden = true;
      }
    },

    onSubtitle: (m) => {
      const b = $('#subBand');
      if (!b) return;
      if (!m.text) { b.hidden = true; b.innerHTML = ''; return; }
      b.innerHTML = '<span class="tag">外部音源</span>'
                  + m.text.replace(/</g, '&lt;');
      b.hidden = false;
    },

    onMic: (on) => {
      const el = $('#micOff');
      if (el) el.hidden = !!on;      // 麦开着就藏，关了就亮
    },

    onMuted: (m) => {
      S.muted = !!(m && m.on);
      render();
    },

    onDirective: (m) => {
      const chip = $('#sysChip');
      if (!chip) return;
      if (!m.label || m.state === 'off') { chip.hidden = true; return; }
      chip.textContent = m.label;
      chip.dataset.state = m.state === 'bad' ? 'bad' : 'on';
      chip.hidden = false;
      // 提示类的（比如"已交给导演"）闪一下就走，别在台上常驻
      if (m.state === 'bad' || m.name === 'note') {
        setTimeout(() => { chip.hidden = true; }, 2600);
      }
    },

    onAiDone: (m) => {
      if (S.studio === 'listen') return;
      if ((S.phase || 'prep') === 'prep') {
        const t = (prepAiBuf || '').trim();
        const noise = /^(无|嗯|哦|啊|。|……)$/.test(t);
        // 不写进 prep.jsonl：对白本来就在会话历史里。
        // 写进去的唯一后果是——它说错一次，那句话就永远留在材料里，每轮被喂回去。
        if (t && noise) {           // 「嗯」「无」这种不占屏幕
          if (prepStreamEl) { prepStreamEl.remove(); prepStreamEl = null; }
        }
        prepAiBuf = '';
        prepAiBuf = '';
        prepStreamEnd();
      }
      if (m && m.empty) {                 // 它选择不说：清干净，别留标点
        aiBody.textContent = '';
        aiBody.classList.add('empty');
        aiPanel.classList.remove('thinking');
        Wave.setMode('listen');
        return;
      }
      if ((S.phase || 'prep') !== 'prep') postAiLine(liveText);
      Wave.setMode('listen');
      // 我答完了，他的话框再留 2.5 秒就收掉
      const cap = $('#camCaption');
      if (cap) {
        clearTimeout(cap._t2);
        cap._t2 = setTimeout(() => cap.classList.remove('on'), 2500);
      }
    },

    onLog: (m) => {
      const w = $('#aiWarn');
      if (w) {
        if (/打不开|没连上|警告|出错|断开/.test(m)) {
          w.hidden = false; w.title = m;
        } else if (/已连接|已开|已就绪/.test(m)) {
          // 通道自己回来了：警告撤掉，别让它粘在台上
          w.hidden = true; w.title = '';
        }
      }
      console.info('[voice]', m);
    }
  });

  /* ---------------- 渲染 ---------------- */
  let lastText = null, lastStatus = null, typeTimer = null;

  /* 半拍窗口的转录：transcript / transcript_translate 共用。
     行 = {text, t, tr}；保留最近 40 行，可滚动。 */
  const transcript = [];
  let transcriptLive = '';
  let transcriptLiveLabel = '';   // 未定行也要标来源，否则这句就成了无主的字

  function mutedNow() {
    return !!S.muted;
  }

  function paintTranscript() {
    if (!aiBody) return;
    aiBody.className = 'ai-body transcript';
    aiBody.innerHTML = '';
    // 固化（final）：已落定的句子，实色。非固化（live）：还在滚动的临时字，
    // 压暗 + 光标闪烁，一眼看得出"这句还没定"。
    for (const line of transcript) {
      const row = document.createElement('div');
      row.className = 'tline';
      row.dataset.known = line.known ? '1' : '0';
      // 行首来源：有名字就写名字，没有就写「现场」。
      // 这一格存在的意义，就是让观众不必猜"这是谁在说"。
      const src = document.createElement('span');
      src.className = 'tsrc';
      src.textContent = line.label || '现场';
      row.appendChild(src);
      const text = document.createElement('span');
      text.className = 'ttext';
      text.textContent = line.text;
      row.appendChild(text);
      if (line.tr) {
        const tr = document.createElement('span');
        tr.className = 'ttr';
        const tag = document.createElement('span');
        tag.className = 'tdir';
        tag.textContent = line.dir === 'zh2en' ? '英' : '中';   // 单字，标目标语言
        tr.appendChild(tag);
        tr.appendChild(document.createTextNode(' ' + line.tr));
        row.appendChild(tr);
      }
      aiBody.appendChild(row);
    }
    if (transcriptLive) {
      const row = document.createElement('div');
      row.className = 'tline live';
      const src = document.createElement('span');
      src.className = 'tsrc';
      src.textContent = transcriptLiveLabel || '现场';
      row.appendChild(src);
      const text = document.createElement('span');
      text.className = 'ttext';
      text.textContent = transcriptLive;
      row.appendChild(text);
      const caret = document.createElement('span');
      caret.className = 'live-caret';
      row.appendChild(caret);
      aiBody.appendChild(row);
    }
    Wave.setMode('listen');
    aiBody.scrollTop = aiBody.scrollHeight;
  }

  function renderTranscript(text, final, m) {
    if (!aiBody) return;
    // 归属只从服务端来：who 有值才写名字，否则明确标「现场」。
    const who = m && m.who ? m.who : null;
    const known = !!(m && m.known);
    const label = (m && m.label) || (known ? (who || '') : '现场');
    if (final) {
      if (text && text.trim()) {
        const line = { text: text.trim(), tr: '', trPending: false,
                       dir: S.translateDir || 'en2zh',
                       who: who, label: label, known: known };
        transcript.push(line);
        if (transcript.length > 40) transcript.shift();
      }
      transcriptLive = '';
      transcriptLiveLabel = '';
    } else {
      transcriptLive = text || '';
      transcriptLiveLabel = label;
    }
    paintTranscript();
  }

  function fmt(ms) {
    const s = Math.max(0, Math.round(ms / 1000));
    return String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
  }

  /* ---------------- 四个阶段 ----------------
     同一个页面，四种状态。prep/live/pause/end 由服务端 state.phase 决定。 */
  let outroLoaded = false;

  function renderPhase() {
    // 服务重启后状态是空的。这时候该默认「准备」，不是「直播」——
    // 没有一个活着的直播会没有状态。
    const ph = S.phase || 'prep';
    document.body.dataset.phase = ph;
    const veil = $('#pauseVeil');
    const outro = $('#outro');
    const prep = $('#prep');
    if (veil) veil.hidden = ph !== 'pause';
    if (outro) outro.hidden = ph !== 'end';
    if (prep) {
      const was = !prep.hidden;
      prep.hidden = ph !== 'prep';
      if (!was && ph === 'prep') prepPoll();   // 增量拉取，顺带把标题填上
      // 头部的标题/副标题由 /__prep 填（场次的），这里只给兜底
      const pt = $('#prepTitle'), ps = $('#prepSub');
      if (pt && !pt.textContent) paintTitle((SHOW && SHOW.title) || '');
      if (ps && !ps.textContent) ps.textContent = (SHOW && SHOW.subtitle) || '';
      const t = $('#prepTitle');
      if (t && !t.textContent) t.textContent = (SHOW && SHOW.title) || '';
    }
    if (ph === 'end' && !outroLoaded) { outroLoaded = true; loadOutro(); }
    if (ph !== 'end') outroLoaded = false;
  }

  /* ---------------- 准备阶段：对词 ----------------
     主播和 AI 用对话的方式把这场的东西过一遍；
     文件、图片、链接由主 agent（我）收进来，变成可提炼的材料。 */
  let prepSid = '', prepLast = 0;
  const prepSeen = new Set();      // 已显示的「谁|内容」，用来挡住回传重复
  let prepAiBuf = '';
  let prepAiWho = '';

  /* 界面不是 Markdown 渲染器。模型一用 **加粗** 和 - 列表，
     屏幕上就是一串星号。这里做一层防御性清洗。 */
  function plain(t) {
    return String(t || '')
      .replace(/\*\*/g, '')
      .replace(/__/g, '')
      .replace(/`/g, '')
      .replace(/^\s*#{1,6}\s*/gm, '')
      .replace(/^\s*[-*·]\s+/gm, '')
      .replace(/\n{3,}/g, '\n\n');
  }

  function prepAdd(who, text, kind, extra) {
    const log = $('#prepLog');
    if (!log) return;
    const isWork = who === '后台';
    const isDir = who === '导演';
    const me = !isDir && who !== '半拍' && !isWork;
    const d = document.createElement('div');
    d.className = 'prep-msg' + (me ? ' me' : '') + (isWork ? ' work' : '')
                  + (isDir ? ' dir' : '')
                  + (kind ? ' ' + kind : '') + (extra && extra.done ? ' done' : '');
    let body = plain(text).replace(/</g, '&lt;');
    // 后台贴进来的整段材料不该占领聊天气泡：只显示第一行 + 长度提示
    if (isWork && body.length > 160) {
      const first = body.split('\n')[0].slice(0, 80);
      body = first + ' …（' + body.length + ' 字，完整材料已入简报）';
    }
    if (kind === 'link' && extra) {
      body = '<b>' + (extra.name || '').replace(/</g, '&lt;') + '</b><br>' + body;
    } else if (kind === 'file' && extra) {
      body = '<b>' + (extra.name || '') + '</b><br>' + body;
    }
    const label = isWork ? '' : (isDir ? '导演' : (me ? '王哥' : '系统'));
    d.innerHTML = '<span class="who">' + label + '</span>'
                + '<span class="say">' + body + '</span>';
    log.appendChild(d);
    log.scrollTop = log.scrollHeight;
    prepSeen.add((who || '') + '|' + (text || '').slice(0, 80));
    updatePending(log);
  }

  /* 王哥说了但导演还没回 —— 给一行提示，别让它看起来石沉大海 */
  function updatePending(log) {
    const old = $('#prepPending');
    if (old) old.remove();
    if (!log) return;
    let pending = false;
    Array.from(log.children).forEach((el) => {
      const t = el.querySelector('.who');
      if (t && t.textContent === '王哥') pending = true;
      if (t && (t.textContent === '导演')) pending = false;
    });
    if (!pending) return;
    const d = document.createElement('div');
    d.className = 'prep-msg pending';
    d.id = 'prepPending';
    d.innerHTML = '<span class="who"></span><span class="say">⟳ 导演正在看…</span>';
    log.appendChild(d);
    log.scrollTop = log.scrollHeight;
  }

  let prepStreamEl = null;

  function prepStream(chunk) {
    const log = $('#prepLog');
    if (!log || !chunk) return;
    if (!prepStreamEl) {
      prepStreamEl = document.createElement('div');
      prepStreamEl.className = 'prep-msg';
      prepStreamEl.innerHTML = '<span class="who">导演</span><span class="say"></span>';
      log.appendChild(prepStreamEl);
    }
    const say = prepStreamEl.querySelector('.say');
    say.textContent += plain(chunk);
    const clean = say.textContent.replace(/[\s。．.！!？?…~～]/g, '');
    if (clean === '' || /^(嗯+|哦+|啊+|无)$/.test(clean)) {
      prepStreamEl.style.opacity = '.35';   // 先淡着，收尾时若还是废话就整条删掉
    } else {
      prepStreamEl.style.opacity = '';
    }
    log.scrollTop = log.scrollHeight;
  }

  function prepStreamEnd() {
    prepStreamEl = null;
  }

  /* 标题按 "+" 分色：碳基=暖橙，硅基=电光青。标题本身就是主题。 */
  function paintTitle(text) {
    const el = $('#prepTitle');
    if (!el) return;
    const t = String(text || '');
    if (t.includes('+')) {
      const [a, b] = t.split('+');
      el.innerHTML = '<span class="warm">' + a.replace(/</g, '&lt;') + '</span>'
                   + '<span class="plus">+</span>'
                   + '<span class="cool">' + b.replace(/</g, '&lt;') + '</span>';
    } else {
      el.textContent = t;
    }
  }

  /* 分类 + 话题。平台靠话题分发，所以它占一行。 */
  function renderTax(d) {
    const box = $('#prepTax');
    if (!box) return;
    const cat = (d && d.category) || '';
    const tps = (d && d.topics) || [];
    if (!cat && !tps.length) { box.hidden = true; box.innerHTML = ''; return; }
    box.hidden = false;
    box.innerHTML = (cat ? '<span class="cat">' + cat + '</span>' : '')
      + tps.map((t) => '<span class="tag">' + String(t).replace(/</g, '&lt;') + '</span>').join('');
  }

  function prepPoll() {
    fetch('/__prep?since=' + prepLast, { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!d || !d.sid) return;
        if (d.sid !== prepSid) {          // 换场次：清屏重载
          const log0 = $('#prepLog');
          if (log0) log0.innerHTML = '';
          prepSeen.clear();
          prepSid = d.sid;
          prepLast = 0;
          return prepPoll();
        }
        if (d.title) {
          paintTitle(d.title);
          if (SHOW.title !== d.title || SHOW.subtitle !== (d.subtitle || '')) {
            SHOW.title = d.title;
            SHOW.subtitle = d.subtitle || '';
            render();                     // 台上那行标题也跟上
          }
        }
        if (d.subtitle) { const s3 = $('#prepSub'); if (s3) s3.textContent = d.subtitle; }
        renderTax(d);
        (d.rows || []).forEach((r) => {
          const key = (r.who || '') + '|' + (r.text || '').slice(0, 80);
          if (prepSeen.has(key)) return;   // 自己刚发的那条，服务端会回传一次
          prepAdd(r.who, r.text, r.kind, r);
        });
        if (d.last) prepLast = d.last;
      })
      .catch(() => {});
  }

  function prepSend(text) {
    text = (text || '').trim();
    if (!text) return;
    const isUrl = /^https?:\/\//.test(text);
    prepAdd('王哥', text, isUrl ? 'link' : '');
    if (isUrl) {
      fetch('/__link', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: text }) })
        .then((r) => r.json())
        .then((d) => {
          if (!d.ok) { prepAdd('系统', '这个链接打不开：' + (d.why || '')); return; }
          prepAdd('系统', '导演看了一遍。' + (d.summary || '').slice(0, 120) + '…');
        })
        .catch(() => {});
      return;
    }
    // 不再 POST：服务端收到 WS 消息时会自己记，
    // 两边都写会出现两条一样的。
    // 同一个入口：准备阶段交给导演，直播阶段进引擎。
    // 准备阶段半拍不参与：只把话交给导演（user_text 走 WS，服务端起导演）
    if (voice) voice.sayText(text);
  }

  function prepUpload(file) {
    const reader = new FileReader();
    reader.onload = () => {
      const b64 = String(reader.result).split(',')[1] || '';
      const kind = /^image\//.test(file.type) ? 'image' : 'file';
      prepAdd('王哥', '（上传中）' + file.name, kind, { name: file.name });
      fetch('/__upload', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: file.name, kind, data: b64 }) })
        .then((r) => r.json())
        .then((d) => {
          if (!d.ok) { prepAdd('系统', '这个文件没处理成：' + (d.why || '')); return; }
          prepAdd('系统', d.summary || '收下了。');
        })
        .catch(() => {});
    };
    reader.readAsDataURL(file);
  }

  if (!isControl) {
    const form = $('#prepForm'), inp = $('#prepText'), picker = $('#prepFile'), prep = $('#prep');
    if (form) {
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        prepSend(inp.value);
        inp.value = '';
      });
    }
    if (picker) picker.addEventListener('change', () => {
      Array.from(picker.files || []).forEach(prepUpload);
      picker.value = '';
    });
    if ($('#prepAttach') && picker) $('#prepAttach').addEventListener('click', () => picker.click());
    /* 整页都能接：文件（拖到任意位置）、链接（拖一个 URL 进来）。
       直播里图片/视频直接上主画面；准备阶段照旧收进记录。 */
    const veil = $('#dropVeil');
    let dragDepth = 0;
    const hasPayload = (e) => {
      const dt = e.dataTransfer;
      if (!dt) return false;
      const types = Array.from(dt.types || []);
      return types.includes('Files') || types.includes('text/uri-list') || types.includes('text/plain');
    };
    window.addEventListener('dragenter', (e) => {
      if (!hasPayload(e)) return;
      e.preventDefault();
      dragDepth += 1;
      if (veil) veil.hidden = false;
    });
    window.addEventListener('dragover', (e) => {
      if (!hasPayload(e)) return;
      e.preventDefault();
    });
    window.addEventListener('dragleave', (e) => {
      if (!hasPayload(e)) return;
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0 && veil) veil.hidden = true;
    });
    window.addEventListener('drop', (e) => {
      if (!hasPayload(e)) return;
      e.preventDefault();
      dragDepth = 0;
      if (veil) veil.hidden = true;
      const files = Array.from((e.dataTransfer && e.dataTransfer.files) || []);
      const live = (S.phase || 'prep') === 'live';
      // 图片/视频进素材带：直播中直接上屏，准备阶段先排队
      const f = files.find((x) => /^image\/|^video\//.test(x.type || '') ||
        /\.(png|jpe?g|gif|webp|avif|mp4|webm|mov|m4v)$/i.test(x.name || ''));
      // 直播里图片/视频上主画面；准备阶段要进准备记录（给导演看），不能走素材带
      if (f) {
        if (live) uploadMediaFile(f, true);
        else prepUpload(f);
        return;
      }
      const url = (e.dataTransfer.getData('text/uri-list') ||
                   e.dataTransfer.getData('text/plain') || '').trim().split('\n')[0];
      if (url && /^https?:\/\//i.test(url)) { applyMedia(mediaKindOf(url), url, live); return; }
      if (files.length && prep && prep.hidden) {
        prepAdd('系统', '收到 ' + files.length + ' 个文件，先放到准备记录里。');
      }
      files.forEach(prepUpload);
    });

    /* 粘贴：截图/图片或链接，直接上主画面（只在直播里，避免和输入框打架） */
    document.addEventListener('paste', (e) => {
      if (isControl || (S.phase || 'prep') !== 'live') return;
      const tag = ((e.target && e.target.tagName) || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea') return;
      const cd = e.clipboardData;
      if (!cd) return;
      const img = Array.from(cd.items || []).find((it) => (it.type || '').startsWith('image/'));
      if (img) { e.preventDefault(); uploadMediaFile(img.getAsFile(), true); return; }
      const text = (cd.getData('text/plain') || '').trim();
      if (text && /^https?:\/\//i.test(text)) { e.preventDefault(); applyMedia(mediaKindOf(text), text, true); }
    });
  }

  /* ---------------- 后台工作条 ----------------
     只有一条，会走时间。不是历史堆叠。 */
  let workTimer = null, workStart = 0, workLabel = '';

  function workRender(d) {
    const bar = $('#workBar');
    if (!bar) return;
    if (!d || !d.label) {
      bar.hidden = true;
      if (workTimer) { clearInterval(workTimer); workTimer = null; }
      return;
    }
    if (d.label !== workLabel) { workLabel = d.label; workStart = d.started || Date.now() / 1000; }
    bar.hidden = false;
    const tick = () => {
      const sec = Math.max(0, Math.round(Date.now() / 1000 - workStart));
      $('#workMain').textContent = d.label + ' · ' + String(Math.floor(sec / 60)).padStart(2, '0')
                                 + ':' + String(sec % 60).padStart(2, '0');
    };
    tick();
    if (workTimer) clearInterval(workTimer);
    workTimer = setInterval(tick, 1000);
    $('#workSteps').innerHTML = (d.steps || []).map((x) =>
      '<div class="work-step">· ' + String(x).replace(/</g, '&lt;') + '</div>').join('');
  }

  function pollWork() {
    fetch('/__work', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then(workRender)
      .catch(() => {});
  }

  function loadOutro() {
    fetch('/__summary', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!d) return;
        $('#outroTitle').textContent = d.title || '这一场';
        $('#outroMeta').textContent = (d.minutes || 0) + ' 分钟 · ' + (d.lines || []).length + ' 来句';
        // 对白滚两遍，接缝看不出来
        const base = d.lines || [];
        const rows = base.concat(base);
        $('#outroLines').innerHTML = rows.map((l) => {
          const esc = (l.text || '').replace(/</g, '&lt;');
          if (l.head) return '<div class="outro-line head"><span class="say">' + esc + '</span></div>';
          return '<div class="outro-line"><span class="who">' + (l.who || '') + '</span>'
               + '<span class="say">' + esc + '</span></div>';
        }).join('') || '<div class="outro-line"><span class="say">这一场没有留下记录</span></div>';
        // 引流卡片
        const cards = d.cards || [];
        $('#outroCards').innerHTML = cards.slice(0, 4).map((c) =>
          '<div class="outro-card"><div class="k">' + (c.kicker || '') + '</div>'
          + '<div class="t">' + (c.title || '') + '</div>'
          + '<div class="b">' + (c.body || '') + '</div></div>').join('');
      })
      .catch(() => {});
  }

  function render() {
    try { renderInner(); }
    catch (e) { console.error('[render] 挂了：', e); }
  }

  function renderInner() {
    // 聆听：AI 窗口是转录窗，人的窗口不留字；对话：正常。
    const listening = S.studio === 'listen';
    // 铭牌与状态行必须跟着说：聆听时这块是「她的记录窗」，不是她在开口。
    const plate = $('#nameplate');
    if (plate) plate.textContent = listening ? '半拍 · 聆听' : '半拍';
    const stateLine = $('#aiState');
    if (stateLine) stateLine.textContent = listening ? '只记不说 · 来源未知' : '';
    if (listening) {
      const cap = $('#camCaption');
      if (cap) {
        clearTimeout(cap._tHide); clearTimeout(cap._t2);
        cap.classList.remove('on');
        cap.textContent = '';
      }
    }
    if (aiBody && !listening && aiBody.classList.contains('transcript')) {
      aiBody.className = 'ai-body';
      aiBody.textContent = '';
      transcript.length = 0;
      transcriptLive = '';
    }
    if (aiBody && listening) {
      paintTranscript();
    }

    if (voice && voice.setRate) voice.setRate(Number(S.rate || 1));

    // 自动增益：跟 state.agc 走（导演台切，SSE 推过来）。关掉 = 底噪不再被放大。
    if (voice && voice.setAgc) voice.setAgc(S.agc !== false);

    // 准备阶段不采集麦克风：那时候是导演和主播在打字。
    if (voice && voice.setMic && !isControl) {
      const want = (S.phase || 'prep') === 'live';
      if (want !== micWant) { micWant = want; voice.setMic(want); }
    }

    // 台上那行标题：只来自本场身份，每次渲染都写
    $('#showTitle').textContent = SHOW.title || '';
    $('#showSub').textContent = SHOW.subtitle || '';

    const orient = forcedOrient || (window.innerWidth >= window.innerHeight ? 'landscape' : 'portrait');
    document.body.dataset.orient = orient;
    document.body.dataset.scene = S.scene;
    document.body.classList.toggle('guides', !!S.guides);

    const prepOn = (S.phase || 'prep') === 'prep';
    if (face) face.el.hidden = S.scene !== 'ai';
    camSlot.hidden = !(S.camVisible &&
      (prepOn || S.scene === 'solo' || S.scene === 'dual'
       || S.scene === 'media' || S.scene === 'ai'));

    // 准备阶段：把摄像头**关掉**（释放设备，指示灯灭），不是遮挡。
    // 开播才打开。所有打开都走 camOn，那里也有一道同样的拦截。
    if (prepOn) {
      if (stream) camOff();
    } else if (S.camVisible && !camDisabled) {
      camOn();
    }
    aiPanel.hidden = !(S.aiVisible &&
      (S.scene === 'dual' || S.scene === 'ai' || S.scene === 'media'
       || S.scene === 'solo'));
    mediaMain.hidden = S.scene !== 'media';
    if (S.scene === 'media') {
      renderMedia();
      // 声带按容器宽度建条；切到观看版面后容器变窄，要让它重算一次。
      requestAnimationFrame(() => { try { Wave.resize(); } catch (e) {} });
    } else if (mediaSig) {
      // 离开观看版面就停掉主画面：视频声音和 iframe 不该在后台继续跑。
      mediaMain.innerHTML = '';
      mediaSig = '';
    }
    mediaScene.hidden = S.scene !== 'card';
    camSlot.classList.toggle('mirror', S.mirror);

    renderPhase();
    if (S.scene === 'card') renderCard();
    renderAI();
    renderCtl();
  }



  function renderCard() {
    const c = CARDS[S.cardIndex] || {};
    cardKicker.textContent = c.kicker || '';
    cardTitle.textContent = c.title || '';
    cardBody.textContent = c.body || '';
    cardKicker.hidden = !c.kicker;
    cardBody.hidden = !c.body;
    cardCount.textContent = CARDS.length ? `${S.cardIndex + 1} / ${CARDS.length}` : '';
    cardMedia.innerHTML = '';
    if (c.media === 'image' && c.src) {
      const img = document.createElement('img');
      img.src = c.src;
      cardMedia.appendChild(img);
    } else if (c.media === 'video' && c.src) {
      const v = document.createElement('video');
      v.src = c.src; v.autoplay = true; v.loop = true; v.muted = true; v.playsInline = true;
      cardMedia.appendChild(v);
    }
  }

  /* ---------------- 观看版面：主画面 ----------------
     主画面是视频 / 图片 / 嵌入页；两个人退成下面的临场窗。
     素材只在签名变化时重建，否则每次 render 都会把视频打回 0 秒。 */
  let mediaSig = '', mediaVideo = null;

  function embedUrl(url, sound) {
    try {
      const u = new URL(url);
      const host = u.hostname.replace(/^www\./, '');
      if (host === 'youtu.be') {
        const id = u.pathname.split('/').filter(Boolean)[0];
        if (id) return 'https://www.youtube.com/embed/' + id +
          '?autoplay=1&mute=' + (sound ? '0' : '1') + '&rel=0&playsinline=1';
      }
      if (host.endsWith('youtube.com')) {
        let id = u.searchParams.get('v');
        if (!id) {
          const m = u.pathname.match(/\/(?:shorts|embed)\/([\w-]+)/);
          if (m) id = m[1];
        }
        if (id) return 'https://www.youtube.com/embed/' + id +
          '?autoplay=1&mute=' + (sound ? '0' : '1') + '&rel=0&playsinline=1';
      }
      if (host.endsWith('bilibili.com')) {
        const m = u.pathname.match(/\/video\/(BV[0-9A-Za-z]+)/);
        if (m) return 'https://player.bilibili.com/player.html?bvid=' + m[1] +
          '&autoplay=1&high_quality=1&danmaku=0';
      }
    } catch (e) {}
    return url;
  }

  function mediaPlaceholder(text) {
    const box = document.createElement('div');
    box.className = 'media-ph';
    const t = document.createElement('span');
    t.textContent = text;
    const hint = document.createElement('em');
    hint.textContent = '拖图片/视频进来 · 粘贴链接';
    box.appendChild(t);
    box.appendChild(hint);
    mediaMain.appendChild(box);
  }

  function renderMedia() {
    const m = S.media || {};
    const kind = m.kind || 'none';
    const sig = [kind, m.url || '', !!m.sound, m.title || '',
                 (S.rundown || []).length, S.rundownIndex].join('|');
    if (sig === mediaSig) return;
    mediaSig = sig;
    mediaMain.innerHTML = '';
    mediaVideo = null;
    mediaMain.dataset.kind = kind;

    if (kind === 'none' || !m.url) {
      mediaPlaceholder(kind === 'none' ? '主画面待命' : '还没给链接');
      return;
    }

    // 一行素材来源：观众得知道现在看的是什么，但它不抢画面。
    if (m.title) {
      const t = document.createElement('div');
      t.className = 'media-title';
      t.textContent = m.title;
      mediaMain.appendChild(t);
    }

    // 素材带进度：右上角，不抢画面。
    const total = (S.rundown || []).length;
    if (total > 1) {
      const c = document.createElement('div');
      c.className = 'media-count';
      c.textContent = (Math.max(0, S.rundownIndex) + 1) + ' / ' + total;
      mediaMain.appendChild(c);
    }

    if (kind === 'image') {
      const img = document.createElement('img');
      img.alt = m.title || '';
      img.src = m.url;
      img.onerror = () => {
        mediaSig = '';
        mediaMain.innerHTML = '';
        mediaPlaceholder('图片加载失败');
      };
      mediaMain.appendChild(img);
      return;
    }

    if (kind === 'video') {
      const v = document.createElement('video');
      v.src = m.url;
      v.autoplay = true;
      v.loop = true;
      v.muted = !m.sound;
      v.playsInline = true;
      v.setAttribute('playsinline', '');
      mediaVideo = v;
      v.onerror = () => {
        mediaSig = '';
        mediaMain.innerHTML = '';
        mediaPlaceholder('视频放不了');
      };
      mediaMain.appendChild(v);
      let p = null;
      try { p = v.play(); } catch (e) {}
      if (p && p.catch) p.catch(() => {
        // 自动播放被拦（带声音必拦）：给一次点击，别假装在放。
        const tap = document.createElement('button');
        tap.className = 'media-tap';
        tap.textContent = '点一下播放';
        tap.onclick = () => { v.muted = !m.sound; v.play().catch(() => {}); tap.remove(); };
        mediaMain.appendChild(tap);
      });
      return;
    }

    const f = document.createElement('iframe');
    f.src = embedUrl(m.url, !!m.sound);
    f.title = m.title || '主画面';
    f.setAttribute('allow', 'autoplay; encrypted-media; picture-in-picture; fullscreen');
    f.setAttribute('allowfullscreen', '');
    f.setAttribute('referrerpolicy', 'strict-origin-when-cross-origin');
    mediaMain.appendChild(f);
  }

  /* ---------------- 舞台直接收素材 ----------------
     主播把图片 / 视频拖进直播页、或直接粘贴，素材就上主画面。
     不再绕去控制台：拖进来 = 最接近"扔到桌上"的动作。 */
  function mediaKindOf(url) {
    const low = String(url || '').toLowerCase().split('?')[0].split('#')[0];
    if (/\.(mp4|webm|mov|m4v)$/.test(low)) return 'video';
    if (/\.(png|jpe?g|gif|webp|avif)$/.test(low)) return 'image';
    return 'embed';
  }

  function applyMedia(kind, url, show) {
    if (!url) return;
    postRundown({ action: 'add', show: show !== false,
                  media: { kind, url, title: '', sound: false, mute_ai: true } });
  }

  function uploadMediaFile(file, show) {
    return new Promise((resolve) => {
      if (!file) return resolve(false);
      const ok = /^image\//.test(file.type || '') || /^video\//.test(file.type || '') ||
                 /\.(png|jpe?g|gif|webp|avif|mp4|webm|mov|m4v)$/i.test(file.name || '');
      if (!ok) return resolve(false);
      const reader = new FileReader();
      reader.onload = () => {
        const b64 = String(reader.result).split(',')[1] || '';
        fetch('/__media', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: file.name || 'media', type: file.type || '', data: b64 }),
        })
          .then((r) => r.json())
          .then((d) => {
            if (d && d.ok && d.url) { applyMedia(d.kind, d.url, show); resolve(true); }
            else resolve(false);
          })
          .catch(() => resolve(false));
      };
      reader.onerror = () => resolve(false);
      reader.readAsDataURL(file);
    });
  }

  function toggleMediaPlay() {
    if (!mediaVideo) return;
    if (mediaVideo.paused) mediaVideo.play().catch(() => {});
    else mediaVideo.pause();
  }

  function renderAI() {
    if (S.studio === 'listen') return;   // 聆听窗不走常规渲染
    const a = S.ai;

    const idle = !a.text && a.status === 'idle';
    aiBody.classList.toggle('idle-ph', idle);

    if (idle) {
      clearInterval(typeTimer);
      lastText = '';
      aiBody.textContent = SHOW.aiIdle || '';
    } else if (a.text !== lastText || (a.status === 'typing' && lastStatus !== 'typing')) {
      // 同一段文本重新推送 = 重新说一遍，打字机要重放
      lastText = a.text;
      if (liveText) {
        // 引擎正在流式吐字：以 liveText 为准，别再让打字机写一遍（会叠字）
        clearInterval(typeTimer);
        aiBody.textContent = liveText;
      } else {
        typeOut(a.text, a.status !== 'typing');
      }
      // 只在「新推送且要开口」时出声。刷新页面带回的旧文本不该重放。
      liveText = '';
      const cap0 = $('#camCaption');
      if (cap0 && a.status === 'typing') { cap0.classList.remove('on'); cap0.style.opacity = '1'; }
      if (voice && a.status === 'typing' && a.text) voice.speak(a.text);
    }
    lastStatus = a.status;

    aiBody.classList.toggle('empty', !a.text && !idle);
    aiPanel.classList.toggle('thinking', a.status === 'thinking');

    const waveMode =
      a.status === 'thinking' ? 'think' :
      a.status === 'typing' ? 'speak' :
      (S.scene === 'dual' || S.scene === 'ai' || S.scene === 'media') ? 'listen' : 'idle';
    Wave.setMode(waveMode);
  }

  function typeOut(text, instant) {
    clearInterval(typeTimer);
    if (instant || isControl) { aiBody.textContent = text; return; }
    let i = 0;
    aiBody.textContent = '';
    typeTimer = setInterval(() => {
      i = Math.min(text.length, i + 1);
      aiBody.textContent = text.slice(0, i);
      Wave.pulse();                          // 真实输出 → 声带
      if (i >= text.length) {
        clearInterval(typeTimer);
        // 只在这一条仍然是当前那条时收尾。否则打字途中被新状态打断，
        // 旧的收尾会把新状态改回「已就位」—— 观众看到的是卡住的上一句。
        if (S.ai.status === 'typing' && S.ai.text === text) {
          S.ai.status = 'done';
          commit();
        }
      }
    }, 55);   // ≈18 字/秒：接近说话的节奏，慢了才有得读
  }

  function renderCtl() {
    if (!isControl) return;
    ctl.querySelectorAll('[data-scene]').forEach(b =>
      b.classList.toggle('active', b.dataset.scene === S.scene));
    ctl.querySelector('[data-toggle="cam"]').classList.toggle('on', S.camVisible);
    ctl.querySelector('[data-toggle="mirror"]').classList.toggle('on', S.mirror);
    ctl.querySelector('[data-toggle="guides"]').classList.toggle('on', S.guides);
    stat.textContent =
      'scene   ' + S.scene + '\n' +
      'media   ' + ((S.media && S.media.kind) || 'none') +
        ((S.media && S.media.url) ? '  ' + S.media.url : '') + '\n' +
      'orient  ' + document.body.dataset.orient + '\n' +
      'cam     ' + (S.camVisible ? 'on' : 'off') + '   stream=' + (stream ? 'live' : 'none') + '\n' +
      'ai      ' + S.ai.status + (S.ai.since ? '  ' + fmt(Date.now() - S.ai.since) : '') + '\n' +
      'card    ' + (S.cardIndex + 1) + '/' + CARDS.length;
  }

  /* ---------------- 声带：它的「身体」 ----------------
     横条，左起。条数按容器宽度算，竖屏横屏都铺满。
     高度由真实输出驱动：说话是逐字包络，思考是一个亮点在走。 */
  const Wave = (() => {
    const el = $('#wave');
    const halo = $('#halo');
    let bars = [], N = 0, mode = 'idle', t0 = performance.now();

    let barW = 8, gap = 5, maxH = 60;

    function build() {
      const w = el.clientWidth || 900;
      // 一切按画布宽度算，不写死 px —— 否则竖屏横屏两个尺度完全不一样
      barW = Math.max(3, Math.round(w * 0.0082));
      gap = Math.max(3, Math.round(w * 0.0056));
      maxH = Math.max(20, Math.round(w * 0.062));
      const n = Math.max(16, Math.floor((w + gap) / (barW + gap)));
      el.style.gap = gap + 'px';
      el.style.height = maxH + 'px';
      if (n === N && bars.length) return;
      N = n;
      el.innerHTML = '';
      bars = [];
      for (let i = 0; i < N; i++) {
        const b = document.createElement('div');
        b.className = 'bar';
        b.style.width = barW + 'px';
        b._seed = Math.random();                 // 每条自己的相位：真实声纹相邻帧差异很大
        el.appendChild(b);
        bars.push(b);
      }
    }

    function setMode(m) { if (m !== mode) { mode = m; t0 = performance.now(); } }

    /* 光晕：它在这儿的"存在感"。攻击快、回落慢，说话立刻亮、停下缓缓暗。 */
    let haloLevel = 0.12;
    let dt = 1 / 60;                 // 上一帧到这一帧的秒数，由 frame() 设
    function updateHalo(v) {
      // 衰减按**时间**算，不按帧数。以前是每调用一次乘 0.93；
      // 换成 rAF 之后 120Hz 屏每帧两次，光晕会比 60Hz 屏暗快一倍。
      const decay = Math.pow(0.93, dt / 0.033);
      haloLevel = Math.max(haloLevel * decay, Math.min(1, v || 0));
      const p = haloLevel;
      if (halo) {
        halo.style.opacity = (0.16 + p * 0.84).toFixed(3);
        halo.style.transform = 'scale(' + (0.72 + p * 0.58).toFixed(3) + ')';
      }
      // 一个数，三个版面共用：看人的画框、看她的那个圆，都读它。
      document.body.style.setProperty('--lvl', p.toFixed(3));
    }

    /* 谁在说。一次只有一个 —— 这是光圈唯一能被读懂的前提。
       人的电平一走一停，按帧开关会让小窗一闪一闪，所以「他刚说过」留 0.7 秒。 */
    let hostSpeakUntil = 0;
    function hostSpeaking(now, lv) {
      if (lv > 0.035) hostSpeakUntil = now + 700;
      return now < hostSpeakUntil;
    }
    function who(w) {
      if (document.body.dataset.who !== w) document.body.dataset.who = w;
    }

    function pulse(v) { updateHalo(v == null ? 0.7 : v); }

    function levelOf(arr) {
      let m = 0;
      for (let i = 0; i < arr.length; i++) if (arr[i] > m) m = arr[i];
      return m;
    }

    // 上下对称镜像：不再把电平按「旧→新」横向铺开（那会造成左右滑动）。
    // 只取一个当前电平，让整条波形随音量一起涨落；竖条以中线为轴上下对称。
    // 轮廓 = 两端渐隐 × 每根条自己的相位起伏，模拟真实声波的峰谷。
    function profile(i, n) {
      const t = n === 1 ? 0 : i / (n - 1);
      const edge = Math.min(1, t / 0.12, (1 - t) / 0.12);      // 两端淡出
      const s = (bars[i] && bars[i]._seed) || 0.5;
      const w = 0.5 + 0.5 * Math.sin(t * Math.PI * 2.4 + s * 8.0);  // 自然起伏
      return edge * (0.22 + 0.78 * w);
    }

    /* 一帧要显示多"高"。
       —— 为什么不是 levelOf(arr)（取 64 格的 max）：
       那是峰值保持表，不是电平表。64 × 20ms = 1.28 秒，于是：
         · 说话时条高恒等于"这 1.28 秒里最响的一下" → 音节起伏全被吃掉，
           实测整段说话的起伏 σ = 0.000（完全冻住）
         · 停嘴后要等最响那块滑出窗口才落，挂 1305ms
       改成：只用最后 4 格（80ms）算 RMS，再过一个攻击快/释放慢的包络。
       实测说完 650ms 落到 10%，说话期间仍有 σ ≈ 0.013 的起伏。 */
    const WIN_MS = 80;               // 显示窗：4 × 20ms
    const TAU_ATTACK = 0.020;        // 20ms：一帧到六成，喷音不迟滞
    const TAU_RELEASE = 0.180;       // 180ms：约 650ms 落到 10%
    let env = 0;

    function windowRms(arr) {
      // 只取尾部（最新）的几格。前面的是历史，遥测用，显示不需要。
      const n = Math.max(1, Math.round(WIN_MS / 20));
      let s = 0, c = 0;
      for (let i = Math.max(0, arr.length - n); i < arr.length; i++) {
        s += arr[i] * arr[i];
        c++;
      }
      return c ? Math.sqrt(s / c) : 0;
    }

    /** 包络一步：dt 秒内从 env0 走向 raw。攻击、释放各一个时间常数。 */
    function step(env0, raw, dtSec) {
      const a = 1 - Math.exp(-dtSec / (raw > env0 ? TAU_ATTACK : TAU_RELEASE));
      return env0 + (raw - env0) * a;
    }

    function renderLevel(lvl) {
      const v = Math.min(1, Math.max(0, lvl || 0));
      // 平方根让小声也看得见，但**上限就是 maxH**，绝不溢出。
      const shaped = Math.min(1, Math.pow(v, 0.7) * 1.25);
      for (let i = 0; i < bars.length; i++) {
        const b = bars[i];
        // 按 0.5px 量化：整数会让低电平的小起伏全压在 2px 地坪上，看着像台阶
        const h = Math.max(2, Math.round(shaped * profile(i, bars.length) * maxH * 2) / 2);
        b.style.height = h + 'px';
        b.style.opacity = v > 0.004 ? (0.35 + Math.min(0.65, v * 3)) : 0.12;
      }
    }

    /* 波形条 = 房间里实际有多少声音（环境声），跟半拍回不回答无关。
       信号源是 `ambientLevels`：**增益之前**的语音带电平。
       以前读的是 `upLevels`，那是过完 AGC、且断线会清零的值 ——
       AGC 能把 -70 dBFS 拉到 -44，房间很吵表上反而正常；
       WS 重连那 0.6 秒里你在说话，波形却全平，看着像麦克风坏了。
       两件事分开：「房间有多吵」看波形，「有没有在传」看 uplink(),
       后者由下面的状态行/光环承担，不占用波形。 */
    let lastT = 0;
    function frame(now) {
      if (!bars.length) build();

      // 帧间隔：包络和光晕都按时间算，所以必须知道真实 dt。
      // 后台标签页回来时 dt 会很大，钳住 —— 否则那一帧会跳变。
      dt = lastT ? Math.min(0.25, (now - lastT) / 1000) : 1 / 60;
      lastT = now;

      const vc = (typeof voice !== 'undefined' && voice) ? voice : null;
      const amb = vc && vc.ambientLevels ? vc.ambientLevels() : null;
      const downs = vc && vc.downLevels ? vc.downLevels() : null;

      // —— 波形条：只读环境声（增益前），短窗 RMS + 包络 ——
      const raw = amb ? windowRms(amb) : 0;
      env = step(env, raw, dt);
      renderLevel(env);

      // —— 下面属于「她」的形象，与波形条无关 ——
      if (mode === 'speak' && downs) {
        updateHalo(levelOf(downs) * 1.05);
        who('ai');
        face && face.setState('speak');
        face && face.setLevel(levelOf(downs));
        return;
      }
      if (mode === 'listen' && amb) {
        // 光晕和「谁在说」也读环境声：ups 过完 AGC 后，安静房间会被抬高，
        // 没人说话光晕也亮 —— 同一个错，只是不那么显眼。
        // 阈值比原来低一点：短窗 RMS 比"1.28 秒取 max"更小更稳，
        // 沿用 0.03 会漏掉轻声（-45 dBFS 时 RMS 约 0.045，max 约 0.045）。
        updateHalo(0.10 + env * 0.45);
        who(hostSpeaking(now, env) ? 'host' : '');
        face && face.setState('listen');
        return;
      }
      if (mode === 'think') {
        const b = 0.5 + 0.5 * Math.sin((now - t0) / 1100);
        updateHalo(0.30 + 0.20 * b);
        who('');
        face && face.setState('think');
        return;
      }
      // idle：光晕只留一点点"还在"
      updateHalo(0.10);
      who('');
      face && face.setState('idle');
    }

    /* 刷新用 rAF，不用 setInterval(33)：
       · 33ms 采样 20ms 的数据源，33/20 不是整数比，每帧拿到的新信息量在
         1 块和 2 块之间交替（实测 21 : 39）→ 条形一顿一顿
       · 120Hz 屏上 30fps 明显发涩；rAF 跟显示器走
       · 后台标签页自动停，不会在看不见的时候还跑
       所有衰减都改成按 dt 算，所以刷新率变了对观感没有影响。 */
    function loop(now) {
      frame(now);
      requestAnimationFrame(loop);
    }
    requestAnimationFrame(loop);
    window.addEventListener('resize', build);
    /* ?debug 时把内部状态挂出去：时间常数这类东西没有真渲染是查不出来的 */
    if (new URLSearchParams(location.search).has('debug')) {
      window.__wave = { env: () => env, rms: () => windowRms(voice ? voice.ambientLevels() : []),
                        halo: () => haloLevel,
                        rmsOf: windowRms, step,               // 纯函数：单测用
                        tau: () => ({ attack: TAU_ATTACK, release: TAU_RELEASE, winMs: WIN_MS }) };
    }
    return { setMode, pulse, resize: build };
  })();

  /* ---------------- 提交 & 同步 ---------------- */
  const CID = Math.random().toString(36).slice(2, 10);
  const serverSync = /^https?:$/.test(location.protocol);
  let rev = 0, sseOK = false;

  /* 她说完一整句，交给服务端一份：导演台「现场」条要看见。
     不逐字推，一句一条，别把通道打满。 */
  function postAiLine(text) {
    if (!serverSync) return;
    const t = String(text || '').replace(/\s+/g, ' ').trim();
    if (!t) return;
    fetch('/__state', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ cid: CID,
        state: { ai: { text: t.slice(-200), status: 'done', since: Date.now() } } })
    }).catch(() => {});
  }

  function postState() {
    if (!serverSync) return;
    fetch('/__state', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      // 只回推页面自己管的东西。scene/phase 由服务端权威，
      // 回推会把刚切好的场景冲掉（切 live 却停在 intro 就是这个）。
      body: JSON.stringify({ cid: CID, state: { camVisible: S.camVisible, aiVisible: S.aiVisible } })
    })
      .then(r => r.json())
      .then(m => { if (m && m.rev > rev) rev = m.rev; })
      .catch(() => {});
  }

  /* 应用一份状态。轮询和 SSE 都走这里，保证只有一套合并规则。 */
  function applyState(m) {
    if (!m) return;
    const body = m.state ? m.state : m;      // 老接口是 {state:...}，SSE 直接给扁平对象
    if (typeof m.rev === 'number') {
      if (m.rev < rev) rev = 0;              // 服务重启过，rev 会倒退
      if (m.rev <= rev) return;
      rev = m.rev;
    }
    Object.assign(S, body);
    render();
  }

  function pollState() {
    if (!serverSync) return;
    fetch('/__state?since=' + rev, { cache: 'no-store' })
      .then(r => (r.status === 200 ? r.json() : null))
      .then((m) => {
        if (!m) return;
        const age = (Date.now() / 1000) - (m.ts || 0);
        if (!m.ts || age > 900) return;
        applyState(m);
      })
      .catch(() => {});
  }

  /* ---------------- 推送 ----------------
     服务端盯文件，变了就推。页面不再轮询三个端点。
     连不上就退回轮询 —— 老浏览器、代理挡了 SSE，都还能用。 */
  let es = null;
  function startEvents() {
    if (!serverSync || !window.EventSource) return false;
    if (new URLSearchParams(location.search).has('nosse')) return false;   // 对比用
    try {
      es = new EventSource('/__events');
    } catch (e) {
      return false;
    }
    es.addEventListener('state', (e) => {
      try { applyState(JSON.parse(e.data)); } catch (err) {}
    });
    es.addEventListener('prep', () => { prepPoll(); });
    es.onopen = () => { sseOK = true; };
    es.onerror = () => {
      // EventSource 自己会重连。真断了（readyState=CLOSED）就退回轮询。
      if (es && es.readyState === 2) {
        sseOK = false;
        setInterval(pollState, 400);
        setInterval(pollWork, 1200);
        setInterval(prepPoll, 1500);
      }
    };
    return true;
  }

  /* 舞台自己切版面时，除了本地渲染，还要落一份到服务端：
     导演台要看得见，刷新/重开页面也要还在这个版面上。 */
  function postStage(patch) {
    if (!serverSync) return;
    fetch('/__stage', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch || {})
    })
      .then(r => r.json())
      .then(m => { if (m && m.rev > rev) rev = m.rev; })
      .catch(() => {});
  }

  function postRundown(patch) {
    if (!serverSync) return;
    fetch('/__rundown', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch || {}),
    })
      .then((r) => r.json())
      .then((d) => {
        if (!d || !d.ok) return;
        if (Array.isArray(d.rundown)) S.rundown = d.rundown;
        if (typeof d.index === 'number') S.rundownIndex = d.index;
        if (d.media) S.media = d.media;
        if (d.scene) S.scene = d.scene;
        render();
      })
      .catch(() => {});
  }

  function rundownJump(action) { postRundown({ action: action }); }

  function setScene(scene) {
    S.scene = scene;
    commit();
    postStage({ scene: scene });
  }

  function commit() {
    render();
    if (BC) BC.postMessage({ type: 'state', state: S });
    postState();
  }

  if (BC) {
    BC.onmessage = (e) => {
      const m = e.data || {};
      if (m.type === 'state') {
        Object.assign(S, m.state);
        render();
      } else if (m.type === 'hello' && !isControl) {
        BC.postMessage({ type: 'state', state: S });
      }
    };
    if (isControl) setTimeout(() => BC.postMessage({ type: 'hello' }), 350);
  }

  /* ---------------- 摄像头 ---------------- */
  let stream = null;

  async function camOn() {
    // 准备阶段不开摄像头：这是唯一的开关，所有调用方都走这里。
    if ((S.phase || 'prep') === 'prep') return;
    if (stream || camDisabled || !navigator.mediaDevices) return;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 1920 }, height: { ideal: 1080 }, facingMode: 'user' },
        audio: false
      });
      cam.srcObject = stream;
      cam.classList.add('ready');
      camPh.hidden = true;
    } catch (err) {
      camPh.hidden = false;
      camPh.querySelector('span').textContent = '摄像头未授权';
      camPh.querySelector('em').textContent = '按 C 重试';
    }
    renderCtl();
  }

  function camOff() {
    if (!stream) return;
    stream.getTracks().forEach(t => t.stop());
    stream = null;
    cam.srcObject = null;
    cam.classList.remove('ready');
    camPh.hidden = false;
    camPh.querySelector('span').textContent = '摄像头已关闭';
    camPh.querySelector('em').textContent = '按 C';
    renderCtl();
  }

  /* ---------------- 快捷键（只在舞台上生效） ---------------- */
  function nextCard(d) {
    if (!CARDS.length) return;
    S.cardIndex = (S.cardIndex + d + CARDS.length) % CARDS.length;
    setScene('card');
  }

  window.addEventListener('keydown', (e) => {
    if (isControl) return;
    const tag = (e.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea') return;
    const k = e.key;

    const scenes = { '2': 'solo', '3': 'dual', '4': 'ai', '5': 'card', '6': 'blank', '7': 'media' };
    if (scenes[k]) {
      if (k === '5' && S.scene === 'card') { nextCard(1); }
      else { setScene(scenes[k]); }
      e.preventDefault(); return;
    }

    // 素材带 / 视频 / 版面：手不离画面
    if (k === ']') { rundownJump('next'); e.preventDefault(); return; }
    if (k === '[') { rundownJump('prev'); e.preventDefault(); return; }
    if (k === '0') { rundownJump('close'); e.preventDefault(); return; }
    if (k === ' ') { toggleMediaPlay(); e.preventDefault(); return; }
    // h / j / k：三个主版面，和老习惯对得上（原来是侧重，现在就是版面）
    if (k === 'h') { setScene('solo'); e.preventDefault(); return; }
    if (k === 'j') { setScene('ai'); e.preventDefault(); return; }
    if (k === 'k') { setScene('dual'); e.preventDefault(); return; }

    // 她那张脸放大缩小
    if (k === '=' || k === '-') {
      faceScale = Math.max(0.7, Math.min(1.3, faceScale + (k === '=' ? 0.06 : -0.06)));
      if (face) face.setScale(faceScale);
      e.preventDefault(); return;
    }

    switch (k) {
      case 'c': case 'C': stream ? camOff() : camOn(); break;
      case 'm': case 'M': S.mirror = !S.mirror; commit(); break;
      case 'a': case 'A': S.aiVisible = !S.aiVisible; commit(); break;
      case 'g': case 'G': S.guides = !S.guides; commit(); break;
      case 'f': case 'F':
        if (document.fullscreenElement) document.exitFullscreen();
        else document.documentElement.requestFullscreen().catch(() => {});
        break;
      case 'x': case 'X': case 'Escape': setScene('blank'); break;
      case 'ArrowRight': nextCard(1); break;
      case 'ArrowLeft': nextCard(-1); break;
    }
  });

  /* ---------------- 控制台交互 ---------------- */
  if (isControl) {
    const ta = $('#ta');

    ctl.querySelectorAll('[data-scene]').forEach(b => {
      b.onclick = () => setScene(b.dataset.scene);
    });

    ctl.querySelectorAll('[data-toggle]').forEach(b => {
      b.onclick = () => {
        const t = b.dataset.toggle;
        if (t === 'cam') { S.camVisible = !S.camVisible; commit(); }
        if (t === 'mirror') { S.mirror = !S.mirror; commit(); }
        if (t === 'guides') { S.guides = !S.guides; commit(); }
      };
    });

    const push = (status) => {
      const t = ta.value.trim();
      if (!t) return;
      S.ai = { text: t, status: status, since: Date.now() };
      ta.value = '';
      commit();
    };

    $('#btnPush').onclick = () => push('typing');
    $('#btnInstant').onclick = () => push('done');
    $('#btnThink').onclick = () => {
      S.ai = { text: '', status: 'thinking', since: Date.now() };
      commit();
    };
    $('#btnClear').onclick = () => {
      S.ai = { text: '', status: 'idle', since: 0 };
      commit();
    };

    ta.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); push('typing'); }
    });

    const list = $('#cardList');
    CARDS.forEach((c, i) => {
      const b = document.createElement('button');
      b.textContent = (i + 1) + '  ' + (c.title || c.kicker || '卡片');
      b.onclick = () => { S.cardIndex = i; setScene('card'); };
      list.appendChild(b);
    });
  }

  /* ---------------- 杂项 ---------------- */
  let idleT;
  window.addEventListener('mousemove', () => {
    document.body.classList.remove('idle');
    clearTimeout(idleT);
    idleT = setTimeout(() => {
      if (!isControl) document.body.classList.add('idle');
    }, 2000);
  });

  window.addEventListener('resize', () => { render(); });

  window.addEventListener('error', () => {
    if (isControl) return;
    camSlot.hidden = true;
    aiPanel.hidden = true;
    mediaMain.hidden = true;
    mediaScene.hidden = true;
    document.body.dataset.scene = 'blank';
  });

  /* ---------------- 启动 ---------------- */
  if (!isControl && P.get('demo') === '1' && SHOW.demo) {
    S.ai = { text: SHOW.demo, status: 'done', since: 0 };
  }
  if (camHold) {
    camPh.querySelector('span').textContent = '你的画面';
    camPh.querySelector('em').hidden = true;
  }
  if (!isControl && P.get('demo') === '3' && SHOW.demo) {
    S.ai = { text: SHOW.demo, status: 'typing', since: 0 };
  }
  if (!isControl && P.get('demo') === '2') {
    S.ai = { text: '', status: 'thinking', since: Date.now() - 4200 };
  }

  if (new URLSearchParams(location.search).has('debug') && voice) {
    window.__voice = voice;
    window.__tr = renderTranscript;      // 验证转录窗用
    window.__sse = () => (es ? es.readyState : -1);   // 0连接中 1已连 2关闭
    window.__muted = mutedNow;
  }

  render();
  if (!isControl && S.camVisible && !camHold) camOn();

  if (voice) setTimeout(() => voice.setMic((S.phase || 'prep') === 'live'), 500);

  /* 浏览器会掐掉没有手势的播放。掐了就要说 —— 否则"没声音"没人知道为什么。 */
  if (voice) {
    setInterval(() => {
      const chip = $('#sysChip');
      if (!chip) return;
      const suspended = voice.state === 'suspended';
      if (suspended) {
        if (!chip.dataset.wake) {
          chip.textContent = '点一下屏幕放声音';
          chip.dataset.state = 'bad';
          chip.hidden = false;
          chip.dataset.wake = '1';
        }
      } else if (chip.dataset.wake) {
        chip.hidden = true;
        delete chip.dataset.wake;
        delete chip.dataset.state;
      }
    }, 1000);
  }

  /* ---------------- 打字代替说话 ----------------
     Enter 发送，↑ 拉回上一句识别结果来改。
     它正在说话时打字，等于文本打断：先让它停。 */
  if (!isControl) {
    const wrap = $('#camInputWrap'), inp = $('#camInput');
    let lastHeard = '';

    wrap.addEventListener('submit', (e) => {
      e.preventDefault();
      const t = inp.value.trim();
      if (!t || !voice) return;
      if (voice.playing) voice.interrupt();      // 正在说 → 先停
      voice.sayText(t);
      const cap = $('#camCaption');
      if (cap) { cap.textContent = t; cap.classList.add('on'); cap.style.opacity = '1'; }
      inp.value = '';
      liveText = '';
    });

    inp.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowUp' && !inp.value && lastHeard) {
        e.preventDefault();
        inp.value = lastHeard;
        inp.setSelectionRange(inp.value.length, inp.value.length);
      }
    });

    // 记下最新一句识别结果，供 ↑ 调出
    const capWatch = new MutationObserver(() => {
      const cap = $('#camCaption');
      if (cap && cap.classList.contains('on') && cap.textContent) lastHeard = cap.textContent;
    });
    setTimeout(() => {
      const cap = $('#camCaption');
      if (cap) capWatch.observe(cap, { childList: true, characterData: true, subtree: true });
    }, 500);
  }

  /* 本地视觉：每 2.5 秒送一帧。画面只到本机，不上网。 */
  function pushFrame() {
    const v = $('#cam');
    if (!voice || !v || !v.videoWidth) return;
    const W = 480, H = Math.round((v.videoHeight / v.videoWidth) * W);
    const c = document.createElement('canvas');
    c.width = W; c.height = H;
    const g = c.getContext('2d');
    g.translate(W, 0); g.scale(-1, 1);        // 镜像：和观众看到的一致
    g.drawImage(v, 0, 0, W, H);
    c.toBlob((b) => { if (b) voice.frame(b); }, 'image/jpeg', 0.7);
  }
  setInterval(pushFrame, 2500);

  /* 本场身份：标题/副标题只从场次来（content.js 已删，不再有写死的文案） */
  fetch('/__prep', { cache: 'no-store' })
    .then((r) => (r.ok ? r.json() : null))
    .then((d) => {
      if (!d) return;
      SHOW.title = d.title || '';
      SHOW.subtitle = d.subtitle || '';
      render();
    })
    .catch(() => {});

  /* 本场卡片：准备阶段编好的那些 */
  if (!isControl) {
    fetch('/__cards', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d && Array.isArray(d.cards) && d.cards.length) { CARDS = d.cards; render(); }
      })
      .catch(() => {});
  }

  /* 跨浏览器 / 跨设备同步：每 400ms 拉一次，同浏览器内由 BroadcastChannel 即时送达 */
  if (serverSync) {
    pollWork();                       // 先拉一次，别等第一次变化
    if (!startEvents()) {             // 有 SSE 就不轮询
      pollState();
      setInterval(pollState, 400);
      setInterval(pollWork, 1200);
      setInterval(prepPoll, 1500);
    }
  }
})();
