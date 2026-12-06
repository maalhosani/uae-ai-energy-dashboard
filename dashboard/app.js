/* app.js - the dashboard front end.
   It loads Python (Pyodide) in the browser, copies our simulation files into it, and calls
   engine.run(settings). Every number on the page comes back from that Python call. */
{
const PYODIDE_SOURCES = ["./pyodide/", "https://cdn.jsdelivr.net/pyodide/v0.27.2/full/"];
const FILES = ["simulation/campus_sim.py", "simulation/marl.py", "simulation/marl_team.json", "dashboard/engine.py"];
const C = {base: "#257de0", smart: "#f47230", marl: "#00a884", solar: "#f2a600", gas: "#ec4647",
           bat: "#6a4ce2", grid: "#7f93ad", A: "#257de0", B: "#f47230", Cc: "#00a884", ink: "#0f1b2d"};
const PRESETS = {
  default: {},
  heat: {temp_shift: 5},
  dust: {solar_kw: 350},
  nobat: {battery_kwh: 0, battery_kw: 0},
  green: {solar_kw: 1950, battery_kwh: 4000, battery_kw: 1000},
  busy: {workload_pct: 10},
  clean: {grid_co2: 0.27},
};
const NOTES = {
  default: "The Reference Scenario reproduces the test week reported in our results.",
  heat: "Every hour is 5 °C hotter than in the Reference Scenario.",
  dust: "Dust reduces the effective solar capacity to 350 kW.",
  nobat: "The data center operates without battery storage.",
  green: "Solar capacity is tripled to 1,950 kW, and the battery is doubled to 4,000 kWh with a 1,000 kW rate.",
  busy: "Every building is 10 percentage points busier than in the Reference Scenario.",
  clean: "The grid carbon emission factor is set to the UAE 2030 target of 0.27 kg CO₂/kWh.",
  custom: "You have changed one or more parameters, so this is a Custom Scenario.",
};
const $ = s => document.querySelector(s);
const esc = s => String(s).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const fmt = (x, d = 0) => { const t = Number(x).toLocaleString("en-US", {minimumFractionDigits: d, maximumFractionDigits: d}); return /^-0(\.0+)?$/.test(t) ? t.slice(1) : t.startsWith("-") ? "−" + t.slice(1) : t; };
let PARAMS = [], py = null, engine = null, last = null, busy = false, detailStale = false, runEndedAt = 0;
const view = {supply: "marl", temps: "marl"};

/* ---------------------------------------------------------------- settings form
   One set of values (vals) is shared by three sets of controls: the compact sliders on the Live Simulation
   tab, the Advanced Settings window and the full form on the Detailed Analysis tab. Every input carries
   data-key, and changing any of them updates the others. */
const LIVE_KEYS = ["temp_shift", "workload_pct", "solar_kw", "battery_kwh", "grid_limit_kw", "baseline_sp"];
const SHORT_UNIT = {"% of capacity": "%", "% of normal": "%"};
const LIVE_LABEL = {workload_pct: "AI Computing Workload Change", baseline_sp: "Baseline Cooling Temperature"};
let vals = {}, pending = false;
const dec = p => p.step < 1 ? (p.step < 0.01 ? 3 : p.step < 0.1 ? 2 : 1) : 0;

function fullField(p) {          // the original Detailed Analysis field
  return `<div class="field" data-field="${p.key}">
      <div class="row1"><label for="n_${p.key}">${esc(p.label)}</label><span class="unit">${esc(p.unit)}</span></div>
      <div class="row2">
        <input type="range" data-key="${p.key}" min="${p.min}" max="${p.max}" step="${p.step}" value="${p.default}" aria-label="${esc(p.label)} slider">
        <input type="number" id="n_${p.key}" data-key="${p.key}" name="${p.key}" min="${p.min}" max="${p.max}" step="${p.step}" value="${p.default}" inputmode="decimal">
      </div>
      <p class="help">${esc(p.help)} <span class="muted">Allowed range: ${rng(p, p.min, p.max)}.</span></p>
      ${p.trained ? `<div class="trained">MARL training range: ${rng(p, p.trained[0], p.trained[1])}</div>` : ""}
    </div>`;
}

function compactField(p, prefix, withHelp = false) {   // Live Simulation sliders and Advanced Settings
  const label = prefix === "lv" ? (LIVE_LABEL[p.key] || p.label) : p.label;
  return `<div class="lf" data-field="${p.key}">
      <div class="lrow"><label for="${prefix}_${p.key}">${esc(label)}</label>
        <span class="lval"><input type="number" id="${prefix}_${p.key}" data-key="${p.key}" min="${p.min}" max="${p.max}" step="${p.step}" value="${p.default}" inputmode="decimal"><span class="u">${esc(prefix === "lv" ? (SHORT_UNIT[p.unit] || p.unit) : p.unit)}</span></span></div>
      <input type="range" data-key="${p.key}" min="${p.min}" max="${p.max}" step="${p.step}" value="${p.default}" aria-label="${esc(label)} slider">
      ${withHelp ? `<p class="help">${esc(p.help)} <span class="muted">Allowed range: ${rng(p, p.min, p.max)}.</span></p>` : ""}
      ${p.trained ? `<div class="ltr">Outside the MARL training range (${rng(p, p.trained[0], p.trained[1])})</div>` : ""}
    </div>`;
}

function buildForm(params) {
  PARAMS = params;
  for (const p of params) vals[p.key] = String(p.default);
  const groups = [...new Set(params.map(p => p.group))];
  $("#fields").innerHTML = groups.map(g => `<div class="group"><h3>${esc(g)}</h3>${params.filter(p => p.group === g).map(fullField).join("")}</div>`).join("");
  $("#liveFields").innerHTML = LIVE_KEYS.map(k => compactField(params.find(p => p.key === k), "lv")).join("");
  const rest = params.filter(p => !LIVE_KEYS.includes(p.key));
  $("#advFields").innerHTML = [...new Set(rest.map(p => p.group))].map(g => `<div class="group"><h3>${esc(g)}</h3>${rest.filter(p => p.group === g).map(p => compactField(p, "ad", true)).join("")}</div>`).join("");
  checkForm();
}

function setVal(key, v, src) {
  vals[key] = String(v);
  const ok = v !== "" && isFinite(v);
  document.querySelectorAll(`[data-key="${key}"]`).forEach(el => {
    if (el === src) return;
    if (el.type === "range" && !ok) return;
    el.value = v;
  });
}

function rng(p, a, b) {          // e.g. "−2.0 to 3.0 °C" or "2,000 kWh"
  const d = dec(p);
  const u = p.unit ? " " + p.unit : "";
  return a === b ? `${fmt(a, d)}${u}` : `${fmt(a, d)} to ${fmt(b, d)}${u}`;
}

function syncPreset() {          // shows the matching scenario name, or "Custom Scenario"
  const v = readForm();
  let match = "custom";
  for (const [name, pre] of Object.entries(PRESETS)) {
    if (PARAMS.every(p => Math.abs(Number(v[p.key]) - (pre[p.key] ?? p.default)) < 1e-9)) { match = name; break; }
  }
  document.querySelectorAll("[data-preset]").forEach(s => s.value = match);
  $("#scenarioNote").textContent = NOTES[match];
  $("#liveNote").textContent = NOTES[match];
}

function readForm() { return {...vals}; }

function setForm(values) {
  for (const p of PARAMS) setVal(p.key, values[p.key] ?? p.default, null);
  checkForm();
}

function checkForm() {          // same rules as engine.validate(); Python checks again
  const v = readForm(), errs = [], outside = [];
  for (const p of PARAMS) {
    const x = Number(v[p.key]);
    const bad = v[p.key] === "" || !isFinite(x) || x < p.min || x > p.max;
    const out = !bad && !!p.trained && (x < p.trained[0] - 1e-9 || x > p.trained[1] + 1e-9);
    document.querySelectorAll(`[data-field="${p.key}"]`).forEach(f => { f.classList.toggle("bad", bad); f.classList.toggle("outside", out); });
    if (bad) errs.push(`${p.label} must be a number between ${p.min} and ${p.max}${p.unit ? " " + p.unit : ""}.`);
    if (out) outside.push(p.label);
  }
  const bk = Number(v.battery_kwh), bw = Number(v.battery_kw);
  if (bk > 0 && bw === 0) errs.push("A battery requires a charge and discharge rate above 0 kW. To simulate no battery, set the storage capacity to 0 kWh.");
  if (bk > 0 && bw > bk) errs.push("The battery charge and discharge rate (kW) cannot be larger than its storage capacity (kWh).");
  showErrors(errs);
  const w = $("#liveWarn"), notes = [];
  if (outside.length) notes.push(`<b>Outside the MARL training range:</b> ${outside.map(esc).join(", ")}. The agents can still produce results, but their performance is less certain.`);
  const sp = Number(v.baseline_sp);
  if (isFinite(sp) && (sp < 23 || sp > 25)) notes.push("<b>Note:</b> The Baseline cooling temperature is outside the safe range of 23–25 °C.");
  w.hidden = !notes.length;
  w.innerHTML = notes.join("<br>");
  for (const b of ["#runBtn", "#liveRun"]) $(b).disabled = !engine || busy || errs.length > 0;
  return errs;
}

function showErrors(errs) {
  const html = errs.length ? `<ul>${errs.map(e => `<li>${esc(e)}</li>`).join("")}</ul>` : "";
  for (const sel of ["#formErrors", "#liveErrors"]) { const box = $(sel); box.hidden = !errs.length; box.innerHTML = html; }
}

function markPending(on) {        // settings changed since the last run
  pending = on && !!last;
  $("#liveRun").classList.toggle("pending", pending);
  $("#liveRun").textContent = pending ? "Run Simulation with New Settings" : "Run Simulation";
}

/* ---------------------------------------------------------------- Python engine */
function progress(pct, msg) {
  $("#loadBar").style.width = pct + "%"; $("#loadMsg").textContent = msg;
  $("#liveLoadBar").style.width = pct + "%"; $("#liveLoadMsg").textContent = msg;
}

function loadScript(src) {
  return new Promise((ok, fail) => {
    const s = document.createElement("script"); s.src = src; s.onload = ok; s.onerror = fail; document.head.appendChild(s);
  });
}

async function startEngine() {
  let base = null;
  for (const src of PYODIDE_SOURCES) {
    try { progress(8, "Loading Python for the browser (Pyodide)…"); await loadScript(src + "pyodide.js"); base = src; break; }
    catch (e) { /* try the next source */ }
  }
  if (!base) throw new Error("Pyodide could not be loaded. Please check the internet connection.");
  py = await loadPyodide({indexURL: base});
  progress(35, "Loading NumPy and pandas…");
  await py.loadPackage(["numpy", "pandas"], {messageCallback: m => { if (/Loading|Loaded/.test(m)) { $("#loadMsg").textContent = m; $("#liveLoadMsg").textContent = m; } }});
  progress(75, "Loading the simulation files and the trained agents…");
  for (const f of FILES) {
    const r = await fetch(f, {cache: "no-cache"});
    if (!r.ok) throw new Error("The file " + f + " could not be found.");
    py.FS.writeFile(f.split("/").pop(), await r.text());
  }
  py.runPython("import sys; sys.path.insert(0, '.'); import engine");
  engine = py.globals.get("engine");
  progress(90, "Running the Reference Scenario…");
  const tag = $("#engineTag"); tag.textContent = "Simulation engine ready"; tag.classList.add("ready");
  $("#runNote").textContent = "Adjust any parameter and select Run Simulation. Each run takes about one second.";
}

async function runSim() {
  if (!engine || busy || checkForm().length) return;      // prevents overlapping runs
  busy = true; checkForm();
  const btns = [$("#runBtn"), $("#liveRun")];
  btns.forEach(b => b.textContent = "Calculating…");
  await new Promise(r => setTimeout(r, 30));
  try {
    const t0 = performance.now();
    const res = JSON.parse(engine.run(JSON.stringify(readForm())));
    if (!res.ok) { showErrors(res.errors); return; }
    res.ms = performance.now() - t0;
    res.scenarioName = $("#preset").selectedOptions[0].textContent;
    last = res;
    $("#loading").hidden = true; $("#out").hidden = false;
    if (current === "detail") render(res); else detailStale = true;
    Live.load(res);
  } catch (e) {
    showErrors(["The simulation stopped because of an error: " + e.message]);
    Live.error("The simulation stopped because of an error: " + e.message);
  } finally {
    busy = false; runEndedAt = performance.now(); btns.forEach(b => b.textContent = "Run Simulation"); markPending(false); checkForm();
  }
}

/* ---------------------------------------------------------------- tabs and full screen */
let current = "live";
function showTab(name) {
  current = name;
  document.querySelectorAll("[data-tab]").forEach(b => b.setAttribute("aria-selected", String(b.dataset.tab === name)));
  $("#tab-live").hidden = name !== "live"; $("#tab-detail").hidden = name !== "detail";
  document.body.classList.toggle("live-on", name === "live");
  if (name === "detail" && detailStale && last) { detailStale = false; requestAnimationFrame(() => render(last)); }   // no new simulation, only drawing
  Live.setVisible(name === "live");
  if (location.hash !== "#" + name) history.replaceState(null, "", name === "live" ? location.pathname + location.search : "#detail");
}

function toggleFull() {
  if (document.fullscreenElement) document.exitFullscreen?.();
  else document.documentElement.requestFullscreen?.().catch(() => {});
}
document.addEventListener("fullscreenchange", () => { $("#fsBtn").textContent = document.fullscreenElement ? "Exit Full Screen" : "Full Screen"; });

/* ---------------------------------------------------------------- results */
// Change compared with the Baseline. A percentage is misleading when the Baseline value is zero or
// very small, so in that case the absolute difference is shown with its unit instead.
function change(b, m, unit = "", dec = 0, lowerIsBetter = true, neutral = false) {
  const diff = m - b, pct = Math.abs(b) >= 1 ? 100 * diff / Math.abs(b) : null;
  const usePct = pct !== null && Math.abs(pct) <= 500;
  const same = usePct ? Math.abs(pct) < 0.05 : Math.abs(diff) < 10 ** -dec / 2;
  const good = lowerIsBetter ? diff < 0 : diff > 0;
  const arrow = same ? "" : diff > 0 ? "▲ +" : "▼ −";
  const txt = same ? "No change" : usePct ? `${arrow}${fmt(Math.abs(pct), 1)}%` : `${arrow}${fmt(Math.abs(diff), dec)}${unit ? " " + unit : ""}`;
  return `<span class="${same || neutral ? "muted" : good ? "good" : "bad"}">${txt}</span>`;
}

function render(r) {
  const S = r.summary, B = S.baseline, M = S.marl, sv = r.savings, days = r.params.days;
  const period = days === 1 ? "1 day" : `${days} days`;
  const co2 = sv.co2_kg >= 0 ? `reduces CO₂ emissions by ${fmt(sv.co2_kg / 1000, 2)} t (${fmt(sv.co2_pct, 1)}%)` : `increases CO₂ emissions by ${fmt(-sv.co2_kg / 1000, 2)} t (${fmt(-sv.co2_pct, 1)}%)`;
  $("#headline").textContent = sv.cost_aed >= 0
    ? `Compared with the Baseline, MARL saves ${fmt(sv.cost_aed)} AED (${fmt(sv.cost_pct, 1)}%) and ${co2} over ${period}`
    : `Compared with the Baseline, MARL costs ${fmt(-sv.cost_aed)} AED (${fmt(-sv.cost_pct, 1)}%) more and ${co2} over ${period}`;
  $("#subline").innerHTML = `<b>${esc(r.scenarioName)}</b> · Outdoor temperature ${fmt(r.weather.min, 1)}–${fmt(r.weather.max, 1)} °C · Solar capacity ${fmt(r.params.solar_kw)} kW · Battery ${fmt(r.params.battery_kwh)} kWh · Grid limit ${fmt(r.params.grid_limit_kw)} kW · Calculated in ${fmt(r.ms / 1000, 1)} s<br>
    All savings and reductions are measured against the selected Baseline (fixed ${fmt(r.params.baseline_sp, 1)} °C set point) under identical simulated conditions.`;

  const kp = [["Total Energy", M.total_kwh, B.total_kwh, "kWh"], ["IT (Computing) Energy", M.it_kwh, B.it_kwh, "kWh"],
    ["Cooling Energy", M.cooling_kwh, B.cooling_kwh, "kWh"], ["Power Usage Effectiveness (PUE)", M.pue, B.pue, "", 3],
    ["Operating Cost", M.cost_aed, B.cost_aed, "AED"], ["CO₂ Emissions", M.co2_kg / 1000, B.co2_kg / 1000, "t", 2],
    ["Gas Backup Generation", M.gas_kwh, B.gas_kwh, "kWh"], ["Peak Electricity Demand", M.peak_demand_kw, B.peak_demand_kw, "kW"]];
  $("#kpis").innerHTML = kp.map(([k, m, b, u, d = 0]) => `<div class="kpi"><div class="k">${k} with MARL</div>
    <div class="v">${fmt(m, d)} <small>${u}</small></div><div class="d">${change(b, m, u, d)} <span class="muted">vs. Baseline: ${fmt(b, d)}${u ? " " + u : ""}</span></div></div>`).join("");

  const badge = {ok: "Normal", warning: "Warning", critical: "Critical"};
  $("#alerts").innerHTML = r.alerts.map(a => `<li class="${a.level}"><b>${badge[a.level]}:</b> ${esc(a.text)}</li>`).join("")
    + r.warnings.map(w => `<li class="warning"><b>Note:</b> ${esc(w)}</li>`).join("");

  const f = r.familiarity, fam = 100 - f.unfamiliar_pct;
  $("#familiar").innerHTML = `<p>Training coverage: <b>${fmt(fam, 1)}%</b>. This is the share of operating situations in this run that the agents also encountered during training.</p>
    <div class="meter" role="img" aria-label="Training coverage ${fmt(fam, 1)}%"><span style="width:${fam}%"></span></div>
    <p class="muted small">Coverage only shows that the agents have seen similar situations before. It does not guarantee that their decisions are optimal or reliable.</p>
    ${f.outside_training.length ? `<p class="bad">The following parameters are outside the range used in training: ${f.outside_training.map(esc).join(", ")}. The MARL results are still calculated, but they should be interpreted with caution.</p>`
      : `<p class="good">All parameters are within the range used in training.</p>`}
    ${f.unfamiliar_pct > 0 ? `<p class="muted small">In ${fmt(f.unfamiliar_pct, 1)}% of decisions, the agents met a situation that they had not observed in training, so they used the Baseline action instead.</p>` : ""}`;

  drawSupply(); drawTemps();
  lineChart("#gas", [{n: "Baseline", c: C.base, v: r.series.baseline.gas}, {n: "Smart Cooling", c: C.smart, v: r.series.smart.gas}, {n: "MARL", c: C.marl, v: r.series.marl.gas}], {unit: "kW"});
  if (r.params.battery_kwh > 0) {
    lineChart("#battery", [{n: "Baseline (automatic rule)", c: C.base, v: r.series.baseline.soc}, {n: "MARL power agent", c: C.bat, v: r.series.marl.soc}],
      {unit: "kWh", min: 0, max: r.params.battery_kwh});
    $("#batteryNote").textContent = `With MARL, the battery was charged with ${fmt(M.battery_charged_kwh)} kWh and supplied ${fmt(M.battery_discharged_kwh)} kWh. Under the Baseline's automatic rule, it supplied ${fmt(B.battery_discharged_kwh)} kWh.`;
  } else { $("#battery").innerHTML = `<p class="muted">This scenario does not include battery storage.</p>`; $("#batteryLeg").innerHTML = ""; $("#batteryNote").textContent = ""; }
  const ms = r.series.marl;
  barLineChart("#work", [{n: "Training delayed in this hour", c: C.smart, v: ms.delayed}], [{n: "Training waiting to run (backlog)", c: C.bat, v: ms.backlog}], {unit: "kWh"});
  $("#workStats").innerHTML = [["Training planned", B.training_done_kwh, "kWh"], ["Delayed by the agent", M.training_delayed_kwh, "kWh"],
    ["Completed on time", 100 * (M.training_done_kwh) / Math.max(B.training_done_kwh, 1), "%"], ["Missed the 06:00 deadline", M.missed_kwh, "kWh"]]
    .map(([k, v, u]) => `<div><b>${fmt(v, u === "%" ? 1 : 0)}${u === "%" ? "" : " "}${u}</b><span>${k}</span></div>`).join("");

  const max = Math.max(B.total_kwh, S.smart.total_kwh, M.total_kwh);
  $("#breakdown").innerHTML = `<div class="legend"><span><i style="background:${C.grid}"></i>IT (computing)</span><span><i style="background:${C.base}"></i>Cooling</span><span><i style="background:${C.solar}"></i>Other infrastructure (UPS and lighting)</span></div>` +
    [["Baseline", B], ["Smart Cooling", S.smart], ["MARL", M]].map(([n, s]) => `<div class="brow"><span>${n}</span><span class="track">
      <span style="width:${100 * s.it_kwh / max}%;background:${C.grid}" title="IT: ${fmt(s.it_kwh)} kWh"></span>
      <span style="width:${100 * s.cooling_kwh / max}%;background:${C.base}" title="Cooling: ${fmt(s.cooling_kwh)} kWh"></span>
      <span style="width:${100 * s.other_kwh / max}%;background:${C.solar}" title="Other infrastructure: ${fmt(s.other_kwh)} kWh"></span></span>
      <span class="num">${fmt(s.total_kwh / 1000, 1)} MWh</span></div>`).join("") +
    `<p class="muted small">PUE: Baseline ${fmt(B.pue, 3)} · Smart Cooling ${fmt(S.smart.pue, 3)} · MARL ${fmt(M.pue, 3)}. Cooling accounts for ${fmt(B.cooling_share, 1)}% of the Baseline's total energy use.</p>`;

  const sp = Math.max(M.solar_produced_kwh, 1);
  $("#solarUse").innerHTML = M.solar_produced_kwh < 1 ? `<p class="muted">This scenario does not include solar panels.</p>` : `<p>The solar panels produced <b>${fmt(M.solar_produced_kwh)} kWh</b>.</p>` +
    [["Baseline", B], ["MARL", M]].map(([n, s]) => `<div class="brow"><span>${n}</span><span class="track">
      <span style="width:${100 * s.solar_used_kwh / sp}%;background:${C.solar}" title="Used directly: ${fmt(s.solar_used_kwh)} kWh"></span>
      <span style="width:${100 * s.solar_to_battery_kwh / sp}%;background:${C.bat}" title="Stored in the battery: ${fmt(s.solar_to_battery_kwh)} kWh"></span>
      <span style="width:${100 * s.solar_wasted_kwh / sp}%;background:${C.gas}" title="Unused: ${fmt(s.solar_wasted_kwh)} kWh"></span></span>
      <span class="num">${fmt(100 * s.solar_wasted_kwh / sp, 1)}% unused</span></div>`).join("") +
    `<div class="legend"><span><i style="background:${C.solar}"></i>Used directly</span><span><i style="background:${C.bat}"></i>Stored in the battery</span><span><i style="background:${C.gas}"></i>Unused (no storage space available)</span></div>`;

  const rows = [["Total energy (kWh)", "total_kwh"], ["IT energy (kWh)", "it_kwh"], ["Cooling energy (kWh)", "cooling_kwh"], ["Power Usage Effectiveness (PUE)", "pue", 3],
    ["Solar energy used directly (kWh)", "solar_used_kwh"], ["Battery energy supplied (kWh)", "battery_discharged_kwh", 0, "kWh"], ["Grid electricity (kWh)", "grid_kwh"],
    ["Gas backup generation (kWh)", "gas_kwh", 0, "kWh"], ["Hours with gas backup (h)", "gas_hours", 0, "h"], ["Peak electricity demand (kW)", "peak_demand_kw"], ["Peak supply from grid and gas (kW)", "peak_outside_kw"],
    ["Operating cost (AED)", "cost_aed"], ["CO₂ emissions (t)", "co2_t", 2], ["Hours within 23–25 °C (%)", "hours_in_range_pct", 1],
    ["Highest indoor temperature (°C)", "max_temp", 1], ["AI training delayed (kWh)", "training_delayed_kwh", 0, "kWh"], ["AI training missed (kWh)", "missed_kwh", 0, "kWh"]];
  for (const s of [B, S.smart, M]) s.co2_t = s.co2_kg / 1000;
  const NEUTRAL = new Set(["solar_used_kwh", "battery_discharged_kwh", "training_delayed_kwh"]);   // neither good nor bad by itself
  $("#table").innerHTML = `<thead><tr><th>Metric</th><th>Baseline</th><th>Smart Cooling</th><th>MARL</th><th>MARL vs. Baseline</th></tr></thead><tbody>` +
    rows.map(([n, k, d = 0, u = ""]) => `<tr><td>${n}</td><td>${fmt(B[k], d)}</td><td>${fmt(S.smart[k], d)}</td><td class="m">${fmt(M[k], d)}</td><td>${
      k === "hours_in_range_pct" ? (Math.abs(M[k] - B[k]) < 0.05 ? `<span class="muted">No change</span>` : `<span class="${M[k] > B[k] ? "good" : "bad"}">${M[k] > B[k] ? "▲ +" : "▼ −"}${fmt(Math.abs(M[k] - B[k]), 1)} percentage points</span>`)
      : k === "max_temp" ? `<span class="muted">${Math.abs(M[k] - B[k]) < 0.05 ? "No change" : (M[k] > B[k] ? "+" : "−") + fmt(Math.abs(M[k] - B[k]), 1) + " °C"}</span>`
      : change(B[k], M[k], u, d, true, NEUTRAL.has(k))}</td></tr>`).join("") + "</tbody>";

  $("#recs").innerHTML = r.recommendations.map(x => `<div class="rec"><h4>${esc(x.title)}</h4><p>${esc(x.text)}</p><div class="imp">${esc(x.impact)}</div></div>`).join("");
  const nOk = r.checks.filter(c => c.ok).length;
  $("#checksSum").innerHTML = `<span class="${nOk === r.checks.length ? "good" : "bad"}">${nOk} of ${r.checks.length} checks passed</span>`;
  $("#checks").innerHTML = r.checks.map(c => `<li class="${c.ok ? "ok" : "no"}">${esc(c.name)} <span class="muted">(${esc(c.detail)})</span></li>`).join("");
}

function drawSupply() {
  if (!last) return;
  const s = last.series[view.supply];
  stackChart("#supply", [{n: "Solar", c: C.solar, v: s.solar_used}, {n: "Battery", c: C.bat, v: s.battery_out},
    {n: "Grid", c: C.grid, v: s.grid}, {n: "Gas backup", c: C.gas, v: s.gas}],
    {unit: "kW", hline: {v: last.params.grid_limit_kw, label: "Grid limit:"}});
}

function drawTemps() {
  if (!last) return;
  const s = last.series[view.temps];
  lineChart("#temps", [{n: "Building A", c: C.A, v: s.temp_A}, {n: "Building B", c: C.B, v: s.temp_B}, {n: "Building C", c: C.Cc, v: s.temp_C}],
    {unit: "°C", min: 22.5, max: Math.max(25.5, ...s.temp_A, ...s.temp_B, ...s.temp_C) + 0.1, band: [23, 25], dec: 2, ticks: [23, 24, 25]});
}

/* ---------------------------------------------------------------- small SVG chart kit (one axis, hover tooltips) */
const charts = {};
function setup(sel, draw) {
  const el = $(sel);
  if (charts[sel]) charts[sel].disconnect();
  const safe = () => { if (el.clientWidth > 20 && el.clientHeight > 20) draw(el); };   // skip while the tab is hidden
  const ro = new ResizeObserver(safe); ro.observe(el); charts[sel] = ro; safe();
}

function frame(el, ymin, ymax, unit, o = {}) {
  const W = el.clientWidth, H = el.clientHeight, narrow = W < 520;
  const P = {l: narrow ? 44 : 60, r: 12, t: 24, b: 28};
  const n = last.labels.length, x = i => P.l + (W - P.l - P.r) * (i + 0.5) / n;
  const y = v => P.t + (H - P.t - P.b) * (1 - (v - ymin) / ((ymax - ymin) || 1));
  let g = "";
  const ticks = o.ticks || niceTicks(ymin, ymax, narrow ? 3 : 5);
  for (const t of ticks) g += `<line class="grid" x1="${P.l}" x2="${W - P.r}" y1="${y(t)}" y2="${y(t)}"/><text x="${P.l - 6}" y="${y(t) + 4}" text-anchor="end">${fmt(t, o.dec && t % 1 ? 1 : 0)}</text>`;
  g += `<text x="${P.l}" y="12">${esc(unit)}</text>`;
  last.hour_of_day.forEach((h, i) => { if (h === 7 && (!narrow || (i / 24) % 2 === 0)) g += `<text x="${x(i)}" y="${H - 8}">Day ${Math.floor(i / 24) + 1}</text>`; });
  return {W, H, P, x, y, g, n};
}

function niceTicks(a, b, k) {
  const span = b - a || 1, step0 = span / k, mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => span / s <= k) || mag * 10;
  const out = []; for (let t = Math.ceil(a / step) * step; t <= b + 1e-9; t += step) out.push(+t.toFixed(6)); return out;
}

