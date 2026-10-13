'use strict';

// ── State ──────────────────────────────────────────────────────────────────
const state = {
  cfg:             {},
  servoEnabled:    false,
  estopped:        false,
  controllerOnline: false,
  uwbHistory:      [],   // last 40 distance_m values
  uwbPrev:         null,
  lastSensor:      null,
  logEntries:      [],
  logFilter:       '',
  cmdTimeout:      5000, // ms to wait for server ack
};

// ── Chart ──────────────────────────────────────────────────────────────────
let uwbChart = null;

function initChart() {
  const ctx = document.getElementById('uwb-chart');
  if (!ctx || typeof Chart === 'undefined') return;

  uwbChart = new Chart(ctx, {
    type: 'line',
    data: {
      labels: [],
      datasets: [{
        data:            [],
        borderColor:     '#58a6ff',
        borderWidth:     1.5,
        pointRadius:     0,
        tension:         0.35,
        fill:            true,
        backgroundColor: 'rgba(88,166,255,0.08)',
      }],
    },
    options: {
      responsive:          true,
      maintainAspectRatio: false,
      animation:           { duration: 300 },
      plugins:             { legend: { display: false }, tooltip: { enabled: false } },
      scales: {
        x: { display: false },
        y: {
          display: true,
          ticks:   { color: '#6e7681', font: { size: 10, family: 'Courier New' }, maxTicksLimit: 4 },
          grid:    { color: '#21262d' },
        },
      },
    },
  });
}

function pushChart(value) {
  if (!uwbChart) return;
  const MAX = 40;
  uwbChart.data.labels.push('');
  uwbChart.data.datasets[0].data.push(value);
  if (uwbChart.data.labels.length > MAX) {
    uwbChart.data.labels.shift();
    uwbChart.data.datasets[0].data.shift();
  }
  uwbChart.update('none');
}

// ── Helpers ─────────────────────────────────────────────────────────────────
function el(id)          { return document.getElementById(id); }
function setText(id, v)  { const e = el(id); if (e) e.textContent = v; }
function setDot(id, cls) {
  const d = el(id);
  if (!d) return;
  d.className = 'dot';
  if (cls) d.classList.add(cls);
}

function setStag(id, text, cls) {
  const t = el(id);
  if (!t) return;
  t.textContent = text;
  t.className   = 'stag';
  if (cls) t.classList.add(cls);
}

function fmtTime(iso) {
  if (!iso) return '—';
  try {
    return new Date(iso).toLocaleTimeString();
  } catch { return '—'; }
}

function calcTrend(history) {
  if (history.length < 4) return 'STABLE';
  const recent = history.slice(-4);
  const diff   = recent[recent.length - 1] - recent[0];
  const thr    = (state.cfg.stability_threshold_m || 0.05);
  if (diff >  thr) return 'FARTHER';
  if (diff < -thr) return 'CLOSER';
  return 'STABLE';
}

function proximity(dist) {
  if (dist === null || dist === undefined) return null;
  const near = state.cfg.near_threshold_m || 0.5;
  const far  = state.cfg.far_threshold_m  || 2.0;
  if (dist <= near) return 'NEAR';
  if (dist >= far)  return 'FAR';
  return 'MEDIUM';
}

// ── Fetch helpers ───────────────────────────────────────────────────────────
async function apiFetch(url, opts = {}) {
  try {
    const r = await fetch(url, { credentials: 'same-origin', ...opts });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return await r.json();
  } catch (e) {
    console.warn('API fetch failed:', url, e.message);
    return null;
  }
}

async function apiPost(url, body) {
  return apiFetch(url, {
    method:  'POST',
    headers: { 'Content-Type': 'application/json' },
    body:    JSON.stringify(body),
  });
}

// ── Config ──────────────────────────────────────────────────────────────────
async function fetchConfig() {
  const data = await apiFetch('/api/config');
  if (!data) return;
  state.cfg = data;
  if (data.cam1_url) {
    const img1 = el('cam1-feed');
    if (img1 && img1.src !== data.cam1_url) img1.src = data.cam1_url;
    window.CAM_URLS = window.CAM_URLS || {};
    window.CAM_URLS.cam1 = data.cam1_url;
  }
  if (data.cam2_url) {
    const img2 = el('cam2-feed');
    if (img2 && img2.src !== data.cam2_url) img2.src = data.cam2_url;
    window.CAM_URLS = window.CAM_URLS || {};
    window.CAM_URLS.cam2 = data.cam2_url;
  }
}

