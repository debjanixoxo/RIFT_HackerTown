/* PulseMesh UI — canvas renderer, controls, MRI chart, alert console */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const sim = new PulseSim.Sim(7);
  const COL = { ok: '#34d399', gw: '#fbbf24', dying: '#ff8a5c', dead: '#7f1d1d', buf: '#7dd3fc' };
  let mode = 'pulsemesh', clickAction = 'inspect', selected = 0, paused = false, showStandby = true, tickN = 0;

  // ---------- helpers ----------
  const fmt = (v, d) => (+v).toFixed(d);
  function alert(sev, msg) {
    const feed = $('alertFeed'), el = document.createElement('div');
    el.className = 'alert-item sev-' + sev;
    const t = document.createElement('time'); t.textContent = new Date().toLocaleTimeString([], { hour12: false });
    const s = document.createElement('span'); s.textContent = msg;
    el.append(t, s); feed.prepend(el);
    while (feed.children.length > 40) feed.lastChild.remove();
  }
  const flush = () => sim.takeEvents().forEach(e => alert(e.sev, e.msg));
  function refresh() { sim.update(false); flush(); updateUI(); }

  // ---------- canvas ----------
  const cv = $('meshCanvas'), ctx = cv.getContext('2d'), stage = $('canvasStage');
  let W = 0, H = 0, dpr = 1;
  function resize() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    W = stage.clientWidth; H = stage.clientHeight;
    cv.width = W * dpr; cv.height = H * dpr; cv.style.width = W + 'px'; cv.style.height = H + 'px';
  }
  new ResizeObserver(resize).observe(stage); resize();

  function panes() {
    if (mode === 'split') return [{ k: 'pm', x: 0, w: W / 2, t: 'PulseMesh' }, { k: 'rpl', x: W / 2, w: W / 2, t: 'Standard RPL' }];
    return [{ k: mode === 'rpl' ? 'rpl' : 'pm', x: 0, w: W, t: '' }];
  }
  const P = (p, n) => [p.x + p.w * (.03 + .94 * n.x), H * (.04 + .92 * n.y)];

  function draw(time) {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H);
    stage.classList.toggle('is-split', mode === 'split');
    const N = sim.N;
    for (const p of panes()) {
      const R = p.k === 'pm' ? sim.pm.route : sim.rpl.route;
      if (p.t) { ctx.fillStyle = 'rgba(232,238,240,.75)'; ctx.font = '600 12px Inter, sans-serif'; ctx.fillText(p.t, p.x + 14, 20); }
      if (mode === 'split' && p.x) { ctx.strokeStyle = 'rgba(255,255,255,.12)'; ctx.beginPath(); ctx.moveTo(p.x, 8); ctx.lineTo(p.x, H - 8); ctx.stroke(); }
      // standby links
      if (p.k === 'pm' && showStandby) {
        ctx.strokeStyle = 'rgba(251,191,36,.28)'; ctx.lineWidth = 1; ctx.setLineDash([3, 3]); ctx.beginPath();
        for (const u of N) { const s = R.std[u.id]; if (u.gw || s < 0 || !sim.alive(u) || !sim.alive(N[s])) continue; const a = P(p, u), b = P(p, N[s]); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); }
        ctx.stroke(); ctx.setLineDash([]);
      }
      // primary links
      ctx.strokeStyle = p.k === 'pm' ? 'rgba(52,211,153,.55)' : 'rgba(148,163,184,.5)'; ctx.lineWidth = 1.2; ctx.beginPath();
      for (const u of N) { const pr = R.pri[u.id]; if (u.gw || pr < 0 || !sim.alive(u) || !sim.alive(N[pr])) continue; const a = P(p, u), b = P(p, N[pr]); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); }
      ctx.stroke();
      // nodes
      for (const u of N) {
        const [x, y] = P(p, u), st = sim.state(u, p.k);
        if (u.gw) {
          ctx.fillStyle = COL.gw; ctx.shadowColor = COL.gw; ctx.shadowBlur = 12;
          ctx.save(); ctx.translate(x, y); ctx.rotate(Math.PI / 4); ctx.fillRect(-6, -6, 12, 12); ctx.restore(); ctx.shadowBlur = 0; continue;
        }
        if (st === 'dead') { ctx.fillStyle = COL.dead; ctx.beginPath(); ctx.arc(x, y, 2.4, 0, 7); ctx.fill(); continue; }
        if (st === 'buf') { ctx.strokeStyle = COL.buf; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.arc(x, y, 3.4, 0, 7); ctx.stroke(); continue; }
        const r = st === 'dying' ? 3.6 + Math.sin(time / 160) * 1.2 : 3;
        ctx.fillStyle = COL[st]; ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.fill();
        if (u.bridge) { ctx.strokeStyle = 'rgba(255,255,255,.5)'; ctx.lineWidth = 1; ctx.beginPath(); ctx.arc(x, y, 6, 0, 7); ctx.stroke(); }
      }
      // selection ring
      const sn = N[selected]; if (sn) { const [x, y] = P(p, sn); ctx.strokeStyle = '#fff'; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.arc(x, y, 9, 0, 7); ctx.stroke(); }
    }
    requestAnimationFrame(draw);
  }

  cv.addEventListener('click', e => {
    const r = cv.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
    let best = -1, bd = 14;
    for (const p of panes()) for (const u of sim.N) { const [x, y] = P(p, u), d = Math.hypot(x - mx, y - my); if (d < bd) { bd = d; best = u.id; } }
    if (best < 0) return;
    selected = best;
    if (clickAction === 'kill') sim.toggleKill(best); else if (clickAction === 'drain') sim.drainNode(best);
    flush(); updateUI();
  });

  // ---------- chart ----------
  function drawChart() {
    const c = $('mriChart'), w = c.clientWidth, h = 130, d = Math.min(window.devicePixelRatio || 1, 2);
    c.width = w * d; c.height = h * d; const x = c.getContext('2d'); x.setTransform(d, 0, 0, d, 0, 0); x.clearRect(0, 0, w, h);
    const L = 30, B = 16, T = 6, hh = sim.hist;
    x.font = '10px JetBrains Mono, monospace'; x.fillStyle = 'rgba(232,238,240,.5)'; x.strokeStyle = 'rgba(255,255,255,.08)'; x.lineWidth = 1;
    for (const v of [0, .5, 1]) { const y = T + (1 - v) * (h - T - B); x.beginPath(); x.moveTo(L, y); x.lineTo(w, y); x.stroke(); x.fillText(v.toFixed(1), 2, y + 3); }
    if (hh.length < 2) return;
    for (const [k, col] of [['rpl', '#e07a5f'], ['pm', '#34d399']]) {
      x.strokeStyle = col; x.lineWidth = 2; x.beginPath();
      hh.forEach((p, i) => { const px = L + (w - L) * i / 89, py = T + (1 - Math.max(0, Math.min(1, p[k]))) * (h - T - B); i ? x.lineTo(px, py) : x.moveTo(px, py); });
      x.stroke();
    }
  }

  // ---------- panels ----------
  function updateUI() {
    const m = sim.m, set = (id, v) => { const el = $(id); if (el) el.textContent = v; };
    set('mriPm', fmt(m.pm.mri, 2)); set('mriRpl', fmt(m.rpl.mri, 2));
    set('pdrPm', fmt(m.pm.pdr * 100, 1) + '%'); set('pdrRpl', fmt(m.rpl.pdr * 100, 1) + '%');
    set('lamPm', fmt(m.pm.lambda, 3)); set('lamRpl', fmt(m.rpl.lambda, 3));
    set('recPm', Math.round(m.pm.rec).toLocaleString() + ' ms'); set('recRpl', Math.round(m.rpl.rec).toLocaleString() + ' ms');
    set('ovhPm', fmt(m.pm.ovh, 1) + ' pkt/m'); set('ovhRpl', fmt(m.rpl.ovh, 1) + ' pkt/m');
    set('batPm', fmt(m.pm.bat, 1) + ' mo'); set('batRpl', fmt(m.rpl.bat, 1) + ' mo');
    set('heroMriPulse', fmt(m.pm.mri, 2)); set('heroMriRpl', fmt(m.rpl.mri, 2)); set('heroLambdaPulse', fmt(m.pm.lambda, 3));
    const sens = sim.N.filter(n => !n.gw), alive = sens.filter(n => sim.alive(n)).length, cut = sens.filter(n => sim.alive(n) && !sim.pm.ok[n.id]).length;
    set('heroAliveCount', alive + ' / 300');
    set('heroStateBadge', cut >= 3 ? `Partitioned · ${cut} sensors cut off` : alive < 300 ? 'Degraded · routing around faults' : 'Nominal · 4 Wards Linked');
    const nk = sens.length - alive; $('killPctLabel').textContent = `${Math.round(nk / 3)}% Killed (${nk} nodes)`;
    $('heroMriPulse').className = 'mini-value ' + (m.pm.mri > .8 ? 'text-emerald' : 'text-amber');
    drawChart(); inspect();
  }

  function inspect() {
    const n = sim.N[selected], k = mode === 'rpl' ? 'rpl' : 'pm', R = sim[k].route, set = (id, v) => $(id).textContent = v;
    const st = sim.state(n, k);
    set('inspId', n.gw ? 'GW-' + (n.ward + 1) : 'N-' + String(n.id).padStart(3, '0'));
    const ps = $('inspStatus'); ps.textContent = { gw: 'GATEWAY', ok: 'ACTIVE', dying: 'DYING-GASP', dead: 'DEAD', buf: 'BUFFERING' }[st]; ps.dataset.state = st;
    set('inspWard', 'Ward ' + (n.ward + 1)); set('inspSoc', Math.round(n.soc) + '%');
    set('inspPri', sim.name(n.gw ? -1 : R.pri[n.id])); set('inspStd', k === 'pm' ? sim.name(n.gw ? -1 : R.std[n.id]) : 'n/a (single parent)');
    const e = !n.gw && R.pri[n.id] >= 0 ? n.nbr.find(x => x.v === R.pri[n.id]) : null; set('inspEtx', e ? fmt(e.etx, 2) : '—');
    set('inspRole', n.gw ? 'Edge gateway' : n.bridge ? 'Ward bridge' : sim[k].load[n.id] > 0 ? `Relay (${sim[k].load[n.id]} downstream)` : 'Leaf sensor');
  }

  // ---------- controls ----------
  document.querySelectorAll('[data-mode]').forEach(b => b.addEventListener('click', () => {
    document.querySelectorAll('[data-mode]').forEach(x => x.classList.toggle('active', x === b)); mode = b.dataset.mode; inspect();
  }));
  document.querySelectorAll('[data-click]').forEach(b => b.addEventListener('click', () => {
    document.querySelectorAll('[data-click]').forEach(x => x.classList.toggle('active', x === b)); clickAction = b.dataset.click;
  }));
  $('toggleStandbyLinks').addEventListener('change', e => showStandby = e.target.checked);
  $('btnPlayPause').addEventListener('click', e => { paused = !paused; e.currentTarget.textContent = paused ? '▶ Resume Tick' : '❚❚ Pause Tick'; });
  const act = fn => () => { fn(); flush(); updateUI(); };
  $('btnFaultBattery').addEventListener('click', act(() => sim.faultBattery()));
  $('btnFaultFlood').addEventListener('click', act(() => sim.faultFlood()));
  $('btnFaultBridge').addEventListener('click', act(() => sim.faultBridge()));
  $('btnInspDrain').addEventListener('click', act(() => sim.drainNode(selected)));
  $('btnInspKill').addEventListener('click', act(() => sim.toggleKill(selected)));
  $('btnClearLog').addEventListener('click', () => $('alertFeed').replaceChildren());
  const slider = $('killSlider');
  slider.addEventListener('input', () => { sim.setKillPct(+slider.value); flush(); updateUI(); });
  $('btnRestoreAll').addEventListener('click', () => { slider.value = 0; sim.heal(); alert('ok', 'Grid healed — all 300 sensors restored, routes recomputed'); flush(); updateUI(); });
  $('btnResetTop').addEventListener('click', () => { slider.value = 0; sim.heal(); sim.hist = []; $('alertFeed').replaceChildren(); alert('info', 'Mesh reset: 300 sensors, 4 gateways, nominal'); updateUI(); });

  function go(id) { $(id).scrollIntoView({ behavior: 'smooth', block: 'start' }); }
  let ramp = null;
  $('btnHeroCompare').addEventListener('click', () => {
    go('simulator'); clearInterval(ramp); slider.value = 0; sim.heal(); alert('warn', 'Stress demo: ramping node-kill 0 → 35%');
    ramp = setInterval(() => { slider.value = Math.min(35, +slider.value + 1); sim.setKillPct(+slider.value); flush(); updateUI(); if (+slider.value >= 35) clearInterval(ramp); }, 220);
  });
  document.querySelectorAll('.trigger-scenario').forEach(b => b.addEventListener('click', () => {
    go('simulator'); setTimeout(() => ({ battery: sim.faultBattery, flood: sim.faultFlood, bridge: sim.faultBridge })[b.dataset.trigger].call(sim) || (flush(), updateUI()), 450);
  }));

  // ---------- pipeline explainer ----------
  const STAGES = {
    sensors: ['IEEE 802.15.4', 'Pipe Sensors — 300 Underground Acoustic & Pressure Nodes', 'Battery-powered sensors wake every 60 s, sample acoustic and pressure anomalies, and send readings toward their ward relays. Target: 12-month battery life.'],
    relays: ['RPL + ETX', 'Mesh Relays — Dual-Parent Battery-Weighted Routing', 'Each node keeps a primary and a standby parent, scored by link quality (ETX) and remaining battery. A failed parent triggers a local switch with no network-wide flooding.'],
    gateway: ['Edge Gateway', 'Edge Gateways — 4 Ward Sinks', 'One gateway per ward collects telemetry, tracks dying-gasp beacons, and forwards data upstream over the city backhaul.'],
    store: ['MQTT / TLS', 'State Store — SQLite Telemetry', 'Gateways publish over MQTT/TLS. Readings, parent changes, and MRI snapshots are stored for the console and for post-incident review.'],
    console: ['WebSocket API', 'MRI Console — Live Health Alerts', 'The console streams PDR, Fiedler λ₂, and recovery time as the Mesh Resilience Index, and alerts the crew before a ward partitions.']
  };
  document.querySelectorAll('.pipe-node').forEach(b => b.addEventListener('click', () => {
    document.querySelectorAll('.pipe-node').forEach(x => x.classList.toggle('active', x === b));
    const s = STAGES[b.dataset.stage]; $('stageProto').textContent = s[0]; $('stageTitle').textContent = s[1]; $('stageDesc').textContent = s[2];
  }));

  // ---------- nav highlight ----------
  const links = [...document.querySelectorAll('.nav-link')];
  const io = new IntersectionObserver(es => es.forEach(e => {
    if (e.isIntersecting) links.forEach(l => l.classList.toggle('active', l.dataset.section === e.target.id));
  }), { rootMargin: '-35% 0px -55% 0px' });
  links.forEach(l => { const s = $(l.dataset.section); if (s) io.observe(s); });

  // ---------- run ----------
  alert('info', 'PulseMesh online · 300 sensors · 4 gateways · MRI monitoring started');
  updateUI(); requestAnimationFrame(draw);
  setInterval(() => { if (paused) return; tickN++; sim.update(true); flush(); updateUI(); }, 1000);
  window.addEventListener('resize', drawChart);
})();
