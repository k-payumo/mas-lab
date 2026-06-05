"""
Hierarchical moodbar v3 — baseline session latency.

L0  : sys(⚠) | plugins(38ms) | LLM(30.5s, cumul.)
        — LLM is the CUMULATIVE sum across all agents; agents run in parallel
          so wall-clock is ~14s (critical path), but we show cumul. to attribute cost.
L1a : ↳ plugins → gov(6ms) | tool(32ms)
L2a :   ↳ gov   → 5 hooks
L2b :   ↳ tool  → 4 agents

Orch.wait is intentionally omitted from L0: it equals user time (moderator
blocks on sub-agent LLM calls), so displaying it alongside LLM would be
double-counting wall-clock time.
"""

import pandas as pd
import matplotlib
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import matplotlib.ticker as mticker
import numpy as np
from pathlib import Path

matplotlib.rcParams.update({
    "font.family": "sans-serif",
    "font.size": 8,
    "axes.titlesize": 8,
    "xtick.labelsize": 7,
})

DATA = Path("~/.mas-lab/labs/lifecycle-control/lifecycle-control/results/mealy_stats.csv").expanduser()
OUT  = Path("labs/results/lifecycle-new/fig-moodbar.png")
OUT.parent.mkdir(parents=True, exist_ok=True)

# ── load & aggregate ──────────────────────────────────────────────────────────
ms = pd.read_csv(DATA)
b  = ms[ms.scenario == "baseline"].copy()
GOV_LAT = 0.194  # ms per governance check (measured)

AGENTS = ["concierge_agent", "itinerary_agent", "schedule_agent", "moderator"]
AL = {"concierge_agent": "Concierge", "itinerary_agent": "Itinerary",
      "schedule_agent": "Schedule",   "moderator": "Moderator"}
# Blue shades, light→dark in agent order
AC = {"concierge_agent": "#9DC8E8", "itinerary_agent": "#5DA3D9",
      "schedule_agent":  "#3A7FC1", "moderator":       "#1A4F8C"}

HOOKS = [
    ("gov_pre_execution_n",  "#A8D5A2", "pre_exec"),
    ("gov_pre_llm_call_n",   "#6CC26A", "pre_llm"),
    ("gov_pre_tool_call_n",  "#3DAB3B", "pre_tool"),
    ("gov_pre_agent_comm_n", "#1E7B1C", "pre_comm"),
    ("gov_user_output_n",    "#0D5C0B", "user_out"),
]

ba = b.groupby("agent_id").agg(
    llm_ms  = ("llm_total_ms",  "mean"),
    tool_ms = ("tool_total_ms", "mean"),
    **{col: (col, "mean") for col, _, _ in HOOKS},
).reindex(AGENTS)

for col, _, _ in HOOKS:
    ba[col + "_ms"] = ba[col] * GOV_LAT
ba["gov_ms"] = sum(ba[col + "_ms"] for col, _, _ in HOOKS)

# Session totals (cumulative sums across agents)
# NOTE: LLM calls run partly in parallel — cumul. sum ≠ wall-clock
T = {
    "sys":     0.0,
    "gov":     ba["gov_ms"].sum(),    # ~6 ms
    "tool":    ba["tool_ms"].sum(),   # ~32 ms
    "llm":     ba["llm_ms"].sum(),    # ~30 500 ms  (cumulative, not wall-clock)
}
T["plugins"] = T["gov"] + T["tool"]  # ~38 ms

print("Session totals (cumulative):")
for k, v in T.items():
    print(f"  {k:10s}: {v:9.2f} ms")

# ── colours ───────────────────────────────────────────────────────────────────
C = {
    "sys":     "#CCCCCC",
    "plugins": "#E8935A",
    "gov":     "#5DBB63",
    "tool":    "#4C9BE8",
    "llm":     "#888888",
}

# ── x-axis: log scale ─────────────────────────────────────────────────────────
# Layout: sys(0.05ms placeholder) → plugins(38ms) → LLM(30 500ms)
# These are placed end-to-end on the log axis.
XMIN  = 0.02
SYS_W = 0.05
TOTAL = SYS_W + T["plugins"] + T["llm"]
XMAX  = TOTAL * 1.12

# Absolute left edges for each L0 segment
pos = {}
cur = XMIN
for seg, w in [("sys", SYS_W), ("plugins", T["plugins"]), ("llm", T["llm"])]:
    pos[seg] = cur
    cur += w
pos["gov"]  = pos["plugins"]                  # gov starts at left edge of plugins
pos["tool"] = pos["plugins"] + T["gov"]       # tool starts right after gov

# ═════════════════════════════════════════════════════════════════════════════
# DRAWING HELPERS
# ═════════════════════════════════════════════════════════════════════════════
BAR_H       = 0.55
BAR_Y       = 0.50
GHOST_ALPHA = 0.10

