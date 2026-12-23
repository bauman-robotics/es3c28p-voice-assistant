const el = id => document.getElementById(id);
let latest = null;
let lastId = 0;
let cfg = null;
let busy = false;
let liveState = {live: false, since: 0, chunks: 0};
// заморозка/приближение графика (как в 04_gui-i2c)
let frozen = false;       // график не следует за новыми кадрами
let frozenData = null;    // снимок графика на момент заморозки
// последняя запись живой сессии (WAV + wave для навигации), показывается после «Стоп»
let sessionView = null;
let zoom = null;          // {i0, i1} — индексы участка в wave
let zoomDrag = null;      // {x0, x1} — выделение мышью (пиксели canvas)
let wavePlot = null;      // геометрия графика для мыши/колеса
// сырые I2S (маркер на WAV-графике, панель вместо спектра)
let rawOn = false;
let rawMarker = null;     // {time, viewKey, meta}
let rawData = null;
let rawPlot = null;
let rawHalfFrames = 4;
let rawSeq = 0;
let rawValuesOn = false;
let rawFmt = 'hex';
let rawValuesUiKey = '';

function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
}
async function j(path, opts) {
  const r = await fetch(path, opts || {cache: 'no-store'});
  return r.json();
}
function fmtNum(v, d) {
  return (v === null || v === undefined || !isFinite(v)) ? '—' : Number(v).toFixed(d);
}
function fmtAmp(v) {
  const a = Math.abs(v);
  return a >= 100 ? v.toFixed(0) : v.toFixed(1);
}
function setSelect(id, val) {
  const s = el(id);
  if (!s) return;
  const sv = String(val);
  if (![...s.options].some(o => o.value === sv)) {
    const o = document.createElement('option');
    o.value = sv; o.textContent = sv;
    s.appendChild(o);
  }
  s.value = sv;
}
function showErr(text) {
  const e = el('err');
  if (!e) return;
  e.style.display = text ? 'block' : 'none';
  e.textContent = text || '';
}
function showWarn(text) {
  const e = el('warn');
  if (!e) return;
  e.style.display = text ? 'block' : 'none';
  e.textContent = text || '';
}
function flashMeta(text) {
  const e = el('capMeta');
  if (!e) return;
  e.textContent = text;
  clearTimeout(flashMeta.t);
  flashMeta.t = setTimeout(() => { if (e.textContent === text) e.textContent = ''; }, 2500);
}

/* всплывающие подсказки (как в 04_gui-i2c) */
function initTips() {
  const tip = el('tip');
  if (!tip) return;
  let current = null;
  const place = (target) => {
    const r = target.getBoundingClientRect();
    const tw = tip.offsetWidth, th = tip.offsetHeight;
    let left = r.left;
    let top = r.bottom + 6;
    if (left + tw > window.innerWidth - 8) left = Math.max(8, window.innerWidth - tw - 8);
    if (top + th > window.innerHeight - 8) top = Math.max(8, r.top - th - 6);
    tip.style.left = left + 'px';
    tip.style.top = top + 'px';
  };
  const show = (target) => {
    // title тоже понимаем и убираем, чтобы не всплывало системное
    const native = target.getAttribute('title');
    let text = target.getAttribute('data-tip');
    if (!text && native) {
      text = native;
      target.setAttribute('data-tip', native);
    }
    if (native) target.removeAttribute('title');
    if (!text) return;
    current = target;
    tip.textContent = text;
    tip.hidden = false;
    requestAnimationFrame(() => { place(target); tip.classList.add('show'); });
  };
  const hide = () => {
    current = null;
    tip.classList.remove('show');
    tip.hidden = true;
  };
  document.addEventListener('mouseover', (e) => {
    const target = e.target.closest('[data-tip],[title]');
    if (target && target !== current) show(target);
  });
  document.addEventListener('mouseout', (e) => {
    const target = e.target.closest('[data-tip],[title]');
    if (target && !target.contains(e.relatedTarget)) hide();
  });
  document.addEventListener('scroll', () => { if (current) place(current); }, true);
  document.addEventListener('mousedown', hide);
}

/* ------------------------------------------------------------------ */
/* заморозка графика и приближение участка                             */
/* ------------------------------------------------------------------ */
function graphData() {
  if (frozen && frozenData) return frozenData;
  if (sessionView) return sessionView;
  return latest;
}
function fullWave() {
  const d = graphData();
  return d && d.wave ? d.wave : [];
}
function sessionGaps() {
  if (!sessionView || !Array.isArray(sessionView.gaps)) return [];
  return sessionView.gaps.filter(g => g && isFinite(Number(g.at_s)) &&
                                      isFinite(Number(g.gap_s)));
}
function updateFreezeUi() {
  const b = el('btnFreeze');
  if (b) {
    b.textContent = frozen ? '▶ продолжить' : '❄ пауза';
    b.classList.toggle('active', frozen);
  }
  const badge = el('freezeBadge');
  if (badge) badge.hidden = !frozen;
}
function toggleFreeze() {
  if (!frozen) {
    const cur = graphData();
    if (!cur) { flashMeta('данных для заморозки нет'); return; }
    frozen = true;
    frozenData = cur;
  } else {
    frozen = false;
    frozenData = null;
    clearRawMarker();
  }
  zoom = null;
  zoomDrag = null;
  updateFreezeUi();
  drawWave();
  drawSpec();
  flashMeta(frozen ? 'график заморожен' : 'график продолжает обновляться');
}
function ensureFrozenForZoom() {
  if (!frozen) {
    const cur = graphData();
    if (!cur) return;
    frozen = true;
    frozenData = cur;
    zoom = null;
    // zoomDrag не трогаем: выделение мышью может быть в процессе
    updateFreezeUi();
    flashMeta('график заморожен для выбора участка');
  }
}
function zoomReset() {
  zoom = null;
  zoomDrag = null;
  drawWave();
}

function setSessionMetrics(d) {
  el('mSource').textContent = 'запись · ' + fmtNum(d.duration_s, 1) + ' с';
  el('mRate').textContent = fmtNum(d.rate_hz, 1) + ' Гц';
  el('mCap').textContent = d.capture_rate_hz ? fmtNum(d.capture_rate_hz, 1) + ' Гц' : '—';
  el('mBits').textContent = d.bits_per_frame || '—';
  el('mSlot').textContent = d.slot_bits ? d.slot_bits + ' бит' : '—';
  el('mOffset').textContent = (d.offset === null || d.offset === undefined) ? '—' : d.offset;
  el('mChannel').textContent = (d.channel_used || '—') +
    (d.channel ? ' (' + d.channel + ')' : '');
  el('mFrames').textContent = d.frames;
  el('mDur').textContent = fmtNum(d.duration_s * 1000, 1) + ' мс';
  el('mRms').textContent = fmtNum(d.rms, 1);
  el('mPeak').textContent = d.peak;
  el('mDc').textContent = fmtNum(d.dc, 1);
  el('mClip').textContent = fmtNum(d.clipping_pct, 2) + ' %';
  el('mPeakHz').textContent = fmtNum(d.peak_hz, 1) + ' Гц';
  el('mAc').textContent = '—';
  el('ratePill').textContent = fmtNum(d.rate_hz, 1) + ' Гц';
  el('slotPill').textContent = d.slot_bits ? d.slot_bits + ' бит' : '—';
  if (d.input) el('srcPill').textContent = d.input + ' (D' + (d.data_line ?? '?') + ')';
}

function showLiveView() {
  sessionView = null;
  frozen = false;
  frozenData = null;
  zoom = null;
  zoomDrag = null;
  clearRawMarker();
  updateFreezeUi();
  const pill = el('recPill');
  if (pill) pill.style.display = 'none';
  if (latest) applyLatest(latest);
  else { drawWave(); drawSpec(); }
}

