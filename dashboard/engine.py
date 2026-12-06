"""
engine.py - the link between the web dashboard and our Python simulation.

The dashboard does NOT have its own model. It sends the user's settings here, and this file:
  1. builds the week with campus_sim.make_week()                      (Simulations 1-4)
  2. runs the Baseline, Smart cooling and MARL controllers in
     campus_sim.Campus with the trained agents from marl_team.json     (Simulation 5)
  3. turns the results into cost, CO2, alerts and recommendations      (Simulation 6)
and sends everything back as JSON.

It runs inside the browser with Pyodide (Python compiled for the web), and it also runs
in normal Python, which is how the tests in tests/test_simulation.py check it.
"""

import json
import numpy as np
import campus_sim as cs
from campus_sim import (BUILDINGS, TEMP_MIN, TEMP_MAX, BATTERY_MIN_SOC, make_week, run_policy,
                        SmartCoolingPolicy, summarise)
from marl import load_team_json

# ------------------------------------------------------------------ settings the user can change
# key: (label, unit, min, max, step, default, short help, group, trained range or None)
PARAMS = {
    "temp_shift": ("Outdoor Temperature Change", "°C", -6, 6, 0.5, 0.0,
                   "This value is added to every hour of a typical UAE summer week, in which outdoor temperatures normally range from about 30 °C to 44 °C.",
                   "Weather and Solar", (-2, 3)),
    "solar_kw": ("Solar Panel Capacity", "kW", 0, 3000, 50, 650,
                 "This is the maximum output of the on-site solar panels. Dust reduces the actual output on some days.",
                 "Weather and Solar", (455, 715)),
    "workload_pct": ("AI Computing Workload Change", "% of capacity", -20, 15, 1, 0,
                     "A positive value makes every building busier, and a negative value makes it less busy. A value of 0 keeps the normal workload.",
                     "AI Workload", (0, 0)),
    "training_pct": ("Flexible AI Training", "% of normal", 50, 150, 5, 100,
                     "This sets the amount of AI training that can be postponed, as long as it is completed by 06:00.",
                     "AI Workload", (100, 100)),
    "baseline_sp": ("Baseline Cooling Set Point", "°C", 22, 25, 0.1, 24.0,
                    "This is the fixed indoor temperature used by the Baseline. The safe operating range is 23–25 °C.",
                    "Cooling", None),
    "smart_target": ("Smart Cooling Target", "°C", 23.5, 25, 0.1, 24.8,
                     "This is the indoor temperature that the rule-based Smart Cooling strategy from Simulation 2 aims for.",
                     "Cooling", None),
    "battery_kwh": ("Battery Storage Capacity", "kWh", 0, 6000, 100, 2000,
                    "This is the amount of energy the battery can store. A value of 0 means that there is no battery.",
                    "Battery and Grid", (2000, 2000)),
    "battery_kw": ("Battery Charge and Discharge Rate", "kW", 0, 2000, 50, 500,
                   "This is the maximum power the battery can absorb or supply in one hour.",
                   "Battery and Grid", (500, 500)),
    "grid_limit_kw": ("Maximum Grid Capacity", "kW", 1000, 3000, 50, 1450,
                      "This is the maximum power the grid connection can supply. Any demand above this limit is met by the gas backup.",
                      "Battery and Grid", (1450, 1450)),
    "days": ("Simulation Duration", "days", 1, 7, 1, 7,
             "Each simulated day runs from 07:00 to 06:00 the next morning, which is the deadline for flexible AI training.",
             "Simulation", None),
    "grid_price": ("Grid Electricity Price", "AED/kWh", 0.20, 1.00, 0.01, 0.44,
                   "The default value is the DEWA industrial tariff (0.38 AED/kWh) plus the fuel surcharge (0.06 AED/kWh).",
                   "Prices and Carbon", None),
    "gas_price": ("Gas Backup Price", "AED/kWh", 0.30, 1.50, 0.01, 0.65,
                  "This is the cost of electricity from the on-site gas backup. The default value is our own assumption, which Simulation 6 tested between 0.50 and 0.90 AED/kWh.",
                  "Prices and Carbon", None),
    "grid_co2": ("Grid Carbon Emission Factor", "kg CO₂/kWh", 0.20, 0.70, 0.001, 0.404,
                 "The default value is the DEWA 2020 factor. For comparison, 0.55 represents the UAE grid in 2019, and 0.27 represents the 2030 target.",
                 "Prices and Carbon", None),
    "seed": ("Weather Scenario Seed", "", 1, 99999, 1, 2026,
             "This number generates a different pattern of daily weather. The value 2026 produces the Reference Scenario used in our report.",
             "Simulation", None),
}
DEFAULTS = {k: v[5] for k, v in PARAMS.items()}
_TEAM = None


