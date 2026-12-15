const CHANNELS = [
  { key: 'f1', label: 'F1\n415', color: '#7b2cbf' },
  { key: 'f2', label: 'F2\n445', color: '#3a0ca3' },
  { key: 'f3', label: 'F3\n480', color: '#0077b6' },
  { key: 'f4', label: 'F4\n515', color: '#00b4d8' },
  { key: 'f5', label: 'F5\n555', color: '#2dc653' },
  { key: 'f6', label: 'F6\n590', color: '#f4c430' },
  { key: 'f7', label: 'F7\n630', color: '#f77f00' },
  { key: 'f8', label: 'F8\n680', color: '#d62828' },
  { key: 'clear', label: 'Clear', color: '#94a3b8' },
  { key: 'nir', label: 'NIR\n910', color: '#be123c' }
];

const REASON_THAI = {
  matched: 'OK: ขอบบนและขอบล่างตรงกัน (S1 == S2 Matched)',
  mismatch_class: 'NG: สีหรือความสว่างขอบบน != ขอบล่าง (Class Mismatch)',
  sensor_dark: 'NG: มีหลอดไฟดับต่ำกว่าเกณฑ์ (Below Dark Gate)',
  asymmetric_beam: 'NG: สัดส่วนความสว่าง/สีไม่สมมาตร (Asymmetric Beam)',
  low_confidence: 'NG: สเปกตรัมก้ำกึ่งความมั่นใจต่ำ (Low Confidence)',
  ambient_light_leak: '⚠️ ฝากล่องเปิด / แสงภายนอกรั่ว (Ambient Light Leak)',
  waiting_samples: 'ยังไม่มีข้อมูลคลาสดีใน cfg.py — กรุณาปลดล็อกเพื่อเก็บตัวอย่าง'
};

const CLASS_BADGE_COLORS = {
  blue5: '#2563eb',
  white5: '#d97706',
  white2: '#64748b',
  mix: '#9333ea',
  off: '#1e293b',
  ambient_open: '#dc2626',
  untrained: '#475569'
};

let trainingUnlocked = false;
let datasetCache = null;
let lastConfigSync = 0;
let lastReportRunning = false;
const timelineHistory = [];

function initChannelBars(prefix) {
  const wrap = document.getElementById(prefix + 'Bars');
  wrap.innerHTML = CHANNELS.map(ch => {
    const lblHtml = ch.label.replace('\n', '<br>');
    return `
      <div class="ch-col">
        <div id="${prefix}_val_${ch.key}" class="ch-num">0</div>
        <div class="ch-track">
          <div id="${prefix}_bar_${ch.key}" class="ch-fill" style="background:${ch.color}"></div>
        </div>
        <div class="ch-lbl">${lblHtml}</div>
      </div>
    `;
  }).join('');
}

initChannelBars('s1');
initChannelBars('s2');

function showToast(msg, isWarn = false) {
  const el = document.getElementById('toastMsg');
  el.textContent = msg;
  el.style.borderLeftColor = isWarn ? '#ef4444' : '#22c55e';
  el.classList.remove('hidden');
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add('hidden'), 5000);
}

function toggleTrainingLock() {
  trainingUnlocked = !trainingUnlocked;
  const btn = document.getElementById('btnModeLock');
  const bar = document.getElementById('recordToolbar');
  if (trainingUnlocked) {
    btn.textContent = '🔓 Training Mode (คีย์ลัด B/W/D/M/Z ทำงาน)';
    btn.className = 'btn btn-lock unlocked';
    bar.classList.remove('disabled-bar');
  } else {
    btn.textContent = '🔒 Inspection Mode (ล็อกคีย์ลัด)';
    btn.className = 'btn btn-lock locked';
    bar.classList.add('disabled-bar');
  }
}

function toggleDrawer() {
  document.getElementById('rightDrawer').classList.toggle('collapsed');
}