async function loadSession(quiet) {
  if (liveState.live) return false;   // во время живой записи запись ещё пишется
  try {
    const r = await j('/api/session/latest');
    if (!r.ok || !r.session) {
      if (!quiet) showErr('запись: ' + (r.detail || 'нет записи'));
      return false;
    }
    const d = r.session;
    sessionView = d;
    frozen = false;
    frozenData = null;
    zoom = null;
    zoomDrag = null;
    clearRawMarker();
    updateFreezeUi();
    const player = el('player');
    if (d.wav && d.wav_url) {
      if (player.dataset.wav !== d.wav) {
        player.dataset.wav = d.wav;
        player.src = d.wav_url;
        player.load();
      }
      el('wavLink').innerHTML = wavLinkHtml(d);
    }
    const pill = el('recPill');
    if (pill) pill.style.display = '';
    const info = el('recInfo');
    if (info) {
      info.textContent = fmtNum(d.duration_s, 1) + ' с · ' + d.chunks +
        ' кадров' + (d.downsampled ? ' · обзор' : '');
    }
    setSessionMetrics(d);
    drawWave();
    drawSpec();
    showErr('');
    return true;
  } catch (e) {
    if (!quiet) showErr('запись: нет связи с сервисом');
    return false;
  }
}

function wavLinkHtml(d) {
  const ll = d.lossless_wav_url;
  const url = ll || d.wav_url;
  const name = ll ? d.lossless_wav : d.wav;
  const label = ll ? 'скачать WAV (без обработки)' : 'скачать WAV (обработанный)';
  return '<a href="' + esc(url) + '" download="' + esc(name) + '">' + label + '</a>' +
    ' · ' + esc(d.wav || '') + ' · ' + (d.wav_bytes || 0) + ' байт' +
    (ll && d.lossless_wav_bytes ? ' · lossless ' + d.lossless_wav_bytes + ' байт' : '');
}
function currentSelection() {
  const d = graphData();
  if (!d || !d.wave || d.wave.length < 2) return null;
  const isSession = !!(sessionView && (d === sessionView ||
    (frozen && frozenData === sessionView)));
  const n = d.wave.length;
  let i0 = 0, i1 = n - 1;
  if (zoom) {
    i0 = Math.max(0, Math.min(n - 1, zoom.i0));
    i1 = Math.max(0, Math.min(n - 1, zoom.i1));
  }
  if (i1 < i0) { i0 = 0; i1 = n - 1; }
  const dur = Number(d.duration_s) || 0;
  return {
    source: isSession ? 'session' : 'latest',
    start_s: dur * i0 / (n - 1),
    end_s: dur * i1 / (n - 1)
  };
}
function showSavedInfo(prefix, files) {
  const box = el('savedInfo');
  if (!box) return;
  const list = files || [];
  const links = list.map(f =>
    '<a href="' + esc(f.url) + '" download="' + esc(f.file || '') + '">' +
    esc(f.file || 'файл') + '</a>').join(' · ');
  box.innerHTML = esc(prefix) + ': ' + links;
}
async function saveWav() {
  const sel = currentSelection();
  if (!sel) { showErr('нечего сохранять'); return; }
  try {
    const r = await j('/api/save/wav', {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify(sel)});
    if (r.ok) {
      showSavedInfo((r.lossless ? 'WAV без обработки сохранён' : 'WAV обработанный сохранён') +
                    ' в data/saved', [r]);
      flashMeta('WAV: ' + r.file);
    } else {
      showErr('сохранить WAV: ' + (r.detail || 'ошибка'));
    }
  } catch (e) { showErr('сохранить WAV: нет связи с сервисом'); }
}
async function saveRaw() {
  const sel = currentSelection();
  if (!sel) { showErr('нечего сохранять'); return; }
  try {
    const r = await j('/api/save/raw', {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify(sel)});
    if (r.ok) {
      const trimmed = (r.files || []).filter(f => f.trimmed).length;
      showSavedInfo('raw сохранены в data/saved (' + r.files.length +
                    (trimmed ? ', обрезано: ' + trimmed : '') + ')', r.files);
      flashMeta('raw: файлов ' + r.files.length + (trimmed ? ', обрезано ' + trimmed : ''));
    } else {
      showErr('сохранить raw: ' + (r.detail || 'ошибка'));
    }
  } catch (e) { showErr('сохранить raw: нет связи с сервисом'); }
}
async function copySavedPath() {
  try {
    const r = await j('/api/saved/info');
    if (!r.ok || !r.path) {
      showErr('путь к data/saved: ' + (r.detail || 'недоступен'));
      return;
    }
    let copied = false;
    if (navigator.clipboard && window.isSecureContext) {
      try { await navigator.clipboard.writeText(r.path); copied = true; } catch (e) {}
    }
    if (!copied) {
      const ta = document.createElement('textarea');
      ta.value = r.path;
      ta.style.position = 'fixed';
      ta.style.left = '-9999px';
      document.body.appendChild(ta);
      ta.select();
      try { copied = document.execCommand('copy'); } catch (e) {}
      ta.remove();
    }
    if (copied) {
      const info = el('copyInfo');
      if (info) info.textContent = 'папка сохранения: ' + r.path;
      flashMeta('путь скопирован');
    } else {
      showErr('не удалось скопировать путь: ' + r.path);
    }
  } catch (e) { showErr('не удалось получить путь к data/saved'); }
}

/* выбор ширины окна просмотра (мс) и горизонтальная прокрутка окна */
function setWindowWidth(val) {
  if (val === 'custom') return;   // текущее выделение мышью — не трогаем
  if (val === 'full') {
    zoom = null;
    zoomDrag = null;
    drawWave();
    return;
  }
  const data = graphData();
  const durMs = data && data.duration_s ? data.duration_s * 1000 : 0;
  const widthMs = parseFloat(val);
  if (!(durMs > 0) || !(widthMs > 0) || fullWave().length < 2) {
    drawWave();
    return;
  }
  ensureFrozenForZoom();
  if (!frozen) { drawWave(); return; }
  const n = fullWave().length;
  if (widthMs >= durMs * 0.999) {
    zoom = null;
    drawWave();
    return;
  }
  const span = Math.max(2, Math.round((n - 1) * widthMs / durMs));
  if (span >= n - 1) {
    zoom = null;
    drawWave();
    return;
  }
  const curCenter = zoom ? (zoom.i0 + zoom.i1) / 2 : (n - 1) / 2;
  let i0 = Math.round(curCenter - span / 2);
  let i1 = i0 + span;
  if (i0 < 0) { i0 = 0; i1 = span; }
  if (i1 > n - 1) { i1 = n - 1; i0 = i1 - span; }
  zoom = {i0, i1};
  drawWave();
}

function setWindowScroll(v) {
  const full = fullWave();
  if (!zoom || full.length < 2) return;
  const n = full.length;
  const span = zoom.i1 - zoom.i0;
  const maxStart = Math.max(0, n - 1 - span);
  const frac = Math.max(0, Math.min(1000, Number(v) || 0)) / 1000;
  const start = Math.round(frac * maxStart);
  zoom = {i0: start, i1: start + span};
  drawWave();
}

function updateWindowUi() {
  const sel = el('selWinWidth');
  const sl = el('winScroll');
  const rng = el('winRange');
  if (!sel || !sl) return;
  const data = graphData();
  const full = fullWave();
  const n = full.length;
  const durMs = data && data.duration_s ? data.duration_s * 1000 : 0;
  if (!zoom || n < 2) {
    sel.value = 'full';
    sl.disabled = true;
    sl.value = 0;
    if (rng) rng.textContent = durMs ? 'весь кадр ' + fmtNum(durMs, 1) + ' мс' : '—';
    return;
  }
  const span = zoom.i1 - zoom.i0;
  const maxStart = Math.max(0, n - 1 - span);
  sl.disabled = maxStart <= 0;
  sl.value = maxStart > 0 ? Math.round(zoom.i0 / maxStart * 1000) : 0;
  const winMs = durMs > 0 ? durMs * span / (n - 1) : 0;
  const t0 = durMs > 0 ? durMs * zoom.i0 / (n - 1) : 0;
  const t1 = durMs > 0 ? durMs * zoom.i1 / (n - 1) : 0;
  if (rng) {
    rng.textContent = fmtNum(t0, 1) + '–' + fmtNum(t1, 1) + ' мс · окно ' +
      fmtNum(winMs, 1) + ' мс';
  }
  let matched = false;
  for (const o of sel.options) {
    if (o.value === 'full' || o.value === 'custom') continue;
    const v = parseFloat(o.value);
    if (Math.abs(v - winMs) <= Math.max(0.5, winMs * 0.05)) {
      sel.value = o.value;
      matched = true;
      break;
    }
  }
  if (!matched) {
    if (![...sel.options].some(o => o.value === 'custom')) {
      const o = document.createElement('option');
      o.value = 'custom';
      o.textContent = 'выделение';
      sel.appendChild(o);
    }
    sel.value = 'custom';
  }
}

