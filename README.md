# Towards Sustainable AI: A Real-Time Energy Consumption Tracker for UAE Data Centers

IDS493 Capstone II, Zayed University. A simulated, Stargate-inspired AI campus with three buildings, controlled by five MARL agents (three cooling agents, one workload-scheduling agent and one battery agent).

The project has three parts. All three use **the same simulation code and the same trained agents**:

| Part | What it is | Main files |
|---|---|---|
| 1. Python simulations | Six notebooks that build up to MARL (Simulations 1–6) | `simulation/` |
| 2. Visual simulation (video) | A Full-HD replay of the test week that plays on a loop on a TV | `video/` |
| 3. Interactive dashboard | A web page where anyone can enter their own conditions and run the simulation | `index.html`, `dashboard/` |

> **Important:** all data is simulated (generated weather, solar and AI workload on a scaled-down campus). It is not measured data from a real data center.

---

## 1. Folder structure

```
Stargate_MARL_Project/
├── index.html                  ← the dashboard (open through a web server, see below)
├── run_dashboard.py            ← starts the dashboard on your computer
├── dashboard/
│   ├── app.js                  ← loads Python in the browser, shared settings, tabs, Detailed Analysis
│   ├── live.js                 ← Live Simulation tab: replays the hourly results hour by hour
│   ├── style.css               ← design (works on laptops and large TVs)
│   ├── engine.py               ← connects the dashboard to the simulation (Python)
│   └── params.json             ← the list of settings (labels, units, limits, defaults)
├── simulation/
│   ├── campus_sim.py           ← the campus model (Simulations 1–4)
│   ├── marl.py                 ← the MARL agents and training (Simulation 5)
│   ├── marl_team.pkl / .json   ← the trained agents (same agents, two file formats)
│   ├── plots.py                ← chart style
│   ├── Simulation_1 … 6.ipynb  ← the six notebooks
│   ├── figures/, *.csv         ← charts and result tables made by the notebooks
│   └── Simulation_Explanation.docx
├── video/
│   ├── make_video.py           ← makes the TV loop and the narrated video
│   ├── Stargate_MARL_Loop_TV.mp4
│   └── play_loop.html          ← plays the loop full-screen, forever
├── tests/
│   └── test_simulation.py      ← 31 validation tests
└── pyodide/                    ← (optional) offline copy of Python-for-the-web
```

---

## 2. How to run each part

### Requirements
Python 3.10 or newer, then once:
```
pip install numpy pandas matplotlib jupyter opencv-python pillow edge-tts gTTS
```
For the video you also need **ffmpeg** (Windows: `winget install ffmpeg`, Mac: `brew install ffmpeg`, Colab: already installed).

### 2.1 Python simulations
```
cd simulation
jupyter notebook
```
Open and run `Simulation_1_Baseline.ipynb` to `Simulation_6_Environmental_Financial_Analysis.ipynb` in order. Simulation 5 loads the trained agents from `marl_team.pkl`. To train again from scratch, set `RETRAIN = True` (about 7 minutes).

### 2.2 Visual simulation (TV loop)
From the project folder:
```
python video/make_video.py --loop-only     # silent Full-HD loop, about 1 minute to make
python video/make_video.py                 # also the narrated version (needs internet for the voice)
python video/make_video.py --scenario "{\"temp_shift\": 5}"   # any dashboard scenario
```
To show it at the poster: open `video/play_loop.html` in Chrome, click once and press **F11**. It plays on a loop with no sound. (Or open the MP4 in VLC and turn on *Loop*.)

### 2.3 Interactive dashboard
From the project folder:
```
python run_dashboard.py
```
Your browser opens `http://localhost:8000`. The first load takes about 10–20 seconds while Python starts inside the browser. After that, each run takes about one second.

The dashboard has two tabs:

- **Live Simulation** (opens first, fits on one screen): six main sliders, the scenario list, an *Advanced Settings…* window for the other eight settings, and playback controls. Select **Run Simulation** and watch the week play hour by hour: three live graphs (total demand, building temperatures, electricity supply), a picture of the three buildings and their power sources for the current hour, what each of the five agents decided in that hour, and eight cards with the **cumulative** results so far. At the end a summary table appears; with **Loop** on, the week restarts after 10 seconds.
- **Detailed Analysis**: the full previous dashboard (all parameters, every chart, the comparison table, recommendations, validation checks, methodology and limitations) for the **same** run. Switching tabs never starts a new simulation.

The dashboard opens in a dark "control room" theme, inspired by our supervisor's hackathon dashboards and easy to read on a TV. **Light Mode / Dark Mode** in the top bar switches the theme, and the browser remembers the choice.

Controls: **Pause/Resume** (or the space bar), **Restart**, **Speed** (0.5×, 1×, 2×, 4×; at 1× a 7-day week takes about 42 seconds), **Loop**, and **Full Screen** (or the F key). For the TV: open the dashboard, select Full Screen, and leave Loop on.

The Live Simulation is a *simulated real-time replay*: Python calculates the whole week first, and the page then shows those exact hourly results one hour at a time. Nothing is invented or smoothed, and the final values are identical to the Detailed Analysis tab.