function switchDrawerTab(tab) {
  document.getElementById('tabBtnDataset').classList.toggle('active', tab === 'dataset');
  document.getElementById('tabBtnReports').classList.toggle('active', tab === 'reports');
  document.getElementById('tabDataset').classList.toggle('hidden', tab !== 'dataset');
  document.getElementById('tabReports').classList.toggle('hidden', tab !== 'reports');
  if (tab === 'dataset') loadDataset();
  if (tab === 'reports') syncReportStatus();
}

async function togglePause() {
  const res = await fetch('/api/pause', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  const d = await res.json();
  updatePauseUI(d.paused);
}

function updatePauseUI(paused) {
  const btn = document.getElementById('btnPause');
  btn.textContent = paused ? '▶ Resume' : '⏸ Pause';
  btn.classList.toggle('paused', paused);
}

async function onChangeEspConfig() {
  lastConfigSync = Date.now();
  const gain = Number(document.getElementById('gainSelect').value);
  const int_ms = Number(document.getElementById('intSelect').value);
  const res = await fetch('/api/esp_config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ gain, int_ms })
  });
  if (res.ok) {
    showToast(`ตั้งค่า ESP32 เป็น Gain ${gain}X, Integration ${int_ms}ms สำเร็จ`);
  } else {
    showToast('ส่งคำสั่งตั้งค่าไปที่ ESP32 ไม่สำเร็จ', true);
  }
}

function edgeGlowStyle(predLabel, rgb, lux) {
  if (predLabel === 'off' || lux < 0.06) {
    return { bg: '#1e293b', shadow: 'none' };
  }
  if (predLabel === 'blue5') {
    return { bg: '#3b82f6', shadow: '0 0 18px #3b82f6, 0 0 6px #93c5fd' };
  }
  if (predLabel === 'white5') {
    return { bg: '#fef08a', shadow: '0 0 20px #fde047, 0 0 8px #ffffff' };
  }
  if (predLabel === 'white2') {
    return { bg: '#cbd5e1', shadow: '0 0 9px rgba(203,213,225,0.65)' };
  }
  const c = `rgb(${rgb.r || 180}, ${rgb.g || 180}, ${rgb.b || 180})`;
  return { bg: c, shadow: `0 0 14px ${c}` };
}

function updateSensorBars(prefix, sensorObj) {
  const connEl = document.getElementById(prefix + 'ConnBadge');
  if (!sensorObj || !sensorObj.connected) {
    connEl.textContent = 'Disconnected';
    connEl.className = 'conn-pill conn-err';
    return;
  }
  connEl.textContent = sensorObj.saturated ? '⚠️ Saturated' : '● Connected';
  connEl.className = sensorObj.saturated ? 'conn-pill conn-err' : 'conn-pill conn-ok';

  const chMap = sensorObj.channels || {};
  const vals = CHANNELS.map(c => Number(chMap[c.key] || 0));
  const scaleMax = Math.max(100, ...vals);

  let peakName = '-';
  let peakVal = -1;
  CHANNELS.slice(0, 8).forEach(c => {
    const v = Number(chMap[c.key] || 0);
    if (v > peakVal) {
      peakVal = v;
      peakName = c.key.toUpperCase();
    }
  });

  document.getElementById(prefix + 'SubMeta').textContent =
    `Lux: ${sensorObj.lux.toFixed(2)} lx | Clear: ${chMap.clear ?? 0} | NIR: ${chMap.nir ?? 0} | Peak: ${peakName} (${peakVal})`;

  CHANNELS.forEach(c => {
    const v = Number(chMap[c.key] || 0);
    const pct = Math.max(2, Math.min(100, (v / scaleMax) * 100));
    document.getElementById(`${prefix}_val_${c.key}`).textContent = String(v);
    document.getElementById(`${prefix}_bar_${c.key}`).style.height = `${pct}%`;
  });
}