/* ------------------------------------------------------------------ */
/* статус и настройки                                                  */
/* ------------------------------------------------------------------ */
function hms(sec) {
  sec = Math.max(0, Math.floor(sec));
  const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
  return String(h).padStart(2, '0') + ':' + String(m).padStart(2, '0') +
         ':' + String(s).padStart(2, '0');
}
function tickLive() {
  if (!liveState.live) return;
  el('liveUp').textContent = hms(Date.now() / 1000 - (liveState.since || Date.now() / 1000));
  el('liveN').textContent = liveState.chunks;
}
function updateLiveUi(r) {
  const live = !!(r && (r.live !== undefined ? r.live : r.auto));
  liveState.live = live;
  liveState.since = (r && r.live_since) || 0;
  liveState.chunks = (r && r.live_chunks) || 0;
  const pill = el('livePill');
  if (pill) pill.style.display = live ? '' : 'none';
  if (el('btnLive')) el('btnLive').disabled = live;
  if (el('btnLiveStop')) el('btnLiveStop').disabled = !live;
  if (el('btnCapture')) el('btnCapture').disabled = live || busy;
  if (el('btnSession')) el('btnSession').disabled = live;
  tickLive();
}

async function loadStatus() {
  try {
    const st = await j('/api/status');
    cfg = st.config || null;
    syncRawFeature();
    el('pillState').innerHTML = st.last_error
      ? '<span class="bad">ошибка</span>'
      : '<span class="ok">● работает</span>';
    const sup = st.supervisor || {};
    el('anaState').innerHTML = sup.present
      ? '<span class="ok">найден</span>'
      : '<span class="bad">' + (sup.ok === false ? 'нет связи' : 'не найден') + '</span>';
    updateLiveUi(st);
    syncControls();
  } catch (e) {
    el('pillState').innerHTML = '<span class="bad">нет связи</span>';
  }
}

function syncControls() {
  if (!cfg) return;
  const a = cfg.analyzer || {};
  const sig = a.signals || {};
  setSelect('selInput', a.input || 'sd');
  setSelect('selChannel', a.channel || 'auto');
  setSelect('selOffset', a.offset === undefined ? 'auto' : a.offset);
  setSelect('selRate', a.samplerate || 8000000);
  setSelect('selDur', a.duration_s || 0.1);
  if (document.activeElement !== el('inGain')) {
    el('inGain').value = (cfg.audio && cfg.audio.gain) || 1;
  }
  const lineIds = ['lineBclk', 'lineWs', 'lineSd', 'lineSdTx'];
  if (!lineIds.includes(document.activeElement.id)) {
    el('lineBclk').value = sig.bclk === null || sig.bclk === undefined ? '' : sig.bclk;
    el('lineWs').value = sig.ws === null || sig.ws === undefined ? '' : sig.ws;
    el('lineSd').value = sig.sd === null || sig.sd === undefined ? '' : sig.sd;
    el('lineSdTx').value = sig.sd_tx === null || sig.sd_tx === undefined ? '' : sig.sd_tx;
  }
  const input = a.input || 'sd';
  const line = sig[input];
  el('srcPill').textContent = input + ' (D' + (line === null || line === undefined ? '?' : line) + ')';
  el('linesInfo').textContent =
    'BCLK D' + (sig.bclk ?? '—') + ' · WS D' + (sig.ws ?? '—') +
    ' · SD D' + (sig.sd ?? '—') +
    ' · ADC ' + (sig.es8311_adc === null || sig.es8311_adc === undefined ? '—' : 'D' + sig.es8311_adc) +
    ' · TX ' + (sig.sd_tx === null || sig.sd_tx === undefined ? '—' : 'D' + sig.sd_tx);
}

async function applyCfg(patch) {
  try {
    const r = await j('/api/config', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(patch)
    });
    if (r.ok) {
      cfg = r.config;
      syncControls();
      flashMeta('сохранено в config.yaml');
    } else {
      showErr('конфиг: ' + (r.detail || 'ошибка'));
    }
  } catch (e) {
    showErr('конфиг: нет связи с сервисом');
  }
}

async function applyLines() {
  const num = id => {
    const v = el(id).value.trim();
    return v === '' ? null : parseInt(v, 10);
  };
  const bclk = num('lineBclk'), ws = num('lineWs'), sd = num('lineSd');
  if (!Number.isFinite(bclk) || !Number.isFinite(ws) || !Number.isFinite(sd)) {
    showErr('линии анализатора: заполните BCLK, WS и SD');
    return;
  }
  await applyCfg({signals: {bclk, ws, sd, sd_tx: num('lineSdTx')}});
}

async function reloadCfg() {
  try {
    const r = await j('/api/config/reload', {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: '{}'});
    if (r.ok) { cfg = r.config; syncControls(); flashMeta('config.yaml перечитан'); }
    else showErr('конфиг: ' + (r.detail || 'ошибка'));
  } catch (e) { showErr('конфиг: нет связи с сервисом'); }
}

async function liveStart() {
  showErr('');
  try {
    const r = await j('/api/live/start', {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: '{}'});
    if (r.ok) {
      showLiveView();
      updateLiveUi(r);
      flashMeta('живой захват идёт');
    } else {
      showErr('живой захват: ' + (r.detail || 'ошибка'));
    }
  } catch (e) { showErr('живой захват: нет связи с сервисом'); }
}
async function liveStop() {
  try {
    const r = await j('/api/live/stop', {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: '{}'});
    if (r.ok) {
      updateLiveUi(r);
      const loaded = await loadSession(true);
      flashMeta(loaded ? 'живой захват остановлен — открыта запись'
                       : 'живой захват остановлен (запись пуста)');
    } else {
      showErr('живой захват: ' + (r.detail || 'ошибка'));
    }
  } catch (e) { showErr('живой захват: нет связи с сервисом'); }
}

/* ------------------------------------------------------------------ */
/* захват                                                              */
/* ------------------------------------------------------------------ */
async function capture() {
  if (busy || liveState.live) return;
  if (sessionView) showLiveView();
  busy = true;
  el('btnCapture').disabled = true;
  el('btnCapture').textContent = 'Снимаю…';
  showErr('');
  try {
    const r = await j('/api/capture', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({})
    });
    if (r.ok && r.latest) {
      clearRawMarker();
      applyLatest(r.latest);
      flashMeta('снято');
    } else {
      showErr((r.detail || 'ошибка захвата') + (r.hint ? ' — ' + r.hint : ''));
    }
  } catch (e) {
    showErr('захват: нет связи с сервисом');
  } finally {
    busy = false;
    el('btnCapture').disabled = liveState.live;
    el('btnCapture').textContent = '▶ Снять (1 кадр)';
  }
}

async function pollLatest() {
  try {
    const r = await j('/api/latest');
    if (r.last_error) showErr(r.last_error);
    else if (!r.busy) showErr('');
    if (r.latest && r.latest.id !== lastId) applyLatest(r.latest);
    updateLiveUi(r);
    el('capMeta').title = r.busy ? 'идёт захват' : '';
  } catch (e) {}
}