def _fmt(x, _):
    if x >= 1_000: return f"{x/1000:.0f}s"
    if x >= 1:     return f"{x:.0f}ms"
    return f"{x:.2f}ms"

def _grid_and_spines(ax):
    for dec in [0.01, 0.1, 1, 10, 100, 1_000, 10_000, 100_000]:
        if XMIN * 0.4 < dec < XMAX:
            ax.axvline(dec, color="#EBEBEB", lw=0.6, zorder=0)
    for sp in ["top", "right", "left"]:
        ax.spines[sp].set_visible(False)
    ax.spines["bottom"].set_color("#CCCCCC")

def _setup_ax(ax, row_label, show_x=False, indent=0):
    ax.set_xscale("log")
    ax.set_xlim(XMIN * 0.4, XMAX)
    ax.set_ylim(0, 1)
    ax.set_yticks([])
    _grid_and_spines(ax)
    if show_x:
        ax.xaxis.set_major_formatter(mticker.FuncFormatter(_fmt))
        ax.set_xlabel("Cumulative time (log scale)", fontsize=7, color="#444")
        ax.tick_params(axis="x", labelsize=7, length=2)
    else:
        ax.tick_params(axis="x", which="both", bottom=False, labelbottom=False)
    prefix = "  " * indent
    ax.set_ylabel(prefix + row_label, fontsize=7, rotation=0,
                  labelpad=74 - indent * 6, va="center", color="#333")

def _ghost(ax, segs):
    for left, w, color in segs:
        ax.barh(BAR_Y, max(w, XMIN), BAR_H, left=left,
                color=color, edgecolor="none", alpha=GHOST_ALPHA, zorder=1)

def _bar(ax, left, width, color, label=None):
    """Draw bar; place label inside if segment is wide enough on log axis."""
    w = max(width, 1e-5)
    ax.barh(BAR_Y, w, BAR_H, left=left,
            color=color, edgecolor="white", linewidth=0.25, zorder=2)
    if label is None:
        return
    log_frac = (np.log10(max(left + w, 1e-12)) - np.log10(max(left, 1e-12))) / \
               (np.log10(XMAX) - np.log10(XMIN * 0.4))
    if log_frac > 0.07:
        ax.text(left + w / 2, BAR_Y, label,
                ha="center", va="center", fontsize=6, color="#111",
                clip_on=True, zorder=3)
    elif log_frac > 0.025:
        ax.text(left + w * 1.06, BAR_Y, label,
                ha="left", va="center", fontsize=5.5, color="#555",
                clip_on=True, zorder=3)

def _summary(ax, text):
    """Right-aligned summary text in top-right corner (axes coords)."""
    ax.text(0.995, 0.97, text, transform=ax.transAxes,
            ha="right", va="top", fontsize=5.5, color="#777", clip_on=False)

# ═════════════════════════════════════════════════════════════════════════════
# FIGURE  — 4 data rows + x-axis row
# ═════════════════════════════════════════════════════════════════════════════
ROW_LABELS = [
    "L0  session",   # full session
    "↳ plugins",     # zoom into plugins
    "  ↳ gov",       # zoom into gov
    "  ↳ tool",      # zoom into tool
    "",              # x-axis ticks
]
HR = [1.0, 1.0, 1.0, 1.0, 0.08]

fig, axes = plt.subplots(
    5, 1, figsize=(7.0, 4.4),
    gridspec_kw={"height_ratios": HR, "hspace": 0.18},
)
fig.suptitle(
    "Baseline — session latency hierarchy  (cumulative, log scale, mean over 13 items)\n"
    "LLM time is the cumulative sum across all agents; agents run in parallel "
    "so wall-clock ≈ 14 s (critical path).",
    fontsize=7.5, y=1.03, color="#333",
)

# ── L0 : sys | plugins | LLM ─────────────────────────────────────────────────
# This is the top-level split of where time is spent.
# sys   = system/SM overhead → not instrumented, shown as 0.05ms placeholder
# plugins = all user-plugin contract overhead (governance + tool calls), sequential
# llm   = cumulative LLM API time across all 4 agents
ax = axes[0]
_bar(ax, pos["sys"],     SYS_W,       C["sys"],     None)
_bar(ax, pos["plugins"], T["plugins"], C["plugins"], "plugins")
_bar(ax, pos["llm"],     T["llm"],     C["llm"],     "LLM")
ax.text(pos["sys"] + SYS_W / 2, BAR_Y + 0.38, "⚠ 0ms",
        ha="center", va="bottom", fontsize=5.5, color="#999")