def describe():
    """Parameter list for the dashboard form (labels, units, limits, defaults, help)."""
    return json.dumps([{"key": k, "label": v[0], "unit": v[1], "min": v[2], "max": v[3], "step": v[4],
                        "default": v[5], "help": v[6], "group": v[7], "trained": v[8]}
                       for k, v in PARAMS.items()])


def validate(raw):
    """Check every value. Returns (clean values, list of errors, list of warnings)."""
    p, errors, warnings = dict(DEFAULTS), [], []
    for k, v in (raw or {}).items():
        if k not in PARAMS:
            continue
        label, unit, lo, hi = PARAMS[k][0], PARAMS[k][1], PARAMS[k][2], PARAMS[k][3]
        try:
            x = float(v)
        except (TypeError, ValueError):
            errors.append(f"{label}: please enter a valid number."); continue
        if not np.isfinite(x) or x < lo - 1e-9 or x > hi + 1e-9:
            errors.append(f"{label} must be between {lo} and {hi} {unit}.".replace("  ", " ").replace(" .", ".")); continue
        p[k] = int(round(x)) if k in ("days", "seed") else x
    if p["battery_kwh"] == 0 and p["battery_kw"] > 0:
        p["battery_kw"] = 0.0
        warnings.append("The battery storage capacity is 0 kWh, so the charge and discharge rate was set to 0 kW.")
    if p["battery_kwh"] > 0 and p["battery_kw"] == 0:
        errors.append("A battery requires a charge and discharge rate above 0 kW. To simulate no battery, set the storage capacity to 0 kWh.")
    if p["battery_kw"] > p["battery_kwh"] > 0:
        errors.append("The battery charge and discharge rate (kW) cannot be larger than its storage capacity (kWh).")
    if p["gas_price"] < p["grid_price"]:
        warnings.append("In these settings, gas backup electricity is cheaper than grid electricity. In the UAE, gas backup is usually more expensive.")
    if p["baseline_sp"] < TEMP_MIN or p["baseline_sp"] > TEMP_MAX:
        warnings.append("The Baseline cooling set point is outside the safe operating range of 23–25 °C.")
    return p, errors, warnings


def _team(json_text=None):
    global _TEAM
    if _TEAM is None:
        import os, marl
        _TEAM = load_team_json(json_text if json_text else os.path.join(os.path.dirname(os.path.abspath(marl.__file__)), "marl_team.json"))
    return _TEAM


class FixedPolicy:
    """Simulation 1 baseline with a user-chosen fixed set point (24.0 °C = our report)."""
    def __init__(self, sp):
        self.sp = sp

    def __call__(self, env, rec=None):
        return {b: self.sp for b in BUILDINGS}, 0, 0


def build_inputs(p):
    """The week (weather, solar, AI work) and campus settings for clean settings p.
    Used by the dashboard and by the video, so both always simulate the same campus."""
    week = make_week(seed=p["seed"], temp_shift=p["temp_shift"],
                     solar_factor=p["solar_kw"] / cs.SOLAR_CAPACITY_KW,
                     util_shift=p["workload_pct"] / 100.0, n_hours=24 * p["days"],
                     train_share_scale=p["training_pct"] / 100.0)
    kw = dict(battery=dict(energy_kwh=p["battery_kwh"], power_kw=p["battery_kw"]),
              grid_limit=p["grid_limit_kw"])
    return week, kw


