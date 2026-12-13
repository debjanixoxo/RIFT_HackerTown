/* PulseMesh simulation engine (no dependencies)
   300 sensors · 4 ward gateways · PulseMesh (dual-parent, battery-weighted) vs Standard RPL (single parent, ETX only) */
(function (g) {
  'use strict';
  const rng = s => () => { s = (s + 0x6D2B79F5) >>> 0; let t = s; t = Math.imul(t ^ t >>> 15, t | 1); t ^= t + Math.imul(t ^ t >>> 7, t | 61); return ((t ^ t >>> 14) >>> 0) / 4294967296; };
  // Ward layout (N, E, W, S) + direction of each ward's single-bridge pipe branch
  const WARDS = [
    { cx: .5, cy: .22, dx: 1, dy: 0 }, { cx: .8, cy: .5, dx: 0, dy: 1 },
    { cx: .2, cy: .5, dx: 0, dy: -1 }, { cx: .5, cy: .78, dx: -1, dy: 0 }
  ];

  // Fiedler value (algebraic connectivity) via inverse iteration + conjugate gradient
  function fiedler(m, edges) {
    const adj = Array.from({ length: m }, () => []);
    for (const [a, b] of edges) { adj[a].push(b); adj[b].push(a); }
    const comp = new Int32Array(m).fill(-1), sz = [];
    for (let s = 0; s < m; s++) {
      if (comp[s] >= 0) continue;
      let c = 0; const q = [s]; comp[s] = sz.length;
      while (q.length) { const u = q.pop(); c++; for (const v of adj[u]) if (comp[v] < 0) { comp[v] = sz.length; q.push(v); } }
      sz.push(c);
    }
    const keep = sz.map((c, i) => c >= 3 ? i : -1).filter(i => i >= 0);
    if (keep.length !== 1) return 0; // partitioned (or empty)
    const idx = new Int32Array(m).fill(-1); let k = 0;
    for (let i = 0; i < m; i++) if (comp[i] === keep[0]) idx[i] = k++;
    const A = Array.from({ length: k }, () => []);
    for (let i = 0; i < m; i++) if (idx[i] >= 0) for (const j of adj[i]) A[idx[i]].push(idx[j]);
    const mul = (x, y) => { for (let i = 0; i < k; i++) { let s = A[i].length * x[i]; for (const j of A[i]) s -= x[j]; y[i] = s; } };
    const dot = (a, b) => { let s = 0; for (let i = 0; i < k; i++) s += a[i] * b[i]; return s; };
    const proj = x => { let s = 0; for (let i = 0; i < k; i++) s += x[i]; s /= k; for (let i = 0; i < k; i++) x[i] -= s; };
    const cg = b => {
      const x = new Float64Array(k), r = Float64Array.from(b), p = Float64Array.from(b), Ap = new Float64Array(k);
      let rs = dot(r, r);
      for (let it = 0; it < 150 && rs > 1e-14; it++) {
        mul(p, Ap); const a = rs / dot(p, Ap);
        for (let i = 0; i < k; i++) { x[i] += a * p[i]; r[i] -= a * Ap[i]; }
        const rn = dot(r, r); for (let i = 0; i < k; i++) p[i] = r[i] + rn / rs * p[i]; rs = rn;
      }
      proj(x); return x;
    };
    let x = Float64Array.from({ length: k }, (_, i) => Math.sin(i * 12.9898 + 1.3)); proj(x);
    for (let it = 0; it < 4; it++) { const y = cg(x), nn = Math.sqrt(dot(y, y)) || 1; for (let i = 0; i < k; i++) y[i] /= nn; x = y; }
    const y = new Float64Array(k); mul(x, y);
    return dot(x, y) / dot(x, x);
  }

  class Sim {
    constructor(seed) { this.seed = seed || 7; this.events = []; this.hist = []; this.cyc = { bat: 0, bridge: 0 }; this.build(); }

    build() {
      const R = rng(this.seed), N = [];
      const add = o => { o.id = N.length; o.nbr = []; o.gw = !!o.gw; o.soc0 = o.gw ? 100 : 55 + R() * 45; o.soc = o.soc0; o.manual = false; o.slider = false; o.fade = false; N.push(o); return o; };
      const link = (a, b, r) => {
        if (a.id === b.id || a.nbr.some(e => e.v === b.id)) return;
        const d = Math.hypot(a.x - b.x, a.y - b.y), etx = 1 + (d / r) * .5 + R() * .15;
        a.nbr.push({ v: b.id, etx }); b.nbr.push({ v: a.id, etx });
      };
      this.gws = []; this.bridges = [];
      WARDS.forEach((w, wi) => {
        const gw = add({ gw: true, ward: wi, x: w.cx, y: w.cy }); this.gws.push(gw.id);
        const core = [];
        while (core.length < 58) {
          const a = R() * 6.2832, r = .125 * Math.sqrt(R()), x = w.cx + r * Math.cos(a), y = w.cy + r * Math.sin(a);
          if (core.every(c => Math.hypot(c.x - x, c.y - y) > .02)) core.push(add({ ward: wi, x, y }));
        }
        const px = -w.dy, py = w.dx, bx = w.cx + w.dx * .15, by = w.cy + w.dy * .15;
        const bridge = add({ ward: wi, x: bx, y: by, bridge: true }); this.bridges.push(bridge.id);
        const rows = [[bridge]];
        for (let i = 1; i <= 8; i++) {
          const cx = bx + w.dx * .034 * i, cy = by + w.dy * .034 * i;
          rows.push([-1, 1].map(s => add({ ward: wi, x: cx + px * .011 * s, y: cy + py * .011 * s, spur: true })));
        }
        for (const a of core) { for (const b of core) if (a.id < b.id && Math.hypot(a.x - b.x, a.y - b.y) < .05) link(a, b, .05); if (Math.hypot(a.x - gw.x, a.y - gw.y) < .06) link(a, gw, .06); }
        for (const a of core) if (a.nbr.length < 2) core.filter(b => b !== a).sort((p, q) => Math.hypot(p.x - a.x, p.y - a.y) - Math.hypot(q.x - a.x, q.y - a.y)).slice(0, 2).forEach(b => link(a, b, .05));
        core.slice().sort((p, q) => Math.hypot(p.x - bx, p.y - by) - Math.hypot(q.x - bx, q.y - by)).slice(0, 2).forEach(c => link(bridge, c, .05));
        for (let i = 1; i < rows.length; i++) { rows[i].forEach(a => { rows[i - 1].forEach(b => link(a, b, .05)); rows[i].forEach(b => link(a, b, .05)); }); }
      });
      this.N = N;
      const sensors = N.filter(n => !n.gw).map(n => n.id), r2 = rng(this.seed + 99);
      for (let i = sensors.length - 1; i > 0; i--) { const j = Math.floor(r2() * (i + 1)); [sensors[i], sensors[j]] = [sensors[j], sensors[i]]; }
      this.order = sensors;
      this.prevA = null; this.prevY = null; this.part = [0, 0, 0, 0];
      this.pm = { route: null, rec: 42, storm: 0, lost: 0 };
      this.rpl = { route: null, rec: 1480, storm: 0, timer: 0 };
      this.pm.route = this.route('pm'); this.rpl.route = this.route('rpl');
      this.prevA = Uint8Array.from(N, n => this.alive(n) ? 1 : 0); this.prevY = Uint8Array.from(N, n => this.dying(n) ? 1 : 0);
      this.metrics(); this.l0 = this.m.pm.lambda || 1e-3; this.metrics(); this.hist = [];
    }

    alive(n) { return n.gw || (!n.manual && !n.slider && n.soc > 0); }
    dying(n) { return !n.gw && this.alive(n) && n.soc < 10; }
    name(id) { if (id < 0) return '—'; const n = this.N[id]; return n.gw ? 'GW-' + (n.ward + 1) : 'N-' + String(id).padStart(3, '0'); }
    log(sev, msg) { this.events.push({ sev, msg }); }
    takeEvents() { const e = this.events; this.events = []; return e; }

    // Dijkstra from the 4 gateways; PulseMesh adds a battery penalty and refuses dying relays as parents
    route(mode) {
      const N = this.N, n = N.length, pm = mode === 'pm', dist = new Float32Array(n).fill(Infinity), done = new Uint8Array(n);
      const can = v => N[v].gw || this.alive(N[v]);
      // dying relays stay usable only as a last resort (e.g. a lone bridge)
      const pen = v => pm ? .15 * 100 / Math.max(N[v].soc, 5) + (this.dying(N[v]) ? 25 : 0) : 0;
      this.gws.forEach(g => dist[g] = 0);
      for (;;) {
        let v = -1, b = Infinity;
        for (let i = 0; i < n; i++) if (!done[i] && dist[i] < b) { b = dist[i]; v = i; }
        if (v < 0) break; done[v] = 1;
        if (!can(v)) continue;
        for (const e of N[v].nbr) { const u = e.v; if (N[u].gw || !this.alive(N[u])) continue; const nd = dist[v] + e.etx + pen(v); if (nd < dist[u]) dist[u] = nd; }
      }
      const pri = new Int16Array(n).fill(-1), std = new Int16Array(n).fill(-1);
      for (const u of N) {
        if (u.gw || !this.alive(u) || dist[u.id] === Infinity) continue;
        const c = u.nbr.filter(e => can(e.v) && dist[e.v] < dist[u.id]).map(e => ({ v: e.v, c: dist[e.v] + e.etx + pen(e.v) })).sort((a, b) => a.c - b.c);
        if (c.length) pri[u.id] = c[0].v;
        if (pm) { const s = c.find(x => x.v !== pri[u.id]); if (s) std[u.id] = s.v; }
      }
      return { pri, std, dist };
    }

    okMap(r) {
      const N = this.N, s = new Int8Array(N.length);
      const f = u => { const m = N[u]; if (m.gw || s[u] === 1) return true; if (s[u] > 1) return false; s[u] = 3; const ok = this.alive(m) && r.pri[u] >= 0 && f(r.pri[u]); s[u] = ok ? 1 : 2; return ok; };
      return Uint8Array.from(N, n => f(n.id) ? 1 : 0);
    }

    lam(route, dual) {
      const N = this.N, E = [];
      for (const u of N) {
        if (u.gw || !this.alive(u)) continue;
        const p = route.pri[u.id]; if (p >= 0 && this.alive(N[p])) E.push([u.id, p]);
        if (dual) { const s = route.std[u.id]; if (s >= 0 && this.alive(N[s])) E.push([u.id, s]); }
      }
      for (let i = 0; i < 4; i++) E.push([this.gws[i], this.gws[(i + 1) % 4]]); // inter-gateway backhaul
      const map = new Map();
      return fiedler(0 + (E.forEach(e => e.forEach(v => { if (!map.has(v)) map.set(v, map.size); })), map.size), E.map(e => e.map(v => map.get(v))));
    }

    metrics() {
      const N = this.N, sens = N.filter(n => !n.gw && this.alive(n)), as = sens.length, m = {};
      for (const k of ['pm', 'rpl']) {
        const P = this[k], ok = this.okMap(P.route); P.ok = ok;
        let del = 0; const load = new Float32Array(N.length);
        for (const u of sens) if (ok[u.id]) { del++; let p = P.route.pri[u.id], g = 0; while (p >= 0 && !N[p].gw && g++ < 80) { load[p]++; p = P.route.pri[p]; } }
        if (k === 'pm') del = Math.max(0, del - P.lost);
        P.load = load;
        const lv = Array.from(load).filter(v => v > 0), mean = lv.reduce((a, b) => a + b, 0) / (lv.length || 1), imb = lv.length ? Math.max(...lv) / mean : 1;
        const pdr = as ? del / as * (k === 'pm' ? .997 : .984) : 0;
        const lambda = this.lam(P.route, k === 'pm');
        const ovh = k === 'pm' ? 1.2 + (P.storm > 0 ? .9 : 0) : 4.8 + (P.storm > 0 ? 7.5 : 0);
        const bat = 16 / (1 + .1 * ovh + .02 * imb * (k === 'pm' ? .6 : 1));
        const ln = this.l0 ? Math.min(1, Math.sqrt(lambda / this.l0)) : 1;
        const mri = .4 * pdr + .35 * ln + .25 * (1 - Math.min(1, P.rec / 4000));
        m[k] = { mri, pdr, lambda, rec: P.rec, ovh, bat };
      }
      this.m = m;
    }

    // One simulation step. drain=true on the 1 Hz tick; false for instant refresh after a user action.
    update(drain) {
      const N = this.N;
      if (drain) for (const n of N) if (!n.gw && this.alive(n)) { n.soc -= n.fade ? .9 : .003; if (n.soc <= 0) n.soc = 0; }
      this.detect();
      if (this.rpl.timer > 0 && --this.rpl.timer === 0) this.rpl.route = this.route('rpl');
      this.pm.lost = 0;
      this.metrics();
      if (drain) { if (this.pm.storm > 0) this.pm.storm--; if (this.rpl.storm > 0) this.rpl.storm--; this.hist.push({ pm: this.m.pm.mri, rpl: this.m.rpl.mri }); if (this.hist.length > 90) this.hist.shift(); }
    }

    detect() {
      const N = this.N, nd = [], ng = []; let healed = false;
      for (const n of N) {
        const a = this.alive(n), y = this.dying(n);
        if (this.prevA[n.id] && !a) nd.push(n.id);
        if (a && y && !this.prevY[n.id]) ng.push(n.id);
        if ((!this.prevA[n.id] && a) || (this.prevY[n.id] && !y && a)) healed = true;
      }
      if (!nd.length && !ng.length && !healed) return;
      const old = this.pm.route, oldR = this.rpl.route, kids = (route, set) => N.filter(u => !u.gw && this.alive(u) && set.has(route.pri[u.id]));
      this.pm.route = this.route('pm');
      const gasp = new Set(ng), dead = new Set(nd), silent = nd.filter(i => !this.prevY[i]), silentSet = new Set(silent);
      for (const d of ng) { const kk = kids(old, new Set([d])), mv = kk.filter(u => this.pm.route.pri[u.id] !== d).length; this.log(mv === kk.length ? 'ok' : 'warn', `Dying-gasp from ${this.name(d)} (SoC ${Math.round(this.N[d].soc)}%): ${mv}/${kk.length} children moved to standby parent` + (mv === kk.length ? ' · 0 packets lost' : ' · no alternate path, ward at risk')); }
      for (const d of nd) if (this.prevY[d]) this.log('info', `${this.name(d)} reached 0% and went offline`);
      if (silent.length) {
        const aff = kids(old, silentSet), fail = aff.filter(u => old.std[u.id] < 0 || !this.alive(N[old.std[u.id]]));
        if (aff.length) {
          this.pm.lost = fail.length; this.pm.rec = fail.length ? Math.round(42 + 160 * fail.length / aff.length) : 42; this.pm.storm = 3;
          this.log(fail.length ? 'warn' : 'ok', `PulseMesh: ${silent.length} node(s) down · ${aff.length - fail.length}/${aff.length} children failed over to standby in ${this.pm.rec} ms` + (fail.length ? ` · ${fail.length} needed local repair` : ' · 0 flood packets'));
        }
      }
      if (silent.length) {
        const aff = kids(oldR, silentSet);
        this.rpl.rec = 1350 + Math.round(Math.random() * 300); this.rpl.storm = 4; this.rpl.timer = 3;
        if (aff.length) this.log('crit', `Std RPL: ${aff.length} nodes orphaned · global DIO reconvergence (~${this.rpl.rec} ms) · packets dropped`);
      } else if (healed) { this.rpl.route = this.route('rpl'); }
      // partition watch
      for (let w = 0; w < 4; w++) {
        const iso = N.filter(u => !u.gw && u.ward === w && this.alive(u) && this.pm.route.dist[u.id] === Infinity).length;
        if (iso >= 3 && !this.part[w]) { this.part[w] = 1; this.log('crit', `Ward ${w + 1} partitioned: ${iso} sensors cut off · λ₂ → 0 · buffering alerts, dispatch crew`); }
        else if (iso < 3 && this.part[w]) { this.part[w] = 0; this.log('ok', `Ward ${w + 1} reconnected to its gateway`); }
      }
      this.prevA = Uint8Array.from(N, n => this.alive(n) ? 1 : 0); this.prevY = Uint8Array.from(N, n => this.dying(n) ? 1 : 0);
    }

    state(n, mode) {
      if (n.gw) return 'gw';
      if (!this.alive(n)) return 'dead';
      if (this.dying(n)) return 'dying';
      return (mode === 'rpl' ? this.rpl : this.pm).ok[n.id] ? 'ok' : 'buf';
    }

    // ---- fault injectors ----
    toggleKill(id) { const n = this.N[id]; if (n.gw) return; n.manual = !n.manual; this.log(n.manual ? 'warn' : 'info', `${this.name(id)} ${n.manual ? 'killed manually' : 'restored'}`); this.update(false); }
    drainNode(id) { const n = this.N[id]; if (n.gw || !this.alive(n)) return; n.soc = 8; n.fade = true; this.update(false); }
    setKillPct(p) {
      const k = Math.round(p / 100 * 300); this.N.forEach(n => n.slider = false);
      for (let i = 0; i < k; i++) this.N[this.order[i]].slider = true;
      this.update(false); return k;
    }
    faultBattery() {
      const w = this.cyc.bat++ % 4;
      const relays = this.N.filter(n => !n.gw && !n.bridge && n.ward === w && this.alive(n) && n.soc >= 10).sort((a, b) => this.pm.load[b.id] - this.pm.load[a.id]).slice(0, 4);
      relays.forEach(n => { n.soc = 8; n.fade = true; });
      this.log('warn', `Ward ${w + 1}: ${relays.length} busiest relays dropped below 10% SoC`); this.update(false);
    }
    faultFlood() {
      const w = Math.floor(Math.random() * 4), pool = this.N.filter(n => !n.gw && !n.bridge && n.ward === w && this.alive(n));
      if (!pool.length) return;
      const c = pool[Math.floor(Math.random() * pool.length)];
      pool.sort((a, b) => Math.hypot(a.x - c.x, a.y - c.y) - Math.hypot(b.x - c.x, b.y - c.y)).slice(0, 15).forEach(n => n.manual = true);
      this.log('crit', `Pipe burst in Ward ${w + 1}: 15-node correlated cluster flooded`); this.update(false);
    }
    faultBridge() {
      for (let t = 0; t < 4; t++) {
        const w = this.cyc.bridge++ % 4, b = this.N[this.bridges[w]];
        if (this.alive(b)) { b.manual = true; this.log('crit', `Bridge node ${this.name(b.id)} in Ward ${w + 1} failed`); this.update(false); return; }
      }
    }
    heal() {
      this.N.forEach(n => { n.manual = n.slider = n.fade = false; n.soc = n.soc0; });
      this.pm.rec = 42; this.rpl.rec = 1480; this.pm.storm = this.rpl.storm = 0;
      this.update(false); this.rpl.route = this.route('rpl'); this.update(false);
    }
  }
  g.PulseSim = { Sim, WARDS };
  if (typeof module !== 'undefined') module.exports = g.PulseSim;
})(typeof window !== 'undefined' ? window : globalThis);
