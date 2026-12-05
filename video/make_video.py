# =====================================================================================
# STAGE 8 - MARL VISUAL SIMULATION (video)
# IDS493 Capstone II: Towards Sustainable AI (Stargate-inspired UAE AI campus)
#
# Makes two videos from our real simulation (nothing is pre-recorded or hard-coded):
#   1. Stargate_MARL_Loop_TV.mp4       - no voice, Full HD, made to play on a loop on a TV
#   2. Stargate_MARL_Narrated.mp4      - with the voice-over, for the presentation
#
# It uses the same files as the notebooks and the dashboard:
#   simulation/campus_sim.py, simulation/marl.py, simulation/marl_team.json, dashboard/engine.py
#
# Run from the project folder:
#   python video/make_video.py                    -> both videos, report test week
#   python video/make_video.py --loop-only        -> only the TV loop (fast, no internet needed)
#   python video/make_video.py --scenario '{"temp_shift": 5}'   -> any dashboard scenario
# In Google Colab: upload the project zip, unzip it, then run the same command with "!" in front.
# =====================================================================================
import argparse, asyncio, json, math, os, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [os.path.join(ROOT, "simulation"), os.path.join(ROOT, "dashboard")]

import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageFont
from campus_sim import BUILDINGS, GRID_LIMIT_KW, SmartCoolingPolicy, run_policy, summarise
import engine

ap = argparse.ArgumentParser()
ap.add_argument("--scenario", default="{}", help="dashboard settings as JSON, e.g. '{\"temp_shift\": 5}'")
ap.add_argument("--loop-only", action="store_true", help="make only the silent TV loop")
ap.add_argument("--out", default=HERE, help="folder for the videos")
ap.add_argument("--seconds", type=float, default=52, help="length of one loop (seconds)")
args = ap.parse_args()


# ------------------------------------------------------------------ 1. RUN THE SIMULATION
p, errors, warnings = engine.validate(json.loads(args.scenario))
if errors:
    sys.exit("Invalid scenario: " + " ".join(errors))
week, runs, familiar, unfamiliar = engine._run_all(p)          # Baseline, Smart cooling, MARL (same week)


class ScheduledBattery(SmartCoolingPolicy):                     # hand-written battery rule from Simulation 5
    def __call__(self, env, rec=None):
        sp, _, _ = super().__call__(env)
        return sp, 0, (1 if 9 <= env.hour_of_day() <= 14 else 0)


_, kw = engine.build_inputs(p)
with engine.prices(p):
    runs["rule"] = run_policy(week, ScheduledBattery(target=p["smart_target"]), **kw)
base, marl = runs["baseline"], runs["marl"]
S = {k: summarise(v) for k, v in runs.items()}
N = len(base)
BAT = p["battery_kwh"]


def pct(a, b):
    return 100 * (a - b) / a if a else 0.0


R = dict(gas_cut=pct(S["baseline"]["Gas backup (kWh)"], S["marl"]["Gas backup (kWh)"]),
         cool_cut=pct(S["baseline"]["Cooling energy (kWh)"], S["marl"]["Cooling energy (kWh)"]),
         cost_cut=pct(S["baseline"]["Cost (AED)"], S["marl"]["Cost (AED)"]),
         co2_cut=pct(S["baseline"]["CO2 (kg)"], S["marl"]["CO2 (kg)"]),
         cost_saved=S["baseline"]["Cost (AED)"] - S["marl"]["Cost (AED)"],
         cool_share=S["baseline"]["Cooling share (%)"], max_out=float(week.outdoor_temp_c.max()))
DEFAULT_RUN = all(abs(p[k] - engine.DEFAULTS[k]) < 1e-9 for k in engine.DEFAULTS)
print("Scenario:", "report test week" if DEFAULT_RUN else p)
for k, v in R.items():
    print(f"  {k:11s} {v:,.2f}")


# ------------------------------------------------------------------ 2. DRAWING (design space 1280x720, drawn at 1920x1080)
W0, H0, S_ = 1280, 720, 1.5
W, H, FPS = int(W0 * S_), int(H0 * S_), 30


