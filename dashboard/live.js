/* live.js - the Live Simulation tab.
   engine.py calculates the whole simulation first (Baseline and MARL, every hour). This file then replays
   those hourly results step by step, like a control room screen. No values are invented or smoothed:
   every point, card and building value comes from the result that engine.run() returned. */
window.Live = (() => {
const $ = s => document.querySelector(s);
const esc = s => String(s).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const fmt = (x, d = 0) => { const t = Number(x).toLocaleString("en-US", {minimumFractionDigits: d, maximumFractionDigits: d}); return /^-0(\.0+)?$/.test(t) ? t.slice(1) : t.startsWith("-") ? "−" + t.slice(1) : t; };
const C = {base: "#257de0", marl: "#00a884", solar: "#f2a600", gas: "#ec4647", bat: "#6a4ce2", grid: "#7f93ad",
           A: "#257de0", B: "#f47230", Cc: "#00a884", bad: "#e5383b"};
const RATE = 4;                       // simulated hours per second at 1× (7 days ≈ 42 seconds)
const END_PAUSE = 10;                 // seconds the final summary stays on screen before a loop restarts
const T_MIN = 23, T_MAX = 25;

let R = null, n = 0, pos = 0, state = "idle", speed = 1, raf = 0, lastTs = 0, endLeft = 0, visible = true, lastK = -1;
let cum = null;
const view = {temps: "marl", supply: "marl"};
const charts = {};

/* ------------------------------------------------------------ helpers */
function prefix(a) { const o = new Float64Array(a.length); let s = 0; a.forEach((v, i) => { s += v; o[i] = s; }); return o; }
function runMax(a) { const o = new Float64Array(a.length); let m = -Infinity; a.forEach((v, i) => { m = Math.max(m, v); o[i] = m; }); return o; }
function niceTicks(a, b, k) {
  const span = b - a || 1, step0 = span / k, mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => span / s <= k) || mag * 10;
  const out = []; for (let t = Math.ceil(a / step) * step; t <= b + 1e-9; t += step) out.push(+t.toFixed(6)); return out;
}
// change compared with the Baseline: percentage, or the absolute difference when the Baseline is (close to) zero
function delta(b, m, unit = "", d = 0, lowerIsBetter = true) {
  const diff = m - b, pct = Math.abs(b) >= 1 ? 100 * diff / Math.abs(b) : null;
  const usePct = pct !== null && Math.abs(pct) <= 500;
  const same = usePct ? Math.abs(pct) < 0.05 : Math.abs(diff) < 10 ** -d / 2;
  if (same) return `<span class="muted">No change</span>`;
  const good = lowerIsBetter ? diff < 0 : diff > 0;
  const txt = usePct ? `${diff > 0 ? "▲ +" : "▼ −"}${fmt(Math.abs(pct), 1)}%` : `${diff > 0 ? "▲ +" : "▼ −"}${fmt(Math.abs(diff), d)}${unit ? " " + unit : ""}`;
  return `<span class="${good ? "good" : "bad"}">${txt}</span>`;
}

/* ------------------------------------------------------------ cumulative values (for "so far" cards) */
function buildCum() {
  cum = {};
  for (const k of ["baseline", "marl"]) {
    const s = R.series[k];
    cum[k] = {total: prefix(s.total), it: prefix(s.it), cool: prefix(s.cooling), cost: prefix(s.cost), co2: prefix(s.co2),
              gas: prefix(s.gas), peak: runMax(s.total), inr: prefix(s.in_range), missed: prefix(s.missed)};
  }
  cum.planned = prefix(R.series.baseline.training);   // the Baseline runs all AI training as soon as it arrives
}

/* ------------------------------------------------------------ charts (static frame + parts that move) */
function makeChart(sel, cfg) {
  const el = $(sel), ch = {el, cfg};
  ch.ro = new ResizeObserver(() => { build(ch); draw(ch, true); });
  ch.ro.observe(el);
  return ch;
}

function build(ch) {
  const {el} = ch, cfg = ch.cfg();
  const W = el.clientWidth, H = el.clientHeight;
  if (W < 20 || H < 20) { ch.ok = false; ch.W = W; ch.H = H; return; }
  const fs = parseFloat(getComputedStyle(el).fontSize) || 12;
  const P = {l: fs * 3.4, r: fs * 0.6, t: fs * 0.7, b: fs * 1.6};
  const x = i => P.l + (W - P.l - P.r) * i / Math.max(1, n - 1);
  const y = v => P.t + (H - P.t - P.b) * (1 - (v - cfg.ymin) / ((cfg.ymax - cfg.ymin) || 1));
  let g = "";
  // night hours (no solar output), so day and night are easy to see
  let start = -1;
  for (let i = 0; i <= n; i++) {
    const night = i < n && R.solar[i] < 1;
    if (night && start < 0) start = i;
    if (!night && start >= 0) { g += `<rect class="night" x="${Math.max(P.l, x(start - 0.5))}" width="${Math.min(W - P.r, x(i - 0.5)) - Math.max(P.l, x(start - 0.5))}" y="${P.t}" height="${H - P.t - P.b}"/>`; start = -1; }
  }
  if (cfg.band) g += `<rect class="band" x="${P.l}" width="${W - P.l - P.r}" y="${y(cfg.band[1])}" height="${y(cfg.band[0]) - y(cfg.band[1])}"/>`;
  const ticks = cfg.ticks || niceTicks(cfg.ymin, cfg.ymax, H < 160 ? 3 : 4);
  for (const t of ticks) g += `<line class="grid" x1="${P.l}" x2="${W - P.r}" y1="${y(t)}" y2="${y(t)}"/><text class="tk" x="${P.l - fs * 0.4}" y="${y(t) + fs * 0.35}" text-anchor="end">${fmt(t, cfg.tdec || 0)}</text>`;
  R.hour_of_day.forEach((h, i) => {
    if (h !== 7) return;
    g += `<line class="day" x1="${x(i)}" x2="${x(i)}" y1="${P.t}" y2="${H - P.b}"/>`;
    if (x(i) + fs * 3 < W) g += `<text class="tk" x="${x(i) + fs * 0.3}" y="${H - fs * 0.4}">Day ${Math.floor(i / 24) + 1}</text>`;
  });
  if (cfg.hline) g += `<line class="hl" x1="${P.l}" x2="${W - P.r}" y1="${y(cfg.hline.v)}" y2="${y(cfg.hline.v)}"/><text class="tk hlt" x="${W - P.r - 4}" y="${y(cfg.hline.v) - fs * 0.35}" text-anchor="end">${esc(cfg.hline.label)}</text>`;
  if (cfg.bandLabel) g += `<text class="tk bandt" x="${W - P.r - 4}" y="${y(cfg.band[0]) - fs * 0.35}" text-anchor="end">${esc(cfg.bandLabel)}</text>`;
  const parts = cfg.series.map((s, j) => cfg.kind === "stack"
    ? `<path class="ar" data-j="${j}" fill="${s.c}"/>`
    : `<polyline class="ln${s.dash ? " dash" : ""}" data-j="${j}" stroke="${s.c}" style="color:${s.c}" fill="none"/>`).join("");
  el.innerHTML = `<svg width="${W}" height="${H}" role="img" aria-label="${esc(cfg.aria)}">${g}<g class="mv">${parts}</g><g class="viol"></g>
    <line class="now" y1="${P.t}" y2="${H - P.b}"/><circle class="nowdot" r="${fs * 0.28}"/><line class="cross" y1="${P.t}" y2="${H - P.b}" style="display:none"/></svg>`;
  Object.assign(ch, {ok: true, W, H, P, x, y, fs, series: cfg.series, kind: cfg.kind, viol: cfg.viol, svg: el.querySelector("svg"),
    paths: [...el.querySelectorAll(".mv > *")], vg: el.querySelector(".viol"), now: el.querySelector(".now"), dot: el.querySelector(".nowdot"), lastK: -1});
  hoverSetup(ch, cfg);
  const leg = $(cfg.leg);
  const legHTML = cfg.series.map(s => `<span><i style="background:${s.c}${s.dash ? ";height:3px" : ""}"></i>${esc(s.n)}</span>`).join("") + (cfg.legExtra || "");
  if (leg && leg.innerHTML !== legHTML) leg.innerHTML = legHTML;
}

function draw(ch, force = false) {
  if (!R) return;
  if (!ch.ok || ch.el.clientWidth !== ch.W || ch.el.clientHeight !== ch.H) { build(ch); force = true; }   // the panel changed size
  if (!ch.ok) return;
  const k = Math.min(n - 1, Math.floor(pos)), fr = Math.min(1, pos - k);
  const {x, y, series} = ch, cfg = ch.cfg();
  const clamp = v => Math.min(cfg.ymax, Math.max(cfg.ymin, v));
  const at = (v, i) => i < k + 1 ? v[i] : v[k] + (v[Math.min(n - 1, k + 1)] - v[k]) * fr;
  const xs = []; for (let i = 0; i <= k; i++) xs.push(i);
  if (fr > 0 && k < n - 1) xs.push(k + fr);
  const val = (v, xi) => xi === Math.floor(xi) ? v[xi] : at(v, k + 1);
  if (ch.kind === "stack") {
    let base = xs.map(() => 0);
    series.forEach((s, j) => {
      const top = xs.map((xi, m) => base[m] + Math.max(0, val(s.v, xi)));
      const d = "M" + xs.map((xi, m) => `${x(xi).toFixed(1)},${y(clamp(top[m])).toFixed(1)}`).join("L")
              + "L" + xs.slice().reverse().map((xi, m) => `${x(xi).toFixed(1)},${y(clamp(base[xs.length - 1 - m])).toFixed(1)}`).join("L") + "Z";
      ch.paths[j].setAttribute("d", d);
      base = top;
    });
    ch.dot.setAttribute("cx", x(xs[xs.length - 1])); ch.dot.setAttribute("cy", y(clamp(base[base.length - 1])));
  } else {
    series.forEach((s, j) => ch.paths[j].setAttribute("points", xs.map(xi => `${x(xi).toFixed(1)},${y(clamp(val(s.v, xi))).toFixed(1)}`).join(" ")));
    const last = series[series.length - 1];
    ch.dot.setAttribute("cx", x(xs[xs.length - 1])); ch.dot.setAttribute("cy", y(clamp(val(last.v, xs[xs.length - 1]))));
    ch.dot.setAttribute("fill", last.c);
  }
  const nx = x(xs[xs.length - 1]);
  ch.now.setAttribute("x1", nx); ch.now.setAttribute("x2", nx);
  if (ch.viol && (force || k !== ch.lastK)) {          // red markers on hours outside 23–25 °C
    let h = "";
    for (let i = 0; i <= k; i++) series.forEach(s => { if (s.v[i] < T_MIN - 1e-6 || s.v[i] > T_MAX + 1e-6) h += `<circle cx="${x(i).toFixed(1)}" cy="${y(clamp(s.v[i])).toFixed(1)}" r="${ch.fs * 0.3}"/>`; });
    ch.vg.innerHTML = h;
  }
  ch.lastK = k;
}

function hoverSetup(ch, cfg) {
  const tip = $("#tip"), cross = ch.svg.querySelector(".cross");
  ch.svg.addEventListener("pointermove", ev => {
    const r = ch.svg.getBoundingClientRect(), px = ev.clientX - r.left;
    const k = Math.min(n - 1, Math.floor(pos));
    const i = Math.max(0, Math.min(k, Math.round((px - ch.P.l) / (ch.W - ch.P.l - ch.P.r) * (n - 1))));
    cross.setAttribute("x1", ch.x(i)); cross.setAttribute("x2", ch.x(i)); cross.style.display = "";
    const rows = ch.series.map(s => `<div><i style="display:inline-block;width:9px;height:9px;border-radius:2px;background:${s.c};margin-right:6px"></i>${esc(s.n)}: ${fmt(s.v[i], cfg.dec || 0)} ${esc(cfg.unit)}</div>`).join("");
    const tot = ch.kind === "stack" ? `<div><b>Total: ${fmt(ch.series.reduce((a, s) => a + s.v[i], 0))} ${esc(cfg.unit)}</b></div>` : "";
    tip.innerHTML = `<b>${esc(R.labels[i])} · ${fmt(R.outdoor[i], 1)} °C outdoors</b>${rows}${tot}`;
    tip.hidden = false;
    tip.style.left = Math.min(window.innerWidth - tip.offsetWidth - 10, ev.clientX + 14) + "px";
    tip.style.top = Math.max(8, ev.clientY - tip.offsetHeight - 12) + "px";
  });
  ch.svg.addEventListener("pointerleave", () => { tip.hidden = true; cross.style.display = "none"; });
}

function chartConfigs() {
  const B = R.series.baseline, M = R.series.marl, gl = R.params.grid_limit_kw;
  const top = Math.max(...B.total, ...M.total, gl);
  charts.energy = charts.energy || makeChart("#lvEnergy", () => ({
    kind: "line", aria: "Total electricity demand per hour, Baseline and MARL", unit: "kW", leg: "#lvEnergyLeg",
    ymin: 0, ymax: top * 1.1,
    hline: {v: R.params.grid_limit_kw, label: `Grid limit ${fmt(R.params.grid_limit_kw)} kW`},
    series: [{n: "Baseline (fixed rules)", c: C.base, v: R.series.baseline.total}, {n: "MARL (five agents)", c: C.marl, v: R.series.marl.total}],
    legExtra: `<span class="muted">Shaded: night hours (no solar output)</span>`}));
  charts.temps = charts.temps || makeChart("#lvTemps", () => {
    const S = R.series[view.temps], all = ["A", "B", "C"].flatMap(b => [...R.series.baseline["temp_" + b], ...R.series.marl["temp_" + b]]);
    const lo = Math.min(22.5, Math.floor((Math.min(...all) - 0.2) * 2) / 2), hi = Math.max(25.5, Math.ceil((Math.max(...all) + 0.2) * 2) / 2);
    return {kind: "line", aria: `Indoor temperature by building (${view.temps === "marl" ? "MARL" : "Baseline"})`, unit: "°C", dec: 2, tdec: 1, leg: "#lvTempsLeg",
      ymin: lo, ymax: hi, band: [T_MIN, T_MAX], bandLabel: "Safe range 23–25 °C", ticks: niceTicks(lo, hi, 4).filter(t => t % 0.5 === 0),
      series: [{n: "Building A", c: C.A, v: S.temp_A}, {n: "Building B", c: C.B, v: S.temp_B}, {n: "Building C", c: C.Cc, v: S.temp_C}],
      viol: true, legExtra: `<span><i class="vdot"></i>Outside 23–25 °C</span>`};
  });
  charts.supply = charts.supply || makeChart("#lvSupply", () => {
    const S = R.series[view.supply];
    const tot = k => R.series[k].solar_used.map((v, i) => v + R.series[k].battery_out[i] + R.series[k].grid[i] + R.series[k].gas[i]);
    const ymax = Math.max(...tot("baseline"), ...tot("marl"), gl) * 1.1;
    return {kind: "stack", aria: `Electricity supply by source (${view.supply === "marl" ? "MARL" : "Baseline"})`, unit: "kW", leg: "#lvSupplyLeg",
      ymin: 0, ymax, hline: {v: gl, label: `Grid limit ${fmt(gl)} kW`},
      series: [{n: "Solar", c: C.solar, v: S.solar_used}, {n: "Battery discharge", c: C.bat, v: S.battery_out},
               {n: "Grid", c: C.grid, v: S.grid}, {n: "Gas backup", c: C.gas, v: S.gas}]};
  });
  for (const ch of Object.values(charts)) { build(ch); draw(ch, true); }
}

/* ------------------------------------------------------------ campus picture (this hour, MARL) */
function campusSVG() {
  const src = [["solar", "Solar", C.solar], ["grid", "Grid", C.grid], ["bat", "Battery", C.bat], ["gas", "Gas Backup", C.gas]];
  let g = `<line class="bus" x1="20" x2="400" y1="80" y2="80"/>`;
  src.forEach(([id, name, c], i) => {
    const x0 = 8 + i * 102;
    g += `<line class="flow" id="cf_${id}" x1="${x0 + 47}" x2="${x0 + 47}" y1="56" y2="80" stroke="${c}"/>
      <rect class="src" id="cb_${id}" x="${x0}" y="4" width="94" height="52" rx="8" stroke="${c}"/>
      ${id === "bat" ? `<rect x="${x0 + 10}" y="47" width="74" height="4" rx="2" class="track"/><rect id="cbar_bat" x="${x0 + 10}" y="47" width="0" height="4" rx="2" fill="${c}"/>` : ""}
      <text x="${x0 + 47}" y="17" class="sn">${name}</text>
      <text x="${x0 + 47}" y="${id === "bat" ? 31 : 33}" class="sv" id="cv_${id}">–</text>
      <text x="${x0 + 47}" y="${id === "bat" ? 42 : 47}" class="ss" id="cs_${id}"></text>`;
  });
  ["A", "B", "C"].forEach((b, i) => {
    const x0 = 8 + i * 137;
    g += `<line class="flow on" x1="${x0 + 63}" x2="${x0 + 63}" y1="80" y2="100" stroke="#7f93ad"/>
      <rect class="bld" id="bb_${b}" x="${x0}" y="100" width="126" height="94" rx="8"/>
      <text x="${x0 + 10}" y="118" class="bn">Building ${b}</text>
      <text x="${x0 + 116}" y="118" class="bs" id="bst_${b}" text-anchor="end"></text>
      <text x="${x0 + 10}" y="146" class="bt" id="bt_${b}">–</text>
      <text x="${x0 + 10}" y="163" class="bl" id="bsp_${b}"></text>
      <text x="${x0 + 10}" y="178" class="bl" id="bit_${b}"></text>
      <rect x="${x0 + 10}" y="183" width="106" height="5" rx="2.5" class="track"/><rect id="bitb_${b}" x="${x0 + 10}" y="183" width="0" height="5" rx="2.5" fill="#7f93ad"/>`;
  });
  $("#campus").innerHTML = `<svg viewBox="0 0 420 198" preserveAspectRatio="xMidYMid meet" role="img" aria-label="The three buildings and their power sources in the current simulated hour">${g}</svg>`;
}

function setT(id, t) { const e = document.getElementById(id); if (e) e.textContent = t; }

function updateCampus(i) {
  const M = R.series.marl, B = R.series.baseline, p = R.params;
  const flow = (id, kw) => { document.getElementById("cf_" + id).classList.toggle("on", kw > 0.5); document.getElementById("cb_" + id).classList.toggle("on", kw > 0.5); };
  setT("cv_solar", `${fmt(M.solar[i])} kW`); setT("cs_solar", M.solar[i] < 1 ? "Night: no output" : `${fmt(M.solar_used[i])} kW used`); flow("solar", M.solar_used[i]);
  setT("cv_grid", `${fmt(M.grid[i])} kW`); setT("cs_grid", `of ${fmt(p.grid_limit_kw)} kW limit`); flow("grid", M.grid[i]);
  if (p.battery_kwh > 0) {
    const soc = 100 * M.soc[i] / p.battery_kwh;
    setT("cv_bat", `${fmt(soc)}% full`);
    setT("cs_bat", M.battery_out[i] > 0.5 ? `Supplying ${fmt(M.battery_out[i])} kW` : M.battery_in[i] > 0.5 ? `Charging ${fmt(M.battery_in[i])} kW` : "Idle");
    document.getElementById("cbar_bat").setAttribute("width", (78 * Math.max(0, Math.min(1, soc / 100))).toFixed(1));
  } else { setT("cv_bat", "None"); setT("cs_bat", "Not installed"); document.getElementById("cbar_bat").setAttribute("width", 0); }
  flow("bat", M.battery_out[i]);
  setT("cv_gas", M.gas[i] > 0.5 ? `${fmt(M.gas[i])} kW` : "Off"); setT("cs_gas", M.gas[i] > 0.5 ? "Above grid limit" : "Not needed"); flow("gas", M.gas[i]);
  document.getElementById("cb_gas").classList.toggle("alarm", M.gas[i] > 0.5);
  for (const b of ["A", "B", "C"]) {
    const t = M["temp_" + b][i], ok = t >= T_MIN - 1e-6 && t <= T_MAX + 1e-6;
    const cap = R.buildings.find(x => x.key === b).it_capacity_kw, load = M["it_" + b][i] / cap;
    setT("bt_" + b, `${fmt(t, 1)} °C`); document.getElementById("bt_" + b).classList.toggle("hot", !ok);
    setT("bst_" + b, ok ? "In range" : "Out of range"); document.getElementById("bst_" + b).classList.toggle("hot", !ok);
    document.getElementById("bb_" + b).classList.toggle("hot", !ok);
    setT("bsp_" + b, `Set point ${fmt(M["sp_" + b][i], 1)} °C`);
    setT("bit_" + b, `IT load ${fmt(M["it_" + b][i])} kW (${fmt(100 * load)}%)`);
    document.getElementById("bitb_" + b).setAttribute("width", (106 * Math.min(1, load)).toFixed(1));
  }
  // what the five agents did in this hour
  const dTrain = M.training[i] - B.training[i];
  const work = M.delayed[i] > 0.5 ? `delayed ${fmt(M.delayed[i])} kWh of AI training` : dTrain > 0.5 ? `ran ${fmt(dTrain)} kWh of delayed AI training` : "ran AI training as scheduled";
  const bat = p.battery_kwh <= 0 ? "no battery in this scenario" : M.battery_out[i] > 0.5 ? `discharged ${fmt(M.battery_out[i])} kW` : M.battery_in[i] > 0.5 ? `charged ${fmt(M.battery_in[i])} kW` : "kept the battery idle";
  const dd = M.total[i] - B.total[i];
  $("#agents").innerHTML = `
    <li><b>Demand this hour:</b> MARL ${fmt(M.total[i])} kW · Baseline ${fmt(B.total[i])} kW <span class="${Math.abs(dd) < 0.5 ? "muted" : dd < 0 ? "good" : "bad"}">(${Math.abs(dd) < 0.5 ? "same" : (dd < 0 ? "−" : "+") + fmt(Math.abs(dd)) + " kW"})</span></li>
    <li><b>Cooling agents:</b> set points A ${fmt(M.sp_A[i], 1)} · B ${fmt(M.sp_B[i], 1)} · C ${fmt(M.sp_C[i], 1)} °C <span class="muted">(Baseline ${fmt(p.baseline_sp, 1)} °C)</span></li>
    <li><b>Workload agent:</b> ${work}${M.backlog[i] > 0.5 ? ` <span class="muted">(${fmt(M.backlog[i])} kWh waiting)</span>` : ""}</li>
    <li><b>Battery agent:</b> ${bat}</li>`;
}

/* ------------------------------------------------------------ cumulative KPI cards */
function kpiShell() {
  const names = ["Total Energy", "Cooling Energy", "PUE", "Operating Cost", "CO₂ Emissions", "Gas Backup", "Peak Demand", "Safety and AI Training"];
  $("#liveKpis").innerHTML = names.map((t, j) => `<div class="lk" id="lk${j}"><div class="lkt">${t}</div><div class="lkv"></div><div class="lkd"></div></div>`).join("");
}

function updateKpis(k) {
  const b = cum.baseline, m = cum.marl, h = k + 1;
  const set = (j, v, d) => { const e = document.getElementById("lk" + j); e.querySelector(".lkv").innerHTML = v; e.querySelector(".lkd").innerHTML = d; };
  const u = s => `<small>${s}</small>`;
  set(0, `${fmt(m.total[k] / 1000, 1)} ${u("MWh")}`, `Baseline ${fmt(b.total[k] / 1000, 1)} · ${delta(b.total[k], m.total[k], "kWh")}`);
  set(1, `${fmt(m.cool[k] / 1000, 1)} ${u("MWh")}`, `Baseline ${fmt(b.cool[k] / 1000, 1)} · ${delta(b.cool[k], m.cool[k], "kWh")}`);
  const pb = b.total[k] / b.it[k], pm = m.total[k] / m.it[k], dp = pm - pb;
  set(2, `${fmt(pm, 3)}`, `Baseline ${fmt(pb, 3)} · ${Math.abs(dp) < 0.0005 ? `<span class="muted">No change</span>` : `<span class="${dp < 0 ? "good" : "bad"}">${dp < 0 ? "▼ −" : "▲ +"}${fmt(Math.abs(dp), 3)}</span>`}`);
  const sc = b.cost[k] - m.cost[k];
  set(3, `${fmt(m.cost[k])} ${u("AED")}`, `<span class="${sc >= 0 ? "good" : "bad"}">${sc >= 0 ? "Saved" : "Extra cost"} ${fmt(Math.abs(sc))} AED</span> <span class="muted">(${fmt(100 * Math.abs(sc) / Math.max(b.cost[k], 1), 1)}%)</span>`);
  const sco = b.co2[k] - m.co2[k];
  set(4, `${fmt(m.co2[k] / 1000, 2)} ${u("t")}`, `<span class="${sco >= 0 ? "good" : "bad"}">${sco >= 0 ? "Reduced" : "Increased"} ${fmt(Math.abs(sco) / 1000, 2)} t</span> <span class="muted">(${fmt(100 * Math.abs(sco) / Math.max(b.co2[k], 1), 1)}%)</span>`);
  set(5, `${fmt(m.gas[k])} ${u("kWh")}`, `Baseline ${fmt(b.gas[k])} · ${delta(b.gas[k], m.gas[k], "kWh")}`);
  set(6, `${fmt(m.peak[k])} ${u("kW")}`, `Baseline ${fmt(b.peak[k])} · ${delta(b.peak[k], m.peak[k], "kW")}`);
  const inr = x => 100 * x.inr[k] / h, ontime = x => cum.planned[k] > 0.5 ? 100 * (1 - x.missed[k] / cum.planned[k]) : 100;
  set(7, `${fmt(inr(m), 0)}% <small>/</small> ${fmt(ontime(m), 0)}%`,
      `<div class="muted">Hours in 23–25 °C / AI training on time</div>Baseline <span class="${inr(b) < 99.95 ? "bad" : ""}">${fmt(inr(b), 0)}%</span> / <span class="${ontime(b) < 99.95 ? "bad" : ""}">${fmt(ontime(b), 0)}%</span>`);
  document.getElementById("lk7").classList.toggle("warnk", inr(m) < 99.95 || ontime(m) < 99.95);
  setT("kpiSpan", `MARL compared with the Baseline under identical conditions · first ${h} of ${n} hours`);
}

/* ------------------------------------------------------------ status, end summary */
function updateStatus(k) {
  // each simulated day runs from 07:00 to 06:00 the next morning (the training deadline), so the day number is k / 24
  const days = R.params.days, hh = String(R.hour_of_day[k]).padStart(2, "0");
  setT("clock", `Day ${Math.floor(k / 24) + 1} of ${days} · ${hh}:00`);
  setT("clockSub", R.scenarioName);
  const pct = n > 1 ? 100 * pos / (n - 1) : 100;
  $("#progFill").style.width = pct + "%"; $("#progBar").setAttribute("aria-valuenow", Math.round(pct));
  $("#outdoorNow").textContent = `Outdoor ${fmt(R.outdoor[k], 1)} °C · Solar ${fmt(R.solar[k])} kW`;
  setPlayState();
}

function setPlayState() {
  const t = {idle: "Ready", playing: `Playing at ${speed}×`, paused: "Paused", ended: "Complete"}[state];
  const e = $("#playState"); e.textContent = t; e.className = "pst " + state;
  $("#pauseBtn").textContent = state === "paused" ? "Resume" : "Pause";
  $("#pauseBtn").disabled = !R || state === "ended";
  $("#restartBtn").disabled = !R;
}

function showEnd() {
  const S = R.summary, B = S.baseline, M = S.marl, sv = R.savings;
  const ontime = s => B.training_done_kwh > 0.5 ? 100 * (1 - s.missed_kwh / B.training_done_kwh) : 100;
  setT("endTitle", `Simulation Complete: ${R.params.days === 1 ? "1 Day" : R.params.days + " Days"}`);
  setT("endSub", `${R.scenarioName} · All values are totals for the whole period and match the Detailed Analysis tab.`);
  const rows = [
    ["Operating cost", `${fmt(B.cost_aed)} AED`, `${fmt(M.cost_aed)} AED`, sv.cost_aed >= 0 ? `<span class="good">Saved ${fmt(sv.cost_aed)} AED (${fmt(sv.cost_pct, 1)}%)</span>` : `<span class="bad">Extra cost ${fmt(-sv.cost_aed)} AED (${fmt(-sv.cost_pct, 1)}%)</span>`],
    ["CO₂ emissions", `${fmt(B.co2_kg / 1000, 2)} t`, `${fmt(M.co2_kg / 1000, 2)} t`, sv.co2_kg >= 0 ? `<span class="good">Reduced ${fmt(sv.co2_kg / 1000, 2)} t (${fmt(sv.co2_pct, 1)}%)</span>` : `<span class="bad">Increased ${fmt(-sv.co2_kg / 1000, 2)} t (${fmt(-sv.co2_pct, 1)}%)</span>`],
    ["Gas backup generation", `${fmt(B.gas_kwh)} kWh`, `${fmt(M.gas_kwh)} kWh`, delta(B.gas_kwh, M.gas_kwh, "kWh")],
    ["Total energy", `${fmt(B.total_kwh / 1000, 1)} MWh`, `${fmt(M.total_kwh / 1000, 1)} MWh`, delta(B.total_kwh, M.total_kwh, "kWh")],
    ["Cooling energy", `${fmt(B.cooling_kwh / 1000, 1)} MWh`, `${fmt(M.cooling_kwh / 1000, 1)} MWh`, delta(B.cooling_kwh, M.cooling_kwh, "kWh")],
    ["Peak electricity demand", `${fmt(B.peak_demand_kw)} kW`, `${fmt(M.peak_demand_kw)} kW`, delta(B.peak_demand_kw, M.peak_demand_kw, "kW")],
    ["Hours within 23–25 °C", `${fmt(B.hours_in_range_pct, 1)}%`, `${fmt(M.hours_in_range_pct, 1)}%`, Math.abs(M.hours_in_range_pct - B.hours_in_range_pct) < 0.05 ? `<span class="muted">No change</span>` : `<span class="${M.hours_in_range_pct > B.hours_in_range_pct ? "good" : "bad"}">${M.hours_in_range_pct > B.hours_in_range_pct ? "+" : "−"}${fmt(Math.abs(M.hours_in_range_pct - B.hours_in_range_pct), 1)} points</span>`],
    ["AI training completed on time", `${fmt(ontime(B), 1)}%`, `${fmt(ontime(M), 1)}%`, Math.abs(ontime(M) - ontime(B)) < 0.05 ? `<span class="muted">No change</span>` : `<span class="${ontime(M) > ontime(B) ? "good" : "bad"}">${ontime(M) > ontime(B) ? "+" : "−"}${fmt(Math.abs(ontime(M) - ontime(B)), 1)} points</span>`]];
  $("#endTable").innerHTML = `<thead><tr><th>Result</th><th>Baseline</th><th>MARL</th><th>Change</th></tr></thead><tbody>${rows.map(r => `<tr>${r.map((c, j) => `<td${j === 2 ? ' class="m"' : ""}>${c}</td>`).join("")}</tr>`).join("")}</tbody>`;
  const f = R.familiarity;
  $("#endNote").innerHTML = f.outside_training.length
    ? `<span class="warnt">Some settings were outside the MARL training range (${f.outside_training.map(esc).join(", ")}). The agents still produced these results, but their performance is less certain.</span>`
    : `<span class="muted">All settings were within the MARL training range. Training coverage in this run: ${fmt(100 - f.unfamiliar_pct, 1)}%.</span>`;
  $("#liveEnd").hidden = false;
}

/* ------------------------------------------------------------ playback loop */
function frame(ts) {
  raf = 0;
  const dt = lastTs ? Math.min(0.1, (ts - lastTs) / 1000) : 0; lastTs = ts;
  if (state === "playing") {
    pos = Math.min(n - 1, pos + dt * RATE * speed);
    if (pos >= n - 1) { state = "ended"; endLeft = END_PAUSE; showEnd(); }
  } else if (state === "ended" && $("#loopChk").checked) {
    endLeft -= dt;
    setT("endCount", `Restarting in ${Math.max(0, Math.ceil(endLeft))} s`);
    if (endLeft <= 0) { restart(); return; }
  }
  if (state === "ended" && !$("#loopChk").checked) setT("endCount", "");
  render();
  schedule();
}

function render() {
  if (!R) return;
  const k = Math.min(n - 1, Math.floor(pos));
  for (const ch of Object.values(charts)) draw(ch);
  if (k !== lastK) { updateCampus(k); updateKpis(k); lastK = k; }
  updateStatus(k);
}

function schedule() {
  const need = visible && R && (state === "playing" || (state === "ended" && $("#loopChk").checked));
  if (need && !raf) { raf = requestAnimationFrame(frame); }
  if (!need) lastTs = 0;
}

function restart() {
  if (!R) return;
  pos = 0; lastK = -1; lastTs = 0; state = "playing";
  $("#liveEnd").hidden = true; setT("endCount", "");
  render(); schedule();
}

/* ------------------------------------------------------------ public API (used by app.js) */
function load(res) {
  R = res; n = res.labels.length;
  if (raf) { cancelAnimationFrame(raf); raf = 0; }       // stop any replay that is still running
  buildCum(); campusSVG(); kpiShell();
  $("#liveLoad").hidden = true;
  setT("campusSub", "Controlled by MARL");
  chartConfigs();
  restart();
}

function setVisible(v) {
  visible = v;
  if (v && R) { for (const ch of Object.values(charts)) { build(ch); draw(ch, true); } lastK = -1; render(); }
  lastTs = 0; schedule();
}

function togglePause() {
  if (!R || state === "ended") return;
  state = state === "paused" ? "playing" : "paused";
  lastTs = 0; setPlayState(); schedule();
}

function error(msg) {
  $("#liveLoad").hidden = false;
  $("#liveLoadMsg").textContent = msg;
}

document.addEventListener("DOMContentLoaded", () => {
  $("#pauseBtn").addEventListener("click", togglePause);
  $("#restartBtn").addEventListener("click", restart);
  $("#replayBtn").addEventListener("click", restart);
  $("#speedSel").addEventListener("change", e => { speed = Number(e.target.value); setPlayState(); });
  $("#loopChk").addEventListener("change", () => { if (state === "ended") { lastTs = 0; endLeft = END_PAUSE; setT("endCount", ""); } schedule(); });
  document.querySelectorAll(".seg[data-live]").forEach(seg => seg.addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b) return;
    seg.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
    view[seg.dataset.live] = b.dataset.v;
    const ch = charts[seg.dataset.live]; if (ch && R) { build(ch); draw(ch, true); }
  }));
});

// read-only values used by the automated tests (cumulative totals for the hours shown so far)
function totals() {
  if (!R) return null;
  const k = Math.min(n - 1, Math.floor(pos)), o = {hours: k + 1};
  for (const s of ["baseline", "marl"]) {
    const c = cum[s];
    o[s] = {total_kwh: c.total[k], cooling_kwh: c.cool[k], cost_aed: c.cost[k], co2_kg: c.co2[k], gas_kwh: c.gas[k],
            peak_demand_kw: c.peak[k], pue: c.total[k] / c.it[k], hours_in_range_pct: 100 * c.inr[k] / (k + 1), missed_kwh: c.missed[k]};
  }
  return o;
}

return {load, setVisible, togglePause, error, totals, state: () => ({state, pos, n, speed})};
})();