function applyLatest(d) {
  latest = d;
  lastId = d.id;
  el('ratePill').textContent = fmtNum(d.rate_hz, 1) + ' Гц';
  el('slotPill').textContent = d.slot_bits + ' бит';
  el('srcPill').textContent = d.input + ' (D' + d.data_line + ')';
  el('mSource').textContent = d.source + ' · ' + (d.ts || '').slice(11);
  el('mRate').textContent = fmtNum(d.rate_hz, 1) + ' Гц';
  el('mCap').textContent = fmtNum(d.capture_rate_hz, 1) + ' Гц';
  el('mBits').textContent = d.bits_per_frame;
  el('mSlot').textContent = d.slot_bits + ' бит';
  el('mOffset').textContent = d.offset;
  el('mChannel').textContent = d.channel_used + ' (' + d.channel + ')';
  el('mFrames').textContent = d.frames;
  el('mDur').textContent = fmtNum(d.duration_s * 1000, 1) + ' мс';
  el('mRms').textContent = fmtNum(d.rms, 1);
  el('mPeak').textContent = d.peak;
  el('mDc').textContent = fmtNum(d.dc, 1);
  el('mClip').textContent = fmtNum(d.clipping_pct, 2) + ' %';
  el('mPeakHz').textContent = fmtNum(d.peak_hz, 1) + ' Гц';
  el('mAc').textContent = fmtNum(d.ac, 3);

  if (!sessionView) {
    const player = el('player');
    if (player.dataset.wav !== d.wav) {
      player.dataset.wav = d.wav;
      player.src = d.wav_url;
      player.load();
    }
    el('wavLink').innerHTML = wavLinkHtml(d);
  }

  const warns = [];
  if (d.clipping_pct > 1) warns.push('клиппинг ' + fmtNum(d.clipping_pct, 2) + ' %');
  if (d.clipping_after_gain_pct > 1)
    warns.push('клиппинг после усиления ' + fmtNum(d.clipping_after_gain_pct, 2) + ' %');
  if (d.rms < 0.5) warns.push('сигнал почти нулевой (RMS ' + fmtNum(d.rms, 2) + ')');
  if (Math.abs(d.dc) > 1000) warns.push('большой DC ' + fmtNum(d.dc, 0) + ' (убран из WAV)');
  showWarn(warns.join(' · '));

  // заморозка/просмотр записи: новые кадры не должны перетирать картинку
  if (!frozen && !sessionView) {
    drawWave();
    drawSpec();
  }
}

/* ------------------------------------------------------------------ */
/* графики (стиль 03_gui-log_analyzer: тёмный фон, зелёная линия,      */
/* градиент под кривой, аккуратная сетка и приглушённые подписи)       */
/* ------------------------------------------------------------------ */
function canvasSetup(c, fallbackH) {
  const dpr = window.devicePixelRatio || 1;
  const w = c.clientWidth || 600;
  const h = c.clientHeight || fallbackH || 200;
  if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
    c.width = Math.round(w * dpr);
    c.height = Math.round(h * dpr);
  }
  const g = c.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  return {g, w, h};
}

function reducePoints(pts, maxPoints) {
  // для длинной записи рисуем не все точки: берём пик в каждой группе,
  // при приближении массив короткий и рисуется полностью
  if (pts.length <= maxPoints) return pts;
  const stride = Math.ceil(pts.length / maxPoints);
  const out = [];
  for (let i = 0; i < pts.length; i += stride) {
    let best = pts[i], bestAbs = Math.abs(best);
    const end = Math.min(pts.length, i + stride);
    for (let j = i + 1; j < end; j++) {
      const a = Math.abs(pts[j]);
      if (a > bestAbs) { best = pts[j]; bestAbs = a; }
    }
    out.push(best);
  }
  return out;
}

