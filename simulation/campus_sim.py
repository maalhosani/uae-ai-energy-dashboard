"""
campus_sim.py - shared model for all Stargate-inspired capstone simulations.

Every simulation notebook (1 to 6) imports this file, so all of them use the
same buildings, weather, cooling physics and power system. Each simulation
only changes ONE thing (the controller or the scenario), which keeps the
comparisons fair.

IMPORTANT: this is a scaled-down, illustrative model. The data are generated
(synthetic), not measurements from Stargate or any UAE data center.
Units: power in kW, energy in kWh (1-hour steps), temperature in deg C.
"""

import numpy as np
import pandas as pd

# ----------------------------------------------------------------------------
# 1. Assumptions (all in one place so they can be reported in a table)
# ----------------------------------------------------------------------------

HOURS_PER_WEEK = 168
TEMP_MIN, TEMP_MAX = 23.0, 25.0          # allowed indoor range (inside ASHRAE 18-27 C)

BUILDINGS = ["Building A", "Building B", "Building C"]

# IT capacity (kW), average utilisation, share of the load that is AI training
# (training is flexible and can be delayed; inference cannot), how inference
# splits between GPT-2 and ResNet, cooling efficiency (COP) at 24 C indoor and
# 35 C outdoor, envelope heat gain (kW per deg C), thermal mass (kWh per deg C).
BUILDING_PARAMS = {
    "Building A": dict(it_capacity=600, base_util=0.75, train_share=0.70, gpt2_share=0.60,
                       cop_ref=3.2, ua=3.5, thermal_mass=150.0),
    "Building B": dict(it_capacity=500, base_util=0.60, train_share=0.45, gpt2_share=0.70,
                       cop_ref=3.6, ua=3.0, thermal_mass=130.0),
    "Building C": dict(it_capacity=450, base_util=0.50, train_share=0.15, gpt2_share=0.70,
                       cop_ref=4.0, ua=2.5, thermal_mass=120.0),
}

IDLE_FRACTION = 0.30          # servers draw 30% of capacity even when idle ("background")
OTHER_INFRA_FRACTION = 0.06   # UPS losses, lighting, etc. as a share of IT power
COOLING_CAPACITY_FACTOR = 1.3 # max heat each cooling plant can remove = 1.3 x IT capacity

# Heat transfer between neighbouring buildings (kW per deg C). A-B and B-C share walls.
COUPLING = {("Building A", "Building B"): 1.5, ("Building B", "Building C"): 1.5}

# Cooling efficiency rules of thumb
COP_GAIN_PER_DEG_SETPOINT = 0.04   # ~4% better per +1 C set point (industry estimate)
COP_LOSS_PER_DEG_OUTDOOR = 0.02    # chillers lose efficiency on hotter days
COP_MIN = 1.5

# Power system
SOLAR_CAPACITY_KW = 650.0
GRID_LIMIT_KW = 1450.0        # grid connection limit; above this, on-site gas backup runs
DEADLINE_HOUR = 6             # delayed training must finish by 06:00 (overnight batch window)
RELEASE_LIMIT_KWH = 150.0     # max delayed work restarted per hour (except at the deadline)
BATTERY_DEFAULT = dict(energy_kwh=0.0, power_kw=0.0)
BATTERY_EFF = 0.95            # one-way charge / discharge efficiency
BATTERY_MIN_SOC = 0.10

# Cost and carbon (sources in the explanation document)
GRID_PRICE_AED = 0.38 + 0.06  # DEWA industrial top slab + fuel surcharge (AED/kWh)
GAS_PRICE_AED = 0.65          # ASSUMED cost of on-site gas backup (AED/kWh), above the grid price
GRID_CO2 = 0.404              # kg CO2 per kWh, DEWA grid emission factor
GAS_CO2 = 0.577               # kg CO2 per kWh: IPCC gas 56.1 kg/GJ at 35% turbine efficiency
SOLAR_CO2 = 0.0


# ----------------------------------------------------------------------------
# 2. Weather, solar and workload (generated data)
# ----------------------------------------------------------------------------

