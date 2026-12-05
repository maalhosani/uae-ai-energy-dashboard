"""
marl.py - Simulation 5: cooperative Multi-Agent Reinforcement Learning (MARL).

Five agents work as a team to lower cost and CO2 while keeping every building at 23-25 C
and finishing all AI work on time:
  * 3 cooling agents   - one per building, each picks its building's set point
  * 1 workload agent   - decides whether flexible AI training runs now or is delayed
  * 1 power agent      - decides how the campus battery is charged / discharged

Method: independent Q-learning (tabular). Each agent keeps its own Q-table.
This is the simplest MARL method and a common starting point; more advanced
methods such as MAPPO are planned for the next phase.
"""

import json
import numpy as np
from campus_sim import (Campus, BUILDINGS, TEMP_MIN, TEMP_MAX, DEADLINE_HOUR, GRID_PRICE_AED, GRID_CO2,
                        GAS_PRICE_AED, GAS_CO2,
                        make_week, run_policy, baseline_policy)

SETPOINT_ACTIONS = [23.5, 24.0, 24.5, 24.9]   # cooling agent choices (deg C)
N_WORKLOAD_ACTIONS = 3                         # run now / delay 50% / delay 100%
N_POWER_ACTIONS = 3                            # auto / charge from grid / discharge

CO2_WEIGHT_AED_PER_KG = 0.25   # how much the team values 1 kg CO2 (shadow carbon price)
TEMP_PENALTY = 30.0            # per deg C outside 23-25 C, per building, per hour
MISSED_PENALTY = 2.0           # AED-equivalent per kWh of AI work not done by the deadline
STORED_VALUE = GRID_PRICE_AED + CO2_WEIGHT_AED_PER_KG * GRID_CO2   # value of 1 kWh left in the battery
# Reward design. Naug et al. (2024) found that how much reward agents share matters. Here:
#  - cooling agents learn from their own building's cooling cost (their effect is local);
#  - the power agent gets 80% from the battery's own contribution and 20% from the team;
#  - the workload agent changes the whole campus, so it learns from the team reward only.
OWN_SHARE = {"cool": 1.0, "power": 0.8}


# ---------------------------------------------------------------- states
def _hour_block(env):
    return env.hour_of_day() // 3                                  # 8 blocks of 3 hours

def cooling_state(env, b):
    out = env.outdoor()
    o = 0 if out < 34 else (1 if out < 40 else 2)
    t = env.temp[b]
    i = 0 if t < 23.8 else (1 if t < 24.5 else 2)
    return (BUILDINGS.index(b), _hour_block(env), o, i)

def _hour(env):
    return env.hour_of_day()

def workload_state(env):
    bl = env.backlog
    k = 0 if bl < 1 else (1 if bl < 500 else (2 if bl < 1500 else 3))
    return (_hour(env), k)

def power_state(env):
    if env.bat_e <= 0:
        s = 0
    else:
        s = min(9, int(10 * env.soc / env.bat_e))     # battery level in 10% steps
    return (_hour(env), s)


# ---------------------------------------------------------------- agents
class QAgent:
    def __init__(self, n_actions, rng, alpha=0.1, gamma=0.99):
        self.q, self.n, self.rng = {}, n_actions, rng
        self.alpha, self.gamma = alpha, gamma

    def values(self, s):
        if s not in self.q:
            self.q[s] = np.zeros(self.n)
        return self.q[s]

    def act(self, s, eps):
        if self.rng.random() < eps:
            return int(self.rng.integers(self.n))
        v = self.values(s)
        return int(self.rng.choice(np.flatnonzero(v == v.max())))

    def learn(self, s, a, r, s2, done):
        target = r if done else r + self.gamma * self.values(s2).max()
        v = self.values(s)
        v[a] += self.alpha * (target - v[a])

    def learn_nstep(self, states, actions, rewards, n):
        """n-step Q-learning on a finished episode: each decision is credited with the
        next n hours of team reward, so e.g. charging the battery at noon is linked to
        the gas it saves in the evening."""
        T = len(rewards)
        for t in range(T):
            end = min(t + n, T)
            g = sum((self.gamma ** (k - t)) * rewards[k] for k in range(t, end))
            if end < T:
                g += (self.gamma ** (end - t)) * self.values(states[end]).max()
            v = self.values(states[t])
            v[actions[t]] += self.alpha * (g - v[actions[t]])