function pushTimeline(label, confPct) {
  const now = new Date().toLocaleTimeString('th-TH', { hour12: false });
  const prev = timelineHistory[0];
  if (prev && prev.label === label && (Date.now() - prev.ts < 1200)) {
    return;
  }
  timelineHistory.unshift({ label, confPct, time: now, ts: Date.now() });
  if (timelineHistory.length > 18) timelineHistory.pop();

  const strip = document.getElementById('timelineStrip');
  strip.innerHTML = timelineHistory.map(item => {
    const bg = CLASS_BADGE_COLORS[item.label] || '#334155';
    const txt = item.label === 'ambient_open' ? 'BOX OPEN' : item.label.toUpperCase();
    return `<span class="tl-dot" style="background:${bg}">${item.time} ${txt} (${item.confPct.toFixed(0)}%)</span>`;
  }).join('');
}

async function pollLive() {
  try {
    const res = await fetch('/api/live');
    const d = await res.json();

    const dot = document.querySelector('.brand-dot');
    const statusTxt = document.getElementById('espStatusText');
    if (d.esp_online) {
      dot.className = 'brand-dot online';
      const ip = (d.wifi && d.wifi.ip) ? d.wifi.ip : '10.87.1.90';
      const ssid = (d.wifi && d.wifi.ssid) ? d.wifi.ssid : 'Wi-Fi';
      statusTxt.textContent = `ESP32 Online (${ip} • ${ssid})`;
    } else {
      dot.className = 'brand-dot offline';
      statusTxt.textContent = d.esp_error || 'ESP32 Offline';
    }

    updatePauseUI(Boolean(d.paused));

    if (d.config && (Date.now() - lastConfigSync > 1500)) {
      const gSel = document.getElementById('gainSelect');
      const iSel = document.getElementById('intSelect');
      if (String(d.config.gain) && gSel.querySelector(`option[value="${d.config.gain}"]`)) {
        gSel.value = String(d.config.gain);
      }
      if (String(d.config.integration_ms) && iSel.querySelector(`option[value="${d.config.integration_ms}"]`)) {
        iSel.value = String(d.config.integration_ms);
      }
    }

    if (d.counts) {
      let sumAll = 0;
      ['blue5', 'white5', 'white2', 'mix'].forEach(k => {
        const c = d.counts[k] || 0;
        sumAll += c;
        document.getElementById('cnt_' + k).textContent = String(c);
      });
      document.getElementById('badgeTotalSamples').textContent = String(sumAll);
    }

    document.getElementById('btnUndo').disabled = !d.can_undo;

    if (d.session) {
      updateSessionUI(d.session);
    }

    if (d.report_job) {
      if (lastReportRunning && !d.report_job.running) {
        renderChartsGallery(d.report_job);
      }
      lastReportRunning = Boolean(d.report_job.running);
    }

    if (!d.prediction || !d.sensors) return;

    const p = d.prediction;
    const s1 = d.sensors.s1;
    const s2 = d.sensors.s2;

    document.getElementById('ambientBanner').classList.toggle('hidden', !p.ambient_alert);

    const vCard = document.getElementById('verdictCard');
    const vTitle = document.getElementById('verdictLabel');
    vCard.className = 'verdict-card';
    if (p.label === 'blue5') {
      vCard.classList.add('verdict-blue5');
      vTitle.textContent = 'PASS — BLUE 5';
    } else if (p.label === 'white5') {
      vCard.classList.add('verdict-white5');
      vTitle.textContent = 'PASS — WHITE 5';
    } else if (p.label === 'white2') {
      vCard.classList.add('verdict-white2');
      vTitle.textContent = 'PASS — WHITE 2 (DIM)';
    } else if (p.label === 'mix') {
      vCard.classList.add('verdict-mix');
      vTitle.textContent = 'NG — MIX / FAULT';
    } else if (p.label === 'ambient_open') {
      vCard.classList.add('verdict-ambient');
      vTitle.textContent = '⚠️ BOX OPEN!';
    } else {
      vCard.classList.add('verdict-waiting');
      vTitle.textContent = 'UNTRAINED';
    }

    document.getElementById('verdictConf').textContent = `Confidence: ${p.conf_pct.toFixed(1)}%`;
    document.getElementById('verdictRule').textContent = REASON_THAI[p.reason] || p.reason;

    document.getElementById('symMetrics').textContent =
      `Clear Ratio: ${p.clear_ratio.toFixed(2)} | ΔBlue: ${p.blue_diff.toFixed(3)}`;

    // Update USB-C Top & Bottom Visualizer
    const s1Badge = document.getElementById('s1PredBadge');
    s1Badge.textContent = `${p.s1_label} (${p.s1_conf_pct.toFixed(0)}%)`;
    s1Badge.style.background = CLASS_BADGE_COLORS[p.s1_label] || '#334155';
    document.getElementById('s1LuxText').textContent = `${s1.lux.toFixed(2)} lx`;
    document.getElementById('s1RatioText').textContent = `Blue: ${s1.blue_ratio.toFixed(2)}`;

    const s2Badge = document.getElementById('s2PredBadge');
    s2Badge.textContent = `${p.s2_label} (${p.s2_conf_pct.toFixed(0)}%)`;
    s2Badge.style.background = CLASS_BADGE_COLORS[p.s2_label] || '#334155';
    document.getElementById('s2LuxText').textContent = `${s2.lux.toFixed(2)} lx`;
    document.getElementById('s2RatioText').textContent = `Blue: ${s2.blue_ratio.toFixed(2)}`;

    const g1 = edgeGlowStyle(p.s1_label, s1.rgb, s1.lux);
    const topBar = document.getElementById('usbcTopGlow');
    topBar.style.background = g1.bg;
    topBar.style.boxShadow = g1.shadow;

    const g2 = edgeGlowStyle(p.s2_label, s2.rgb, s2.lux);
    const botBar = document.getElementById('usbcBotGlow');
    botBar.style.background = g2.bg;
    botBar.style.boxShadow = g2.shadow;

    updateSensorBars('s1', s1);
    updateSensorBars('s2', s2);

    if (d.esp_online && p.label !== 'untrained') {
      pushTimeline(p.label, p.conf_pct);
    }
  } catch (err) {
    console.error('Live poll error:', err);
  }
}