def bgr(h):
    h = h.lstrip("#"); return (int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16))


C = dict(bg=bgr("#0b1220"), card=bgr("#141d2e"), border=bgr("#2a3a55"), text=bgr("#f2f4f8"), muted=bgr("#a3b0c2"),
         baseline=bgr("#257de0"), smart=bgr("#f47230"), marl=bgr("#00b894"), solar=bgr("#f2a600"), gas=bgr("#ec4647"),
         battery=bgr("#6a4ce2"), grid=bgr("#7f93ad"), band=bgr("#1f4a3a"))
BCOL = {"Building A": C["baseline"], "Building B": C["smart"], "Building C": C["marl"]}


def _font(bold, size):
    names = ["DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"]
    for d in ["/usr/share/fonts/truetype/dejavu/", ""]:
        for n in names:
            try:
                return ImageFont.truetype(d + n, size)
            except OSError:
                pass
    return ImageFont.load_default(size)


_FONTS = {}


def font(size, bold):
    k = (int(size * S_), bold)
    if k not in _FONTS:
        _FONTS[k] = _font(bold, k[0])
    return _FONTS[k]


class Canvas:
    """Shapes are drawn with OpenCV; text is collected and drawn with a real font at the end."""
    def __init__(self, bg):
        self.img = bg.copy(); self.texts = []

    def P(self, xy):
        return (int(round(xy[0] * S_)), int(round(xy[1] * S_)))

    def rect(self, p1, p2, color, th=-1):
        cv2.rectangle(self.img, self.P(p1), self.P(p2), color, th if th < 0 else max(1, int(th * S_)), cv2.LINE_AA)

    def line(self, p1, p2, color, th=1):
        cv2.line(self.img, self.P(p1), self.P(p2), color, max(1, int(th * S_)), cv2.LINE_AA)

    def circle(self, c, r, color, th=-1):
        cv2.circle(self.img, self.P(c), int(r * S_), color, th, cv2.LINE_AA)

    def poly(self, pts, color, th=2):
        a = (np.asarray(pts, float) * S_).astype(np.int32)
        if len(a) > 1:
            cv2.polylines(self.img, [a], False, color, max(1, int(th * S_)), cv2.LINE_AA)

    def panel(self, p1, p2, border=None, top=None):
        self.rect(p1, p2, C["card"]); self.rect(p1, p2, border or C["border"], 1)
        if top:
            self.rect(p1, (p2[0], p1[1] + 5), top)

    def text(self, s, xy, size=16, color=None, bold=False, align="left"):
        self.texts.append((s, xy, size, color or C["text"], bold, align))

    def finish(self, alpha=1.0):
        im = Image.fromarray(self.img); d = ImageDraw.Draw(im)
        for s, (x, y), size, color, bold, align in self.texts:
            f = font(size, bold); w = d.textlength(s, font=f)
            X = x * S_ - (w if align == "right" else w / 2 if align == "center" else 0)
            d.text((X, y * S_), s, font=f, fill=color, anchor="ls")      # y = text baseline
        out = np.asarray(im)
        return out if alpha >= 1 else (out.astype(np.float32) * max(0.0, alpha)).astype(np.uint8)


BG = np.zeros((H, W, 3), np.uint8)
for yy in range(H):
    BG[yy, :] = np.array(C["bg"]) * (1 - 0.35 * yy / H)


def clock(h):
    return f"Day {int(base.day.iloc[h])}  {int(base.hour_of_day.iloc[h]):02d}:00"