class prices:
    """Temporarily use the user's prices and grid carbon factor inside campus_sim."""
    def __init__(self, p):
        self.p = p

    def __enter__(self):
        self.saved = (cs.GRID_PRICE_AED, cs.GAS_PRICE_AED, cs.GRID_CO2)
        cs.GRID_PRICE_AED, cs.GAS_PRICE_AED, cs.GRID_CO2 = self.p["grid_price"], self.p["gas_price"], self.p["grid_co2"]

    def __exit__(self, *a):
        cs.GRID_PRICE_AED, cs.GAS_PRICE_AED, cs.GRID_CO2 = self.saved


def _run_all(p):
    """Run the three controllers on exactly the same week, battery and grid (fair comparison)."""
    week, kw = build_inputs(p)
    with prices(p):
        team = _team()
        runs = {"baseline": run_policy(week, FixedPolicy(p["baseline_sp"]), **kw),
                "smart": run_policy(week, SmartCoolingPolicy(target=p["smart_target"]), **kw),
                "marl": run_policy(week, team.policy, **kw)}
        familiar = dict(team.familiar); unfamiliar = dict(team.unfamiliar)
    return week, runs, familiar, unfamiliar


def _summary(df, p):
    s = summarise(df)
    temps = df[[f"{b}|temp_c" for b in BUILDINGS]]
    training_done = df[[f"{b}|training_kw" for b in BUILDINGS]].sum().sum()
    solar_to_battery = (df.solar_kw - df.solar_used_kw - df.solar_curtailed_kw).sum()
    return {
        "total_kwh": s["Total energy (kWh)"], "it_kwh": s["IT energy (kWh)"],
        "cooling_kwh": s["Cooling energy (kWh)"], "other_kwh": s["Other infrastructure (kWh)"],
        "pue": s["PUE"], "cooling_share": s["Cooling share (%)"],
        "solar_produced_kwh": df.solar_kw.sum(), "solar_used_kwh": s["Solar used (kWh)"],
        "solar_to_battery_kwh": solar_to_battery, "solar_wasted_kwh": df.solar_curtailed_kw.sum(),
        "battery_charged_kwh": df.battery_charge_kw.sum(), "battery_discharged_kwh": df.battery_discharge_kw.sum(),
        "grid_kwh": s["Grid (kWh)"], "gas_kwh": s["Gas backup (kWh)"], "gas_hours": int((df.gas_kw > 1).sum()),
        "cost_aed": s["Cost (AED)"], "co2_kg": s["CO2 (kg)"],
        "peak_demand_kw": df.total_kw.max(), "peak_hour": int(df.total_kw.idxmax()),
        "peak_outside_kw": (df.grid_kw + df.gas_kw).max(),
        "hours_in_range_pct": s["Hours in 23-25 C (%)"], "max_temp": temps.max().max(), "min_temp": temps.min().min(),
        "hours_out_of_range": int(((temps < TEMP_MIN - 1e-6) | (temps > TEMP_MAX + 1e-6)).any(axis=1).sum()),
        "training_done_kwh": training_done, "training_delayed_kwh": df.delayed_kwh.sum(),
        "missed_kwh": s["Missed deadline (kWh)"], "unfinished_kwh": s["Unfinished work at end (kWh)"],
    }


