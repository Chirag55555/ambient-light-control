/**
 * app.js — Ambient Light Control UI
 *
 * Responsibilities:
 *  1. Load monitor list & config from /api/monitors and /api/config.
 *  2. Connect WebSocket to /ws/leds and render live LED data on the canvas.
 *  3. Debounce slider changes → POST /api/config.
 *  4. Mode / hardware controls → POST /api/config.
 *  5. Poll /api/status every 2 s for the status bar.
 */

'use strict';

// ═══════════════════════════════════════════════════════════
// Constants & state
// ═══════════════════════════════════════════════════════════

const API = '';           // same origin
const WS_PROTO = location.protocol === 'https:' ? 'wss:' : 'ws:';
const WS_URL = `${WS_PROTO}//${location.host}/ws/leds`;
const DEBOUNCE_MS = 180;  // slider debounce
const GLOW_BLUR   = 18;   // canvas LED glow radius (px)
const LED_SIZE    = 0.6;  // LED segment thickness as a fraction of strip width

/** Current LED layout (updated whenever config changes) */
let ledLayout = { top: 30, bottom: 30, left: 18, right: 18 };

/** Latest LED array received from the WebSocket */
let latestLeds = [];

/** Canvas sizing cache (CSS pixels) */
let canvasW = 0, canvasH = 0;

/** Canvas 2D context */
let ctx = null;

/** WebSocket reference */
let ws = null;

/** Interpolation buffer for smooth rendering */
let displayLeds = [];

// ═══════════════════════════════════════════════════════════
// Bootstrap
// ═══════════════════════════════════════════════════════════

document.addEventListener('DOMContentLoaded', async () => {
  initCanvas();
  await loadMonitors();
  await loadConfig();
  bindControls();
  connectWebSocket();
  pollStatus();
  requestAnimationFrame(renderLoop);
});

// ═══════════════════════════════════════════════════════════
// Config loading
// ═══════════════════════════════════════════════════════════

async function loadConfig() {
  try {
    const cfg = await apiFetch('/api/config');
    applyConfigToUI(cfg);
  } catch (e) {
    console.error('Failed to load config:', e);
  }
}

function applyConfigToUI(cfg) {
  // Sliders
  setSlider('sl-brightness', 'val-brightness', cfg.brightness ?? 1.0,
            v => `${Math.round(v * 100)}%`);
  setSlider('sl-smoothing', 'val-smoothing', cfg.smoothing ?? 0.25,
            v => `${Math.round(v * 100)}%`);
  setSlider('sl-saturation', 'val-saturation', cfg.saturation ?? 1.3,
            v => `${v.toFixed(2)}×`);
  setSlider('sl-speed', 'val-speed', cfg.effect_speed ?? 1.0,
            v => `${v.toFixed(1)}×`);

  // Mode buttons
  setActiveMode(cfg.mode ?? 'screen_sync');

  // Solid colour
  if (Array.isArray(cfg.solid_color) && cfg.solid_color.length === 3) {
    const hex = rgbToHex(...cfg.solid_color);
    document.getElementById('solid-color-picker').value = hex;
  }

  // Output
  const selOutput = document.getElementById('sel-output');
  if (cfg.output_target) selOutput.value = cfg.output_target;
  toggleHardwareRows(cfg.output_target ?? 'simulator');

  if (cfg.wled_ip) document.getElementById('inp-wled-ip').value = cfg.wled_ip;
  if (cfg.serial_port) document.getElementById('inp-serial').value = cfg.serial_port;

  // Monitor (options are already populated by loadMonitors)
  if (cfg.monitor_index !== undefined) {
    const selMon = document.getElementById('sel-monitor');
    const targetVal = String(cfg.monitor_index);
    const hasOption = Array.from(selMon.options).some(o => o.value === targetVal);
    if (hasOption) {
      selMon.value = targetVal;
    } else if (selMon.options.length > 0) {
      selMon.selectedIndex = 0;
    }
  }

  // LED counts
  if (cfg.led_top    !== undefined) document.getElementById('led-top').value    = cfg.led_top;
  if (cfg.led_bottom !== undefined) document.getElementById('led-bottom').value = cfg.led_bottom;
  if (cfg.led_left   !== undefined) document.getElementById('led-left').value   = cfg.led_left;
  if (cfg.led_right  !== undefined) document.getElementById('led-right').value  = cfg.led_right;

  ledLayout = {
    top:    cfg.led_top    ?? 30,
    bottom: cfg.led_bottom ?? 30,
    left:   cfg.led_left   ?? 18,
    right:  cfg.led_right  ?? 18,
  };
}

