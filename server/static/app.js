/* ============================================================================
   UAV Demining Drone — operator dashboard
   Commit 1: layout + mission state machine + mocked data.
   Commits 2+ swap the mock for live MQTT data via a server WebSocket.
============================================================================ */

const el = (id) => document.getElementById(id);
const CFG = window.MISSION_CFG;

// ── Small helpers ──────────────────────────────────────────────────────────

function setDot(id, cls) {
  const d = el(id);
  if (!d) return;
  d.className = 'dot';
  if (cls) cls.split(/\s+/).filter(Boolean).forEach(c => d.classList.add(c));
}
function setStag(id, text, cls) {
  const t = el(id);
  if (!t) return;
  t.textContent = text;
  t.className   = 'stag';
  if (cls) cls.split(/\s+/).filter(Boolean).forEach(c => t.classList.add(c));
}
function pad2(n) { return n.toString().padStart(2, '0'); }
function fmtClock(d) {
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
}
function nowIso() { return new Date().toISOString(); }

// ── Camera onload/onerror — three independent feeds ─────────────────────
// Each feed (cam1, cam2, thermal) has its own <img>, its own overlay with a
// Reconnect button, its own top-bar dot, and its own auto-retry counter.

const FEEDS = {
  cam1:    { imgId: 'cam1-feed',    overlayId: 'cam1-overlay',    dotId: 'dot-cam1',    hdrDotId: 'dot-cam1-hdr',    urlKey: 'camera_url'  },
  thermal: { imgId: 'thermal-feed', overlayId: 'thermal-overlay', dotId: 'dot-thermal', hdrDotId: 'dot-thermal-hdr', urlKey: 'thermal_url' },
};
const camState   = { cam1: 'loading', thermal: 'loading' };
const camRetries = { cam1: 0, thermal: 0 };
const CAM_MAX_AUTO = 5;
const CAM_RETRY_MS = 2000;
const _camResetting = new Set();

function _applyFeedState(id, state) {
  camState[id] = state;
  const spec = FEEDS[id]; if (!spec) return;
  const cls = state === 'online' ? 'on' : state === 'loading' ? '' : 'off';
  setDot(spec.dotId,    cls);
  setDot(spec.hdrDotId, cls);
  const overlay = el(spec.overlayId);
  if (overlay) overlay.classList.toggle('hidden', state === 'online');
}

window.camOnline = function (id) {
  if (!FEEDS[id]) return;
  camRetries[id] = 0;
  _camResetting.delete(id);
  _applyFeedState(id, 'online');
};
if (window._pendingCam) {
  Object.entries(window._pendingCam).forEach(([id, ev]) => {
    if (ev === 'online') window.camOnline(id);
  });
  delete window._pendingCam;
}
window.camError = function (id) {
  if (!FEEDS[id]) return;
  if (_camResetting.has(id)) return;
  camRetries[id] = (camRetries[id] || 0) + 1;
  _applyFeedState(id, 'error');
  if (camRetries[id] <= CAM_MAX_AUTO) {
    // Stagger per feed so they don't all hammer the network at once.
    const order = { cam1: 0, cam2: 1, thermal: 2 }[id] ?? 0;
    const jitter = order * 600 + Math.random() * 400;
    setTimeout(() => window.reconnectCam(id), CAM_RETRY_MS + jitter);
  }
};
window.reconnectCam = function (id) {
  const spec = FEEDS[id]; if (!spec) return;
  const feed = el(spec.imgId); if (!feed) return;
  _camResetting.add(id);
  feed.src = '';
  setTimeout(() => {
    _camResetting.delete(id);
    feed.src = CFG[spec.urlKey];
  }, 400);
};

// ── Fullscreen (unchanged) ─────────────────────────────────────────────────

window.toggleCamFullscreen = function (id) {
  const vp = el(`${id}-viewport`);
  if (!vp) return;
  if (document.fullscreenElement === vp) {
    document.exitFullscreen();
  } else {
    (vp.requestFullscreen ? vp.requestFullscreen()
      : vp.webkitRequestFullscreen ? vp.webkitRequestFullscreen()
      : Promise.reject('fullscreen unsupported'))
      .catch(err => console.warn('Fullscreen request failed:', err));
  }
};
window.exitCamFullscreen = function () {
  if (document.fullscreenElement) document.exitFullscreen();
};

// (View-mode switcher removed — cameras now live in three independent panels.)

// ── Mission state machine ──────────────────────────────────────────────────