If the `pyodide/` folder is present, the dashboard works **without internet** (good for the poster day). Without it, it downloads Python-for-the-web from the jsDelivr CDN.

---

## 3. How the dashboard is connected to the MARL model

The dashboard does **not** have its own model and shows **no stored results**.

1. `app.js` loads **Pyodide**, which is real Python compiled to run in a web browser.
2. It copies our real files into it: `campus_sim.py`, `marl.py`, `marl_team.json` and `engine.py`.
3. When you press **Run simulation**, your settings go to `engine.run()` in Python.
4. `engine.py` builds the week with `campus_sim.make_week()`, then runs three controllers in `campus_sim.Campus` on exactly the same week, battery and grid:
   - **Baseline:** a fixed set point (24 °C by default), training runs immediately, battery on its automatic rule (Simulation 1).
   - **Smart cooling:** the simple rule from Simulation 2.
   - **MARL:** the five trained agents from Simulation 5.
5. Python returns the totals, the hour-by-hour series, alerts, recommendations and validation checks. The page draws them.

With the default settings, the dashboard gives **exactly** the test-week numbers in our report (Baseline 103,901 AED, MARL 102,453 AED, gas backup 6,610 → 3,490 kWh). The video uses the same `engine.py`, so all three parts always agree.

### Settings you can change
| Setting | Unit | Range | Default | Agents trained at |
|---|---|---|---|---|
| Outdoor Temperature Change | °C | −6 to +6 | 0 | −2 to +3 |
| Solar Panel Capacity | kW | 0–3,000 | 650 | 455–715 |
| AI Computing Workload Change | % of capacity | −20 to +15 | 0 | 0 |
| Flexible AI Training | % of normal | 50–150 | 100 | 100 |
| Baseline Cooling Set Point | °C | 22–25 | 24.0 | not used by the agents |
| Smart Cooling Target | °C | 23.5–25 | 24.8 | not used by the agents |
| Battery Storage Capacity | kWh | 0–6,000 | 2,000 | 2,000 |
| Battery Charge and Discharge Rate | kW | 0–2,000 | 500 | 500 |
| Maximum Grid Capacity | kW | 1,000–3,000 | 1,450 | 1,450 |
| Simulation Duration | days | 1–7 | 7 | 3-day periods |
| Grid Electricity Price | AED/kWh | 0.20–1.00 | 0.44 | prices don't affect decisions |
| Gas Backup Price | AED/kWh | 0.30–1.50 | 0.65 | prices don't affect decisions |
| Grid Carbon Emission Factor | kg CO₂/kWh | 0.20–0.70 | 0.404 | does not affect decisions |
| Weather Scenario Seed | — | 1–99,999 | 2026 (Reference Scenario) | random weeks |

Values outside the range are refused, both in the page and again in Python. A battery speed larger than its capacity is refused too.

### Limits of the trained agents when you change the settings
- The agents **do not learn again** when you change settings. They use what they learned in Simulation 5.
- Settings outside the "trained at" column are marked in orange. The MARL result is still calculated, but it is less reliable.
- If the agents meet a situation they never saw in training, they use the Baseline action (24 °C, run training now, battery on automatic). The dashboard shows how often this happened.
- Example: with **no battery**, MARL is slightly *more* expensive than the Baseline (−0.3%), because the agents were trained with a battery. The dashboard shows this honestly.

---

## 4. What changed in this update

| Area | Change | Why |
|---|---|---|
| Video | Rebuilt as `video/make_video.py`: Full HD (1920×1080), larger and clearer text, a progress bar for the week | Readable on a large TV |
| Video | Plays about 30% faster (4.7 simulated hours per second instead of 3.6) | Supervisor's request |
| Video | New silent loop version that starts and ends on black, plus `play_loop.html` to play it forever | Continuous loop at the poster |
| Video | Uses `engine.py`, so it can show any dashboard scenario | Same numbers everywhere |
| Dashboard | New interactive dashboard (HTML, CSS, JavaScript + our Python running in the browser) | Supervisor's request |
| `marl.py` | Added `save_team_json` / `load_team_json` | The browser loads the agents from a JSON file instead of a pickle |
| `marl.py` | `MARLTeam.policy` now breaks ties the same way every time, and uses the Baseline action in situations the agents never saw in training. It also counts those situations | Before, unseen situations led to a random choice, so new settings could give different answers each run. **The report results do not change** (0 unseen situations on the test week and the 30 unseen weeks). |
| Tests | Added `tests/test_simulation.py` (31 tests) | Check calculations and consistency |
| Dashboard (December) | New **Live Simulation** tab that fits on one screen and replays the run hour by hour, with live graphs, a building picture, agent decisions, cumulative cards, playback controls, loop and full screen. The previous dashboard is kept as the **Detailed Analysis** tab | Supervisor's feedback: keep visitors' attention, one screen, real-time graphs |
| `engine.py` (December) | Returns a few more hourly values that already existed in the simulation (CO₂, missed training, solar, outdoor temperature, IT power per building, hours in range) and labels hours by simulated day (07:00–06:00). **No calculation changed** | Needed for the replay |
| Tests (December) | 5 more Python tests (36 in total) and `tests/test_dashboard_browser.py` (43 browser tests) | Check the replay matches the Python results |