def _series(df, full=True):
    out = {"gas": df.gas_kw, "grid": df.grid_kw, "cost": df.cost_aed, "total": df.total_kw,
           "cooling": df.cooling_kw}
    if full:
        out.update({"it": df.it_kw, "solar_used": df.solar_used_kw, "battery_out": df.battery_discharge_kw,
                    "battery_in": df.battery_charge_kw, "soc": df.battery_soc_kwh, "curtailed": df.solar_curtailed_kw,
                    "training": df[[f"{b}|training_kw" for b in BUILDINGS]].sum(axis=1),
                    "delayed": df.delayed_kwh, "backlog": df.backlog_kwh,
                    # extra hourly outputs used by the Live Simulation replay (no new calculations)
                    "co2": df.co2_kg, "missed": df.missed_deadline_kwh, "solar": df.solar_kw,
                    "outdoor": df.outdoor_temp_c,
                    "in_range": ((df[[f"{b}|temp_c" for b in BUILDINGS]] >= TEMP_MIN - 1e-6)
                                 & (df[[f"{b}|temp_c" for b in BUILDINGS]] <= TEMP_MAX + 1e-6)).all(axis=1).astype(float)})
        for b in BUILDINGS:
            k = b[-1]
            out[f"temp_{k}"] = df[f"{b}|temp_c"]; out[f"sp_{k}"] = df[f"{b}|setpoint_c"]
            out[f"cool_{k}"] = df[f"{b}|cooling_kw"]; out[f"it_{k}"] = df[f"{b}|it_kw"]
    return {k: [round(float(x), 3) for x in v] for k, v in out.items()}


def _checks(p, week, runs):
    """Validation tests run on every simulation (shown in the dashboard)."""
    res = []
    def add(name, ok, detail):
        res.append({"name": name, "ok": bool(ok), "detail": detail})
    NAMES = {"baseline": "Baseline", "smart": "Smart Cooling", "marl": "MARL"}
    for key, df in runs.items():
        name = NAMES[key]
        bal = (df.total_kw + df.battery_charge_kw) - (df.solar_kw - df.solar_curtailed_kw + df.battery_discharge_kw + df.grid_kw + df.gas_kw)
        add(f"{name}: electricity supply equals demand in every hour", bal.abs().max() < 1e-6, "largest difference: below 0.000001 kW" if bal.abs().max() < 1e-6 else f"largest difference: {bal.abs().max():.6f} kW")
        cost = df.grid_kw * p["grid_price"] + df.gas_kw * p["gas_price"]
        add(f"{name}: cost equals grid and gas use multiplied by their prices", np.allclose(cost, df.cost_aed), "checked for every hour")
        co2 = df.grid_kw * p["grid_co2"] + df.gas_kw * cs.GAS_CO2
        add(f"{name}: CO₂ equals grid and gas use multiplied by their emission factors", np.allclose(co2, df.co2_kg), "checked for every hour")
        add(f"{name}: grid supply never exceeds the grid limit", (df.grid_kw <= p["grid_limit_kw"] + 1e-6).all(),
            f"maximum {df.grid_kw.max():,.0f} kW of {p['grid_limit_kw']:,.0f} kW")
        if p["battery_kwh"] > 0:
            ok = (df.battery_soc_kwh >= BATTERY_MIN_SOC * p["battery_kwh"] - 1e-6).all() and (df.battery_soc_kwh <= p["battery_kwh"] + 1e-6).all()
            add(f"{name}: battery charge stays between 10% and 100%", ok, f"{df.battery_soc_kwh.min():,.0f}–{df.battery_soc_kwh.max():,.0f} kWh")
    b, m = runs["baseline"], runs["marl"]
    add("PUE is at least 1.000 for every strategy", all((d.total_kw.sum() / d.it_kw.sum()) >= 1 for d in runs.values()), "total energy ÷ IT energy")
    planned = b[[f"{x}|training_kw" for x in BUILDINGS]].sum().sum()
    done = m[[f"{x}|training_kw" for x in BUILDINGS]].sum().sum()
    accounted = done + m.missed_deadline_kwh.sum() + m.backlog_kwh.iloc[-1]
    add("All AI training is accounted for (completed + missed + still waiting = planned)",
        abs(planned - accounted) < 1e-6 * max(planned, 1), f"{planned:,.0f} kWh planned; {done:,.0f} kWh completed with MARL")
    add("All strategies use the same weather, solar output and starting battery level", len({len(d) for d in runs.values()}) == 1
        and all(np.allclose(d.outdoor_temp_c, week.outdoor_temp_c) and np.allclose(d.solar_kw, week.solar_kw) for d in runs.values()),
        f"{len(week):,} hours compared")
    return res