async function recordSample(clsName) {
  if (!trainingUnlocked) {
    showToast('กรุณากดปุ่ม Unlock Training Mode ด้านบนก่อนบันทึกตัวอย่าง', true);
    return;
  }
  const res = await fetch('/api/record', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ class_name: clsName })
  });
  const d = await res.json();
  if (!res.ok) {
    showToast(d.message || 'บันทึกไม่สำเร็จ', true);
    return;
  }
  let msg = `+ บันทึก ${clsName} สำเร็จ (รวม ${d.new_count} ตัวอย่าง | S1=${d.s1_lux.toFixed(2)}lx, S2=${d.s2_lux.toFixed(2)}lx)`;
  if (d.warnings && d.warnings.length > 0) {
    msg += ` ⚠️ คำเตือน: ${d.warnings[0]}`;
    showToast(msg, true);
  } else {
    showToast(msg, false);
  }
  loadDataset();
}

async function undoLastSample() {
  if (!trainingUnlocked) return;
  const res = await fetch('/api/undo', { method: 'POST' });
  const d = await res.json();
  if (res.ok) {
    showToast(`ยกเลิกตัวอย่างล่าสุดของ '${d.undone_class}' เรียบร้อยแล้ว`);
    loadDataset();
  } else {
    showToast(d.message || 'ไม่สามารถ Undo ได้', true);
  }
}

// Scoped Keyboard Shortcuts (Spacebar = บันทึกสถิติ QC ในโหมดตรวจงาน | B/W/D/M/Z = เก็บตัวอย่างเฉพาะโหมด Training)
window.addEventListener('keydown', (ev) => {
  const tag0 = (ev.target && ev.target.tagName) ? ev.target.tagName.toLowerCase() : '';
  if (tag0 === 'input' || tag0 === 'textarea' || tag0 === 'select') return;
  if (ev.code === 'Space' && !ev.ctrlKey && !ev.altKey && !ev.metaKey) {
    ev.preventDefault();
    logCurrentInspection();
    return;
  }
  if (!trainingUnlocked) return;
  const tag = (ev.target && ev.target.tagName) ? ev.target.tagName.toLowerCase() : '';
  if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
  if (ev.ctrlKey || ev.altKey || ev.metaKey) return;

  const k = ev.key.toUpperCase();
  if (k === 'B') recordSample('blue5');
  else if (k === 'W') recordSample('white5');
  else if (k === 'D') recordSample('white2');
  else if (k === 'M') recordSample('mix');
  else if (k === 'Z') undoLastSample();
});