function legend(sel, series) {
  $(sel + "Leg").innerHTML = series.map(s => `<span><i style="background:${s.c}"></i>${esc(s.n)}</span>`).join("");
}

function hover(el, f, series, unit, dec = 0) {
  const svg = el.querySelector("svg"), tip = $("#tip"), cross = svg.querySelector(".cross");
  const at = ev => {
    const rect = svg.getBoundingClientRect(), px = ev.clientX - rect.left;
    const i = Math.max(0, Math.min(f.n - 1, Math.floor((px - f.P.l) / (f.W - f.P.l - f.P.r) * f.n)));
    cross.setAttribute("x1", f.x(i)); cross.setAttribute("x2", f.x(i)); cross.style.display = "";
    tip.innerHTML = `<b>${esc(last.labels[i])} · ${fmt(last.outdoor[i], 1)} °C outdoors</b>` + series.map(s => `<div><i style="display:inline-block;width:9px;height:9px;border-radius:2px;background:${s.c};margin-right:6px"></i>${esc(s.n)}: ${fmt(s.v[i], dec)} ${esc(unit)}</div>`).join("");
    tip.hidden = false;
    const tx = Math.min(window.innerWidth - tip.offsetWidth - 10, ev.clientX + 14);
    tip.style.left = tx + "px"; tip.style.top = Math.max(8, ev.clientY - tip.offsetHeight - 12) + "px";
  };
  svg.addEventListener("pointermove", at);
  svg.addEventListener("pointerleave", () => { tip.hidden = true; cross.style.display = "none"; });
}