const STATES = ['SEARCHING', 'MINE_DETECTED', 'CLEARING_DUST', 'NEUTRALIZING', 'NEUTRALIZED'];
const STATE_LABEL = {
  SEARCHING:     '▶ SEARCHING',
  MINE_DETECTED: '⚠ MINE DETECTED',
  CLEARING_DUST: '≈ CLEARING DUST',
  NEUTRALIZING:  '⚙ NEUTRALIZING',
  NEUTRALIZED:   '✓ NEUTRALIZED',
};

const mission = {
  state: 'SEARCHING',
  log:   [],   // {ts, state, kind, alt_cm, thermal_max, note, snapshot}
  altCm: null,
  thermalMax: null,
  fanOn: false,
  gateOpen: false,
  alertMuted: false,
};

function setMissionState(newState, note) {
  if (!STATES.includes(newState)) return;
  mission.state = newState;
  const badge = el('mission-state-badge');
  badge.textContent      = STATE_LABEL[newState];
  badge.dataset.state    = newState;
  // Alert banner + continuous alarm only in MINE_DETECTED
  const alert = el('mission-alert');
  if (newState === 'MINE_DETECTED') {
    alert.hidden = false;
    startAlarm();
  } else {
    alert.hidden = true;
    stopAlarm();
  }
  // Pulsing red border on every camera viewport while DETECTED
  document.querySelectorAll('.feed-panel .camera-viewport').forEach(vp => {
    vp.classList.toggle('alert-pulse', newState === 'MINE_DETECTED');
  });
  // Re-evaluate button enablement
  updateActionEnable();
  // Log the transition
  addLogEntry({
    kind:  'state',
    note:  `→ ${newState}${note ? ' · ' + note : ''}`,
    state: newState,
  });
}

function updateActionEnable() {
  document.querySelectorAll('.action-card').forEach(card => {
    const enable = card.dataset.enableState || '';
    const states = enable.split(',').map(s => s.trim());
    const ok = states.includes('*') || states.includes(mission.state);
    card.classList.toggle('action-disabled', !ok);
    // Any element marked data-always-enabled stays live regardless of mission
    // state — used for the manual fan/gate overrides that MUST always work.
    card.querySelectorAll('button, input').forEach(b => {
      const inAlwaysBlock = b.closest('[data-always-enabled="true"]');
      b.disabled = !ok && !inAlwaysBlock;
    });
  });
}

// ── Mission log ────────────────────────────────────────────────────────────

function addLogEntry(entry) {
  const e = Object.assign({
    ts:          nowIso(),
    alt_cm:      mission.altCm,
    thermal_max: mission.thermalMax,
    snapshot:    null,  // commit 2+ attaches a snapshot path on key transitions
  }, entry);
  mission.log.push(e);
  renderLog();
}

function renderLog() {
  const filter = el('log-filter').value;
  const container = el('mission-log');
  const rows = mission.log
    .filter(e => !filter || e.kind === filter)
    .slice()
    .reverse()
    .slice(0, 50)
    .map(e => {
      const t = new Date(e.ts);
      const meta = [
        e.alt_cm      != null ? `alt ${e.alt_cm.toFixed(0)} cm`           : null,
        e.thermal_max != null ? `tmax ${e.thermal_max.toFixed(1)}°C`      : null,
      ].filter(Boolean).join(' · ');
      return `
        <div class="log-entry log-${e.kind || 'misc'}">
          <span class="log-time">${fmtClock(t)}</span>
          <span class="log-kind">[${e.kind || 'misc'}]</span>
          <span class="log-note">${escapeHtml(e.note || '')}</span>
          <span class="log-meta">${escapeHtml(meta)}</span>
        </div>`;
    });
  container.innerHTML = rows.join('') || '<div class="log-empty">No events yet.</div>';
}
function escapeHtml(s) { return s.replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]); }