function drawWave() {
  const {g, w, h} = canvasSetup(el('wave'), 220);
  const pad = {l: 44, r: 12, t: 18, b: 28};
  const W = w - pad.l - pad.r, H = h - pad.t - pad.b;
  const data = graphData();
  const full = data && data.wave ? data.wave : [];
  if (full.length < 2) {
    wavePlot = null;
    el('waveMeta').textContent = 'данных пока нет';
    updateWindowUi();
    drawGapbar();
    g.fillStyle = '#8b949e';
    g.font = '13px sans-serif';
    g.fillText('данных пока нет', pad.l + 8, pad.t + 24);
    return;
  }
  // выбранный участок приближения (индексы в wave)
  let i0 = 0, i1 = full.length - 1;
  if (zoom && zoom.i1 > zoom.i0 && zoom.i1 < full.length) {
    i0 = Math.max(0, zoom.i0);
    i1 = Math.min(full.length - 1, zoom.i1);
  } else if (zoom) {
    zoom = null;
  }
  const pts = full.slice(i0, i1 + 1);
  if (pts.length < 2) {
    wavePlot = null;
    el('waveMeta').textContent = 'данных пока нет';
    updateWindowUi();
    drawGapbar();
    g.fillStyle = '#8b949e';
    g.font = '13px sans-serif';
    g.fillText('данных пока нет', pad.l + 8, pad.t + 24);
    return;
  }
  let mx = 0;
  for (let i = 0; i < pts.length; i++) mx = Math.max(mx, Math.abs(pts[i]));
  if (mx < 1) mx = 1;
  const lim = mx * 1.12;
  const drawPts = reducePoints(pts, Math.max(400, Math.floor(W * 2)));

  const nFull = full.length;
  const durMs = (data.duration_s ? data.duration_s : 0) * 1000;
  const frac0 = nFull > 1 ? i0 / (nFull - 1) : 0;
  const frac1 = nFull > 1 ? i1 / (nFull - 1) : 1;
  const t0 = durMs * frac0, t1 = durMs * frac1;
  const tSpan = Math.max(0, t1 - t0);
  const n = drawPts.length;

  // сетка Y
  g.strokeStyle = '#232a33';
  g.lineWidth = 1;
  g.fillStyle = '#8b949e';
  g.font = '11px ui-monospace, monospace';
  for (let i = 0; i <= 4; i++) {
    const y = pad.t + H * i / 4;
    g.beginPath(); g.moveTo(pad.l, y); g.lineTo(pad.l + W, y); g.stroke();
    const val = lim - (2 * lim) * i / 4;
    const lbl = fmtAmp(val);
    g.fillText(lbl, pad.l - g.measureText(lbl).width - 6, y + 4);
  }
  // ось X (время выбранного участка)
  for (let i = 0; i <= 4; i++) {
    const xp = pad.l + W * i / 4;
    g.strokeStyle = '#232a33';
    g.beginPath(); g.moveTo(xp, pad.t); g.lineTo(xp, pad.t + H); g.stroke();
    const lbl = (t0 + tSpan * i / 4).toFixed(1) + ' мс';
    g.fillStyle = '#8b949e';
    g.font = '10px ui-monospace, monospace';
    const tw = g.measureText(lbl).width;
    g.fillText(lbl, Math.min(Math.max(xp - tw / 2, pad.l), pad.l + W - tw), pad.t + H + 14);
  }
  // нулевая линия
  g.strokeStyle = '#30363d';
  g.beginPath(); g.moveTo(pad.l, pad.t + H / 2); g.lineTo(pad.l + W, pad.t + H / 2); g.stroke();

  const gaps = sessionGaps();
  const gapTotal = gaps.reduce((a, g) => a + Math.max(0, Number(g.gap_s) || 0), 0);
  wavePlot = {l: pad.l, t: pad.t, w: W, h: H, nFull: nFull, nView: n};
  el('waveMeta').textContent =
    (sessionView ? 'запись · ' : '') +
    data.frames + ' отсчётов · ' + fmtNum(data.duration_s * 1000, 1) + ' мс · ' +
    fmtNum(data.rate_hz, 1) + ' Гц' +
    (zoom ? ' · участок ' + t0.toFixed(1) + '–' + t1.toFixed(1) + ' мс' : '') +
    (gaps.length ? ' · разрывов: ' + gaps.length + ' (' + fmtNum(gapTotal, 1) + ' с)' : '') +
    (data.downsampled ? ' · обзор (прорежено)' : '') +
    (frozen ? ' · ❄' : '');
  updateWindowUi();
    drawGapbar();

  const x = i => pad.l + (n === 1 ? 0 : W * i / (n - 1));
  const y = v => pad.t + H * (lim - v) / (2 * lim);

  const grad = g.createLinearGradient(0, pad.t, 0, pad.t + H);
  grad.addColorStop(0, 'rgba(63,185,80,.30)');
  grad.addColorStop(1, 'rgba(63,185,80,0)');
  g.beginPath();
  g.moveTo(x(0), y(drawPts[0]));
  for (let i = 1; i < n; i++) g.lineTo(x(i), y(drawPts[i]));
  g.lineTo(x(n - 1), pad.t + H);
  g.lineTo(x(0), pad.t + H);
  g.closePath();
  g.fillStyle = grad;
  g.fill();

  g.beginPath();
  g.moveTo(x(0), y(drawPts[0]));
  for (let i = 1; i < n; i++) g.lineTo(x(i), y(drawPts[i]));
  g.strokeStyle = '#3fb950';
  g.lineWidth = n > 2500 ? 1 : 1.5;
  g.stroke();

  // реальные разрывы между чанками записи (пунктир + подпись для небольшого числа)
  for (const gp of gaps) {
    const atMs = Math.max(0, Number(gp.at_s) || 0) * 1000;
    if (atMs < t0 - 0.001 || atMs > t1 + 0.001) continue;
    const xp = pad.l + W * (atMs - t0) / (tSpan || 1);
    g.save();
    g.strokeStyle = '#8b949e';
    g.globalAlpha = 0.85;
    g.lineWidth = 1;
    g.setLineDash([3, 3]);
    g.beginPath(); g.moveTo(xp, pad.t); g.lineTo(xp, pad.t + H); g.stroke();
    g.restore();
    if (gaps.length <= 12) {
      g.fillStyle = '#8b949e';
      g.font = '10px ui-monospace, monospace';
      const txt = 'разрыв ' + fmtNum(Number(gp.gap_s) || 0, 2) + ' с';
      const tw = g.measureText(txt).width;
      g.fillText(txt, Math.min(xp + 3, pad.l + W - tw), pad.t + 10);
    }
  }

  // маркер сырого I2S (если включён режим и маркер относится к этому кадру/записи)
  if (rawOn && rawMarker && rawMarker.viewKey === viewKeyOf(data)) {
    const tm = rawMarker.time * 1000;
    if (tm >= t0 - 0.0001 && tm <= t1 + 0.0001) {
      const xp = pad.l + W * (tm - t0) / (tSpan || 1);
      g.save();
      g.strokeStyle = '#f0883e';
      g.lineWidth = 1.5;
      g.setLineDash([4, 3]);
      g.beginPath(); g.moveTo(xp, pad.t); g.lineTo(xp, pad.t + H); g.stroke();
      g.restore();
      g.fillStyle = '#f0883e';
      g.font = '10px ui-monospace, monospace';
      g.fillText('raw', Math.min(xp + 3, pad.l + W - 28), pad.t + 10);
    }
  }

  // последняя точка
  const lx = x(n - 1), ly = y(drawPts[n - 1]);
  g.beginPath(); g.arc(lx, ly, 3.5, 0, Math.PI * 2);
  g.fillStyle = '#3fb950'; g.fill();
  g.strokeStyle = '#0e1116'; g.lineWidth = 2; g.stroke();

  // выделение мышью (до отпускания)
  if (zoomDrag) {
    const xa = Math.max(pad.l, Math.min(pad.l + W, Math.min(zoomDrag.x0, zoomDrag.x1)));
    const xb = Math.max(pad.l, Math.min(pad.l + W, Math.max(zoomDrag.x0, zoomDrag.x1)));
    if (xb > xa) {
      g.fillStyle = 'rgba(63,185,80,.16)';
      g.fillRect(xa, pad.t, xb - xa, H);
      g.strokeStyle = '#3fb950';
      g.lineWidth = 1;
      g.strokeRect(xa, pad.t, xb - xa, H);
    }
  }
}

function drawSpec() {
  const {g, w, h} = canvasSetup(el('spec'), 160);
  const pad = {l: 44, r: 12, t: 14, b: 26};
  const W = w - pad.l - pad.r, H = h - pad.t - pad.b;
  const data = graphData();
  const sp = data && data.spectrum ? data.spectrum : null;
  const freqs = sp && sp.freq ? sp.freq : [];
  const db = sp && sp.db ? sp.db : [];
  if (db.length < 2) {
    el('specMeta').textContent = 'нет данных';
    g.fillStyle = '#8b949e';
    g.font = '13px sans-serif';
    g.fillText('данных пока нет', pad.l + 8, pad.t + 24);
    return;
  }
  const maxf = sp.max_hz || freqs[freqs.length - 1] || 1;
  el('specMeta').textContent =
    (sessionView ? 'запись · ' : '') +
    'пик ' + fmtNum(sp.peak_hz, 1) + ' Гц · до ' +
    fmtNum(sp.max_hz / 1000, 1) + ' кГц' + (frozen ? ' · ❄' : '');

  g.strokeStyle = '#232a33';
  g.lineWidth = 1;
  g.fillStyle = '#8b949e';
  g.font = '11px ui-monospace, monospace';
  for (let i = 0; i <= 3; i++) {
    const y = pad.t + H * i / 3;
    g.beginPath(); g.moveTo(pad.l, y); g.lineTo(pad.l + W, y); g.stroke();
    const lbl = (i === 0 ? '0' : '-' + (i * 30)) + ' дБ';
    g.fillText(lbl, pad.l - g.measureText(lbl).width - 6, y + 4);
  }
  for (let i = 0; i <= 4; i++) {
    const xp = pad.l + W * i / 4;
    g.strokeStyle = '#232a33';
    g.beginPath(); g.moveTo(xp, pad.t); g.lineTo(xp, pad.t + H); g.stroke();
    const fv = maxf * i / 4;
    const lbl = maxf >= 2000 ? (fv / 1000).toFixed(1) + ' кГц'
                             : fv.toFixed(0) + ' Гц';
    const tw = g.measureText(lbl).width;
    g.fillStyle = '#8b949e';
    g.font = '10px ui-monospace, monospace';
    g.fillText(lbl, Math.min(Math.max(xp - tw / 2, pad.l), pad.l + W - tw), pad.t + H + 14);
  }
  g.strokeStyle = '#30363d';
  g.beginPath(); g.moveTo(pad.l, pad.t + H); g.lineTo(pad.l + W, pad.t + H); g.stroke();

  const n = db.length;
  const x = i => pad.l + W * (freqs[i] || 0) / maxf;
  const y = v => pad.t + H * Math.min(1, Math.max(0, (0 - v) / 90));

  const grad = g.createLinearGradient(0, pad.t, 0, pad.t + H);
  grad.addColorStop(0, 'rgba(63,185,80,.35)');
  grad.addColorStop(1, 'rgba(63,185,80,0)');
  g.beginPath();
  g.moveTo(x(0), y(db[0]));
  for (let i = 1; i < n; i++) g.lineTo(x(i), y(db[i]));
  g.lineTo(x(n - 1), pad.t + H);
  g.lineTo(x(0), pad.t + H);
  g.closePath();
  g.fillStyle = grad;
  g.fill();

  g.beginPath();
  g.moveTo(x(0), y(db[0]));
  for (let i = 1; i < n; i++) g.lineTo(x(i), y(db[i]));
  g.strokeStyle = '#3fb950';
  g.lineWidth = 2;
  g.stroke();
}