function lineChart(sel, series, o = {}) {
  legend(sel, series);
  setup(sel, el => {
    const all = series.flatMap(s => s.v);
    const ymin = o.min ?? 0, ymax = o.max ?? Math.max(1, ...all) * 1.08;
    const f = frame(el, ymin, ymax, o.unit, o);
    let g = f.g;
    if (o.band) g += `<rect x="${f.P.l}" width="${f.W - f.P.l - f.P.r}" y="${f.y(o.band[1])}" height="${f.y(o.band[0]) - f.y(o.band[1])}" fill="${C.marl}" opacity=".1"/><text x="${f.W - f.P.r - 4}" y="${f.y(o.band[0]) - 6}" text-anchor="end">Safe range: ${o.band[0]}–${o.band[1]} °C</text>`;
    for (const s of series) g += `<polyline fill="none" stroke="${s.c}" stroke-width="2" stroke-linejoin="round" points="${s.v.map((v, i) => `${f.x(i).toFixed(1)},${f.y(Math.min(ymax, Math.max(ymin, v))).toFixed(1)}`).join(" ")}"/>`;
    el.innerHTML = `<svg role="img" aria-label="${esc(series.map(s => s.n).join(", "))} over time">${g}<line class="cross" y1="${f.P.t}" y2="${f.H - f.P.b}" stroke="currentColor" opacity=".4" style="display:none"/></svg>`;
    hover(el, f, series, o.unit, o.dec || 0);
  });
}