// ═══════════════════════════════════════════════════════════
// Monitor list
// ═══════════════════════════════════════════════════════════

async function loadMonitors() {
  try {
    const monitors = await apiFetch('/api/monitors');
    if (!Array.isArray(monitors) || monitors.length === 0) return;
    const sel = document.getElementById('sel-monitor');
    sel.innerHTML = '';
    monitors.forEach(m => {
      const opt = document.createElement('option');
      opt.value = String(m.index);
      opt.textContent = `Display ${m.index}  (${m.width}×${m.height})`;
      sel.appendChild(opt);
    });
  } catch (e) {
    console.warn('Could not load monitors:', e);
  }
}

// ═══════════════════════════════════════════════════════════
// Control binding
// ═══════════════════════════════════════════════════════════

function clampIntInput(id, minVal, maxVal, fallback) {
  const el = document.getElementById(id);
  const parsed = parseInt(el.value, 10);
  const clamped = Number.isFinite(parsed)
    ? Math.max(minVal, Math.min(maxVal, parsed))
    : fallback;
  el.value = String(clamped);
  return clamped;
}

function bindControls() {
  // ── Sliders (debounced live updates on input) ──
  bindSlider('sl-brightness', 'val-brightness',
             v => `${Math.round(v * 100)}%`, v => patchConfig({ brightness: v }));
  bindSlider('sl-smoothing', 'val-smoothing',
             v => `${Math.round(v * 100)}%`, v => patchConfig({ smoothing: v }));
  bindSlider('sl-saturation', 'val-saturation',
             v => `${v.toFixed(2)}×`, v => patchConfig({ saturation: v }));
  bindSlider('sl-speed', 'val-speed',
             v => `${v.toFixed(1)}×`, v => patchConfig({ effect_speed: v }));

  // ── Mode buttons ──
  document.getElementById('mode-buttons').addEventListener('click', e => {
    const btn = e.target.closest('.mode-btn');
    if (!btn) return;
    const mode = btn.dataset.mode;
    setActiveMode(mode);
    patchConfig({ mode });
  });

  // ── Solid colour ──
  const picker = document.getElementById('solid-color-picker');
  picker.addEventListener('input', debounce(() => {
    const [r, g, b] = hexToRgb(picker.value);
    patchConfig({ solid_color: [r, g, b] });
  }, DEBOUNCE_MS));

  // ── Output target ──
  document.getElementById('sel-output').addEventListener('change', e => {
    toggleHardwareRows(e.target.value);
  });

  // ── Apply hardware settings ──
  document.getElementById('btn-apply-hw').addEventListener('click', () => {
    const output  = document.getElementById('sel-output').value;
    const wledIp  = document.getElementById('inp-wled-ip').value.trim();
    const serial  = document.getElementById('inp-serial').value.trim();
    const monitor = parseInt(document.getElementById('sel-monitor').value, 10) || 1;
    const ledTop    = clampIntInput('led-top', 1, 300, ledLayout.top);
    const ledBottom = clampIntInput('led-bottom', 1, 300, ledLayout.bottom);
    const ledLeft   = clampIntInput('led-left', 1, 300, ledLayout.left);
    const ledRight  = clampIntInput('led-right', 1, 300, ledLayout.right);

    ledLayout = { top: ledTop, bottom: ledBottom, left: ledLeft, right: ledRight };

    const patch = {
      output_target: output,
      monitor_index: monitor,
      led_top: ledTop,
      led_bottom: ledBottom,
      led_left: ledLeft,
      led_right: ledRight,
    };
    if (wledIp) patch.wled_ip = wledIp;
    if (serial) patch.serial_port = serial;

    patchConfig(patch);
    flashButton(document.getElementById('btn-apply-hw'), 'Applied ✓');
  });
}

// ═══════════════════════════════════════════════════════════
// WebSocket
// ═══════════════════════════════════════════════════════════

