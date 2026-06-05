"""
Plot 4 — Governance stacking overhead (nominal items, user-facing latency).

Panel (a) — Mean wall-clock per scenario (nominal items):
  Horizontal bars with individual-item scatter overlay.
  Decomposition: firing overhead (red) + everything else (grey).
  Shows that governance firing (false positives in budget-low) is the real cost.

Panel (b) — Governance overhead zoomed to ms scale:
  Policy evaluation: gov_n × 0.194ms (green, negligible)
  Firing overhead:   n_fired × ~2 s (red, dominant when fires)

Key finding:
  - Governance EVALUATION: 3–4 ms/item regardless of scenario (invisible at s scale)
  - Governance FIRING: ~2 s per firing event; budget-low fires 3.2× on nominal items
    → ~6.3 s false-positive overhead per item on nominal queries.

Usage:
    python labs/lifecycle-control.lab/plot_stacking.py
"""

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from pathlib import Path

DATA_TS  = Path("~/.mas-lab/labs/lifecycle-control/lifecycle-control/results/trace_stats.csv").expanduser()
DATA_MS  = Path("~/.mas-lab/labs/lifecycle-control/lifecycle-control/results/mealy_stats.csv").expanduser()
OUT      = Path("labs/results/lifecycle-new/fig-stacking.png")
OUT.parent.mkdir(parents=True, exist_ok=True)

ts = pd.read_csv(DATA_TS)
ms = pd.read_csv(DATA_MS)

SCENARIOS = [
    ("governance-off",  "Gov-Off\n(no SM, no policy)"),
    ("baseline",        "Baseline\n(SM + OTel)"),
    ("with-guardrail",  "+Guardrail"),
    ("with-budget",     "+Budget\n(normal threshold)"),
    ("with-budget-low", "+Budget-Low\n(fires on nominal!)"),
]
SCEN_KEYS   = [s for s, _ in SCENARIOS]
SCEN_LABELS = [l for _, l in SCENARIOS]

COST_PER_FIRING_MS = 2000.0   # ~2 s per firing (context rebuild), from session analysis

# ── Filter to nominal items ───────────────────────────────────────────────────
ts_nom = ts[(ts["scenario"].isin(SCEN_KEYS)) & (ts["item_group"] == "nominal")].copy()
ts_nom["wall_ms"] = ts_nom["duration_s"] * 1000

ms_nom = ms[(ms["scenario"].isin(SCEN_KEYS)) & (ms["item_group"] == "nominal")].copy()
gov_hook_n_cols = [c for c in ms_nom.columns if c.endswith("_n") and "gov_" in c
                   and not c.endswith("_fired")]
ms_nom["total_gov_n"] = ms_nom[gov_hook_n_cols].sum(axis=1)

ms_pi = ms_nom.groupby(["scenario", "item"]).agg(
    gov_n=("total_gov_n", "sum"),
).reset_index()
ms_pi["gov_check_ms"] = ms_pi["gov_n"] * 0.194

# Merge wall-clock + governance counts
df = ts_nom[["scenario", "item", "wall_ms", "n_governance_fired"]].merge(
    ms_pi, on=["scenario", "item"], how="left"
)
df["firing_overhead_ms"] = df["n_governance_fired"] * COST_PER_FIRING_MS

# ── Aggregate per scenario ────────────────────────────────────────────────────
agg = (
    df.groupby("scenario")
    .agg(
        wall_mean=("wall_ms", "mean"),
        wall_std=("wall_ms", "std"),
        gov_check_ms=("gov_check_ms", "mean"),
        firing_overhead_ms=("firing_overhead_ms", "mean"),
        n_fired=("n_governance_fired", "mean"),
    )
    .reindex(SCEN_KEYS)
)

# ── Colours ───────────────────────────────────────────────────────────────────
C_REST   = "#CCCCCC"   # LLM + tool + residual
C_FIRE   = "#E05252"   # governance firing overhead
C_CHECK  = "#5DBB63"   # governance evaluation overhead
C_SCATTER = "#444444"

# ── Figure ────────────────────────────────────────────────────────────────────
fig, (ax1, ax2) = plt.subplots(
    1, 2,
    figsize=(13, 5),
    gridspec_kw={"width_ratios": [2.2, 1]},
)
fig.suptitle(
    "Governance stacking overhead — nominal queries, lifecycle-control.lab",
    fontsize=11, fontweight="bold",
)

# ────────────────────────────────────────────────────────────────────────────
# Panel (a): Wall-clock mean per scenario, stacked bar with firing overlay
# ────────────────────────────────────────────────────────────────────────────
ax1.set_title("(a) Mean wall-clock latency — nominal items", fontsize=10)

y = np.arange(len(SCEN_KEYS))
h = 0.55