function exportLog(format) {
  if (format === 'json') {
    download('mission.json', 'application/json', JSON.stringify(mission.log, null, 2));
  } else if (format === 'csv') {
    const header = 'ts,kind,state,note,alt_cm,thermal_max,snapshot';
    const rows = mission.log.map(e => [
      e.ts, e.kind, e.state || '', e.note || '', e.alt_cm ?? '', e.thermal_max ?? '', e.snapshot ?? '',
    ].map(v => `"${String(v).replace(/"/g, '""')}"`).join(','));
    download('mission.csv', 'text/csv', [header, ...rows].join('\n'));
  } else if (format === 'zip') {
    alert('ZIP export (with snapshots) lands in commit 7.');
  }
}
function download(name, type, data) {
  const url = URL.createObjectURL(new Blob([data], { type }));
  const a = document.createElement('a');
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ── Altitude gauge + chart ─────────────────────────────────────────────────

const ALT_MAX_CM = 150;
const altHistory = [];        // {t:Date, cm:number}
const ALT_HISTORY_MS = 60000;
let altChart = null;

function initAltChart() {
  const ctx = el('alt-chart').getContext('2d');
  altChart = new Chart(ctx, {
    type: 'line',
    data: { datasets: [{
      label: 'altitude cm',
      data: [],
      borderColor: '#4ea0ff',
      backgroundColor: 'rgba(78,160,255,0.15)',
      borderWidth: 1.5,
      pointRadius: 0,
      tension: 0.25,
      fill: true,
    }] },
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      scales: {
        x: { type: 'time', time: { unit: 'second', displayFormats: { second: 'HH:mm:ss' } },
             ticks: { color: '#6a7988', maxTicksLimit: 4 }, grid: { color: '#1e2730' } },
        y: { min: 0, max: ALT_MAX_CM,
             ticks: { color: '#6a7988' }, grid: { color: '#1e2730' } },
      },
      plugins: { legend: { display: false } },
    },
  });
  // Set initial gauge safe band
  const safe = el('alt-gauge-safe');
  const pctLo = (CFG.safe_alt_min_cm / ALT_MAX_CM) * 100;
  const pctHi = (CFG.safe_alt_max_cm / ALT_MAX_CM) * 100;
  safe.style.bottom = `${pctLo}%`;
  safe.style.height = `${pctHi - pctLo}%`;
  el('alt-gauge-max').textContent = ALT_MAX_CM;
}

function setAltitude(cm) {
  mission.altCm = cm;
  el('alt-cm').textContent = cm.toFixed(0);
  const marker = el('alt-gauge-marker');
  const pct = Math.min(1, Math.max(0, cm / ALT_MAX_CM)) * 100;
  marker.style.bottom = `${pct}%`;

  // Safety badge
  let state = 'ok', text = 'IN SAFE RANGE';
  if (cm < CFG.safe_alt_min_cm) { state = 'bad';  text = 'TOO LOW';  }
  if (cm > CFG.safe_alt_max_cm) { state = 'warn'; text = 'TOO HIGH'; }
  setStag('alt-safety-stag', text, state === 'ok' ? 'normal' : state === 'warn' ? 'warning' : 'critical');

  const now = new Date();
  altHistory.push({ t: now, cm });
  const cutoff = now.getTime() - ALT_HISTORY_MS;
  while (altHistory.length && altHistory[0].t.getTime() < cutoff) altHistory.shift();
  if (altChart) {
    altChart.data.datasets[0].data = altHistory.map(p => ({ x: p.t, y: p.cm }));
    altChart.update('none');
  }
}

// ── Alert sound (WebAudio, looping while MINE_DETECTED) ───────────────────

// Safety-critical default: every fresh page load starts UNMUTED so a mine
// detection is always audible. Operators can still mute mid-session via the
// 🔊 button in the alert banner, but the mute does NOT persist across
// reloads — an earlier "I'll silence it for a minute" click can't leave the
// next operator deaf to an alarm. If a long-running silence is ever needed,
// use the operating system mute instead.
localStorage.removeItem('alertMuted');
mission.alertMuted = false;
console.log('[alarm] starting state: muted =', mission.alertMuted, '(fresh session = unmuted)');

let audioCtx = null;
let alarmTimer = null;      // setInterval id — null when alarm is not playing
let alarmChain = null;      // {osc, gain} currently sounding, so we can hard-stop

function _ensureAudio() {
  try {
    if (!audioCtx) {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    }
    // Chrome suspends the context until a user gesture; resume() is async,
    // so we fire it and return true anyway — if the context is still
    // suspended, the schedule will simply be silent and the next real
    // user click will unlock it. Returning false here (as before) was
    // preventing the alarm from EVER starting for Chrome's first alert.
    if (audioCtx.state === 'suspended') audioCtx.resume().catch(() => {});
    return true;
  } catch (e) {
    console.warn('[alarm] audio context init failed:', e);
    return false;
  }
}