function stackChart(sel, series, o = {}) {
  legend(sel, series);
  setup(sel, el => {
    const n = series[0].v.length, tot = Array.from({length: n}, (_, i) => series.reduce((a, s) => a + s.v[i], 0));
    const ymax = Math.max(1, ...tot, o.hline ? o.hline.v : 0) * 1.08;
    const f = frame(el, 0, ymax, o.unit, o);
    const bw = Math.max(1, (f.W - f.P.l - f.P.r) / n - (n > 100 ? 0.5 : 2));
    let g = f.g;
    for (let i = 0; i < n; i++) {
      let acc = 0;
      for (const s of series) {
        const v = s.v[i]; if (v <= 0.5) continue;
        g += `<rect x="${(f.x(i) - bw / 2).toFixed(1)}" width="${bw.toFixed(1)}" y="${f.y(acc + v).toFixed(1)}" height="${(f.y(acc) - f.y(acc + v)).toFixed(1)}" fill="${s.c}"/>`;
        acc += v;
      }
    }
    if (o.hline) g += `<line x1="${f.P.l}" x2="${f.W - f.P.r}" y1="${f.y(o.hline.v)}" y2="${f.y(o.hline.v)}" stroke="currentColor" stroke-dasharray="5 4" opacity=".7"/><text x="${f.W - f.P.r - 4}" y="${f.y(o.hline.v) - 6}" text-anchor="end">${esc(o.hline.label)} ${fmt(o.hline.v)} kW</text>`;
    el.innerHTML = `<svg role="img" aria-label="Power supply by source over time">${g}<line class="cross" y1="${f.P.t}" y2="${f.H - f.P.b}" stroke="currentColor" opacity=".4" style="display:none"/></svg>`;
    hover(el, f, series, o.unit);
  });
}