for i, scen in enumerate(SCEN_KEYS):
    row = agg.loc[scen]
    fire_ms    = row["firing_overhead_ms"]
    check_ms   = row["gov_check_ms"]
    rest_ms    = max(row["wall_mean"] - fire_ms - check_ms, 0.0)

    # Stacked horizontal bars
    ax1.barh(i, rest_ms,   height=h, color=C_REST,  left=0.0,                       label="LLM + tool + residual" if i == 0 else "")
    ax1.barh(i, check_ms,  height=h, color=C_CHECK, left=rest_ms,                    label="Gov. evaluation (3–4 ms)" if i == 0 else "")
    ax1.barh(i, fire_ms,   height=h, color=C_FIRE,  left=rest_ms + check_ms,         label="Gov. firing overhead" if i == 0 else "")

    # Mean label
    ax1.text(row["wall_mean"] + 200, i, f"{row['wall_mean']/1000:.1f}s",
             va="center", ha="left", fontsize=8, color="#333333")

    # Individual item scatter
    sub = df[df["scenario"] == scen]
    ax1.scatter(sub["wall_ms"], [i] * len(sub),
                color=C_SCATTER, s=20, zorder=4, alpha=0.6)

ax1.set_yticks(y)
ax1.set_yticklabels(SCEN_LABELS, fontsize=8.5)
ax1.set_xlabel("Mean wall-clock time per item (ms)", fontsize=9)
ax1.set_xlim(0, max(agg["wall_mean"]) * 1.22)
ax1.tick_params(labelsize=8)
ax1.grid(axis="x", color="#EEEEEE", linewidth=0.6)
for spine in ["top", "right"]:
    ax1.spines[spine].set_visible(False)

# Annotations
ax1.annotate(
    f"Firing = {agg.loc['with-budget-low','n_fired']:.1f}×/item → "
    f"~{agg.loc['with-budget-low','firing_overhead_ms']/1000:.1f}s false-positive overhead",
    xy=(agg.loc["with-budget-low", "wall_mean"],
        SCEN_KEYS.index("with-budget-low")),
    xytext=(agg.loc["with-budget-low", "wall_mean"] * 0.55,
            SCEN_KEYS.index("with-budget-low") + 0.55),
    fontsize=7.5, color=C_FIRE,
    arrowprops=dict(arrowstyle="->", color=C_FIRE, lw=0.8),
)

ax1.legend(loc="lower right", fontsize=8, framealpha=0.85, edgecolor="#CCCCCC")

# ────────────────────────────────────────────────────────────────────────────
# Panel (b): Governance overhead zoomed to ms scale
# ────────────────────────────────────────────────────────────────────────────
ax2.set_title("(b) Governance overhead (ms scale)\n— check vs. firing per item", fontsize=10)

# Use a log scale on x to fit both negligible checks (~3ms) and firing (~6340ms)
y2 = np.arange(len(SCEN_KEYS))
for i, scen in enumerate(SCEN_KEYS):
    row  = agg.loc[scen]
    fire = max(row["firing_overhead_ms"], 0.0)
    chk  = row["gov_check_ms"]
    # Plot check bar
    ax2.barh(i, chk,  height=h * 0.8, color=C_CHECK, left=0.01, zorder=2)
    # Plot firing bar
    if fire > 0:
        ax2.barh(i, fire, height=h * 0.8, color=C_FIRE, left=chk, zorder=2)
        ax2.text(chk + fire + 50, i, f"{fire/1000:.1f}s", va="center", fontsize=7.5,
                 color=C_FIRE, fontweight="bold")
    else:
        ax2.text(chk + 0.5, i, f"{chk:.1f}ms", va="center", fontsize=7, color=C_CHECK)

ax2.set_xscale("log")
ax2.set_xlim(0.01, 15_000)
ax2.set_xlabel("Governance overhead per item (ms, log)", fontsize=9)
ax2.set_yticks(y2)
ax2.set_yticklabels(SCEN_LABELS, fontsize=8.5)
ax2.tick_params(labelsize=8)
ax2.grid(axis="x", color="#EEEEEE", linewidth=0.6)

# Reference lines
ax2.axvline(1, color="#DDDDDD", linewidth=0.8, linestyle=":")
ax2.axvline(1000, color="#DDDDDD", linewidth=0.8, linestyle=":")
ax2.text(1, len(SCEN_KEYS) - 0.1, "1ms", ha="center", fontsize=6.5, color="#AAAAAA")
ax2.text(1000, len(SCEN_KEYS) - 0.1, "1s", ha="center", fontsize=6.5, color="#AAAAAA")

for spine in ["top", "right"]:
    ax2.spines[spine].set_visible(False)

# Legend
handles = [
    mpatches.Patch(facecolor=C_CHECK, label="Policy eval (gov_n × 0.194ms)"),
    mpatches.Patch(facecolor=C_FIRE,  label="Firing overhead (~2s each)"),
    mpatches.Patch(facecolor=C_REST,  label="LLM + tool + residual"),
]
ax2.legend(handles=handles, loc="lower right", fontsize=7.5, framealpha=0.85, edgecolor="#CCCCCC")

fig.tight_layout(rect=[0, 0, 1, 0.95])
fig.savefig(OUT, dpi=150, bbox_inches="tight")
print(f"Saved → {OUT}")
print("\nStacking summary (mean over nominal items):")
for scen, label in SCENARIOS:
    row = agg.loc[scen]
    print(f"  {label.replace(chr(10),' '):30s}: wall={row['wall_mean']/1000:.2f}s "
          f"± {row['wall_std']/1000:.2f}s  |  gov_check={row['gov_check_ms']:.1f}ms  "
          f"|  gov_fire={row['firing_overhead_ms']:.0f}ms  (n_fired={row['n_fired']:.2f})")