# ------------------------------------------------------------------ 3. SCENES
def intro(cv, t):
    cv.text("STARGATE-INSPIRED AI CAMPUS, UAE", (640, 105), 40, bold=True, align="center")
    cv.text("Live replay of our Python simulation  ·  Baseline vs 5 MARL agents", (640, 145), 20, C["muted"], align="center")
    info = {"Building A": ("600 kW of computers", "mostly AI training", "oldest cooling"),
            "Building B": ("500 kW of computers", "mixed AI work", "average cooling"),
            "Building C": ("450 kW of computers", "mostly AI answers", "newest cooling")}
    for i, b in enumerate(BUILDINGS):
        a = min(1.0, max(0.0, (t - 0.05 - i * 0.1) / 0.15))
        if a <= 0:
            continue
        x = 170 + i * 330
        cv.panel((x, 185), (x + 280, 470), BCOL[b], BCOL[b])
        cv.text(b.upper(), (x + 140, 230), 26, BCOL[b], True, "center")
        for j, line in enumerate(info[b]):
            cv.text(line, (x + 140, 272 + j * 30), 18, align="center")
        cv.text("Cooling agent " + b[-1], (x + 140, 378), 18, C["marl"], True, "center")
        for k in range(4):
            cv.rect((x + 50 + k * 48, 395), (x + 80 + k * 48, 452), C["border"])
            for m in range(4):
                on = math.sin(t * 40 + i + k + m) > -0.3
                cv.line((x + 55 + k * 48, 405 + m * 12), (x + 75 + k * 48, 405 + m * 12), C["marl"] if on else C["muted"], 2)
    if t > 0.45:
        cv.text("+ Workload agent (delays flexible AI training)     + Power agent (battery)", (640, 535), 22, align="center")
        cv.text(f"Solar {p['solar_kw']:,.0f} kW  →  battery {BAT:,.0f} kWh  →  grid (max {p['grid_limit_kw']:,.0f} kW)  →  gas backup",
                (640, 575), 19, C["muted"], align="center")
        cv.text("Simulated data, not real measurements", (640, 640), 17, C["solar"], True, "center")