function _playOneBeepPattern() {
  if (!audioCtx) return;
  const t0 = audioCtx.currentTime;
  // Two-tone chirp: 880 Hz + 660 Hz, each 150 ms, 80 ms gap
  [[880, 0.00], [660, 0.23]].forEach(([freq, offset]) => {
    const osc  = audioCtx.createOscillator();
    const gain = audioCtx.createGain();
    osc.type = 'square';
    osc.frequency.value = freq;
    gain.gain.setValueAtTime(0.0001, t0 + offset);
    gain.gain.exponentialRampToValueAtTime(0.25, t0 + offset + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, t0 + offset + 0.17);
    osc.connect(gain).connect(audioCtx.destination);
    osc.start(t0 + offset);
    osc.stop (t0 + offset + 0.19);
    alarmChain = { osc, gain };
  });
}

async function startAlarm() {
  if (mission.alertMuted) { console.log('[alarm] skipped: muted'); return; }
  if (alarmTimer != null) { console.log('[alarm] already running'); return; }
  try {
    if (!audioCtx) {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    }
    // AWAIT the resume() — Chrome's AudioContext.resume() is async. Scheduling
    // oscillators on a still-suspended context produces no sound, which was
    // exactly the "I must mute+unmute to get sound" symptom. By the time we
    // reach _playOneBeepPattern below, the context is really running.
    if (audioCtx.state === 'suspended') {
      await audioCtx.resume();
    }
  } catch (e) {
    console.warn('[alarm] audio resume failed:', e);
  }
  // Re-check in case state changed while awaiting (muted mid-await, etc.)
  if (mission.alertMuted || alarmTimer != null) return;
  console.log('[alarm] starting (audioCtx state =', audioCtx && audioCtx.state, ')');
  _playOneBeepPattern();
  alarmTimer = setInterval(_playOneBeepPattern, 650);
}

function stopAlarm() {
  if (alarmTimer != null) { clearInterval(alarmTimer); alarmTimer = null; }
  if (alarmChain) {
    try { alarmChain.gain.gain.cancelScheduledValues(audioCtx.currentTime); } catch (_) {}
    try { alarmChain.gain.gain.setValueAtTime(0.0001, audioCtx.currentTime); } catch (_) {}
    alarmChain = null;
  }
}

// Prime the audio context on the first user interaction. CRITICAL: this
// function is SYNCHRONOUS (no await) — Chrome's autoplay policy requires
// audio ops to happen in the same call stack as the user gesture. Any
// `await` pushes the real audio schedule to a later microtask, which
// Chrome doesn't consider part of the gesture → context stays suspended →
// silence. The user then has to mute/unmute (which runs SYNCHRONOUSLY from
// its click handler) to actually unlock. This fix is why that workaround
// is no longer needed.
let _audioPrimed = false;
function _primeAudioOnce() {
  if (_audioPrimed) return;
  try {
    if (!audioCtx) {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    }
    // Fire-and-forget resume (no await). AudioContext.resume() is enough
    // to count as "started by a gesture" even if the Promise is still pending.
    if (audioCtx.state === 'suspended') audioCtx.resume().catch(() => {});
    // Short audible confirmation chirp — tells the operator "sound is on now"
    // AND forces Chrome to commit the audio-unlock for real. All synchronous.
    const t0 = audioCtx.currentTime;
    const osc  = audioCtx.createOscillator();
    const gain = audioCtx.createGain();
    osc.type = 'sine';
    osc.frequency.value = 1000;
    gain.gain.setValueAtTime(0.0001, t0);
    gain.gain.exponentialRampToValueAtTime(0.12, t0 + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.12);
    osc.connect(gain).connect(audioCtx.destination);
    osc.start(t0);
    osc.stop(t0 + 0.13);
    _audioPrimed = true;
    console.log('[alarm] audio primed, state =', audioCtx.state);
    const btn = el('hdr-audio-prime');
    if (btn) { btn.textContent = '🔊 sound ready'; btn.classList.add('ready');
               setTimeout(() => { btn.style.display = 'none'; }, 1500); }
  } catch (e) {
    console.warn('[alarm] audio prime failed:', e);
  }
  document.removeEventListener('click',   _primeAudioOnce);
  document.removeEventListener('keydown', _primeAudioOnce);
}
// Three ways the user can prime: the explicit button (preferred), any click
// anywhere, or any keypress. Whichever fires first wins.
el('hdr-audio-prime')?.addEventListener('click', _primeAudioOnce);
document.addEventListener('click',   _primeAudioOnce);
document.addEventListener('keydown', _primeAudioOnce);