class MARLTeam:
    def __init__(self, seed=0):
        self.rng = np.random.default_rng(seed)
        # The three cooling agents share one Q-table (parameter sharing): each still
        # acts for its own building (the building is part of its state), but all three
        # learn from each other's experience.
        shared = QAgent(len(SETPOINT_ACTIONS), self.rng)
        self.cool = {b: shared for b in BUILDINGS}
        self.work = QAgent(N_WORKLOAD_ACTIONS, self.rng)
        self.power = QAgent(N_POWER_ACTIONS, self.rng)

    def observe(self, env):
        return ({b: cooling_state(env, b) for b in BUILDINGS}, workload_state(env), power_state(env))

    def choose(self, obs, eps, active=None):
        """active = which agent group explores this episode ('cool', 'work', 'power');
        the other groups act greedily. None = everyone explores."""
        cs, ws, ps = obs
        e = lambda g: eps if active in (None, g) else 0.0
        ca = {b: self.cool[b].act(cs[b], e("cool")) for b in BUILDINGS}
        return ca, self.work.act(ws, e("work")), self.power.act(ps, e("power"))

    # Default actions used only for situations the agents never met in training
    # (an untrained Q-table row is all zeros, so "greedy" would be a random tie-break).
    # Defaults = the baseline behaviour: 24.0 C, run training now, battery on auto.
    DEFAULT_ACTIONS = {"cool": SETPOINT_ACTIONS.index(24.0), "work": 0, "power": 0}

    def _greedy(self, agent, s, group):
        v = agent.q.get(s)
        if v is None or np.all(v == v[0]):          # never learned anything for this situation
            self.unfamiliar[group] += 1
            return self.DEFAULT_ACTIONS[group]
        self.familiar[group] += 1
        return int(np.flatnonzero(v == v.max())[0])

    def reset_counters(self):
        self.familiar = {"cool": 0, "work": 0, "power": 0}
        self.unfamiliar = {"cool": 0, "work": 0, "power": 0}

    def policy(self, env):
        """Greedy policy (no exploration) for evaluation, same interface as other controllers.
        Deterministic: the same inputs always give the same decisions."""
        if not hasattr(self, "familiar") or env.t == 0:
            self.reset_counters()
        cs, ws, ps = self.observe(env)
        sp = {b: SETPOINT_ACTIONS[self._greedy(self.cool[b], cs[b], "cool")] for b in BUILDINGS}
        return sp, self._greedy(self.work, ws, "work"), self._greedy(self.power, ps, "power")


def save_team_json(team, path):
    """Save the trained Q-tables as plain JSON (used by the web dashboard; no pickle needed)."""
    def tab(agent):
        return [[list(k), [float(x) for x in v]] for k, v in agent.q.items()]
    data = {"setpoint_actions": SETPOINT_ACTIONS, "cool": tab(team.cool[BUILDINGS[0]]),
            "work": tab(team.work), "power": tab(team.power)}
    with open(path, "w") as f:
        json.dump(data, f)


def load_team_json(path_or_text):
    """Rebuild a trained MARLTeam from the JSON file written by save_team_json."""
    text = path_or_text if path_or_text.lstrip().startswith("{") else open(path_or_text).read()
    data = json.loads(text)
    team = MARLTeam(seed=0)
    for agent, key in [(team.cool[BUILDINGS[0]], "cool"), (team.work, "work"), (team.power, "power")]:
        agent.q = {tuple(k): np.array(v, dtype=float) for k, v in data[key]}
    return team


def step_cost(rec):
    """Team cost for one hour (lower is better)."""
    c = rec["cost_aed"] + CO2_WEIGHT_AED_PER_KG * rec["co2_kg"]
    for b in BUILDINGS:
        t = rec[f"{b}|temp_c"]
        c += TEMP_PENALTY * (max(0.0, TEMP_MIN - t) + max(0.0, t - TEMP_MAX))
    c += MISSED_PENALTY * rec["missed_deadline_kwh"]
    return c


# How far ahead each agent's decision is credited (hours). Cooling affects the next hour or
# two; a battery charged at noon pays off in the evening; delayed training must be finished
# by 06:00, up to a day later. (Similar to DeepEE's use of two time-scales.)
N_STEP = {"cool": 2, "power": 12, "work": 24}


def building_cost(rec, b, base_cool_kw):
    """Own-building part of a cooling agent's reward: cooling electricity saved compared
    with the baseline (valued at the marginal source, gas if gas is running, else grid),
    minus a penalty for leaving the 23-25 C range."""
    gas_on = rec["gas_kw"] > 1
    price = (GAS_PRICE_AED + CO2_WEIGHT_AED_PER_KG * GAS_CO2) if gas_on else STORED_VALUE
    t = rec[f"{b}|temp_c"]
    pen = TEMP_PENALTY * (max(0.0, TEMP_MIN - t) + max(0.0, t - TEMP_MAX))
    return (base_cool_kw - rec[f"{b}|cooling_kw"]) * price - pen