async function loadDataset() {
  const res = await fetch('/api/dataset');
  const d = await res.json();
  datasetCache = d;

  const cleanBox = document.getElementById('ambientCleanBox');
  if (d.ambient_contaminated_count > 0) {
    document.getElementById('ambLeakCount').textContent = String(d.ambient_contaminated_count);
    cleanBox.classList.remove('hidden');
  } else {
    cleanBox.classList.add('hidden');
  }
  renderDatasetList();
}

function renderDatasetList() {
  if (!datasetCache || !datasetCache.classes) return;
  const filterCls = document.getElementById('dsFilterSelect').value;
  const container = document.getElementById('datasetList');
  const rowsHtml = [];

  ['blue5', 'white5', 'white2', 'mix'].forEach(cls => {
    if (filterCls !== 'all' && filterCls !== cls) return;
    const arr = datasetCache.classes[cls] || [];
    arr.forEach(item => {
      const clsState = item.ambient_leak ? 'ds-leak' : (item.warnings.length > 0 ? 'ds-warn' : '');
      const warnHtml = item.warnings.length > 0
        ? `<div class="ds-warn-txt">⚠️ ${item.warnings[0]}</div>`
        : '';
      rowsHtml.push(`
        <div class="ds-item ${clsState}">
          <div>
            <div>
              <span class="ds-cls-tag tag-${cls}">${cls}[${item.index}]</span>
              <span>S1: <b>${item.s1_lux.toFixed(2)}lx</b> (C=${item.s1_clear}) • S2: <b>${item.s2_lux.toFixed(2)}lx</b> (C=${item.s2_clear})</span>
            </div>
            <div class="ds-metrics">BlueRatio S1=${item.s1_blue.toFixed(2)}, S2=${item.s2_blue.toFixed(2)} | NIR: ${item.s1_nir}/${item.s2_nir}</div>
            ${warnHtml}
          </div>
          <button class="del-btn" title="ลบแถวนี้" onclick="deleteSampleRow('${cls}', ${item.index})">🗑</button>
        </div>
      `);
    });
  });

  container.innerHTML = rowsHtml.length > 0
    ? rowsHtml.join('')
    : '<div style="color:#94a3b8;text-align:center;padding:24px 0;">ยังไม่มีข้อมูลตัวอย่างในหมวดนี้</div>';
}

async function deleteSampleRow(clsName, idx) {
  const res = await fetch('/api/delete_sample', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ class_name: clsName, index: idx })
  });
  if (res.ok) {
    showToast(`ลบแถว ${clsName}[${idx}] และเทรนโมเดลใหม่เรียบร้อย`);
    loadDataset();
  }
}

async function cleanAmbientRows() {
  const res = await fetch('/api/clean_ambient', { method: 'POST' });
  const d = await res.json();
  if (res.ok) {
    showToast(`🧹 ล้างแถวแสงห้องรั่วออกทั้งหมด ${d.total_removed} แถว และเทรนโมเดลใหม่สำเร็จ!`);
    loadDataset();
  }
}

async function triggerGenerateReport() {
  const btn = document.getElementById('btnGenReport');
  btn.disabled = true;
  document.getElementById('reportStatusText').textContent = '⏳ กำลังรัน report.py สร้างกราฟทั้ง 5 แผ่นในเบื้องหลัง...';
  await fetch('/api/generate_report', { method: 'POST' });
  lastReportRunning = true;
  setTimeout(syncReportStatus, 800);
}

async function syncReportStatus() {
  const res = await fetch('/api/report_status');
  const d = await res.json();
  if (d.report_job) {
    renderChartsGallery(d.report_job);
    if (d.report_job.running) {
      setTimeout(syncReportStatus, 1000);
    }
  }
}