// Stop the alarm if the tab is closed / navigated away / minimized for long
// periods. Belt-and-suspenders safety so no audio ever rings "into the void".
window.addEventListener('beforeunload', () => { try { stopAlarm(); } catch (_) {} });
document.addEventListener('visibilitychange', () => {
  if (document.hidden) stopAlarm();
});

// ── Action handlers ────────────────────────────────────────────────────────

let fanTimer = null, gateTimer = null;

function setFan(on, reason) {
  mission.fanOn = on;
  el('fan-state').textContent = on ? 'ON' : 'OFF';
  el('fan-state').className   = on ? 'state-on' : 'state-off';
  addLogEntry({ kind: 'action', note: `Fan ${on ? 'ON' : 'OFF'}${reason ? ' (' + reason + ')' : ''}` });
}
function setGate(open, reason) {
  mission.gateOpen = open;
  el('gate-state').textContent = open ? 'OPEN' : 'CLOSED';
  el('gate-state').className   = open ? 'state-on' : 'state-off';
  addLogEntry({ kind: 'action', note: `Gate ${open ? 'OPEN' : 'CLOSED'}${reason ? ' (' + reason + ')' : ''}` });
}

function clearDust() {
  if (mission.state !== 'MINE_DETECTED' && mission.state !== 'CLEARING_DUST') return;
  if (mission.state === 'MINE_DETECTED') setMissionState('CLEARING_DUST');
  setFan(true, 'clear-dust cycle');
  const secs = CFG.clear_dust_secs;
  let remaining = secs;
  el('fan-countdown').textContent = `· ${remaining}s`;
  if (fanTimer) clearInterval(fanTimer);
  fanTimer = setInterval(() => {
    remaining--;
    el('fan-countdown').textContent = remaining > 0 ? `· ${remaining}s` : '';
    if (remaining <= 0) {
      clearInterval(fanTimer); fanTimer = null;
      setFan(false, 'cycle done');
    }
  }, 1000);
}

function neutralize() {
  if (mission.state !== 'CLEARING_DUST') return;
  setMissionState('NEUTRALIZING');
  setGate(true, 'release');
  const secs = CFG.gate_open_secs;
  let remaining = secs;
  el('gate-countdown').textContent = `· ${remaining}s`;
  if (gateTimer) clearInterval(gateTimer);
  gateTimer = setInterval(() => {
    remaining--;
    el('gate-countdown').textContent = remaining > 0 ? `· ${remaining}s` : '';
    if (remaining <= 0) {
      clearInterval(gateTimer); gateTimer = null;
      setGate(false, 'cycle done');
      setMissionState('NEUTRALIZED');
    }
  }, 1000);
}

function resetMission() {
  if (fanTimer)  { clearInterval(fanTimer);  fanTimer  = null; el('fan-countdown').textContent  = ''; }
  if (gateTimer) { clearInterval(gateTimer); gateTimer = null; el('gate-countdown').textContent = ''; }
  setFan(false, 'reset');
  setGate(false, 'reset');
  setMissionState('SEARCHING', 'mission reset by operator');
}

function stopAll() {
  if (fanTimer)  { clearInterval(fanTimer);  fanTimer  = null; el('fan-countdown').textContent  = ''; }
  if (gateTimer) { clearInterval(gateTimer); gateTimer = null; el('gate-countdown').textContent = ''; }
  setFan(false, 'STOP ALL');
  setGate(false, 'STOP ALL');
  addLogEntry({ kind: 'safety', note: '■ STOP ALL pressed — fan off, gate closed' });
}

// ── Confirm modal ──────────────────────────────────────────────────────────

let _modalResolve = null;
function confirmDialog(title, message) {
  el('modal-title').textContent   = title;
  el('modal-message').textContent = message;
  el('modal-overlay').classList.add('open');
  return new Promise(res => { _modalResolve = res; });
}
el('btn-modal-cancel') ?.addEventListener('click', () => { el('modal-overlay').classList.remove('open'); _modalResolve?.(false); });
el('btn-modal-confirm')?.addEventListener('click', () => { el('modal-overlay').classList.remove('open'); _modalResolve?.(true);  });

// ── Wire up buttons ────────────────────────────────────────────────────────

