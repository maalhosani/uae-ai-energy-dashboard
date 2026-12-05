"""plots.py - one consistent chart style for every simulation figure."""
import os
import matplotlib.pyplot as plt

FIG_DIR = "figures"
os.makedirs(FIG_DIR, exist_ok=True)

# Fixed colours: each thing always has the same colour in every figure.
COLORS = {
    "Building A": "#257de0", "Building B": "#f47230", "Building C": "#00b894",
    "Baseline": "#257de0", "Smart cooling": "#f47230", "MARL": "#00b894",
    "Smart cooling + rule battery": "#6a4ce2",
    "IT": "#257de0", "Cooling": "#f47230", "Other": "#9c9c9c",
    "Solar": "#f2a600", "Grid": "#257de0", "Gas backup": "#ec4647", "Battery": "#6a4ce2",
    "BERT training": "#257de0", "GPT-2 inference": "#f47230",
    "ResNet inference": "#00b894", "Background": "#9c9c9c",
}

plt.rcParams.update({
    "figure.dpi": 110, "savefig.dpi": 160, "font.size": 10,
    "axes.spines.top": False, "axes.spines.right": False,
    "axes.edgecolor": "#666666", "axes.labelcolor": "#191919",
    "xtick.color": "#666666", "ytick.color": "#666666",
    "axes.grid": True, "grid.color": "#e6e6e6", "grid.linewidth": 0.8,
    "axes.titleweight": "bold", "axes.titlesize": 11, "legend.frameon": False,
    "lines.linewidth": 2.0,
})


def save(fig, name):
    fig.tight_layout()
    path = os.path.join(FIG_DIR, name)
    fig.savefig(path, bbox_inches="tight")
    return path


def day_ticks(ax, n_hours=168):
    ax.set_xticks(range(0, n_hours + 1, 24))
    ax.set_xticklabels([f"Day {i+1}" for i in range(n_hours // 24 + 1)])
    ax.set_xlim(0, n_hours - 1)