function barLineChart(sel, bars, lines, o = {}) {
  legend(sel, [...bars, ...lines]);
  setup(sel, el => {
    const ymax = Math.max(1, ...bars.flatMap(s => s.v), ...lines.flatMap(s => s.v)) * 1.08;
    const f = frame(el, 0, ymax, o.unit, o), n = f.n, bw = Math.max(1, (f.W - f.P.l - f.P.r) / n - 0.5);
    let g = f.g;
    for (const s of bars) s.v.forEach((v, i) => { if (v > 0.5) g += `<rect x="${(f.x(i) - bw / 2).toFixed(1)}" width="${bw.toFixed(1)}" y="${f.y(v).toFixed(1)}" height="${(f.y(0) - f.y(v)).toFixed(1)}" fill="${s.c}"/>`; });
    for (const s of lines) g += `<polyline fill="none" stroke="${s.c}" stroke-width="2" points="${s.v.map((v, i) => `${f.x(i).toFixed(1)},${f.y(v).toFixed(1)}`).join(" ")}"/>`;
    el.innerHTML = `<svg role="img" aria-label="AI training delayed and waiting over time">${g}<line class="cross" y1="${f.P.t}" y2="${f.H - f.P.b}" stroke="currentColor" opacity=".4" style="display:none"/></svg>`;
    hover(el, f, [...bars, ...lines], o.unit);
  });
}