The five-agent structure, the Q-learning method, the rewards, the training and the trained agents themselves are **unchanged**.

---

## 5. Calculations and validation tests

Each hour, for each building:

- IT power = capacity × (30% idle + 70% × utilisation)
- Heat to remove = IT heat + heat through the walls (UA × (outside − inside)) + heat from the neighbouring building + a correction towards the set point; limited by the cooling capacity
- Cooling power = heat removed ÷ COP, where COP improves about 4% per °C of set point and gets worse 2% per °C above 35 °C outside
- Campus demand = IT + cooling + 6% other infrastructure; **PUE = total ÷ IT**

Power supply order: solar → battery → grid (up to the limit) → gas backup.
**Cost** = grid kWh × grid price + gas kWh × gas price. **CO₂** = grid kWh × grid factor + gas kWh × 0.577.

`python tests/test_simulation.py` runs 36 tests. All pass:

- The report's numbers are reproduced exactly (Baseline 103,901 AED, Smart cooling 102,708 AED, MARL 102,453 AED, MARL gas 3,490 kWh)
- The JSON agents (dashboard) behave exactly like the pickle agents (notebooks) in every hour
- Running MARL twice gives the same result
- Energy balance every hour (largest gap 2×10⁻¹³ kW), total = IT + cooling + other, PUE = total ÷ IT
- Cost and CO₂ recalculated hour by hour, grid never above its limit, battery always between 10% and 100%
- All buildings stay in 23–25 °C, and no AI training is missed on the test week
- The model reacts in the right direction: hotter weather means more cooling, more solar means less grid, and a higher set point means less cooling
- The dashboard's own checks pass in 7 different scenarios
- Unrealistic inputs are refused
- The hourly values used by the Live Simulation add up exactly to the reported totals (4 scenarios)

`tests/test_dashboard_browser.py` checks the web page itself in a real browser (43 tests): playback, pause, speed, loop, tabs, sliders, warnings, full screen, no scrolling at six screen sizes from 1280×720 to 1920×1080, and that the final animated totals equal the Python results. See the top of the file for how to run it.

The dashboard also runs 18 of these checks on **every** run and shows them under *Validation checks for this run*.

**Fair comparison:** Baseline, Smart cooling and MARL always use the same generated week, the same solar, the same battery size and starting level, the same grid limit and the same prices. The MARL agents never saw the test week (seed 2026) during training.

---

## 6. Put the project online (GitHub + GitHub Pages)

1. Create a free account at github.com and click **New repository**. Name it, for example, `uae-ai-campus-marl`, and make it **Public**.
2. Click **uploading an existing file**, drag in **everything inside** `Stargate_MARL_Project` (not the folder itself), and click **Commit changes**. (Or use GitHub Desktop.)
3. Go to **Settings → Pages**. Under *Build and deployment*, choose **Deploy from a branch**, branch **main**, folder **/ (root)**, then **Save**.
4. After 1–2 minutes your dashboard is live at `https://YOUR-USERNAME.github.io/uae-ai-campus-marl/`.
5. Share links:
   - Dashboard: `https://YOUR-USERNAME.github.io/uae-ai-campus-marl/`
   - TV loop video: `https://YOUR-USERNAME.github.io/uae-ai-campus-marl/video/play_loop.html`
   - Code and notebooks: `https://github.com/YOUR-USERNAME/uae-ai-campus-marl`

   Tip: turn the dashboard link into a QR code for the poster.

GitHub Pages only serves files. That works here, because the Python runs inside each visitor's browser, so no server is needed. GitHub also shows the notebooks with their charts directly on the website.

Other options: **Netlify Drop** (drag the folder onto app.netlify.com/drop), or open the notebooks in **Google Colab** from GitHub.

### Updating the website you already published
Your site is already live, so you only need to replace the changed files in the same repository (the web address stays the same):

1. Open your repository on github.com and click **Add file → Upload files**.
2. Drag in `index.html`, the whole `dashboard` folder and the `tests` folder from this project, then click **Commit changes**. GitHub replaces the old files with the same names and adds the new one (`dashboard/live.js`).
3. Wait 1–2 minutes for GitHub Pages to update (the *Actions* tab shows a green tick when it is done).
4. Open the site and press **Ctrl + Shift + R** (Windows) or **Cmd + Shift + R** (Mac) once, so the browser loads the new version.

You do not need to upload `simulation/` or `pyodide/` again: they did not change.

### Poster-day checklist
- Open the dashboard once before the session starts, so the Python engine is loaded.
- Keep the `pyodide/` folder in the project, and run `python run_dashboard.py` on the laptop. Then the dashboard works even if the Wi-Fi is down.
- TV: open the dashboard, select **Full Screen**, and leave **Loop** on. (The video `video/play_loop.html` is still available as a backup.)