function connectWebSocket() {
  const wsChip = document.getElementById('status-ws');

  if (ws) {
    try { ws.close(); } catch (_) {}
  }

  ws = new WebSocket(WS_URL);

  ws.onopen = () => {
    wsChip.textContent = '⬤ Connected';
    wsChip.classList.replace('disconnected', 'connected');
  };

  ws.onmessage = e => {
    try {
      const data = JSON.parse(e.data);
      if (Array.isArray(data.leds)) {
        latestLeds = data.leds;
        if (data.fps !== undefined) {
          document.getElementById('status-fps').textContent = `${data.fps} FPS`;
        }
      }
    } catch (_) {}
  };

  ws.onclose = () => {
    wsChip.textContent = '⬤ Disconnected';
    wsChip.classList.replace('connected', 'disconnected');
    setTimeout(connectWebSocket, 2000);
  };

  ws.onerror = () => {
    try { ws.close(); } catch (_) {}
  };
}

// ═══════════════════════════════════════════════════════════
// Status polling
// ═══════════════════════════════════════════════════════════

function pollStatus() {
  const refresh = async () => {
    try {
      const s = await apiFetch('/api/status');
      document.getElementById('status-leds').textContent = `${s.led_count} LEDs`;
      document.getElementById('status-mode').textContent = formatMode(s.mode);
    } catch (_) {}
  };
  refresh();
  setInterval(refresh, 2000);
}

// ═══════════════════════════════════════════════════════════
// Canvas / LED Renderer
// ═══════════════════════════════════════════════════════════

function initCanvas() {
  const canvas = document.getElementById('led-canvas');
  ctx = canvas.getContext('2d');

  const resize = () => {
    const rect = canvas.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width  = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    canvasW = rect.width;
    canvasH = rect.height;
  };

  resize();
  new ResizeObserver(resize).observe(canvas);
}

function renderLoop() {
  requestAnimationFrame(renderLoop);
  if (!ctx) return;

  // Smooth interpolation toward latest data
  if (latestLeds.length > 0) {
    if (displayLeds.length !== latestLeds.length) {
      displayLeds = latestLeds.map(c => [...c]);
    } else {
      const alpha = 0.35; // local display lerp
      for (let i = 0; i < displayLeds.length; i++) {
        displayLeds[i][0] += alpha * (latestLeds[i][0] - displayLeds[i][0]);
        displayLeds[i][1] += alpha * (latestLeds[i][1] - displayLeds[i][1]);
        displayLeds[i][2] += alpha * (latestLeds[i][2] - displayLeds[i][2]);
      }
    }
  }

  drawFrame(displayLeds);
}

/**
 * Draw the LED frame on the canvas.
 * LED order (from backend): bottom(R→L) → left(B→T) → top(L→R) → right(T→B)
 *
 * @param {Array<[number,number,number]>} leds
 */
function drawFrame(leds) {
  const W = canvasW, H = canvasH;
  if (W === 0 || H === 0) return;

  ctx.clearRect(0, 0, W, H);

  // Dark inner screen region
  const stripW = Math.min(W, H) * 0.065;
  const innerW = W - 2 * stripW;
  const innerH = H - 2 * stripW;
  ctx.fillStyle = '#050507';
  ctx.beginPath();
  ctx.roundRect(stripW, stripW, innerW, innerH, 6);
  ctx.fill();

  const { bottom, left, top, right } = ledLayout;
  const total = bottom + left + top + right;
  if (leds.length < total) return;

  let idx = 0;

  // ── Bottom edge (right → left) ──
  for (let i = 0; i < bottom; i++, idx++) {
    const frac = (i + 0.5) / bottom;
    const x = W - stripW - frac * innerW;
    drawLED(x, H - stripW / 2, innerW / bottom, stripW, leds[idx]);
  }

  // ── Left edge (bottom → top) ──
  for (let i = 0; i < left; i++, idx++) {
    const frac = (i + 0.5) / left;
    const y = H - stripW - frac * innerH;
    drawLED(stripW / 2, y, stripW, innerH / left, leds[idx]);
  }

  // ── Top edge (left → right) ──
  for (let i = 0; i < top; i++, idx++) {
    const frac = (i + 0.5) / top;
    const x = stripW + frac * innerW;
    drawLED(x, stripW / 2, innerW / top, stripW, leds[idx]);
  }

  // ── Right edge (top → bottom) ──
  for (let i = 0; i < right; i++, idx++) {
    const frac = (i + 0.5) / right;
    const y = stripW + frac * innerH;
    drawLED(W - stripW / 2, y, stripW, innerH / right, leds[idx]);
  }
}