/* ---------------------------------------------------------------- wiring */
document.querySelectorAll(".seg[data-target]").forEach(seg => seg.addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  seg.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
  view[seg.dataset.target] = b.dataset.v;
  seg.dataset.target === "supply" ? drawSupply() : drawTemps();
}));
// Clicks made while Python was busy are delivered afterwards; their time stamps show they belong to the old run.
const runOnce = e => { if (e.timeStamp && e.timeStamp < runEndedAt) return; runSim(); };
$("#form").addEventListener("submit", e => { e.preventDefault(); runOnce(e); });
$("#liveRun").addEventListener("click", runOnce);
document.addEventListener("input", e => {
  const k = e.target.dataset && e.target.dataset.key; if (!k) return;
  setVal(k, e.target.value, e.target); checkForm(); syncPreset(); markPending(true);
});
$("#resetBtn").addEventListener("click", () => { setForm({}); syncPreset(); markPending(true); });
document.querySelectorAll("[data-preset]").forEach(sel => sel.addEventListener("change", e => {
  if (e.target.value === "custom") return;
  setForm(PRESETS[e.target.value] || {}); syncPreset(); if (engine) runSim();
}));
document.querySelectorAll("[data-tab]").forEach(b => b.addEventListener("click", () => showTab(b.dataset.tab)));
$("#fsBtn").addEventListener("click", toggleFull);
function setTheme(t) {
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("theme", t); } catch (e) {}
  $("#themeBtn").textContent = t === "dark" ? "Light Mode" : "Dark Mode";
  if (last && current === "detail") render(last);       // redraw so the charts pick up the new colours
}
$("#themeBtn").addEventListener("click", () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
$("#themeBtn").textContent = document.documentElement.dataset.theme === "dark" ? "Light Mode" : "Dark Mode";
$("#advBtn").addEventListener("click", () => $("#advDlg").showModal());
$("#advClose").addEventListener("click", () => $("#advDlg").close());
$("#advDlg").addEventListener("click", e => { if (e.target === $("#advDlg")) $("#advDlg").close(); });
$("#toDetailBtn").addEventListener("click", () => showTab("detail"));
document.addEventListener("keydown", e => {
  if (e.target.closest("input, select, textarea, button, dialog") || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === "f" || e.key === "F") toggleFull();
  else if (e.key === " " && current === "live") { e.preventDefault(); Live.togglePause(); }
});
window.addEventListener("hashchange", () => showTab(location.hash === "#detail" ? "detail" : "live"));

(async () => {
  try {
    const r = await fetch("dashboard/params.json", {cache: "no-cache"});
    buildForm(await r.json());
    showTab(location.hash === "#detail" ? "detail" : "live");
    await startEngine();
    checkForm();
    await runSim();
  } catch (e) {
    $("#loadMsg").textContent = "The simulation engine could not be started. " + e.message;
    $("#engineTag").textContent = "Engine error";
    Live.error("The simulation engine could not be started. " + e.message);
  }
})();
}