// ── Status ──────────────────────────────────────────────────────────────────
async function fetchStatus() {
  const data = await apiFetch('/api/status');
  if (!data) { setDot('dot-system', 'off'); return; }

  state.controllerOnline = !!data.controller_online;

  // header dots
  setDot('dot-system',  data.controller_online ? 'on' : 'off');
  setDot('dot-esp32',   data.controller_online ? 'on' : 'off');
  setDot('dot-cam1', camState.cam1 === 'online' ? 'on' : camState.cam1 === 'loading' ? '' : 'off');
  setDot('dot-cam2', camState.cam2 === 'online' ? 'on' : camState.cam2 === 'loading' ? '' : 'off');
  setDot('dot-uwb',     data.uwb_connected      ? 'on' : 'warn');

  // hardware panel dots
  setDot('hw-esp32',      data.controller_online ? 'on' : 'off');
  setDot('hw-uwb-drone',  triDot(data.uwb_connected));
  setDot('hw-uwb-target', triDot(data.uwb_connected));
  setDot('hw-us-drone',   triDot(data.controller_online));
  setDot('hw-us-target',  triDot(data.controller_online));
  setDot('hw-buzzer',     data.buzzer     === null ? '' : data.buzzer    ? 'on'  : '');
  setDot('hw-led-green',  data.led_green  === null ? '' : data.led_green  ? 'on' : '');
  setDot('hw-led-yellow', data.led_yellow === null ? '' : data.led_yellow ? 'warn': '');
  setDot('hw-led-red',    data.led_red    === null ? '' : data.led_red    ? 'off' : '');
  setDot('hw-servo',      data.servo_enabled ? 'on' : '');
  setDot('hw-wifi',       data.wifi_rssi !== null ? 'on' : '');

  const rssi = data.wifi_rssi !== null ? `${data.wifi_rssi} dBm` : 'UNKNOWN';
  setText('hw-wifi-rssi', rssi);

  updateControlButtons();
}

function triDot(v) {
  if (v === null || v === undefined) return '';
  return v ? 'on' : 'off';
}

// ── Sensors ─────────────────────────────────────────────────────────────────
async function fetchSensors() {
  const data = await apiFetch('/api/sensors');
  if (!data) return;

  state.lastSensor = data;
  setText('last-update', fmtTime(data.timestamp));

  // UWB
  const uwb = data.uwb || {};
  if (uwb.valid && uwb.distance_m !== null) {
    setText('uwb-distance', uwb.distance_m.toFixed(2));
    setStag('uwb-stag', 'VALID', 'valid');
    setText('uwb-quality',     uwb.quality || '—');
    setText('uwb-last-valid',  fmtTime(data.timestamp));
    pushChart(uwb.distance_m);

    if (state.uwbPrev !== null) state.uwbHistory.push(uwb.distance_m);
    if (state.uwbHistory.length > 40) state.uwbHistory.shift();
    state.uwbPrev = uwb.distance_m;

    const trend     = calcTrend(state.uwbHistory);
    const trendEl   = el('uwb-trend');
    if (trendEl) {
      trendEl.textContent = trend === 'CLOSER' ? '▼ CLOSER' : trend === 'FARTHER' ? '▲ FARTHER' : '— STABLE';
      trendEl.className   = `trend ${trend.toLowerCase()}`;
    }
  } else {
    setText('uwb-distance', '--');
    setStag('uwb-stag', 'NO DATA', 'nodata');
    setText('uwb-trend', '—');
  }

  // Drone ultrasonic
  const du = data.drone_ultrasonic || {};
  if (du.valid && du.distance_cm !== null) {
    setText('us-drone-val',  du.distance_cm.toFixed(1));
    setStag('us-drone-stag', 'VALID',   'valid');
    setText('us-drone-time', fmtTime(data.timestamp));
  } else {
    setText('us-drone-val',  '--');
    setStag('us-drone-stag', 'INVALID', 'invalid');
  }

  // Target ultrasonic
  const tu = data.target_ultrasonic || {};
  if (tu.valid && tu.distance_cm !== null) {
    setText('us-target-val',  tu.distance_cm.toFixed(1));
    setStag('us-target-stag', 'VALID',   'valid');
    setText('us-target-time', fmtTime(data.timestamp));
  } else {
    setText('us-target-val',  '--');
    setStag('us-target-stag', 'INVALID', 'invalid');
  }

  // System interpretation
  const uwbV  = uwb.valid  && uwb.distance_m  !== null;
  const duV   = du.valid   && du.distance_cm  !== null;
  const tuV   = tu.valid   && tu.distance_cm  !== null;

  setStag('interp-uwb',      uwbV ? 'VALID' : 'INVALID', uwbV ? 'valid' : 'invalid');
  setStag('interp-drone-us', duV  ? 'VALID' : 'INVALID', duV  ? 'valid' : 'invalid');
  setStag('interp-target-us',tuV  ? 'VALID' : 'INVALID', tuV  ? 'valid' : 'invalid');

  let overall, overallCls;
  if (!uwbV && !duV && !tuV)    { overall = 'NO DATA';      overallCls = 'nodata'; }
  else if (uwbV && duV && tuV)  { overall = 'NORMAL';       overallCls = 'normal'; }
  else                           { overall = 'CHECK SENSOR'; overallCls = 'check'; }
  setStag('interp-overall', overall, `${overallCls} lg`);

  const prox = uwbV ? proximity(uwb.distance_m) : null;
  setStag('interp-proximity', prox || '—', prox ? '' : 'nodata');

  // Simulation watermark
  if (data.simulation) {
    const sw = el('sim-watermark');
    if (sw) sw.style.display = 'block';
  }
}