/**
 * Draw a single LED segment with a glow effect.
 *
 * @param {number} cx   - Centre X of the LED
 * @param {number} cy   - Centre Y of the LED
 * @param {number} segW - Segment width
 * @param {number} segH - Segment height
 * @param {[number,number,number]} color
 */
function drawLED(cx, cy, segW, segH, color) {
  const [r, g, b] = color.map(v => Math.round(Math.max(0, Math.min(255, v))));
  const cssColor = `rgb(${r},${g},${b})`;
  const alpha = Math.min(1, (r + g + b) / (255 * 1.5));

  if (alpha < 0.01) return; // Skip nearly-black LEDs

  const hw = segW * LED_SIZE * 0.5;
  const hh = segH * LED_SIZE * 0.5;

  // Glow halo
  ctx.save();
  ctx.globalAlpha = alpha * 0.65;
  ctx.shadowColor = cssColor;
  ctx.shadowBlur  = GLOW_BLUR;
  ctx.fillStyle   = cssColor;
  ctx.beginPath();
  ctx.roundRect(cx - hw, cy - hh, hw * 2, hh * 2, 4);
  ctx.fill();
  ctx.restore();

  // Bright core
  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.fillStyle   = cssColor;
  ctx.beginPath();
  const coreW = Math.max(2, hw * 0.7);
  const coreH = Math.max(2, hh * 0.7);
  ctx.roundRect(cx - coreW, cy - coreH, coreW * 2, coreH * 2, 3);
  ctx.fill();
  ctx.restore();
}

// ═══════════════════════════════════════════════════════════
// API helpers
// ═══════════════════════════════════════════════════════════

async function apiFetch(path, options = {}) {
  const res = await fetch(API + path, options);
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json();
}

const _patchTimers = {};
function patchConfig(patch) {
  const key = JSON.stringify(Object.keys(patch).sort());
  clearTimeout(_patchTimers[key]);
  _patchTimers[key] = setTimeout(async () => {
    try {
      await apiFetch('/api/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      });
    } catch (e) {
      console.warn('Config patch failed:', e);
    }
  }, DEBOUNCE_MS);
}

// ═══════════════════════════════════════════════════════════
// UI helpers
// ═══════════════════════════════════════════════════════════

function setSlider(id, valId, value, format) {
  const el = document.getElementById(id);
  const valEl = document.getElementById(valId);
  el.value = value;
  valEl.textContent = format(parseFloat(value));
}

function bindSlider(id, valId, format, onChangeDebounced) {
  const el  = document.getElementById(id);
  const valEl = document.getElementById(valId);
  const handler = debounce(() => {
    const v = parseFloat(el.value);
    valEl.textContent = format(v);
    onChangeDebounced(v);
  }, DEBOUNCE_MS);
  el.addEventListener('input', () => {
    valEl.textContent = format(parseFloat(el.value));
    handler();
  });
}

function setActiveMode(mode) {
  document.querySelectorAll('.mode-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.mode === mode);
  });
  // Show colour picker for solid / breathing
  const showPicker = mode === 'solid' || mode === 'breathing';
  document.getElementById('solid-color-row').classList.toggle('visible', showPicker);
}

function toggleHardwareRows(target) {
  document.getElementById('wled-row').style.display   = target === 'wled_udp' ? '' : 'none';
  document.getElementById('serial-row').style.display = target === 'serial'   ? '' : 'none';
}

function flashButton(btn, msg) {
  const orig = btn.textContent;
  btn.textContent = msg;
  btn.style.background = '#3ddc84';
  setTimeout(() => {
    btn.textContent = orig;
    btn.style.background = '';
  }, 1800);
}

function formatMode(mode) {
  return {
    screen_sync:  'Screen Sync',
    solid:        'Solid',
    breathing:    'Breathing',
    rainbow_wave: 'Rainbow',
    fire:         'Fire',
  }[mode] ?? mode;
}

function debounce(fn, ms) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

function rgbToHex(r, g, b) {
  return '#' + [r, g, b].map(v => v.toString(16).padStart(2, '0')).join('');
}

function hexToRgb(hex) {
  const n = parseInt(hex.replace('#', ''), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