def make_week(seed=2026, temp_shift=0.0, solar_factor=1.0, util_shift=0.0,
              n_hours=HOURS_PER_WEEK, start_hour=7, train_share_scale=1.0):
    """Generate one week (168 hours) of hourly UAE-summer weather, solar output and AI demand.
    The week runs from 07:00 on day 1 to 06:00 on day 8, so it ends exactly at the
    06:00 deadline for delayed training and every strategy completes the same work."""
    rng = np.random.default_rng(seed)
    h = np.arange(n_hours)
    hod = (h + start_hour) % 24
    day = (h + start_hour) // 24
    n_days = int(day.max()) + 1

    daily_mean = 36.0 + rng.normal(0, 1.2, n_days)
    outdoor = (daily_mean[day] + 6.5 * np.sin(2 * np.pi * (hod - 9) / 24)
               + rng.normal(0, 0.4, n_hours) + temp_shift)

    daylight = np.clip(np.sin(np.pi * (hod - 6) / 12.5), 0, None)   # sunrise ~6:00, sunset ~18:30
    dust = rng.uniform(0.85, 1.0, n_days)                            # dust/haze per day
    solar = SOLAR_CAPACITY_KW * solar_factor * daylight * dust[day]

    data = {"hour": h, "hour_of_day": hod, "day": day + 1,
            "outdoor_temp_c": outdoor, "solar_kw": solar}
    for b in BUILDINGS:
        p = BUILDING_PARAMS[b]
        total = np.clip(p["base_util"] + util_shift + 0.10 * np.sin(2 * np.pi * (hod - 9) / 24)
                        + rng.normal(0, 0.03, n_hours), 0.15, 0.95)
        share = min(0.9, p["train_share"] * train_share_scale)
        training = np.clip(p["base_util"] * share * (1 + rng.normal(0, 0.05, n_hours)),
                           0, None)
        training = np.minimum(training, total * 0.9)
        data[f"{b}|train_util"] = training
        data[f"{b}|infer_util"] = total - training
    return pd.DataFrame(data)


# ----------------------------------------------------------------------------
# 3. The campus environment
# ----------------------------------------------------------------------------