// ── Events (log) ────────────────────────────────────────────────────────────
async function fetchEvents() {
  const filter = state.logFilter ? `?type=${state.logFilter}` : '';
  const data   = await apiFetch(`/api/events${filter}`);
  if (!data) return;

  state.logEntries = data;
  renderLog();
}

function renderLog() {
  const container = el('log-entries');
  if (!container) return;
  container.innerHTML = '';

  state.logEntries.forEach(e => {
    const row = document.createElement('div');
    row.className = `log-entry level-${e.level}`;
    row.innerHTML = `
      <span class="log-time">${fmtTime(e.timestamp)}</span>
      <span class="log-type">[${e.type}]</span>
      <span class="log-msg">${escHtml(e.message)}</span>
    `;
    container.appendChild(row);
  });
}

function escHtml(str) {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

window.filterLog = function () {
  state.logFilter = el('log-filter').value;
  fetchEvents();
};

window.clearLog = function () {
  el('log-entries').innerHTML = '';
};

// ── Camera handling ──────────────────────────────────────────────────────────
const camState        = { cam1: 'loading', cam2: 'loading' };
const camRetries      = { cam1: 0,         cam2: 0 };
const _camResetting   = new Set(); // prevents img.src='' from firing camError recursively
const CAM_MAX_AUTO    = 8;
const CAM_RETRY_MS    = 3000;

function setCamState(id, st) {
  camState[id] = st;
  const overlay = el(`${id}-overlay`);
  const msg     = el(`${id}-msg`);

  if (st === 'online') {
    if (overlay) overlay.classList.add('hidden');
    setDot(`dot-${id}-footer`, 'on');
  } else if (st === 'error') {
    if (overlay) overlay.classList.remove('hidden');
    if (msg)     msg.textContent = 'Stream unavailable — camera offline or unreachable';
    setDot(`dot-${id}-footer`, 'off');
  } else if (st === 'reconnecting') {
    if (overlay) overlay.classList.remove('hidden');
    setDot(`dot-${id}-footer`, '');
  } else {
    if (overlay) overlay.classList.add('hidden');
    setDot(`dot-${id}-footer`, '');
  }
}

window.camOnline = function (id) {
  camRetries[id] = 0;
  _camResetting.delete(id);
  setCamState(id, 'online');
};

window.camError = function (id) {
  if (_camResetting.has(id)) return; // ignore onerror fired by src='' during reset
  camRetries[id]++;
  if (camRetries[id] <= CAM_MAX_AUTO) {
    const msg = el(`${id}-msg`);
    if (msg) msg.textContent = `Stream dropped — reconnecting (${camRetries[id]}/${CAM_MAX_AUTO})…`;
    setCamState(id, 'reconnecting');
    // Stagger cam2 so both cameras never reconnect at the same instant
    const jitter = id === 'cam1' ? 0 : 1500 + Math.random() * 1000;
    setTimeout(() => reconnectCam(id), CAM_RETRY_MS + jitter);
  } else {
    setCamState(id, 'error');
  }
};

window.reconnectCam = function (id) {
  const img = el(`${id}-feed`);
  if (!img) return;
  const msg = el(`${id}-msg`);
  if (msg) msg.textContent = 'Reconnecting…';
  camState[id] = 'loading';
  _camResetting.add(id);   // block camError during the blank-src reset
  img.src = '';
  setTimeout(() => {
    _camResetting.delete(id);
    img.src = (window.CAM_URLS || {})[id] || `/stream/${id}`;
  }, 500);
};

// After initial load timeout → trigger camError (staggered so both don't fire together)
['cam1', 'cam2'].forEach((id, i) => {
  setTimeout(() => {
    if (camState[id] === 'loading') window.camError(id);
  }, 8000 + i * 2000);
});

// ── Controls ─────────────────────────────────────────────────────────────────
function updateControlButtons() {
  const online     = state.controllerOnline;
  const estopped   = state.estopped;
  const toggle     = el('servo-toggle');
  const btnRelease = el('btn-release');
  const btnEstop   = el('btn-estop');

  if (toggle)     toggle.disabled     = !online || estopped;
  if (btnRelease) btnRelease.disabled = !online || !state.servoEnabled || estopped;
  if (btnEstop)   btnEstop.disabled   = false; // always enabled
  if (btnEstop)   btnEstop.classList.toggle('active', estopped);

  const statusEl = el('ctrl-status');
  if (!statusEl) return;
  if (estopped) {
    statusEl.textContent = 'EMERGENCY STOP ACTIVE — reset dashboard to re-enable controls';
    statusEl.className   = 'ctrl-status fail';
  } else if (!online) {
    statusEl.textContent = 'Controller offline — hardware controls disabled';
    statusEl.className   = 'ctrl-status';
  } else if (!state.servoEnabled) {
    statusEl.textContent = 'Servo disabled — enable servo before releasing marker';
    statusEl.className   = 'ctrl-status warning';
  } else {
    statusEl.textContent = 'Servo enabled — ready';
    statusEl.className   = 'ctrl-status ok';
  }
}

window.toggleServo = async function (checked) {
  const result = await apiPost('/api/control/servo-enable', { enable: checked });
  if (result && result.success) {
    state.servoEnabled = checked;
    updateControlButtons();
    setCtrlStatus(checked ? 'Servo enabled' : 'Servo disabled', checked ? 'ok' : '');
  } else {
    // revert toggle
    const toggle = el('servo-toggle');
    if (toggle) toggle.checked = !checked;
    setCtrlStatus('Command failed — no acknowledgement from controller', 'fail');
  }
};

window.demoRelease = function () {
  showModal(
    'Confirm Demo Release',
    'Are you sure you want to release the demo marker? This will activate the servo.',
    async () => {
      const result = await apiPost('/api/control/demo-release', {});
      if (result && result.success) {
        setCtrlStatus('Demo marker released', 'ok');
      } else {
        setCtrlStatus('Release command failed — no acknowledgement', 'fail');
      }
    }
  );
};

window.emergencyStop = async function () {
  const result = await apiPost('/api/control/emergency-stop', {});
  state.estopped   = true;
  state.servoEnabled = false;
  const toggle = el('servo-toggle');
  if (toggle) toggle.checked = false;
  updateControlButtons();
  setCtrlStatus('EMERGENCY STOP sent', 'fail');
  if (!result || !result.success) {
    setCtrlStatus('EMERGENCY STOP sent — no hardware ack (check physical switch)', 'fail');
  }
};

window.resetDashboard = function () {
  state.estopped     = false;
  state.servoEnabled = false;
  const toggle = el('servo-toggle');
  if (toggle) toggle.checked = false;
  updateControlButtons();
  setCtrlStatus('Dashboard reset', '');
};

function setCtrlStatus(msg, cls) {
  const s = el('ctrl-status');
  if (!s) return;
  s.textContent = msg;
  s.className   = `ctrl-status${cls ? ' ' + cls : ''}`;
}

// ── Modal ────────────────────────────────────────────────────────────────────
let _modalConfirmFn = null;

function showModal(title, message, onConfirm) {
  setText('modal-title',   title);
  setText('modal-message', message);
  _modalConfirmFn = onConfirm;
  el('modal-overlay').classList.add('open');
}

window.closeModal = function () {
  el('modal-overlay').classList.remove('open');
  _modalConfirmFn = null;
};

window.modalConfirm = function () {
  window.closeModal();
  if (_modalConfirmFn) _modalConfirmFn();
};

// ── Camera Discovery ─────────────────────────────────────────────────────────
function discSetStatus(msg, color) {
  const s = el('disc-status');
  if (!s) return;
  s.style.display = msg ? 'block' : 'none';
  s.style.color   = color || 'var(--text-3)';
  s.textContent   = msg;
}

window.scanCameras = async function () {
  const btn = el('btn-scan');
  if (btn) { btn.disabled = true; btn.textContent = '⟳ Scanning…'; }
  discSetStatus('Scanning local network for devices on port 80…');
  el('disc-results').innerHTML = '';

  const data = await apiFetch('/api/scan-cameras');

  if (btn) { btn.disabled = false; btn.textContent = '⟳ Scan Network'; }

  if (!data) {
    discSetStatus('Scan failed — check server logs', 'var(--red)');
    return;
  }

  if (!data.found || data.found.length === 0) {
    discSetStatus(`No devices found on ${data.subnet} — is the camera powered on?`, 'var(--yellow)');
    return;
  }

  discSetStatus(`Found ${data.found.length} device(s) on ${data.subnet}:`, 'var(--green)');

  const container = el('disc-results');
  data.found.forEach(d => {
    const ip  = typeof d === 'string' ? d : d.ip;
    const mac = typeof d === 'string' ? '—' : (d.mac || '—');
    const row = document.createElement('div');
    row.className = 'disc-result-row';
    row.innerHTML = `
      <span class="disc-ip">${ip}</span>
      <span class="disc-mac">${mac}</span>
      <button class="btn btn-sm" onclick="fillCamera('cam1','${ip}')">→ CAM1</button>
      <button class="btn btn-sm" onclick="fillCamera('cam2','${ip}')">→ CAM2</button>
    `;
    container.appendChild(row);
  });
};

window.fillCamera = function (cam, ip) {
  const input = el(`disc-${cam}-url`);
  if (input) input.value = `http://${ip}/mjpeg`;
  applyCamera(cam);
};

window.applyCamera = async function (cam) {
  const input = el(`disc-${cam}-url`);
  const url   = input ? input.value.trim() : '';
  if (!url) return;

  const result = await apiPost('/api/set-camera', { cam, url });
  if (result && result.success) {
    // update the live stream
    const img = el(`${cam}-feed`);
    if (img) {
      window.CAM_URLS = window.CAM_URLS || {};
      window.CAM_URLS[cam] = url;
      camRetries[cam] = 0;
      camState[cam] = 'loading';
      img.src = '';
      setTimeout(() => { img.src = url; }, 300);
    }
    discSetStatus(`${cam.toUpperCase()} updated to ${url}`, 'var(--green)');
  } else {
    discSetStatus(`Failed to save — check server logs`, 'var(--red)');
  }
};

// ── Boot ─────────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', async () => {
  initChart();
  await fetchConfig();
  // Pre-fill discovery inputs with current URLs
  const c1 = el('disc-cam1-url'); if (c1 && state.cfg.cam1_url) c1.value = state.cfg.cam1_url;
  const c2 = el('disc-cam2-url'); if (c2 && state.cfg.cam2_url) c2.value = state.cfg.cam2_url;
  fetchStatus();
  fetchSensors();
  fetchEvents();

  setInterval(fetchSensors, 2000);
  setInterval(fetchStatus,  5000);
  setInterval(fetchEvents,  3000);
});