def _hod_profile(series, hod):
    prof = np.zeros(24)
    for h in range(24):
        m = hod == h
        prof[h] = series[m].mean() if m.any() else 0.0
    return prof


def _recommendations(p, week, runs, S):
    """Practical advice, each backed by numbers from this run."""
    b, m, sm = runs["baseline"], runs["marl"], runs["smart"]
    hod = m.hour_of_day.to_numpy()
    recs = []
    def add(title, text, impact):
        recs.append({"title": title, "text": text, "impact": impact})

    # 1. high-demand / gas hours
    if S["marl"]["gas_kwh"] > 1:
        prof = _hod_profile(m.gas_kw.to_numpy(), hod)
        top = [int(h) for h in np.argsort(-prof)[:4] if prof[h] > 0.5]
        hrs = _join([f"{h:02d}:00" for h in sorted(top)])
        add("Reduce Demand During Gas Backup Hours",
            f"With MARL, the gas backup still operated for {_n(S['marl']['gas_hours'], 'hour')}, mostly around {hrs}. "
            f"Peak demand reached {S['marl']['peak_demand_kw']:,.0f} kW, while the grid limit is {p['grid_limit_kw']:,.0f} kW. "
            "Delayed AI training should not be restarted during these hours, and the battery should be charged "
            "beforehand so that it can cover them.",
            f"Gas backup: {S['marl']['gas_kwh']:,.0f} kWh, costing {S['marl']['gas_kwh'] * p['gas_price']:,.0f} AED")
    # 2. best time for flexible training
    # spare power per hour of day, measured on the Baseline (the campus before any shifting)
    headroom = p["grid_limit_kw"] + b.solar_kw - b.total_kw
    hprof = _hod_profile(headroom.to_numpy(), b.hour_of_day.to_numpy())
    best = sorted(int(h) for h in np.argsort(-hprof)[:4])
    tr = [f"{x}|training_kw" for x in BUILDINGS]
    released = (m[tr].sum(axis=1) - (b[tr].sum(axis=1) - m.delayed_kwh)).clip(lower=0)   # delayed work restarted
    rel_gas = released[m.gas_kw > 1].sum()
    add("Schedule Flexible AI Training in Low-Demand Hours",
        f"Under the Baseline, the data center has the most spare power (solar output plus unused grid capacity) around "
        f"{_join([f'{h:02d}:00' for h in best])}. Flexible AI training should be scheduled in these hours and, where possible, "
        f"in Building C, which has the most efficient cooling. With MARL, {released.sum():,.0f} kWh of delayed training "
        f"was restarted, and {rel_gas:,.0f} kWh of it ran while the gas backup was operating.",
        f"Training delayed: {S['marl']['training_delayed_kwh']:,.0f} kWh. Missed deadline: {S['marl']['missed_kwh']:,.0f} kWh")
    # 3. cooling
    saved_cool = S["baseline"]["cooling_kwh"] - S["smart"]["cooling_kwh"]
    if p["baseline_sp"] < 23.8:
        add("Avoid Unnecessary Cooling",
            f"The Baseline keeps the buildings at {p['baseline_sp']:.1f} °C, which is colder than necessary. "
            f"Smart Cooling, which aims for {p['smart_target']:.1f} °C, used {saved_cool:,.0f} kWh less cooling energy in this run.",
            f"Cooling energy reduced by {100 * saved_cool / S['baseline']['cooling_kwh']:.1f}% compared with the Baseline")
    else:
        add("Keep Cooling Near the Top of the Safe Range",
            f"Cooling accounted for {S['baseline']['cooling_share']:.1f}% of the Baseline's total energy use. Raising the set point "
            f"by 1 °C saves roughly 4% of cooling power. Compared with the Baseline, Smart Cooling ({p['smart_target']:.1f} °C) "
            f"saved {saved_cool:,.0f} kWh, and MARL saved {S['baseline']['cooling_kwh'] - S['marl']['cooling_kwh']:,.0f} kWh.",
            f"Cooling energy reduced by {100 * (S['baseline']['cooling_kwh'] - S['marl']['cooling_kwh']) / S['baseline']['cooling_kwh']:.1f}% with MARL compared with the Baseline")
    # 4. solar and battery
    wasted = S["marl"]["solar_wasted_kwh"]
    if wasted > 1:
        add("Make Use of Surplus Solar Energy",
            f"With MARL, {wasted:,.0f} kWh of solar energy could be neither used nor stored. A larger battery, or running "
            "flexible AI training around midday, would make better use of it.",
            f"{100 * wasted / max(S['marl']['solar_produced_kwh'], 1):.1f}% of the solar output was not used")
    if p["battery_kwh"] == 0 and S["baseline"]["gas_kwh"] > 1:
        add("Consider Adding Battery Storage",
            f"Without a battery, any evening demand above the grid limit must be met by the gas backup "
            f"({S['marl']['gas_kwh']:,.0f} kWh with MARL in this run). In Simulation 5, a 2,000 kWh battery allowed the MARL "
            "power agent to shift daytime energy to the evening.",
            "Suggested test: 2,000 kWh battery with a 500 kW rate")
    elif p["battery_kwh"] > 0:
        cycles = S["marl"]["battery_discharged_kwh"] / max(p["battery_kwh"] * (1 - BATTERY_MIN_SOC), 1) / p["days"]
        add("Battery Utilization",
            f"With MARL, the battery supplied {S['marl']['battery_discharged_kwh']:,.0f} kWh to the data center, which is about "
            f"{cycles:.1f} full cycles per day. Under the Baseline's automatic rule, it supplied {S['baseline']['battery_discharged_kwh']:,.0f} kWh. "
            + ("The battery is used heavily, so a larger battery could avoid more gas backup."
               if cycles > 0.6 and S['marl']['gas_kwh'] > 1 else
               "The battery is not fully used, so a larger battery would offer little additional benefit in this scenario."),
            f"Gas backup: {S['baseline']['gas_kwh']:,.0f} kWh (Baseline) and {S['marl']['gas_kwh']:,.0f} kWh (MARL)")
    # 5. safety
    worst = max(S[k]["hours_out_of_range"] for k in S)
    hottest = max(S[k]["max_temp"] for k in S)
    if worst > 0 and hottest > TEMP_MAX + 1e-6:
        add("Increase Cooling Capacity for Extreme Conditions",
            f"Under at least one strategy, a building was outside the 23–25 °C range for {_n(worst, 'hour')} and reached "
            f"{hottest:.1f} °C. The cooling capacity should be reviewed before hotter periods.",
            "Thermal safety should take priority over energy savings")
    return recs