el('btn-clear-dust') ?.addEventListener('click', clearDust);
el('btn-neutralize') ?.addEventListener('click', async () => {
  const ok = await confirmDialog('Release neutralizer?',
    'This opens the gate for ' + CFG.gate_open_secs + ' seconds. Proceed?');
  if (ok) neutralize();
});
el('btn-reset')      ?.addEventListener('click', resetMission);
el('btn-stop-all')   ?.addEventListener('click', stopAll);
function refreshMuteButton() {
  const btn = el('btn-mute-alert');
  if (btn) {
    btn.classList.toggle('muted', mission.alertMuted);
    btn.textContent = mission.alertMuted ? '🔇' : '🔊';
    btn.title = mission.alertMuted ? 'Alert sound MUTED (click to unmute)'
                                    : 'Alert sound ON (click to mute)';
  }
  const eng = el('eng-mute-state');
  if (eng) eng.textContent = mission.alertMuted ? 'MUTED' : 'ON';
}

// Engineering-panel diagnostic: play the alarm for 3 seconds regardless of
// mission state, so you can verify audio works without needing a real
// detection. Ignores mute (otherwise clicking "test" while muted does nothing
// and looks broken). Also unlocks the AudioContext for subsequent real
// alarms since the click counts as the user gesture Chrome requires.
// Per-node log file list (Engineering panel)
window.refreshNodeLogs = async function () {
  try {
    const r = await fetch('/api/node-logs');
    const d = await r.json();
    const box = el('eng-node-logs');
    if (!box) return;
    if (!d.files || !d.files.length) {
      box.innerHTML = '<div class="footer-note">No log files yet. Logs are created on the first message from each board.</div>';
      return;
    }
    const fmtKB = b => b < 1024 ? b + ' B' : (b/1024).toFixed(1) + ' KB';
    box.innerHTML = '<table class="eng-table"><tbody>' +
      d.files.map(f => `
        <tr>
          <td><code>${f.name}</code></td>
          <td>${fmtKB(f.size)}</td>
          <td><a class="btn btn-sm" href="/api/node-logs/${encodeURIComponent(f.name)}">Download</a></td>
        </tr>`).join('') +
      '</tbody></table>';
  } catch (e) { console.warn('refreshNodeLogs failed', e); }
};
// Load once on boot + whenever Engineering panel is opened
window.refreshNodeLogs();
document.querySelector('.engineering-panel')?.addEventListener('toggle', e => {
  if (e.target.open) refreshNodeLogs();
});

el('btn-test-alarm')?.addEventListener('click', () => {
  const wasMuted = mission.alertMuted;
  mission.alertMuted = false;
  startAlarm();
  setTimeout(() => {
    stopAlarm();
    mission.alertMuted = wasMuted;
    refreshMuteButton();
  }, 3000);
});
el('btn-mute-alert')?.addEventListener('click', () => {
  mission.alertMuted = !mission.alertMuted;
  localStorage.setItem('alertMuted', mission.alertMuted ? '1' : '0');
  refreshMuteButton();
  if (mission.alertMuted) {
    stopAlarm();                                  // silence immediately
  } else if (mission.state === 'MINE_DETECTED') {
    startAlarm();                                 // resume live
  }
});
refreshMuteButton();   // reflect the persisted preference on load

// (The old 'fan-manual' checkbox was replaced by the always-enabled Fan ON/Fan
// OFF buttons; its handler has been removed. A dangling el('fan-manual').addEventListener
// here previously threw a null-reference error that killed every statement
// below it — including connectWS() — which was the real reason the alert
// never fired in the browser despite the server detecting correctly.)

el('log-filter')     ?.addEventListener('change', renderLog);
el('btn-export-json')?.addEventListener('click', () => exportLog('json'));
el('btn-export-csv') ?.addEventListener('click', () => exportLog('csv'));
el('btn-export-zip') ?.addEventListener('click', () => exportLog('zip'));

// Engineering servo
el('eng-servo-slider')?.addEventListener('input', (e) => {
  el('eng-servo-value').textContent = e.target.value + '°';
});

// ── Clock ──────────────────────────────────────────────────────────────────

setInterval(() => { el('clock').textContent = fmtClock(new Date()); }, 1000);
el('clock').textContent = fmtClock(new Date());

// ── Live WebSocket (preferred) with mock fallback ─────────────────────────

let wsConnected = false;
let wsLive = false;              // true after first bus message
let mockTimer = null;