def battery_contribution(rec):
    """Own part of the power agent's reward: how much cheaper/cleaner this hour was than if
    the battery had done nothing (energy put into the battery is valued at the end)."""
    w = CO2_WEIGHT_AED_PER_KG
    idle = rec["grid_if_battery_idle_kw"] * (GRID_PRICE_AED + w * GRID_CO2) + rec["gas_if_battery_idle_kw"] * (GAS_PRICE_AED + w * GAS_CO2)
    actual = rec["grid_kw"] * (GRID_PRICE_AED + w * GRID_CO2) + rec["gas_kw"] * (GAS_PRICE_AED + w * GAS_CO2)
    return idle - actual


def train(n_episodes=40000, campus_kwargs=None, seed=0, log_every=4000, episode_hours=72,
          n_step=None, pool_size=400):
    """Train the team on many randomly generated 3-day periods (07:00 to 06:00), never the
    test week. Each episode starts with a random battery level, and energy left in the
    battery at the end is valued, so the agents neither waste nor hoard stored energy.
    The three agent groups take turns exploring; each learns from its own reward (see OWN_SHARE)."""
    campus_kwargs = campus_kwargs or {}
    team = MARLTeam(seed)
    rng = np.random.default_rng(seed + 1)

    # a pool of training periods, each with its baseline cost (computed once, reused)
    pool = []
    for _ in range(pool_size):
        week = make_week(seed=10_000 + int(rng.integers(1_000_000)),
                         temp_shift=float(rng.uniform(-2, 3)),
                         solar_factor=float(rng.uniform(0.7, 1.1)),
                         n_hours=episode_hours)
        soc0 = float(rng.uniform(0.1, 1.0))
        kw = dict(campus_kwargs, init_soc_frac=soc0)
        base = run_policy(week, baseline_policy, **kw)
        pool.append((week, kw, base.apply(step_cost, axis=1).to_numpy(), base.battery_soc_kwh.iloc[-1],
                     {b: base[f"{b}|cooling_kw"].to_numpy() for b in BUILDINGS}))

    history = []
    for ep in range(n_episodes):
        frac = ep / max(1, n_episodes - 1)
        eps = max(0.03, 1.0 - 1.3 * frac)          # explore less and less, then mostly use what was learned
        alpha = 0.10 * (1 - frac) + 0.02
        for ag in {id(a): a for a in [*team.cool.values(), team.work, team.power]}.values():
            ag.alpha = alpha
        active = ["power", "work", "cool"][ep % 3]   # groups take turns exploring

        week, kw, base_cost, base_soc_end, base_cool = pool[int(rng.integers(len(pool)))]
        env = Campus(week, **kw)
        traj = {"cool": {b: ([], []) for b in BUILDINGS}, "work": ([], []), "power": ([], [])}
        rewards = []
        cool_rewards = {b: [] for b in BUILDINGS}
        power_rewards = []
        soc_start = env.soc
        obs = team.observe(env)
        done = False
        while not done:
            ca, wa, pa = team.choose(obs, eps, active)
            for b in BUILDINGS:
                traj["cool"][b][0].append(obs[0][b]); traj["cool"][b][1].append(ca[b])
            traj["work"][0].append(obs[1]); traj["work"][1].append(wa)
            traj["power"][0].append(obs[2]); traj["power"][1].append(pa)
            t = env.t
            rec, done = env.step({b: SETPOINT_ACTIONS[ca[b]] for b in BUILDINGS}, wa, pa)
            r = (base_cost[t] - step_cost(rec)) / 10.0       # shared team reward
            if done:   # value of energy left in the battery compared with the baseline
                r += STORED_VALUE * (env.soc - base_soc_end) / 10.0
            rewards.append(r)
            for b in BUILDINGS:
                own = building_cost(rec, b, base_cool[b][t]) / 10.0
                cool_rewards[b].append(OWN_SHARE["cool"] * own + (1 - OWN_SHARE["cool"]) * r)
            own_p = battery_contribution(rec) / 10.0
            if done:
                own_p += STORED_VALUE * (env.soc - soc_start) / 10.0
            power_rewards.append(OWN_SHARE["power"] * own_p + (1 - OWN_SHARE["power"]) * r)
            if not done:
                obs = team.observe(env)
        ns = n_step or N_STEP
        for b in BUILDINGS:
            team.cool[b].learn_nstep(*traj["cool"][b], cool_rewards[b], ns["cool"])
        team.work.learn_nstep(*traj["work"], rewards, ns["work"])
        team.power.learn_nstep(*traj["power"], power_rewards, ns["power"])

        history.append({"episode": ep + 1, "epsilon": eps,
                        "saving_vs_baseline_aed": float(np.sum(rewards)) * 10.0})
        if log_every and (ep + 1) % log_every == 0:
            recent = np.mean([h["saving_vs_baseline_aed"] for h in history[-log_every:]])
            print(f"episode {ep+1:6d}  epsilon {eps:.2f}  avg saving vs baseline per 3 days {recent:8.1f} AED-eq")
    return team, history