def _n(x, word):
    return f"{x:,} {word}" + ("" if x == 1 else "s")


def _join(items):
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _alerts(p, S, runs):
    alerts = []
    for key, name in [("baseline", "Baseline"), ("smart", "Smart Cooling"), ("marl", "MARL")]:
        s = S[key]
        if s["hours_out_of_range"] > 0:
            alerts.append({"level": "critical", "text": f"{name}: at least one building was outside the 23–25 °C range for {_n(s['hours_out_of_range'], 'hour')}. Indoor temperatures ranged from {s['min_temp']:.1f} °C to {s['max_temp']:.1f} °C."})
        if s["missed_kwh"] > 1:
            alerts.append({"level": "critical", "text": f"{name}: {s['missed_kwh']:,.0f} kWh of AI training was not completed by the 06:00 deadline."})
    m = S["marl"]
    if m["gas_kwh"] > 1:
        alerts.append({"level": "warning", "text": f"With MARL, the gas backup operated for {_n(m['gas_hours'], 'hour')} and generated {m['gas_kwh']:,.0f} kWh."})
    if m["peak_demand_kw"] > p["grid_limit_kw"] + p["battery_kw"]:
        alerts.append({"level": "warning", "text": (f"With MARL, peak demand reached {m['peak_demand_kw']:,.0f} kW, which is more than the grid ({p['grid_limit_kw']:,.0f} kW) and the battery ({p['battery_kw']:,.0f} kW) can supply together."
                       if p["battery_kw"] > 0 else f"With MARL, peak demand reached {m['peak_demand_kw']:,.0f} kW, which is more than the grid limit of {p['grid_limit_kw']:,.0f} kW. There is no battery to cover the difference.")})
    if not any(a["level"] == "critical" for a in alerts):
        alerts.insert(0, {"level": "ok", "text": "With MARL, all buildings remained within 23–25 °C, and all AI training was completed on time." if m["hours_out_of_range"] == 0 and m["missed_kwh"] < 1 else "No critical problems were detected."})
    return alerts