function renderChartsGallery(job) {
  const btn = document.getElementById('btnGenReport');
  const note = document.getElementById('reportStatusText');
  const gal = document.getElementById('chartsGallery');

  btn.disabled = Boolean(job.running);
  if (job.running) {
    note.textContent = `⏳ กำลังประมวลผลกราฟ (เริ่มเมื่อ ${job.started_at || '-'})...`;
  } else if (job.last_error) {
    note.textContent = `❌ เกิดข้อผิดพลาด: ${job.last_error}`;
  } else if (job.charts && job.charts.length > 0) {
    note.textContent = `✅ อัปเดตชุดกราฟล่าสุดเมื่อ ${job.finished_at || 'พร้อมแสดงผล'} (คลิกที่รูปเพื่อขยาย)`;
  }

  const charts = job.charts || [];
  gal.innerHTML = charts.map(fname => {
    const url = `/reports/${encodeURIComponent(fname)}?t=${job.finished_at || ''}`;
    return `
      <div class="chart-thumb-card" onclick="openModal('${url}', '${fname}')">
        <img src="${url}" alt="${fname}" loading="lazy">
        <div class="chart-thumb-title">${fname}</div>
      </div>
    `;
  }).join('');
}

function openModal(url, caption) {
  document.getElementById('modalImg').src = url;
  document.getElementById('modalCaption').textContent = caption;
  document.getElementById('imgModal').classList.remove('hidden');
}

function closeModal() {
  document.getElementById('imgModal').classList.add('hidden');
}

// Initial boot
loadDataset();
syncReportStatus();
setInterval(pollLive, 260);
pollLive();


async function logCurrentInspection() {
  const res = await fetch('/api/session/log', { method: 'POST' });
  const d = await res.json();
  if (!res.ok) {
    showToast(d.message || 'บันทึกผลตรวจลงสถิติไม่สำเร็จ', true);
    return;
  }
  updateSessionUI(d.session);
  const e = d.entry;
  showToast(`บันทึกชิ้นที่ #${e.seq}: ${e.result} (${e.verdict.toUpperCase()} • ${e.conf_pct.toFixed(1)}%)`, e.result !== 'OK');
}

async function toggleAutoCount() {
  const res = await fetch('/api/session/toggle_auto', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  const d = await res.json();
  if (res.ok && d.session) {
    updateSessionUI(d.session);
    showToast(d.session.auto_count
      ? 'เปิดโหมด Auto-Count แล้ว (ระบบจะนับอัตโนมัติเมื่อวางชิ้นงานใหม่ในกล่องมืด)'
      : 'ปิดโหมด Auto-Count แล้ว');
  }
}

async function resetSessionStats() {
  if (!confirm('ต้องการรีเซ็ตตัวนับยอดตรวจและล้างประวัติ CSV รอบนี้หรือไม่?')) return;
  const res = await fetch('/api/session/reset', { method: 'POST' });
  const d = await res.json();
  if (res.ok && d.session) {
    updateSessionUI(d.session);
    showToast('รีเซ็ตตัวนับสถิติประจำรอบเรียบร้อย');
  }
}

function updateSessionUI(sess) {
  if (!sess || !sess.stats) return;
  document.getElementById('kpiTotal').textContent = String(sess.stats.total || 0);
  document.getElementById('kpiOk').textContent = String(sess.stats.ok || 0);
  document.getElementById('kpiNg').textContent = String(sess.stats.ng || 0);
  document.getElementById('kpiYield').textContent = `${(sess.yield_pct || 0).toFixed(1)}%`;

  const autoBtn = document.getElementById('btnAutoCount');
  if (sess.auto_count) {
    const stateTag = sess.armed ? 'พร้อมรับชิ้นถัดไป' : 'นับแล้ว (รอถอดชิ้นงาน)';
    autoBtn.textContent = `🤖 Auto-Count: ON (${stateTag})`;
    autoBtn.classList.add('btn-auto-on');
  } else {
    autoBtn.textContent = '🤖 Auto-Count: OFF';
    autoBtn.classList.remove('btn-auto-on');
  }
}