function startMock() {
  if (mockTimer) return;
  let mockT0 = Date.now();
  let mockDetectAt = Date.now() + 12000;
  let mockDetected = false;
  mockTimer = setInterval(() => {
    if (wsLive) return;          // real data is flowing; skip mock
    const t = (Date.now() - mockT0) / 1000;
    const alt = 55 + 18 * Math.sin(t * 0.25) + 5 * Math.sin(t * 1.3);
    setAltitude(alt);
    const base = 24 + 2 * Math.sin(t * 0.5);
    const hot  = base + (mockDetected ? 10 : 4) + Math.random();
    mission.thermalMax = hot;
    el('t-min').textContent = (base - 1).toFixed(1);
    el('t-max').textContent = hot.toFixed(1);
    el('t-avg').textContent = ((base + hot) / 2).toFixed(1);
    const mineCm = mockDetected ? (42 + 3 * Math.sin(t * 2.0)) : (120 + 20 * Math.sin(t * 0.4));
    el('eng-mine-cm').textContent = mineCm.toFixed(0);
    el('eng-mine-overhead').textContent = mockDetected ? '✓' : '—';
    if (!mockDetected && mission.state === 'SEARCHING' && Date.now() >= mockDetectAt) {
      mockDetected = true;
      setMissionState('MINE_DETECTED', 'mock detector fired');
    }
    setDot('dot-drone', 'on');
    setDot('dot-mine',  'on');
  }, 500);
}

function applyBusSnapshot(bus, serverState) {
  wsLive = true;
  // Altitude
  if (bus.drone.altitude_cm != null) setAltitude(bus.drone.altitude_cm);
  // Thermal
  const tstats = bus.drone.thermal || {};
  if (tstats.min != null) el('t-min').textContent = Number(tstats.min).toFixed(1);
  if (tstats.max != null) el('t-max').textContent = Number(tstats.max).toFixed(1);
  if (tstats.avg != null) el('t-avg').textContent = Number(tstats.avg).toFixed(1);
  if (tstats.max != null) mission.thermalMax = Number(tstats.max);
  // Fan + gate state from device echo (not from click)
  el('fan-state').textContent  = bus.drone.fan ? 'ON' : 'OFF';
  el('fan-state').className    = bus.drone.fan ? 'state-on' : 'state-off';
  el('gate-state').textContent = bus.drone.gate_open ? 'OPEN' : 'CLOSED';
  el('gate-state').className   = bus.drone.gate_open ? 'state-on' : 'state-off';
  // Dots: drone/cam/mine online
  setDot('dot-drone',  bus.drone.online ? 'on' : 'off');
  setDot('dot-camera', bus.cam.online   ? 'on' : 'off');
  setDot('dot-mine',   bus.mine.online  ? 'on' : 'off');
  // Engineering mine-sim raw
  if (bus.mine.cm != null) el('eng-mine-cm').textContent = Number(bus.mine.cm).toFixed(0);
  el('eng-mine-overhead').textContent = bus.mine.overhead ? '✓' : '—';
  // Engineering: per-board table
  const tbody = el('eng-boards-body');
  const rows = [];
  for (const [name, b] of Object.entries({drone: bus.drone, cam: bus.cam, mine: bus.mine})) {
    rows.push(`<tr>
      <td>${name}</td>
      <td>${b.ip ?? '—'}</td>
      <td>${b.rssi ?? '—'}</td>
      <td>${b.heap ?? '—'}</td>
      <td>${b.uptime_s != null ? b.uptime_s + ' s' : '—'}</td>
    </tr>`);
  }
  tbody.innerHTML = rows.join('');
  // MQTT log
  const log = (bus.mqtt && bus.mqtt.last_messages) || [];
  el('eng-mqtt-broker').textContent = bus.mqtt && bus.mqtt.connected
    ? `tcp://127.0.0.1:1883 (connected)` : 'tcp://127.0.0.1:1883 (disconnected)';
  if (log.length) {
    el('eng-mqtt-log').innerHTML = log.slice(-20).reverse().map(m => {
      const t = new Date(m.ts * 1000);
      return `<div>${fmtClock(t)} <span class="mqtt-topic">${m.topic}</span> (${m.len} B) ${escapeHtml(m.preview)}</div>`;
    }).join('');
  }
  // Sync mission state badge if server moved it (debounced detector)
  if (serverState && serverState !== mission.state) {
    setMissionState(serverState, 'from server');
  }
}