function drawGapbar() {
  const c = el('gapbar');
  if (!c) return;
  const d = sessionView;
  const gaps = sessionGaps()
    .slice()
    .sort((a, b) => Number(a.at_s) - Number(b.at_s));
  if (!d || !gaps.length || !(d.duration_s > 0)) {
    c.style.display = 'none';
    return;
  }
  c.style.display = 'block';
  const dpr = window.devicePixelRatio || 1;
  const w = c.clientWidth || 600;
  const h = 18;
  if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
    c.width = Math.round(w * dpr);
    c.height = Math.round(h * dpr);
  }
  const g = c.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const pad = {l: 44, r: 12};
  const W = Math.max(1, w - pad.l - pad.r);
  const y = 4, bh = 10;
  const gapTotal = gaps.reduce((a, gp) => a + Math.max(0, Number(gp.gap_s) || 0), 0);
  const total = Math.max(1e-9, Number(d.duration_s) + gapTotal);
  let pos = 0;
  let prevAt = 0;
  const seg = (len, color) => {
    len = Number(len) || 0;
    if (len <= 0) return;
    const x = pad.l + W * pos / total;
    const ww = W * len / total;
    g.fillStyle = color;
    g.fillRect(x, y, Math.max(0.6, ww), bh);
    pos += len;
  };
  for (const gp of gaps) {
    const at = Math.max(0, Math.min(Number(d.duration_s) || 0, Number(gp.at_s) || 0));
    seg(Math.max(0, at - prevAt), 'rgba(63,185,80,.55)');
    seg(Math.max(0, Number(gp.gap_s) || 0), 'rgba(139,148,158,.60)');
    prevAt = at;
  }
  seg(Math.max(0, (Number(d.duration_s) || 0) - prevAt), 'rgba(63,185,80,.55)');
  g.strokeStyle = '#30363d';
  g.lineWidth = 1;
  g.strokeRect(pad.l, y, W, bh);
}