class Campus:
    """Three-building AI campus. Call reset(), then step() once per hour."""

    def __init__(self, week, battery=None, grid_limit=GRID_LIMIT_KW,
                 cop_factor=1.0, cooling_capacity_factor=COOLING_CAPACITY_FACTOR,
                 init_soc_frac=BATTERY_MIN_SOC):
        self.week = week.reset_index(drop=True)
        self.n = len(self.week)
        bat = battery or BATTERY_DEFAULT
        self.bat_e, self.bat_p = bat["energy_kwh"], bat["power_kw"]
        self.grid_limit = grid_limit
        self.cop_factor = cop_factor
        self.qmax = {b: cooling_capacity_factor * BUILDING_PARAMS[b]["it_capacity"] for b in BUILDINGS}
        self.init_soc_frac = init_soc_frac
        # fast arrays (looking values up in a DataFrame every hour is slow)
        w = self.week
        self._hod = w.hour_of_day.to_numpy(int); self._day = w.day.to_numpy(int)
        self._out = w.outdoor_temp_c.to_numpy(float); self._solar = w.solar_kw.to_numpy(float)
        self._tr = {b: w[f"{b}|train_util"].to_numpy(float) for b in BUILDINGS}
        self._inf = {b: w[f"{b}|infer_util"].to_numpy(float) for b in BUILDINGS}
        self.reset()

    def hour_of_day(self):
        return int(self._hod[self.t])

    def outdoor(self):
        return float(self._out[self.t])

    def reset(self):
        self.t = 0
        self.temp = {b: 24.0 for b in BUILDINGS}
        self.soc = self.init_soc_frac * self.bat_e
        self.backlog = 0.0               # delayed training work (kWh of dynamic IT energy)
        self.last_gas = 0.0
        self.records = []
        return self

    # --- helpers ---------------------------------------------------------
    def cop(self, b, setpoint, outdoor):
        p = BUILDING_PARAMS[b]
        c = (p["cop_ref"] * self.cop_factor
             * (1 + COP_GAIN_PER_DEG_SETPOINT * (setpoint - 24.0))
             * (1 - COP_LOSS_PER_DEG_OUTDOOR * (outdoor - 35.0)))
        return max(COP_MIN, c)

    def neighbours_heat(self, b):
        q = 0.0
        for (x, y), u in COUPLING.items():
            if b == x:
                q += u * (self.temp[y] - self.temp[b])
            elif b == y:
                q += u * (self.temp[x] - self.temp[b])
        return q

    # --- one hour ------------------------------------------------------------
    def step(self, setpoints, workload_action=0, power_action=0):
        """
        setpoints       : dict building -> indoor set point (deg C)
        workload_action : 0 = run training now (+ catch up on delayed work)
                          1 = delay 50% of new training
                          2 = delay 100% of new training
        power_action    : 0 = auto (store spare solar; use battery only to avoid gas)
                          1 = also charge battery from spare grid capacity
                          2 = discharge battery as much as possible
        """
        t = self.t
        hod, outdoor, solar = int(self._hod[t]), float(self._out[t]), float(self._solar[t])

        # ---------------- workload (when and where AI training runs) ----------
        # Safety rule: if delayed work could no longer finish by the deadline,
        # the scheduler is overridden and restarts delayed work now.
        hours_left = (DEADLINE_HOUR - hod) % 24
        if self.backlog > max(0, hours_left - 1) * RELEASE_LIMIT_KWH or hod == DEADLINE_HOUR:
            workload_action = 0
        util, train_run, infer = {}, {}, {}
        new_backlog = 0.0
        for b in BUILDINGS:
            cap = BUILDING_PARAMS[b]["it_capacity"]
            tr, inf = self._tr[b][t], self._inf[b][t]
            delay_frac = {0: 0.0, 1: 0.5, 2: 1.0}[workload_action]
            new_backlog += tr * delay_frac * cap * (1 - IDLE_FRACTION)
            train_run[b] = tr * (1 - delay_frac)
            infer[b] = inf
            util[b] = tr * (1 - delay_frac) + inf

        # catch up on delayed work (action 0), or forced at the daily deadline (06:00)
        released = 0.0
        limit = self.backlog if hod == DEADLINE_HOUR else min(self.backlog, RELEASE_LIMIT_KWH)
        if workload_action == 0 or hod == DEADLINE_HOUR:
            # most efficient building first (spatial shifting)
            for b in sorted(BUILDINGS, key=lambda x: -BUILDING_PARAMS[x]["cop_ref"]):
                if released >= limit - 1e-9:
                    break
                cap = BUILDING_PARAMS[b]["it_capacity"]
                spare_util = max(0.0, 0.95 - util[b])
                take = min(limit - released, spare_util * cap * (1 - IDLE_FRACTION))
                util[b] += take / (cap * (1 - IDLE_FRACTION))
                train_run[b] += take / (cap * (1 - IDLE_FRACTION))
                self.backlog -= take
                released += take
        missed = 0.0
        if hod == DEADLINE_HOUR:            # work still not done at the deadline is dropped and penalised
            missed = self.backlog
            self.backlog = 0.0
        self.backlog += new_backlog

        # ---------------- IT power and cooling per building --------------------
        rec = {"hour": self.t, "hour_of_day": hod, "day": int(self._day[t]),
               "outdoor_temp_c": outdoor, "solar_kw": solar}
        it_total = cool_total = 0.0
        new_temp = {}
        for b in BUILDINGS:
            p = BUILDING_PARAMS[b]
            cap = p["it_capacity"]
            it = cap * (IDLE_FRACTION + (1 - IDLE_FRACTION) * util[b])
            sp = setpoints[b]
            q_env = p["ua"] * (outdoor - self.temp[b])
            q_nb = self.neighbours_heat(b)
            q_needed = it + q_env + q_nb + p["thermal_mass"] * (self.temp[b] - sp)
            q_cool = float(np.clip(q_needed, 0.0, self.qmax[b]))
            t_next = self.temp[b] + (it + q_env + q_nb - q_cool) / p["thermal_mass"]
            cop = self.cop(b, 0.5 * (self.temp[b] + t_next), outdoor)
            cool = q_cool / cop
            new_temp[b] = t_next
            it_total += it
            cool_total += cool

            dyn = cap * (1 - IDLE_FRACTION)
            rec[f"{b}|it_kw"] = it
            rec[f"{b}|cooling_kw"] = cool
            rec[f"{b}|temp_c"] = t_next
            rec[f"{b}|setpoint_c"] = sp
            rec[f"{b}|cop"] = cop
            rec[f"{b}|background_kw"] = cap * IDLE_FRACTION
            rec[f"{b}|training_kw"] = dyn * train_run[b]
            rec[f"{b}|gpt2_kw"] = dyn * infer[b] * p["gpt2_share"]
            rec[f"{b}|resnet_kw"] = dyn * infer[b] * (1 - p["gpt2_share"])
            rec[f"{b}|neighbour_heat_kw"] = q_nb
        self.temp = new_temp

        other = OTHER_INFRA_FRACTION * it_total
        demand = it_total + cool_total + other

        # ---------------- power supply: solar -> battery -> grid -> gas ----------
        solar_used = min(solar, demand)
        surplus = solar - solar_used
        deficit = demand - solar_used
        room = (self.bat_e - self.soc)
        avail = max(0.0, self.soc - BATTERY_MIN_SOC * self.bat_e)

        ch_solar = min(surplus, self.bat_p, room / BATTERY_EFF) if self.bat_e > 0 else 0.0
        ch_grid = 0.0
        if self.bat_e > 0 and power_action == 1:
            headroom = max(0.0, self.grid_limit - deficit)
            ch_grid = min(self.bat_p - ch_solar, (room - ch_solar * BATTERY_EFF) / BATTERY_EFF, headroom)
            ch_grid = max(0.0, ch_grid)
        if self.bat_e > 0 and power_action == 2:
            dis = min(self.bat_p, avail * BATTERY_EFF, deficit)
        elif self.bat_e > 0:
            dis = min(self.bat_p, avail * BATTERY_EFF, max(0.0, deficit - self.grid_limit))
        else:
            dis = 0.0
        if ch_grid > 0:
            dis = 0.0
        self.soc += (ch_solar + ch_grid) * BATTERY_EFF - dis / BATTERY_EFF

        need = deficit - dis + ch_grid
        grid = min(self.grid_limit, need)
        gas = max(0.0, need - grid)
        curtailed = surplus - ch_solar
        self.last_gas = gas

        cost = grid * GRID_PRICE_AED + gas * GAS_PRICE_AED
        co2 = grid * GRID_CO2 + gas * GAS_CO2

        grid_nb = min(self.grid_limit, deficit)            # what would happen with the battery idle
        gas_nb = deficit - grid_nb
        rec.update({"grid_if_battery_idle_kw": grid_nb, "gas_if_battery_idle_kw": gas_nb})
        rec.update({"it_kw": it_total, "cooling_kw": cool_total, "other_kw": other,
                    "total_kw": demand, "solar_used_kw": solar_used, "solar_curtailed_kw": curtailed,
                    "battery_charge_kw": ch_solar + ch_grid, "battery_discharge_kw": dis,
                    "battery_soc_kwh": self.soc, "grid_kw": grid, "gas_kw": gas,
                    "cost_aed": cost, "co2_kg": co2, "backlog_kwh": self.backlog,
                    "missed_deadline_kwh": missed, "delayed_kwh": new_backlog,
                    "workload_action": workload_action, "power_action": power_action})
        self.records.append(rec)
        self.t += 1
        done = self.t >= self.n
        return rec, done

    def results(self):
        return pd.DataFrame(self.records)