def week_scene(cv, prog):
    h = min(N - 1, int(prog * N))
    rb, rm = base.iloc[h], marl.iloc[h]
    # header + timeline
    cv.panel((20, 14), (1260, 76))
    cv.text("MARL CONTROL OF THE CAMPUS  ·  hour by hour", (38, 46), 24, bold=True)
    cv.text(f"{clock(h)}   ·   outside {rm.outdoor_temp_c:.1f} °C", (1242, 46), 24, C["solar"], True, "right")
    cv.rect((38, 60), (1242, 66), C["border"]); cv.rect((38, 60), (38 + 1204 * (h + 1) / N, 66), C["marl"])

    # buildings (MARL)
    for i, b in enumerate(BUILDINGS):
        x, y = 20 + i * 205, 88
        cv.panel((x, y), (x + 195, y + 255), BCOL[b], BCOL[b])
        cv.text(b, (x + 14, y + 34), 21, BCOL[b], True)
        temp, sp = rm[f"{b}|temp_c"], rm[f"{b}|setpoint_c"]
        cv.text(f"{temp:.1f} °C", (x + 14, y + 86), 40, bold=True)
        cv.text(f"agent set point {sp:.1f} °C", (x + 14, y + 112), 15, C["marl"])
        x0, x1, by = x + 14, x + 181, y + 132
        tx = lambda v: x0 + (min(25.5, max(22.5, v)) - 22.5) / 3 * (x1 - x0)
        cv.rect((x0, by), (x1, by + 10), C["border"]); cv.rect((tx(23), by), (tx(25), by + 10), C["band"])
        cv.circle((tx(temp), by + 5), 7, C["text"])
        cv.text("23", (tx(23), by + 30), 14, C["muted"], align="center"); cv.text("25", (tx(25), by + 30), 14, C["muted"], align="center")
        cv.text(f"Computers  {rm[f'{b}|it_kw']:.0f} kW", (x + 14, y + 200), 17)
        cv.text(f"Cooling  {rm[f'{b}|cooling_kw']:.0f} kW", (x + 14, y + 226), 17)
        cv.text(f"baseline {rb[f'{b}|cooling_kw']:.0f} kW", (x + 14, y + 247), 14, C["muted"])

    # power supply now
    x0, y0 = 640, 88
    cv.panel((x0, y0), (1260, y0 + 255))
    cv.text("Where the power comes from now", (x0 + 16, y0 + 32), 20, bold=True)
    sc = 470 / max(2100.0, p["grid_limit_kw"] * 1.3)
    for j, (name, r, col) in enumerate([("Baseline", rb, C["baseline"]), ("MARL", rm, C["marl"])]):
        yy = y0 + 56 + j * 58
        cv.text(name, (x0 + 16, yy + 24), 18, col, True)
        xx = x0 + 120
        for key, c in [("solar_used_kw", C["solar"]), ("battery_discharge_kw", C["battery"]), ("grid_kw", C["grid"]), ("gas_kw", C["gas"])]:
            w = r[key] * sc
            if w > 1:
                cv.rect((xx, yy), (xx + w - 2, yy + 32), c); xx += w
    lim = x0 + 120 + p["grid_limit_kw"] * sc
    cv.line((lim, y0 + 50), (lim, y0 + 156), C["text"], 1)
    cv.text("grid limit", (lim, y0 + 176), 14, C["muted"], align="center")
    for k, (lab, c) in enumerate([("Solar", C["solar"]), ("Battery", C["battery"]), ("Grid", C["grid"]), ("Gas backup", C["gas"])]):
        cv.rect((x0 + 120 + k * 118, y0 + 192), (x0 + 134 + k * 118, y0 + 206), c)
        cv.text(lab, (x0 + 140 + k * 118, y0 + 205), 15, C["muted"])
    if BAT > 0:
        soc = rm.battery_soc_kwh / BAT
        cv.text("Battery (power agent)", (x0 + 16, y0 + 240), 16)
        cv.rect((x0 + 200, y0 + 225), (x0 + 400, y0 + 245), C["border"]); cv.rect((x0 + 200, y0 + 225), (x0 + 200 + 200 * soc, y0 + 245), C["battery"])
        state = "discharging" if rm.battery_discharge_kw > 1 else "charging" if rm.battery_charge_kw > 1 else "waiting"
        cv.text(f"{100 * soc:.0f}%  {state}", (x0 + 412, y0 + 242), 17, C["text"], True)

    # gas chart
    cx0, cy0, cx1, cy1 = 20, 356, 1260, 556
    cv.panel((cx0, cy0), (cx1, cy1))
    cv.text("Gas backup through the week (kW)", (cx0 + 16, cy0 + 28), 19, bold=True)
    cv.text("Baseline", (cx1 - 210, cy0 + 28), 18, C["baseline"], True); cv.text("MARL", (cx1 - 80, cy0 + 28), 18, C["marl"], True)
    px0, px1, py0, py1 = cx0 + 62, cx1 - 20, cy0 + 44, cy1 - 32
    gmax = max(base.gas_kw.max(), marl.gas_kw.max(), 50) * 1.1
    for v in np.arange(0, gmax, 200 if gmax > 450 else 100):
        yv = py1 - v / gmax * (py1 - py0)
        cv.line((px0, yv), (px1, yv), C["border"], 1); cv.text(f"{v:.0f}", (px0 - 8, yv + 5), 14, C["muted"], align="right")
    for d in range(int(np.ceil(N / 24))):
        cv.text(f"Day {d + 1}", (px0 + (d * 24 + 4) / N * (px1 - px0), cy1 - 10), 14, C["muted"])
    xs = lambda i: px0 + i / max(N - 1, 1) * (px1 - px0)
    ys = lambda v: py1 - v / gmax * (py1 - py0)
    if h > 0:
        cv.poly([(xs(i), ys(v)) for i, v in enumerate(base.gas_kw.to_numpy()[:h + 1])], C["baseline"], 2)
        cv.poly([(xs(i), ys(v)) for i, v in enumerate(marl.gas_kw.to_numpy()[:h + 1])], C["marl"], 2)
    cv.line((xs(h), py0), (xs(h), py1), C["muted"], 1)

    # running totals
    cb, cm = base.iloc[:h + 1], marl.iloc[:h + 1]
    inr = 100 * np.mean([cm[f"{b}|temp_c"].between(23 - 1e-6, 25 + 1e-6).mean() for b in BUILDINGS])
    cards = [("Money saved so far", f"{cb.cost_aed.sum() - cm.cost_aed.sum():,.0f} AED", f"Baseline {cb.cost_aed.sum():,.0f} · MARL {cm.cost_aed.sum():,.0f}"),
             ("Gas avoided so far", f"{cb.gas_kw.sum() - cm.gas_kw.sum():,.0f} kWh", f"Baseline {cb.gas_kw.sum():,.0f} · MARL {cm.gas_kw.sum():,.0f}"),
             ("CO₂ avoided so far", f"{(cb.co2_kg.sum() - cm.co2_kg.sum()) / 1000:,.2f} t", f"Baseline {cb.co2_kg.sum() / 1000:,.1f} t · MARL {cm.co2_kg.sum() / 1000:,.1f} t"),
             ("Safety (23–25 °C)", f"{inr:.0f}% of hours", f"Training delayed now {rm.delayed_kwh:,.0f} kWh · missed {cm.missed_deadline_kwh.sum():,.0f}")]
    for k, (title, big, small) in enumerate(cards):
        x = 20 + k * 312
        cv.panel((x, 572), (x + 302, 706), C["marl"] if k < 3 else C["border"])
        cv.text(title, (x + 16, 602), 17, C["muted"])
        cv.text(big, (x + 16, 650), 30, C["marl"] if k < 3 else C["text"], True)
        cv.text(small, (x + 16, 688), 14, C["muted"])