/* ------------------------------------------------------------------ */
/* сырые I2S: маркер на WAV-графике и локальный срез линий             */
/* ------------------------------------------------------------------ */
function viewKeyOf(d) {
  if (!d) return '';
  const isSess = !!(sessionView &&
    (d === sessionView || (frozen && frozenData === sessionView)));
  return (isSess ? 'session:' : 'latest:') + (d.id || '');
}
function rawMetaForData(d) {
  const isSess = !!(sessionView &&
    (d === sessionView || (frozen && frozenData === sessionView)));
  return {
    source: isSess ? 'session' : 'latest',
    session_id: isSess ? d.id : undefined,
    file: isSess ? undefined : d.file,
    id: d.id,
    duration_s: d.duration_s,
    rate_hz: d.rate_hz,
    capture_rate_hz: d.capture_rate_hz,
    bits_per_frame: d.bits_per_frame,
    slot_bits: d.slot_bits,
    offset: d.offset,
    input: d.input,
    channel_used: d.channel_used,
    signals: d.signals
  };
}
function drawRawEmpty(text) {
  const c = el('rawWave');
  if (!c) return;
  const {g, w, h} = canvasSetup(c, 210);
  g.fillStyle = '#8b949e';
  g.font = '13px sans-serif';
  g.fillText(text || 'raw недоступен', 16, 32);
  rawPlot = null;
}
function clearRawMarker() {
  rawMarker = null;
  rawData = null;
  rawPlot = null;
  rawSeq++;
  if (rawOn) {
    const rm = el('rawMeta');
    if (rm) rm.textContent = '—';
    const hint = el('rawHint');
    if (hint) hint.textContent = 'кликните по осциллограмме — поставить маркер';
    drawRawEmpty('кликните по осциллограмме — поставить маркер');
  }
  syncRawFeature();
}
function toggleRawView(on) {
  rawOn = !!on;
  const spec = el('spec');
  const rw = el('rawWave');
  const title = el('specTitle');
  const sm = el('specMeta');
  const rm = el('rawMeta');
  const hint = el('rawHint');
  const ids = ['btnRawPrev', 'btnRawNext', 'selRawFrames'];
  if (rawOn) {
    if (spec) spec.style.display = 'none';
    if (rw) rw.style.display = 'block';
    if (title) title.textContent = 'сырые I2S';
    if (sm) sm.style.display = 'none';
    if (rm) { rm.style.display = 'inline'; rm.textContent = '—'; }
    if (hint) {
      hint.style.display = 'block';
      hint.textContent = 'кликните по осциллограмме — поставить маркер';
    }
    ids.forEach(id => { const x = el(id); if (x) x.style.display = ''; });
    const sel = el('selRawFrames');
    if (sel) sel.value = String(rawHalfFrames);
    if (rawMarker && rawMarker.viewKey === viewKeyOf(graphData())) {
      fetchRawWindow();
    } else {
      rawData = null;
      drawRawEmpty('кликните по осциллограмме — поставить маркер');
    }
  } else {
    if (spec) spec.style.display = 'block';
    if (rw) rw.style.display = 'none';
    if (title) title.textContent = 'спектр';
    if (sm) sm.style.display = '';
    if (rm) rm.style.display = 'none';
    if (hint) { hint.style.display = 'none'; hint.textContent = ''; }
    ids.forEach(id => { const x = el(id); if (x) x.style.display = 'none'; });
    rawPlot = null;
    drawSpec();
  }
  syncRawFeature();
  drawWave();
}
async function fetchRawWindow() {
  if (!rawOn || !rawMarker) return;
  const seq = ++rawSeq;
  const payload = Object.assign({}, rawMarker.meta || {}, {
    time_s: rawMarker.time,
    half_frames: rawHalfFrames
  });
  try {
    const r = await j('/api/raw/window', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload)
    });
    if (seq !== rawSeq) return;
    if (!r || !r.ok) {
      rawData = null;
      const msg = (r && r.detail) || 'raw для этого участка недоступен';
      const hint = el('rawHint');
      if (hint) hint.textContent = 'raw: ' + msg;
      const rm = el('rawMeta');
      if (rm) rm.textContent = '—';
      drawRawEmpty(msg);
      syncRawFeature();
      return;
    }
    rawData = r;
    drawRaw();
    syncRawFeature();
  } catch (e) {
    if (seq !== rawSeq) return;
    rawData = null;
    const hint = el('rawHint');
    if (hint) hint.textContent = 'raw: нет связи с сервисом';
    drawRawEmpty('raw: нет связи с сервисом');
    syncRawFeature();
  }
}
function drawRaw() {
  const c = el('rawWave');
  if (!c) return;
  if (!rawData || !rawData.lines || !rawData.lines.length) {
    drawRawEmpty('raw недоступен');
    return;
  }
  const lines = rawData.lines;
  const n = lines[0].bits.length;
  if (n < 2) { drawRawEmpty('raw пуст'); return; }
  const {g, w, h} = canvasSetup(c, 210);
  const pad = {l: 64, r: 12, t: 12, b: 28};
  const W = w - pad.l - pad.r, H = h - pad.t - pad.b;
  const cap = Number(rawData.capture_rate_hz) || 0;
  const markerLoc = Math.max(0, Math.min(n - 1, Number(rawData.marker_local) || 0));
  const xAt = i => pad.l + W * i / (n - 1);
  // сетка/ось времени относительно маркера
  g.strokeStyle = '#232a33'; g.lineWidth = 1;
  g.fillStyle = '#8b949e'; g.font = '10px ui-monospace, monospace';
  for (let k = 0; k <= 4; k++) {
    const xp = pad.l + W * k / 4;
    g.beginPath(); g.moveTo(xp, pad.t); g.lineTo(xp, pad.t + H); g.stroke();
    const idx = Math.round((n - 1) * k / 4);
    let lbl = '—';
    if (cap > 0) {
      const us = (idx - markerLoc) / cap * 1e6;
      lbl = (Math.abs(us) < 0.5 ? '0' :
             us.toFixed(Math.abs(us) >= 100 ? 0 : 1)) + ' мкс';
    }
    const tw = g.measureText(lbl).width;
    g.fillText(lbl, Math.min(Math.max(xp - tw / 2, pad.l), pad.l + W - tw), pad.t + H + 16);
  }
  const colors = {bclk: '#58a6ff', ws: '#d2a8ff', sd: '#3fb950',
    es8311_adc: '#f778ba', sd_tx: '#f0883e'};
  const laneH = H / Math.max(1, lines.length);
  lines.forEach((line, li) => {
    const top = pad.t + laneH * li;
    const yHi = top + 6, yLo = top + laneH - 6;
    const bits = line.bits;
    g.fillStyle = colors[line.key] || '#e6edf3';
    g.font = '10px ui-monospace, monospace';
    g.fillText((line.label || line.key) + ' D' + line.channel, 4, top + laneH / 2 + 3);
    g.strokeStyle = '#1f2630';
    g.beginPath(); g.moveTo(pad.l, top + laneH); g.lineTo(pad.l + W, top + laneH); g.stroke();
    g.beginPath();
    let prev = bits[0] ? 1 : 0;
    g.moveTo(pad.l, prev ? yHi : yLo);
    for (let i = 1; i < n; i++) {
      const cur = bits[i] ? 1 : 0;
      if (cur !== prev) {
        const x = xAt(i);
        g.lineTo(x, prev ? yHi : yLo);
        g.lineTo(x, cur ? yHi : yLo);
        prev = cur;
      }
    }
    g.lineTo(pad.l + W, prev ? yHi : yLo);
    g.strokeStyle = colors[line.key] || '#e6edf3';
    g.lineWidth = 1.2;
    g.stroke();
  });
  // маркер
  const xm = xAt(markerLoc);
  g.save();
  g.strokeStyle = '#f0883e'; g.lineWidth = 1.5; g.setLineDash([4, 3]);
  g.beginPath(); g.moveTo(xm, pad.t); g.lineTo(xm, pad.t + H); g.stroke();
  g.restore();
  g.fillStyle = '#f0883e';
  g.font = '10px ui-monospace, monospace';
  g.fillText('маркер', Math.min(xm + 3, pad.l + W - 42), pad.t + 10);
  rawPlot = {l: pad.l, t: pad.t, w: W, h: H, n: n, markerLocal: markerLoc, cap: cap};
  const rm = el('rawMeta');
  if (rm) {
    rm.textContent = fmtNum(Number(rawData.capture_rate_hz) / 1e6, 1) +
      ' МГц · ±' + rawData.half_frames + ' кадр. · маркер ' +
      fmtNum(Number(rawData.marker_audio_time_s) * 1000, 3) + ' мс';
  }
  const idx = markerLoc;
  const levels = lines.map(l => l.label + '=' + ((l.bits[idx] || 0) ? 1 : 0)).join(' ');
  const lr = (rawData.marker_left !== null && rawData.marker_left !== undefined)
    ? ' · L=' + rawData.marker_left + ' R=' + rawData.marker_right : '';
  const fr = (rawData.marker_frame_start_sample !== null &&
              rawData.marker_frame_start_sample !== undefined)
    ? ' · кадр raw #' + rawData.marker_frame_start_sample : '';
  const hint = el('rawHint');
  if (hint) {
    hint.textContent = 'маркер: ' + levels + lr + fr +
      ' · клик по панели — перенести маркер, ◀/▶ — шаг на кадр';
  }
}
function setRawMarkerByWaveIndex(idx) {
  const d0 = graphData();
  const full = fullWave();
  if (!d0 || !full || full.length < 2) return;
  const dur = Number(d0.duration_s) || 0;
  const t = dur * idx / (full.length - 1);
  if (!frozen) ensureFrozenForZoom();
  const d = graphData() || d0;
  rawMarker = {time: t, viewKey: viewKeyOf(d), meta: rawMetaForData(d)};
  const hint = el('rawHint');
  if (hint) hint.textContent = 'загрузка raw…';
  fetchRawWindow();
  drawWave();
  flashMeta('raw-маркер: ' + fmtNum(t * 1000, 3) + ' мс');
}
function setRawMarkerTime(t) {
  if (!rawMarker) return;
  const d = graphData();
  if (d) {
    const dur = Number(d.duration_s) || 0;
    if (dur > 0) t = Math.max(0, Math.min(dur, t));
  }
  rawMarker.time = t;
  if (rawOn) fetchRawWindow();
  drawWave();
}
function rawStep(dir) {
  if (!rawOn || !rawMarker) return;
  const rate = (rawData && Number(rawData.rate_hz)) ||
               (graphData() && Number(graphData().rate_hz)) || 0;
  if (!rate) return;
  setRawMarkerTime(rawMarker.time + dir / rate);
}
function setRawFrames(val) {
  const v = parseInt(val, 10);
  if (!isFinite(v)) return;
  rawHalfFrames = Math.max(1, Math.min(64, v));
  if (rawOn && rawMarker) fetchRawWindow();
}
function rawMasterEnabled() {
  return !!(cfg && cfg.ui && cfg.ui.raw_values);
}
function syncRawFeature() {
  const master = rawMasterEnabled();
  const label = el('lblRawValues');
  if (label) label.style.display = master ? '' : 'none';
  if (!master) {
    rawValuesOn = false;
    const cb = el('cbRawValues');
    if (cb) cb.checked = false;
  }
  const bar = el('rawValuesBar');
  const show = master && rawOn && rawValuesOn;
  if (bar) bar.style.display = show ? 'block' : 'none';
  const key = [master, rawOn, rawValuesOn, rawFmt,
    rawData ? (rawData.marker_sample + ':' + rawData.window_start_sample +
               ':' + (rawData.frames || []).length + ':' +
               (rawData.lines ? rawData.lines.length : 0)) : 'none'].join('|');
  if (show && key !== rawValuesUiKey) {
    rawValuesUiKey = key;
    renderRawValues();
  } else if (!show) {
    rawValuesUiKey = '';
  }
}
function toggleRawValues(on) {
  rawValuesOn = !!on;
  syncRawFeature();
}
function rawFrameValues() {
  if (!rawData || !Array.isArray(rawData.frames) || !rawData.frames.length) return null;
  const useRight = /прав/i.test(String(rawData.channel_used || ''));
  const vals = rawData.frames.map(f => useRight ? f.right : f.left);
  let sel = -1;
  const ms = rawData.marker_frame_start_sample;
  if (ms !== null && ms !== undefined) {
    sel = rawData.frames.findIndex(f =>
      rawData.window_start_sample + f.start === ms);
  }
  if (sel < 0) {
    const ml = Number(rawData.marker_local);
    sel = rawData.frames.findIndex(f => f.start <= ml && ml < f.end);
  }
  if (sel < 0) sel = 0;
  return {useRight, vals, sel, frames: rawData.frames};
}
function fmtRawValue(v) {
  if (v === null || v === undefined) return '—';
  if (rawFmt === 'dec') return String(v);
  return '0x' + ((Number(v) & 0xFFFF).toString(16).padStart(4, '0'));
}
function renderRawValues() {
  const bar = el('rawValuesBar');
  const row = el('rawValuesRow');
  const info = el('rawValuesInfo');
  if (!bar || !row) return;
  if (!rawOn || !rawValuesOn || !rawMasterEnabled()) {
    bar.style.display = 'none';
    return;
  }
  bar.style.display = 'block';
  row.innerHTML = '';
  const fv = rawFrameValues();
  if (!fv) {
    if (info) info.textContent = 'значения: нет кадров/raw';
    const sp = document.createElement('span');
    sp.className = 'muted';
    sp.textContent = 'кадры не распознаны или raw недоступен';
    row.appendChild(sp);
    return;
  }
  if (info) {
    info.textContent = 'значения ' + (fv.useRight ? 'R' : 'L') +
      ' · кадров: ' + fv.vals.length + (rawFmt === 'hex' ? ' · hex' : ' · dec');
  }
  fv.vals.forEach((v, i) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'rawval' + (i === fv.sel ? ' cur' : '');
    b.textContent = fmtRawValue(v);
    b.dataset.idx = String(i);
    const fr = fv.frames[i];
    b.title = 'кадр raw #' + (rawData.window_start_sample + fr.start) +
      ' · ' + (rawFmt === 'hex' ? 'hex' : 'dec');
    row.appendChild(b);
  });
  const cur = row.querySelector('.rawval.cur');
  if (cur) {
    requestAnimationFrame(() => {
      row.scrollLeft = Math.max(0, cur.offsetLeft - row.clientWidth / 2 +
        cur.clientWidth / 2);
    });
  }
}
function setRawFmt(val) {
  rawFmt = val === 'dec' ? 'dec' : 'hex';
  const sel = el('selRawFmt');
  if (sel) sel.value = rawFmt;
  syncRawFeature();
}
async function copyText(text) {
  let ok = false;
  if (navigator.clipboard && window.isSecureContext) {
    try { await navigator.clipboard.writeText(text); ok = true; } catch (e) {}
  }
  if (!ok) {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.left = '-9999px';
    document.body.appendChild(ta);
    ta.select();
    try { ok = document.execCommand('copy'); } catch (e) {}
    ta.remove();
  }
  return ok;
}
async function copyRawRow() {
  const fv = rawFrameValues();
  if (!fv || !fv.vals.length) { showErr('нет строки значений для копирования'); return; }
  const ok = await copyText(fv.vals.map(fmtRawValue).join(', '));
  if (ok) flashMeta('строка значений скопирована');
  else showErr('не удалось скопировать строку');
}
async function copyRawSelected() {
  const fv = rawFrameValues();
  if (!fv || fv.sel < 0) { showErr('выбранное значение недоступно'); return; }
  const ok = await copyText(fmtRawValue(fv.vals[fv.sel]));
  if (ok) flashMeta('выбранное значение скопировано');
  else showErr('не удалось скопировать значение');
}