# ----------------------------------------------------------------------------
# 4. Controllers used in Simulations 1 and 2
# ----------------------------------------------------------------------------

def baseline_policy(env, rec=None):
    """Simulation 1: fixed 24 C set point, training runs immediately, battery on auto."""
    return {b: 24.0 for b in BUILDINGS}, 0, 0


class SmartCoolingPolicy:
    """Simulation 2: rule-based smart cooling.
    Lets each building warm up gradually (max +0.4 C per hour) to 24.8 C,
    still inside the 23-25 C range. On extreme-heat hours (>44 C) it keeps a
    0.3 C safety margin. No AI training involved."""
    def __init__(self, target=24.8, ramp=0.4):
        self.target, self.ramp = target, ramp
        self.sp = {b: 24.0 for b in BUILDINGS}

    def __call__(self, env, rec=None):
        outdoor = env.outdoor()
        goal = self.target - (0.3 if outdoor > 44 else 0.0)
        for b in BUILDINGS:
            self.sp[b] = min(goal, self.sp[b] + self.ramp) if self.sp[b] < goal else goal
        return dict(self.sp), 0, 0


def run_policy(week, policy, **campus_kwargs):
    env = Campus(week, **campus_kwargs)
    done = False
    while not done:
        sp, wa, pa = policy(env)
        _, done = env.step(sp, wa, pa)
    return env.results()


# ----------------------------------------------------------------------------
# 5. Summary numbers used in every simulation
# ----------------------------------------------------------------------------

def summarise(df, name=""):
    temps = df[[f"{b}|temp_c" for b in BUILDINGS]]
    inside = ((temps >= TEMP_MIN - 1e-6) & (temps <= TEMP_MAX + 1e-6)).all(axis=1).mean() * 100
    s = {
        "Scenario": name,
        "IT energy (kWh)": df.it_kw.sum(),
        "Cooling energy (kWh)": df.cooling_kw.sum(),
        "Other infrastructure (kWh)": df.other_kw.sum(),
        "Total energy (kWh)": df.total_kw.sum(),
        "Cooling share (%)": 100 * df.cooling_kw.sum() / df.total_kw.sum(),
        "PUE": df.total_kw.sum() / df.it_kw.sum(),
        "Solar used (kWh)": df.solar_used_kw.sum(),
        "Grid (kWh)": df.grid_kw.sum(),
        "Gas backup (kWh)": df.gas_kw.sum(),
        "Cost (AED)": df.cost_aed.sum(),
        "CO2 (kg)": df.co2_kg.sum(),
        "Hours in 23-25 C (%)": inside,
        "Max temp (C)": temps.max().max(),
        "Missed deadline (kWh)": df.missed_deadline_kwh.sum(),
        "Unfinished work at end (kWh)": df.backlog_kwh.iloc[-1],
    }
    return s


def summary_table(results: dict):
    t = pd.DataFrame([summarise(df, k) for k, df in results.items()]).set_index("Scenario")
    return t.round(3)