def results(cv, t):
    days = p["days"]
    cv.text(f"RESULTS FOR THE {'TEST WEEK' if DEFAULT_RUN else f'{days}-DAY SCENARIO'}", (640, 92), 36, bold=True, align="center")
    cols = [("Baseline", "baseline", C["baseline"]), ("Smart cooling", "smart", C["smart"]),
            ("Smart + battery rule", "rule", C["battery"]), ("MARL", "marl", C["marl"])]
    rows = [("Cooling energy (kWh)", "Cooling energy (kWh)", "{:,.0f}", 1), ("Gas backup (kWh)", "Gas backup (kWh)", "{:,.0f}", 1),
            ("Cost (AED)", "Cost (AED)", "{:,.0f}", 1), ("CO₂ (tonnes)", "CO2 (kg)", "{:,.1f}", 1000),
            ("Hours in 23–25 °C", "Hours in 23-25 C (%)", "{:.0f}%", 1)]
    for j, (n, _, c) in enumerate(cols):
        cv.text(n, (420 + j * 225, 150), 19, c, True, "center")
    for i, (lab, key, f, div) in enumerate(rows):
        if t < 0.04 + i * 0.06:
            break
        y = 205 + i * 56
        cv.line((60, y - 36), (1220, y - 36), C["border"], 1)
        cv.text(lab, (60, y), 19, C["muted"])
        for j, (_, k, _) in enumerate(cols):
            cv.text(f.format(S[k][key] / div), (420 + j * 225, y), 22, bold=(k == "marl"), align="center")
    if t > 0.4:
        cv.text(f"MARL vs Baseline: gas −{R['gas_cut']:.0f}%, cooling −{R['cool_cut']:.0f}%, cost −{R['cost_cut']:.1f}%, CO₂ −{R['co2_cut']:.1f}%"
                if R["cost_cut"] >= 0 else f"In this scenario MARL costs {-R['cost_cut']:.1f}% more than the Baseline", (640, 520), 24, C["marl"], True, "center")
        cv.text("A hand-written battery rule is still slightly cheaper, but MARL found its strategy without being told.", (640, 565), 18, align="center")
        cv.text("Simulated, scaled-down campus. Next step: coordinated MARL (MAPPO) on realistic data.", (640, 605), 17, C["muted"], align="center")
        cv.text("Try your own conditions on our interactive dashboard", (640, 668), 18, C["solar"], True, "center")