function _setWsBadge(state) {
  const b = el('hdr-ws-status'); if (!b) return;
  b.textContent = 'WS: ' + state;
  b.className   = 'hdr-ws-status ws-' + state;
}
function connectWS() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  _setWsBadge('connecting');
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onopen  = () => { wsConnected = true; _setWsBadge('live'); };
  ws.onclose = () => {
    // System-off safety: silence the alarm + hide the banner immediately
    // if we lose the server. Without this, an alarm triggered just before
    // disconnect would ring forever because no state-change message can
    // arrive to stop it.
    wsConnected = false; wsLive = false;
    _setWsBadge('offline');
    stopAlarm();
    const banner = el('mission-alert'); if (banner) banner.hidden = true;
    // Force the state badge to show DISCONNECTED so the operator knows the
    // alarm being off isn't the same as "system says all clear".
    if (mission.state !== 'SEARCHING') {
      mission.state = 'SEARCHING';
      const badge = el('mission-state-badge');
      if (badge) { badge.textContent = '⚠ DISCONNECTED'; badge.dataset.state = 'SEARCHING'; }
    }
    setTimeout(connectWS, 2000);
  };
  ws.onerror = () => { /* onclose will follow */ };
  ws.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === 'bus' || msg.type === 'bootstrap') {
        applyBusSnapshot(msg.bus, msg.mission_state);
        if (msg.type === 'bootstrap' && msg.log) {
          mission.log = msg.log.slice();
          renderLog();
        }
      } else if (msg.type === 'mission_state') {
        if (msg.state !== mission.state) setMissionState(msg.state, 'from server');
      } else if (msg.type === 'mission_event') {
        mission.log.push(msg.event);
        renderLog();
      }
    } catch (e) { console.warn('bad ws message', e); }
  };
}

// REST commands — replaces the click-only state transitions. UI reflects
// device-reported state via the WebSocket, not the click.
async function postMission(path, body) {
  try {
    const r = await fetch('/api/mission/' + path, {
      method:  'POST',
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body:    body ? JSON.stringify(body) : undefined,
    });
    return await r.json();
  } catch (e) {
    console.warn('mission command failed', path, e);
    return { ok: false, error: String(e) };
  }
}

// Override local click handlers to use REST when the server is reachable
el('btn-clear-dust').onclick = () => {
  if (wsConnected) postMission('clear-dust'); else clearDust();
};
el('btn-neutralize').onclick = async () => {
  const ok = await confirmDialog('Release neutralizer?',
    'This opens the gate for ' + CFG.gate_open_secs + ' seconds. Proceed?');
  if (!ok) return;
  if (wsConnected) postMission('release'); else neutralize();
};
el('btn-reset').onclick = () => {
  if (wsConnected) postMission('reset'); else resetMission();
};
el('btn-stop-all').onclick = () => {
  if (wsConnected) postMission('stop-all'); else stopAll();
};
// Always-available manual overrides. These bypass the mission state machine
// and talk directly to node1's relay (fan) and servo (gate) via the server.
// Gate angles come from /api/config so operator doesn't need to know numbers.
let _gateAngleOpen = 120, _gateAngleClosed = 30;
fetch('/api/config').then(r => r.json()).then(cfg => {
  if (cfg.gate_angle_open   != null) _gateAngleOpen   = cfg.gate_angle_open;
  if (cfg.gate_angle_closed != null) _gateAngleClosed = cfg.gate_angle_closed;
}).catch(() => {});

el('btn-fan-on') ?.addEventListener('click', () => {
  if (wsConnected) postMission('manual-fan', { on: true });
  else             setFan(true,  'manual button');
});
el('btn-fan-off')?.addEventListener('click', () => {
  if (wsConnected) postMission('manual-fan', { on: false });
  else             setFan(false, 'manual button');
});
el('btn-gate-open') ?.addEventListener('click', () => {
  if (wsConnected) postMission('manual-gate', { angle: _gateAngleOpen });
  else             setGate(true,  'manual button');
});
el('btn-gate-close')?.addEventListener('click', () => {
  if (wsConnected) postMission('manual-gate', { angle: _gateAngleClosed });
  else             setGate(false, 'manual button');
});
el('eng-servo-slider').addEventListener('change', (e) => {
  if (wsConnected) postMission('manual-gate', { angle: Number(e.target.value) });
});

// ── Boot ──────────────────────────────────────────────────────────────────

initAltChart();
addLogEntry({ kind: 'state', note: '→ SEARCHING · dashboard loaded' });
updateActionEnable();
startMock();
connectWS();

el('eng-servo-open').textContent   = 'from .env (GATE_ANGLE_OPEN)';
el('eng-servo-closed').textContent = 'from .env (GATE_ANGLE_CLOSED)';
