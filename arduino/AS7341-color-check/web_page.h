// ================= หน้า Web App (HTML + Chart.js) สำหรับ Dual AS7341 =================
const char index_html[] PROGMEM = R"rawliteral(
<!DOCTYPE html>
<html lang="th">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>ESP32-S3 Dual AS7341 10-Channel Spectral Monitor</title>
  <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
  <style>
    * { box-sizing: border-box; }
    body { font-family: 'Segoe UI', Tahoma, sans-serif; margin: 20px; background: #f4f6f9; color: #222; }
    h2 { margin-top: 0; margin-bottom: 12px; }
    .controls { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin-bottom: 16px; }
    button { padding: 8px 14px; border: none; border-radius: 6px; background: #007bff; color: #fff; cursor: pointer; font-size: 14px; }
    button.paused { background: #dc3545; }
    button.secondary { background: #6c757d; }
    button.active-mode { background: #198754; font-weight: bold; }
    select { padding: 7px 10px; border-radius: 6px; border: 1px solid #ccc; font-size: 14px; background: #fff; cursor: pointer; }
    .panel { background: #fff; padding: 14px 16px; border-radius: 8px; box-shadow: 0 2px 6px rgba(0,0,0,0.08); margin-bottom: 18px; display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
    .panel-title { font-weight: bold; font-size: 14px; }
    .manual-group { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
    .manual-group.disabled { opacity: 0.45; pointer-events: none; }
    input[type="color"] { width: 42px; height: 34px; border: none; background: none; cursor: pointer; padding: 0; }
    .preset-btn { width: 26px; height: 26px; border-radius: 50%; border: 1px solid #999; padding: 0; }
    .sensor-section { background: #eef1f5; padding: 16px; border-radius: 10px; margin-bottom: 22px; border: 1px solid #dce1e8; }
    .sensor-header { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 12px; }
    .sensor-header h3 { margin: 0; font-size: 18px; }
    .badge { padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: bold; }
    .badge-ok { background: #d1e7dd; color: #0f5132; }
    .badge-err { background: #f8d7da; color: #842029; }
    .badge-warn { background: #fff3cd; color: #664d03; display: none; }
    .badge-info { background: #e2e3e5; color: #41464b; font-weight: normal; }
    .cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(155px, 1fr)); gap: 12px; margin-bottom: 12px; }
    .card { background: #fff; padding: 12px 14px; border-radius: 8px; box-shadow: 0 2px 6px rgba(0,0,0,0.06); }
    .card .label { font-size: 12px; color: #666; }
    .card .val { font-size: 18px; font-weight: bold; margin-top: 4px; }
    .card .val-lux { color: #0d6efd; }
    .card .val-lux.sat { color: #b45309; }
    .swatch { width: 100%; height: 28px; border-radius: 6px; border: 1px solid #ccc; margin-top: 4px; }
    .ch-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(88px, 1fr)); gap: 8px; margin-bottom: 16px; }
    .ch-pill { background: #fff; border-radius: 7px; padding: 7px 8px; text-align: center; box-shadow: 0 1px 4px rgba(0,0,0,0.06); border-top: 4px solid #ccc; }
    .ch-pill .ch-name { font-size: 11px; color: #555; font-weight: 600; }
    .ch-pill .ch-val { font-size: 15px; font-weight: bold; margin-top: 2px; color: #111; }
    .charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: 16px; }
    .chart-box { background: #fff; padding: 14px; border-radius: 8px; box-shadow: 0 2px 6px rgba(0,0,0,0.06); min-width: 0; }
    .chart-wrapper { position: relative; width: 100%; height: 300px; }
  </style>
</head>
<body>
  <h2>Dual AS7341 10-Channel Spectral Monitor (ESP32-S3)</h2>

  <div class="controls">
    <button id="toggleBtn" onclick="togglePause()">Pause</button>
    <label>
      Gain:
      <select id="gainSelect" onchange="updateSensorConfig()">
        <option value="0.5">0.5X</option>
        <option value="1">1X</option>
        <option value="2">2X</option>
        <option value="4">4X</option>
        <option value="8">8X</option>
        <option value="16">16X</option>
        <option value="32">32X</option>
        <option value="64">64X</option>
        <option value="128">128X</option>
        <option value="256">256X (แสงน้อย)</option>
        <option value="512" selected>512X (Default — แสงน้อยมาก)</option>
      </select>
    </label>
    <label>
      Integration:
      <select id="intSelect" onchange="updateSensorConfig()">
        <option value="10">~10 ms (เร็วมาก)</option>
        <option value="29">~29 ms</option>
        <option value="50">~50 ms</option>
        <option value="100">~100 ms</option>
        <option value="200" selected>~200 ms (Default — กล่องทึบแสง)</option>
        <option value="500">~500 ms (แสงน้อยมาก)</option>
      </select>
    </label>
    <label>
      Y-Axis Scale:
      <select id="yScaleSelect" onchange="onYScaleChange(this.value)">
        <option value="auto" selected>Auto (Smooth)</option>
        <option value="50">Fix: 50</option>
        <option value="100">Fix: 100</option>
        <option value="250">Fix: 250</option>
        <option value="500">Fix: 500</option>
        <option value="1000">Fix: 1,000</option>
        <option value="2000">Fix: 2,000</option>
        <option value="4000">Fix: 4,000</option>
        <option value="8000">Fix: 8,000</option>
        <option value="15000">Fix: 15,000</option>
        <option value="25000">Fix: 25,000</option>
        <option value="50000">Fix: 50,000</option>
        <option value="70000">Fix: 70,000 (Max 16-bit)</option>
      </select>
    </label>
    <span id="satInfo" class="badge badge-info">Sat Limit: -</span>
    <span id="wifiInfo" class="badge badge-info">Wi-Fi: -</span>
    <span>API: <a href="/api/data" target="_blank">/api/data</a></span>
  </div>

  <!-- แผงควบคุม RGB LED บนบอร์ด -->
  <div class="panel">
    <span class="panel-title">Onboard RGB LED:</span>
    <button id="btnAuto1" class="active-mode" onclick="setLedMode('auto')">Auto (Sensor 1)</button>
    <button id="btnAuto2" class="secondary" onclick="setLedMode('auto2')">Auto (Sensor 2)</button>
    <button id="btnManual" class="secondary" onclick="setLedMode('manual')">Manual (เลือกสีเอง)</button>

    <div id="manualControls" class="manual-group disabled">
      <input type="color" id="colorPicker" value="#00ff00" oninput="pickColor(this.value)">
      <button class="preset-btn" style="background:#ff0000" title="Red" onclick="setManualRGB(255,0,0)"></button>
      <button class="preset-btn" style="background:#00ff00" title="Green" onclick="setManualRGB(0,255,0)"></button>
      <button class="preset-btn" style="background:#0000ff" title="Blue" onclick="setManualRGB(0,0,255)"></button>
      <button class="preset-btn" style="background:#ffff00" title="Yellow" onclick="setManualRGB(255,255,0)"></button>
      <button class="preset-btn" style="background:#ffffff" title="White" onclick="setManualRGB(255,255,255)"></button>
      <button class="secondary" style="padding:5px 10px; font-size:12px;" onclick="setManualRGB(0,0,0)">ปิดไฟ (Off)</button>
    </div>
  </div>

  <!-- ================= Sensor 1 (GPIO 4, 5) ================= -->
  <div class="sensor-section">
    <div class="sensor-header">
      <h3>Sensor 1 — AS7341 (SDA: 4, SCL: 5)</h3>
      <span id="s1Badge" class="badge badge-ok">Connected</span>
      <span id="s1Sat" class="badge badge-warn">⚠️ ค่าแสงทะลุเพดาน (Saturated)</span>
    </div>
    <div class="cards">
      <div class="card"><div class="label">Estimated Color Preview</div><div id="s1Swatch" class="swatch"></div></div>
      <div class="card"><div class="label">Est. Illuminance (Lux)</div><div id="s1Lux" class="val val-lux">-</div></div>
      <div class="card"><div class="label">Est. RGB (0-255)</div><div id="s1Rgb" class="val">-</div></div>
      <div class="card"><div class="label">Peak Visible Band</div><div id="s1Peak" class="val">-</div></div>
      <div class="card"><div class="label">Clear (Broadband)</div><div id="s1Clear" class="val">-</div></div>
      <div class="card"><div class="label">NIR (910 nm)</div><div id="s1Nir" class="val">-</div></div>
    </div>
    <div id="s1Channels" class="ch-grid"></div>
    <div class="charts">
      <div class="chart-box"><div class="chart-wrapper"><canvas id="s1Bar"></canvas></div></div>
      <div class="chart-box"><div class="chart-wrapper"><canvas id="s1Curve"></canvas></div></div>
    </div>
  </div>

  <!-- ================= Sensor 2 (GPIO 6, 7) ================= -->
  <div class="sensor-section">
    <div class="sensor-header">
      <h3>Sensor 2 — AS7341 (SDA: 6, SCL: 7)</h3>
      <span id="s2Badge" class="badge badge-ok">Connected</span>
      <span id="s2Sat" class="badge badge-warn">⚠️ ค่าแสงทะลุเพดาน (Saturated)</span>
    </div>
    <div class="cards">
      <div class="card"><div class="label">Estimated Color Preview</div><div id="s2Swatch" class="swatch"></div></div>
      <div class="card"><div class="label">Est. Illuminance (Lux)</div><div id="s2Lux" class="val val-lux">-</div></div>
      <div class="card"><div class="label">Est. RGB (0-255)</div><div id="s2Rgb" class="val">-</div></div>
      <div class="card"><div class="label">Peak Visible Band</div><div id="s2Peak" class="val">-</div></div>
      <div class="card"><div class="label">Clear (Broadband)</div><div id="s2Clear" class="val">-</div></div>
      <div class="card"><div class="label">NIR (910 nm)</div><div id="s2Nir" class="val">-</div></div>
    </div>
    <div id="s2Channels" class="ch-grid"></div>
    <div class="charts">
      <div class="chart-box"><div class="chart-wrapper"><canvas id="s2Bar"></canvas></div></div>
      <div class="chart-box"><div class="chart-wrapper"><canvas id="s2Curve"></canvas></div></div>
    </div>
  </div>

  <script>
    let paused = false;
    let currentLedMode = 'auto';
    let lastUserPickTime = 0;
    let lastConfigChangeTime = 0;

    // รายละเอียดทั้ง 10 ช่องของ AS7341
    const ALL_CHANNELS = [
      { key: 'f1',    label: 'F1 (415nm)', nm: 415, color: '#7b2cbf', vis: true },
      { key: 'f2',    label: 'F2 (445nm)', nm: 445, color: '#3a0ca3', vis: true },
      { key: 'f3',    label: 'F3 (480nm)', nm: 480, color: '#0077b6', vis: true },
      { key: 'f4',    label: 'F4 (515nm)', nm: 515, color: '#00b4d8', vis: true },
      { key: 'f5',    label: 'F5 (555nm)', nm: 555, color: '#2dc653', vis: true },
      { key: 'f6',    label: 'F6 (590nm)', nm: 590, color: '#f4c430', vis: true },
      { key: 'f7',    label: 'F7 (630nm)', nm: 630, color: '#f77f00', vis: true },
      { key: 'f8',    label: 'F8 (680nm)', nm: 680, color: '#d62828', vis: true },
      { key: 'clear', label: 'Clear',      nm: null, color: '#6c757d', vis: false },
      { key: 'nir',   label: 'NIR (910nm)', nm: 910, color: '#590d22', vis: false }
    ];

    const BAR_CHANNELS = ALL_CHANNELS;
    const VIS_CHANNELS = ALL_CHANNELS.filter(c => c.vis);

    const Y_LEVELS = [
      { max: 50,    step: 10 },
      { max: 100,   step: 20 },
      { max: 250,   step: 50 },
      { max: 500,   step: 100 },
      { max: 1000,  step: 200 },
      { max: 2000,  step: 500 },
      { max: 4000,  step: 1000 },
      { max: 6000,  step: 1000 },
      { max: 8000,  step: 2000 },
      { max: 10000, step: 2000 },
      { max: 15000, step: 3000 },
      { max: 25000, step: 5000 },
      { max: 50000, step: 10000 },
      { max: 70000, step: 10000 }
    ];

    let yScaleMode = 'auto';
    const SCALE_DOWN_DELAY_MS = 2000;

    function formatLux(luxVal, isSat) {
      const v = Math.max(0, Number(luxVal) || 0);
      let numStr;
      if (v < 10) {
        numStr = v.toFixed(2);
      } else if (v < 100) {
        numStr = v.toFixed(1);
      } else {
        numStr = Math.round(v).toLocaleString();
      }
      return isSat ? `> ${numStr} lx ⚠️` : `${numStr} lx`;
    }

    function buildChannelPills(prefix) {
      const container = document.getElementById(prefix + 'Channels');
      container.innerHTML = ALL_CHANNELS.map(ch => `
        <div class="ch-pill" style="border-top-color: ${ch.color}">
          <div class="ch-name">${ch.label}</div>
          <div id="${prefix}_ch_${ch.key}" class="ch-val">-</div>
        </div>
      `).join('');
    }

    function createSensorView(prefix, labelName) {
      buildChannelPills(prefix);
      const initLevel = Y_LEVELS[4];

      // 1) Bar Chart ครบทั้ง 10 ช่อง (F1..F8, Clear, NIR)
      const barChart = new Chart(document.getElementById(prefix + 'Bar'), {
        type: 'bar',
        data: {
          labels: BAR_CHANNELS.map(c => c.key === 'clear' ? 'Clear' : (c.key === 'nir' ? 'NIR\n910' : `${c.key.toUpperCase()}\n${c.nm}`)),
          datasets: [{
            label: 'Raw Counts',
            data: BAR_CHANNELS.map(() => 0),
            backgroundColor: BAR_CHANNELS.map(c => c.color),
            borderColor: '#222',
            borderWidth: 1,
            borderRadius: 3
          }]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          animation: false,
          plugins: {
            title: { display: true, text: `${labelName} — 10-Channel Raw Intensity (F1–F8, Clear, NIR)`, font: { size: 14 } },
            legend: { display: false }
          },
          scales: {
            x: {
              title: { display: true, text: 'AS7341 Channel / Wavelength (nm)' },
              grid: { color: 'rgba(0,0,0,0.06)' }
            },
            y: {
              min: 0,
              max: initLevel.max,
              title: { display: true, text: 'Raw Counts' },
              grid: { color: 'rgba(0,0,0,0.08)' },
              ticks: { stepSize: initLevel.step, autoSkip: false }
            }
          }
        }
      });

      // 2) Continuous Spectral Curve (380nm - 730nm จาก F1..F8)
      const curveChart = new Chart(document.getElementById(prefix + 'Curve'), {
        type: 'line',
        data: {
          datasets: [
            {
              label: 'Visible Spectrum (F1–F8)',
              data: [{x: 380, y: 0}, ...VIS_CHANNELS.map(c => ({x: c.nm, y: 0})), {x: 730, y: 0}],
              borderColor: '#0d6efd',
              backgroundColor: 'rgba(13, 110, 253, 0.16)',
              borderWidth: 2.2,
              fill: true,
              cubicInterpolationMode: 'monotone',
              tension: 0.35,
              pointRadius: 0
            },
            {
              label: 'Measured Channels',
              type: 'scatter',
              data: VIS_CHANNELS.map(c => ({x: c.nm, y: 0})),
              backgroundColor: VIS_CHANNELS.map(c => c.color),
              borderColor: '#111',
              borderWidth: 1,
              pointRadius: 5.5
            }
          ]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          animation: false,
          plugins: {
            title: { display: true, text: `${labelName} — Visible Spectral Curve (415–680 nm)`, font: { size: 14 } },
            legend: { display: true }
          },
          scales: {
            x: {
              type: 'linear',
              min: 380,
              max: 730,
              title: { display: true, text: 'Wavelength (nm)' },
              grid: { color: 'rgba(0,0,0,0.08)' }
            },
            y: {
              min: 0,
              max: initLevel.max,
              title: { display: true, text: 'Raw Counts' },
              grid: { color: 'rgba(0,0,0,0.08)' },
              ticks: { stepSize: initLevel.step, autoSkip: false }
            }
          }
        }
      });

      return { prefix, barChart, curveChart, levelIdx: 4, lowSinceTime: 0 };
    }

    const views = [
      createSensorView('s1', 'Sensor 1'),
      createSensorView('s2', 'Sensor 2')
    ];

    function getTargetYScale(view, peak) {
      if (yScaleMode !== 'auto') {
        const fixedMax = Number(yScaleMode);
        const found = Y_LEVELS.find(l => l.max === fixedMax);
        return found || { max: fixedMax, step: fixedMax / 5 };
      }

      if (peak > Y_LEVELS[view.levelIdx].max * 0.90) {
        while (view.levelIdx < Y_LEVELS.length - 1 && peak > Y_LEVELS[view.levelIdx].max * 0.90) {
          view.levelIdx++;
        }
        view.lowSinceTime = 0;
        return Y_LEVELS[view.levelIdx];
      }

      if (view.levelIdx > 0 && peak < Y_LEVELS[view.levelIdx - 1].max * 0.70) {
        if (view.lowSinceTime === 0) {
          view.lowSinceTime = Date.now();
        } else if (Date.now() - view.lowSinceTime >= SCALE_DOWN_DELAY_MS) {
          while (view.levelIdx > 0 && peak < Y_LEVELS[view.levelIdx - 1].max * 0.70) {
            view.levelIdx--;
          }
          view.lowSinceTime = 0;
        }
      } else {
        view.lowSinceTime = 0;
      }

      return Y_LEVELS[view.levelIdx];
    }

    function applyYScale(view, yMax, yStep) {
      [view.barChart, view.curveChart].forEach(chart => {
        chart.options.scales.y.max = yMax;
        chart.options.scales.y.ticks.stepSize = yStep;
      });
    }

    function onYScaleChange(val) {
      yScaleMode = val;
      views.forEach(v => {
        v.lowSinceTime = 0;
        if (val !== 'auto') {
          const cfg = getTargetYScale(v, 0);
          applyYScale(v, cfg.max, cfg.step);
          v.barChart.update();
          v.curveChart.update();
        }
      });
    }

    async function updateSensorConfig() {
      lastConfigChangeTime = Date.now();
      const gain = document.getElementById('gainSelect').value;
      const intMs = document.getElementById('intSelect').value;
      await fetch(`/api/config?gain=${gain}&int_ms=${intMs}`);
    }

    function rgbToHex(r, g, b) {
      return '#' + [r, g, b]
        .map(v => Math.max(0, Math.min(255, Number(v) || 0)).toString(16).padStart(2, '0'))
        .join('');
    }

    function togglePause() {
      paused = !paused;
      const btn = document.getElementById('toggleBtn');
      btn.textContent = paused ? 'Resume' : 'Pause';
      btn.classList.toggle('paused', paused);
    }

    function updateLedUI(mode) {
      currentLedMode = mode;
      document.getElementById('btnAuto1').className = (mode === 'auto') ? 'active-mode' : 'secondary';
      document.getElementById('btnAuto2').className = (mode === 'auto2') ? 'active-mode' : 'secondary';
      document.getElementById('btnManual').className = (mode === 'manual') ? 'active-mode' : 'secondary';
      document.getElementById('manualControls').classList.toggle('disabled', mode !== 'manual');
    }

    async function setLedMode(mode) {
      updateLedUI(mode);
      if (mode === 'manual') {
        pickColor(document.getElementById('colorPicker').value);
      } else {
        await fetch(`/api/led?mode=${mode}`);
      }
    }

    function pickColor(hex) {
      const r = parseInt(hex.substr(1, 2), 16);
      const g = parseInt(hex.substr(3, 2), 16);
      const b = parseInt(hex.substr(5, 2), 16);
      setManualRGB(r, g, b);
    }

    async function setManualRGB(r, g, b) {
      lastUserPickTime = Date.now();
      updateLedUI('manual');
      document.getElementById('colorPicker').value = rgbToHex(r, g, b);
      await fetch(`/api/led?mode=manual&r=${r}&g=${g}&b=${b}`);
    }

    function updateSensorSection(view, s) {
      const p = view.prefix;
      const badge = document.getElementById(p + 'Badge');
      const sat = document.getElementById(p + 'Sat');
      const luxEl = document.getElementById(p + 'Lux');
      const raw = s.raw || {};

      if (!s.connected) {
        badge.textContent = '❌ Disconnected (รอเชื่อมต่อใหม่...)';
        badge.className = 'badge badge-err';
        sat.style.display = 'none';
        luxEl.textContent = '-';
        luxEl.classList.remove('sat');
        document.getElementById(p + 'Rgb').textContent = '-';
        document.getElementById(p + 'Peak').textContent = '-';
        document.getElementById(p + 'Clear').textContent = '-';
        document.getElementById(p + 'Nir').textContent = '-';
        document.getElementById(p + 'Swatch').style.backgroundColor = '#e9ecef';
        ALL_CHANNELS.forEach(ch => {
          document.getElementById(`${p}_ch_${ch.key}`).textContent = '-';
        });
      } else {
        badge.textContent = '● Connected';
        badge.className = 'badge badge-ok';
        sat.style.display = s.saturated ? 'inline-block' : 'none';

        luxEl.textContent = formatLux(s.lux, s.saturated);
        luxEl.classList.toggle('sat', Boolean(s.saturated));

        document.getElementById(p + 'Rgb').textContent = `${s.rgb.r}, ${s.rgb.g}, ${s.rgb.b}`;
        document.getElementById(p + 'Clear').textContent = `${raw.clear ?? 0}`;
        document.getElementById(p + 'Nir').textContent = `${raw.nir ?? 0}`;
        document.getElementById(p + 'Swatch').style.backgroundColor = `rgb(${s.rgb.r}, ${s.rgb.g}, ${s.rgb.b})`;

        let bestVis = VIS_CHANNELS[0];
        let bestVal = -1;
        VIS_CHANNELS.forEach(ch => {
          const v = Number(raw[ch.key] || 0);
          if (v > bestVal) {
            bestVal = v;
            bestVis = ch;
          }
        });
        document.getElementById(p + 'Peak').textContent = bestVal > 0 ? `${bestVis.label} (${bestVal})` : '0';

        ALL_CHANNELS.forEach(ch => {
          document.getElementById(`${p}_ch_${ch.key}`).textContent = `${raw[ch.key] ?? 0}`;
        });
      }

      const allVals = BAR_CHANNELS.map(ch => Number(raw[ch.key] || 0));
      const peakAll = Math.max(0, ...allVals);
      const yCfg = getTargetYScale(view, peakAll);
      applyYScale(view, yCfg.max, yCfg.step);

      view.barChart.data.datasets[0].data = allVals;
      view.barChart.update();

      const visPoints = VIS_CHANNELS.map(ch => ({ x: ch.nm, y: Number(raw[ch.key] || 0) }));
      view.curveChart.data.datasets[0].data = [
        { x: 380, y: 0 },
        ...visPoints,
        { x: 730, y: 0 }
      ];
      view.curveChart.data.datasets[1].data = visPoints;
      view.curveChart.update();
    }

    async function fetchData() {
      if (paused) return;
      try {
        const res = await fetch('/api/data');
        const d = await res.json();

        if (d.config) {
          document.getElementById('satInfo').textContent = `Sat Limit: ${d.config.sat_limit}`;
          if (Date.now() - lastConfigChangeTime > 800) {
            const gSel = document.getElementById('gainSelect');
            const iSel = document.getElementById('intSelect');
            if (Number(gSel.value) !== Number(d.config.gain)) gSel.value = String(d.config.gain);
            if (Number(iSel.value) !== Number(d.config.integration_ms)) iSel.value = String(d.config.integration_ms);
          }
        }

        if (d.wifi) {
          document.getElementById('wifiInfo').textContent = `Wi-Fi: ${d.wifi.ssid} (${d.wifi.ip} | ${d.wifi.rssi} dBm)`;
        }

        if (d.led) {
          if (d.led.mode !== currentLedMode) {
            updateLedUI(d.led.mode);
          }
          if (d.led.mode === 'manual' && (Date.now() - lastUserPickTime > 800)) {
            const hex = rgbToHex(d.led.r, d.led.g, d.led.b);
            const picker = document.getElementById('colorPicker');
            if (picker.value.toLowerCase() !== hex.toLowerCase()) {
              picker.value = hex;
            }
          }
        }

        if (d.sensors && d.sensors.length >= 2) {
          updateSensorSection(views[0], d.sensors[0]);
          updateSensorSection(views[1], d.sensors[1]);
        }
      } catch (err) {
        console.error('Fetch error:', err);
      }
    }

    setInterval(fetchData, 300);
    fetchData();
  </script>
</body>
</html>
)rawliteral";