def render(path, seconds, shares, audio=None):
    """shares = (intro, week, results) as fractions of the length."""
    frames = int(seconds * FPS)
    raw = path.replace(".mp4", "_raw.mp4")
    vw = cv2.VideoWriter(raw, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    e1, e2 = shares[0], shares[0] + shares[1]
    for fr in range(frames):
        t = fr / frames
        cv = Canvas(BG)
        if t < e1:
            s = t / e1; intro(cv, s); a = min(s / 0.12, (1 - s) / 0.08)
        elif t < e2:
            s = (t - e1) / (e2 - e1); week_scene(cv, s); a = min(s / 0.02, (1 - s) / 0.012)
        else:
            s = (t - e2) / (1 - e2); results(cv, s); a = min(s / 0.07, (1 - s) / 0.07)
        vw.write(cv.finish(min(1.0, a)))
        if fr % (FPS * 5) == 0:
            print(f"  {path.split(os.sep)[-1]}: {100 * fr / frames:.0f}%", flush=True)
    vw.release()
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", raw]
    if audio:
        cmd += ["-i", audio, "-c:a", "aac", "-b:a", "192k", "-shortest"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", path]
    subprocess.run(cmd, check=True)
    os.remove(raw)
    print("Saved", path)


# ------------------------------------------------------------------ 4. MAKE THE VIDEOS
if shutil.which("ffmpeg") is None:
    sys.exit("Please install ffmpeg first (Colab: !apt-get install -y ffmpeg).")
os.makedirs(args.out, exist_ok=True)

# (a) silent TV loop: 4.7 simulated hours per second (about 30% faster than before), ends black like it starts
render(os.path.join(args.out, "Stargate_MARL_Loop_TV.mp4"), args.seconds, (0.12, 0.68, 0.20))

# (b) narrated version
if not args.loop_only:
    NARRATION = (
        "This is our Stargate-inspired AI campus in the U A E. Three buildings run A I training and inference "
        f"through a hot summer week, with outdoor temperatures up to {R['max_out']:.0f} degrees. "
        f"In the baseline, cooling uses about {R['cool_share']:.0f} percent of the energy, and every evening, when the sun sets "
        "but the heat stays, the campus goes over its grid limit and burns expensive gas backup. "
        "Now five A I agents take control: three cooling agents, a workload agent for flexible A I training, "
        "and a power agent for the battery. They learned by trial and error, and have never seen this week before. "
        "Watch the battery. The power agent learned on its own to charge it during the day and use it in the evening, instead of gas. "
        f"Over the week, MARL cut gas backup by {R['gas_cut']:.0f} percent, cooling energy by {R['cool_cut']:.0f} percent, "
        f"and cost by {R['cost_cut']:.1f} percent, while every building stayed between twenty-three and twenty-five degrees "
        "and all A I work finished on time. The savings are modest in our simplified model, and a hand-written battery rule "
        "still did slightly better. Next, we will test coordinated methods such as MAPPO on more realistic data.")
    audio = os.path.join(args.out, "narration.mp3")

    async def _edge(voice):
        import edge_tts
        await edge_tts.Communicate(NARRATION, voice, rate="+5%").save(audio)

    ok = False
    for voice in ["en-AE-HamdanNeural", "en-AE-FatimaNeural", "en-US-AndrewNeural"]:
        try:
            asyncio.run(_edge(voice)); ok = os.path.getsize(audio) > 1000
            if ok:
                print("Voice:", voice); break
        except Exception as e:
            print(f"  voice {voice} not available ({type(e).__name__})")
    if not ok:
        try:
            from gtts import gTTS
            gTTS(text=NARRATION, lang="en", tld="ae").save(audio); ok = True; print("Voice: Google TTS")
        except Exception as e:
            print(f"No voice service reachable ({type(e).__name__}); skipping the narrated video. The TV loop is ready.")
    if not ok and os.path.exists(audio):
        os.remove(audio)
    if ok:
        dur = float(json.loads(subprocess.check_output(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", audio]))["format"]["duration"])
        render(os.path.join(args.out, "Stargate_MARL_Narrated.mp4"), dur + 1.0, (0.18, 0.64, 0.18), audio)