/* ------------------------------------------------------------------ */
/* консоль                                                             */
/* ------------------------------------------------------------------ */
async function refreshConsole() {
  try {
    const r = await j('/api/console?n=200');
    const pre = el('console');
    const atBottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 20;
    const lines = (r.items || []).map(x =>
      (x.iso || '').slice(11, 19) + '  [' + x.level + ']  ' + x.text);
    pre.textContent = lines.join('\n') || 'пусто';
    if (atBottom) pre.scrollTop = pre.scrollHeight;
  } catch (e) {}
}
async function clearConsole() {
  try {
    await j('/api/console/clear', {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: '{}'});
  } catch (e) {}
  refreshConsole();
}

/* ------------------------------------------------------------------ */
/* мышь: выделение участка приближения, двойной клик и колесо          */
/* ------------------------------------------------------------------ */
function waveX(ev) {
  const r = el('wave').getBoundingClientRect();
  return ev.clientX - r.left;
}
function waveIdxAt(x) {
  const p = wavePlot;
  const full = fullWave();
  if (!p || full.length < 2) return 0;
  // если уже приближены — координата мыши относится к видимому участку
  const base0 = zoom ? zoom.i0 : 0;
  const base1 = zoom ? zoom.i1 : full.length - 1;
  const frac = Math.max(0, Math.min(1, (x - p.l) / p.w));
  return Math.round(base0 + frac * (base1 - base0));
}
el('wave').style.cursor = 'crosshair';
el('wave').addEventListener('mousedown', (e) => {
  if (e.button !== 0 || !wavePlot) return;
  const x = waveX(e), p = wavePlot;
  if (x < p.l || x > p.l + p.w) return;
  const xc = Math.max(p.l, Math.min(p.l + p.w, x));
  zoomDrag = {x0: xc, x1: xc, moved: false};
  drawWave();
  e.preventDefault();
});
window.addEventListener('mousemove', (e) => {
  if (!zoomDrag) return;
  const p = wavePlot;
  if (!p) return;
  zoomDrag.x1 = Math.max(p.l, Math.min(p.l + p.w, waveX(e)));
  if (!zoomDrag.moved && Math.abs(zoomDrag.x1 - zoomDrag.x0) >= 3) {
    zoomDrag.moved = true;
    ensureFrozenForZoom();   // замораживаем только при реальном выделении
  }
  drawWave();
});
window.addEventListener('mouseup', () => {
  if (!zoomDrag) return;
  const dg = zoomDrag;
  zoomDrag = null;
  if (!wavePlot) { drawWave(); return; }
  const i0 = waveIdxAt(Math.min(dg.x0, dg.x1));
  const i1 = waveIdxAt(Math.max(dg.x0, dg.x1));
  if (rawOn && !dg.moved) {
    setRawMarkerByWaveIndex(Math.round((i0 + i1) / 2));
  } else if (Math.abs(i1 - i0) >= 2) {
    ensureFrozenForZoom();
    zoom = {i0: Math.min(i0, i1), i1: Math.max(i0, i1)};
    flashMeta('выбран участок приближения');
  }
  drawWave();
});
el('wave').addEventListener('dblclick', () => {
  zoom = null;
  zoomDrag = null;
  drawWave();
});
el('wave').addEventListener('wheel', (e) => {
  const p = wavePlot;
  if (!p) return;
  const x = waveX(e);
  if (x < p.l || x > p.l + p.w) return;
  e.preventDefault();
  ensureFrozenForZoom();
  if (!frozen) return;
  const full = fullWave();
  const n = full.length;
  if (n < 2) return;
  const cur0 = zoom ? zoom.i0 : 0;
  const cur1 = zoom ? zoom.i1 : n - 1;
  const span0 = Math.max(2, cur1 - cur0);
  const frac = Math.max(0, Math.min(1, (x - p.l) / p.w));
  const icursor = cur0 + frac * span0;
  const factor = e.deltaY > 0 ? 1.25 : 0.8;   // вниз — отдалить, вверх — приблизить
  let span = Math.max(Math.min(span0 * factor, n - 1), 2);
  let a = icursor - frac * span;
  let b = icursor + (1 - frac) * span;
  if (a < 0) { b -= a; a = 0; }
  if (b > n - 1) { a -= b - (n - 1); b = n - 1; }
  a = Math.max(0, a);
  b = Math.min(n - 1, b);
  if (b - a >= (n - 1) * 0.995) zoom = null;
  else zoom = {i0: Math.round(a), i1: Math.round(b)};
  drawWave();
}, {passive: false});

el('rawWave').addEventListener('click', (e) => {
  if (!rawOn || !rawData || !rawPlot) return;
  const r = el('rawWave').getBoundingClientRect();
  const x = e.clientX - r.left;
  const p = rawPlot;
  if (x < p.l || x > p.l + p.w) return;
  const frac = (x - p.l) / p.w;
  const i = frac * (p.n - 1);
  if (!p.cap) return;
  setRawMarkerTime(Number(rawData.marker_audio_time_s) +
                   (i - p.markerLocal) / p.cap);
});
el('rawValuesRow').addEventListener('click', (e) => {
  if (!rawOn || !rawData) return;
  const cell = e.target.closest('.rawval');
  if (!cell) return;
  const fv = rawFrameValues();
  if (!fv) return;
  const fr = fv.frames[Number(cell.dataset.idx)];
  if (!fr) return;
  const rawStart = rawData.window_start_sample + fr.start;
  const t = Number(rawData.marker_audio_time_s) +
    (rawStart - rawData.marker_sample) / rawData.capture_rate_hz;
  setRawMarkerTime(t);
});
window.addEventListener('resize', () => {
  drawWave();
  drawSpec();
  drawGapbar();
  if (rawOn) drawRaw();
});

updateFreezeUi();

initTips();
loadStatus();
pollLatest();
refreshConsole();
setInterval(loadStatus, 2000);
setInterval(pollLatest, 500);
setInterval(refreshConsole, 2000);
setInterval(tickLive, 1000);