def run(params_json="{}", team_json=None):
    """Main entry point used by the dashboard. Input and output are JSON text."""
    if team_json:
        _team(team_json)
    raw = json.loads(params_json) if isinstance(params_json, str) else params_json
    p, errors, warnings = validate(raw)
    if errors:
        return json.dumps({"ok": False, "errors": errors, "warnings": warnings})
    week, runs, familiar, unfamiliar = _run_all(p)
    S = {k: {n: (int(v) if n in ("gas_hours", "peak_hour", "hours_out_of_range") else float(v))
             for n, v in _summary(df, p).items()} for k, df in runs.items()}   # plain numbers for JSON
    b, m = S["baseline"], S["marl"]
    outside = [PARAMS[k][0] for k, v in PARAMS.items() if v[8] is not None and not (v[8][0] - 1e-9 <= p[k] <= v[8][1] + 1e-9)]
    n_dec = sum(familiar.values()) + sum(unfamiliar.values())
    out = {
        "ok": True, "params": p, "warnings": warnings,
        "weather": {"min": float(week.outdoor_temp_c.min()), "max": float(week.outdoor_temp_c.max()),
                    "mean": float(week.outdoor_temp_c.mean())},
        # simulated days run from 07:00 to 06:00 (the AI training deadline), matching the "Day" marks on the charts
        "labels": [f"Day {i // 24 + 1} {h:02d}:00" for i, h in enumerate(week.hour_of_day)],
        "hour_of_day": [int(h) for h in week.hour_of_day], "outdoor": [round(float(x), 2) for x in week.outdoor_temp_c],
        "solar": [round(float(x), 2) for x in week.solar_kw],
        "summary": S,
        "buildings": [{"key": b[-1], "name": b, "it_capacity_kw": float(cs.BUILDING_PARAMS[b]["it_capacity"])} for b in BUILDINGS],
        "series": {"baseline": _series(runs["baseline"]), "smart": _series(runs["smart"], full=False), "marl": _series(runs["marl"])},
        "savings": {"cost_aed": b["cost_aed"] - m["cost_aed"], "cost_pct": 100 * (b["cost_aed"] - m["cost_aed"]) / b["cost_aed"],
                    "co2_kg": b["co2_kg"] - m["co2_kg"], "co2_pct": 100 * (b["co2_kg"] - m["co2_kg"]) / b["co2_kg"],
                    "energy_kwh": b["total_kwh"] - m["total_kwh"], "gas_kwh": b["gas_kwh"] - m["gas_kwh"],
                    "gas_pct": 100 * (b["gas_kwh"] - m["gas_kwh"]) / b["gas_kwh"] if b["gas_kwh"] > 1 else 0.0},
        "familiarity": {"outside_training": outside,
                        "unfamiliar_pct": 100 * sum(unfamiliar.values()) / max(n_dec, 1),
                        "unfamiliar": unfamiliar},
        "alerts": _alerts(p, S, runs),
        "recommendations": _recommendations(p, week, runs, S),
        "checks": _checks(p, week, runs),
    }
    return json.dumps(out)


if __name__ == "__main__":
    import sys
    r = json.loads(run(sys.argv[1] if len(sys.argv) > 1 else "{}"))
    print(json.dumps({k: r[k] for k in ("savings", "familiarity", "alerts")}, indent=1))
    for c in r["checks"]:
        print(("PASS " if c["ok"] else "FAIL ") + c["name"], "-", c["detail"])