_summary(ax, f"plugins {T['plugins']:.0f}ms  |  LLM {T['llm']/1000:.1f}s (cumul.)")
_setup_ax(ax, ROW_LABELS[0], indent=0)

# ── L1a : zoom into plugins → gov | tool ─────────────────────────────────────
# Decomposes the orange segment: gov(green) is governance contract overhead,
# tool(blue) is tool-call execution overhead. sys and llm are shown as ghosts.
ax = axes[1]
_ghost(ax, [(pos["sys"], SYS_W, C["sys"]), (pos["llm"], T["llm"], C["llm"])])
_bar(ax, pos["gov"],  T["gov"],  C["gov"],  "Gov")
_bar(ax, pos["tool"], T["tool"], C["tool"], "Tool")
_summary(ax, f"Gov {T['gov']:.1f}ms  |  Tool {T['tool']:.0f}ms")
_setup_ax(ax, ROW_LABELS[1], indent=1)

# ── L2a : zoom into GovernanceContract → 5 hooks ─────────────────────────────
# Decomposes the green segment by which governance hook fired.
# pre_tool and pre_llm dominate because those hooks fire on every tool/LLM call.
ax = axes[2]
_ghost(ax, [(pos["sys"], SYS_W, C["sys"]),
            (pos["tool"], T["tool"], C["tool"]),
            (pos["llm"], T["llm"], C["llm"])])
left = pos["gov"]
for col, color, lbl in HOOKS:
    v = ba[col + "_ms"].sum()
    _bar(ax, left, v, color, lbl)
    left += max(v, 1e-5)
_summary(ax, "  ".join(f"{lbl} {ba[col+'_ms'].sum():.2f}ms" for col, _, lbl in HOOKS))
_setup_ax(ax, ROW_LABELS[2], indent=2)

# ── L2b : zoom into ToolContract → per-agent tool time ───────────────────────
# Decomposes the blue segment by agent.
# Itinerary dominates because it makes more/heavier tool calls.
ax = axes[3]
_ghost(ax, [(pos["sys"], SYS_W, C["sys"]),
            (pos["gov"], T["gov"], C["gov"]),
            (pos["llm"], T["llm"], C["llm"])])
left = pos["tool"]
for agent in AGENTS:
    v = ba.loc[agent, "tool_ms"]
    _bar(ax, left, v, AC[agent], None)   # no inline label; summary gives values
    left += max(v, 1e-5)
_summary(ax, "  ".join(f"{AL[a]}: {ba.loc[a,'tool_ms']:.1f}ms" for a in AGENTS if ba.loc[a,'tool_ms'] > 0.5))
_setup_ax(ax, ROW_LABELS[3], indent=2)

# ── x-axis row ────────────────────────────────────────────────────────────────
ax = axes[4]
ax.set_xscale("log"); ax.set_xlim(XMIN * 0.4, XMAX); ax.set_ylim(0, 1)
ax.set_yticks([]); ax.set_frame_on(False)
ax.xaxis.set_major_formatter(mticker.FuncFormatter(_fmt))
ax.set_xlabel("Cumulative time (log scale)", fontsize=7, color="#444")
ax.tick_params(axis="x", labelsize=7, length=2, top=False)
ax.spines["bottom"].set_color("#CCCCCC")
for dec in [0.01, 0.1, 1, 10, 100, 1_000, 10_000, 100_000]:
    if XMIN * 0.4 < dec < XMAX:
        ax.axvline(dec, color="#EBEBEB", lw=0.6, zorder=0)

# ── Legend ────────────────────────────────────────────────────────────────────
legend_entries = [
    mpatches.Patch(facecolor=C["sys"],     label="System (not instrumented)"),
    mpatches.Patch(facecolor=C["plugins"], label="User-plugin contracts"),
    mpatches.Patch(facecolor=C["gov"],     label="GovernanceContract"),
    mpatches.Patch(facecolor=C["tool"],    label="ToolContract"),
    mpatches.Patch(facecolor=C["llm"],     label="LLM API (cumulative)"),
    mpatches.Patch(facecolor=AC["concierge_agent"], label="Concierge"),
    mpatches.Patch(facecolor=AC["itinerary_agent"], label="Itinerary"),
    mpatches.Patch(facecolor=AC["schedule_agent"],  label="Schedule"),
    mpatches.Patch(facecolor=AC["moderator"],       label="Moderator"),
]
fig.legend(handles=legend_entries, loc="lower center", ncol=5, fontsize=6.0,
           bbox_to_anchor=(0.5, -0.10), framealpha=0.97, edgecolor="#DDDDDD",
           handlelength=1.0, handletextpad=0.5, columnspacing=1.0)

fig.savefig(OUT, dpi=300, bbox_inches="tight")
print(f"Saved → {OUT}")
