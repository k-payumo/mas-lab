"""
Hierarchical moodbar v2 — baseline session latency.

Design principles:
  - Every row is a full-width bar on the SAME log x-axis (0.02ms → ~50s)
  - Child rows "zoom into" one segment of their parent; the rest is shown as a
    faint ghost so the reader always has positional context
  - Row label on the left shows WHICH segment is being decomposed (e.g. "↳ plugins")
  - Labels appear INSIDE the bar when wide enough, otherwise outside (right of bar)
  - Legend is compact, 2-column, no overlap
  - No brackets — parent/child relationship conveyed by indentation in row labels

Layer structure:
  L0  : sys(⚠) | plugins | orch | llm          ← full session
  L1a : ··gov | tool··                          ← zoom into plugins
  L2a : ····pre_exec|pre_llm|pre_tool|pre_comm|user_out   ← zoom into gov
  L2b : ····Concierge|Itinerary|Schedule|Mod    ← zoom into tool
  L1b : ··Concierge|Itinerary|Schedule|Mod      ← zoom into orch
"""

import pandas as pd
import matplotlib
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import matplotlib.ticker as mticker
import numpy as np
from pathlib import Path

# ── matplotlib paper settings ─────────────────────────────────────────────────
matplotlib.rcParams.update({
    "font.family": "sans-serif",
    "font.size": 8,
    "axes.titlesize": 8,
    "xtick.labelsize": 7,
})

# ── paths ─────────────────────────────────────────────────────────────────────
DATA = Path("~/.mas-lab/labs/lifecycle-control/lifecycle-control/results/mealy_stats.csv").expanduser()
OUT  = Path("labs/results/lifecycle-new/fig-moodbar.png")
OUT.parent.mkdir(parents=True, exist_ok=True)

# ── raw data ──────────────────────────────────────────────────────────────────
ms = pd.read_csv(DATA)
b  = ms[ms.scenario == "baseline"].copy()

# Governance latency per check (measured empirically)
GOV_LAT = 0.194  # ms per check

# Agents in display order (top→bottom for tool/orch sub-bars)
AGENTS = ["concierge_agent", "itinerary_agent", "schedule_agent", "moderator"]
AL = {
    "concierge_agent": "Concierge",
    "itinerary_agent": "Itinerary",
    "schedule_agent":  "Schedule",
    "moderator":       "Moderator",
}
# Blue shades for agent sub-bars (lighter → darker)
AC = {
    "concierge_agent": "#9DC8E8",
    "itinerary_agent": "#5DA3D9",
    "schedule_agent":  "#3A7FC1",
    "moderator":       "#1A4F8C",
}

# Governance hook columns, their colours, and display names
HOOKS = [
    ("gov_pre_execution_n",  "#A8D5A2", "pre_exec"),
    ("gov_pre_llm_call_n",   "#6CC26A", "pre_llm"),
    ("gov_pre_tool_call_n",  "#3DAB3B", "pre_tool"),
    ("gov_pre_agent_comm_n", "#1E7B1C", "pre_comm"),
    ("gov_user_output_n",    "#0D5C0B", "user_out"),
]

# ── aggregate per agent (mean over all items in baseline) ─────────────────────
ba = b.groupby("agent_id").agg(
    exec_ms  = ("execution_ms",    "mean"),
    llm_ms   = ("llm_total_ms",    "mean"),
    tool_ms  = ("tool_total_ms",   "mean"),
    **{col: (col, "mean") for col, _, _ in HOOKS},
).reindex(AGENTS)

# Convert governance check counts → ms using constant latency
for col, _, _ in HOOKS:
    ba[col + "_ms"] = ba[col] * GOV_LAT

# Total governance time per agent = sum of all hook timings
ba["gov_ms"]  = sum(ba[col + "_ms"] for col, _, _ in HOOKS)

# Orchestration wait = total execution minus the known components
# For moderator this is parallelism slack (waiting for sub-agents), not overhead
ba["orch_ms"] = (ba["exec_ms"] - ba["llm_ms"] - ba["tool_ms"] - ba["gov_ms"]).clip(0)

# ── session totals ─────────────────────────────────────────────────────────────
T = {
    "sys":   0.0,                            # SM timing not instrumented → 0
    "gov":   ba["gov_ms"].sum(),             # ~6 ms  — all governance hooks
    "tool":  ba["tool_ms"].sum(),            # ~32 ms — all tool calls
    "orch":  ba["orch_ms"].sum(),            # ~13 900 ms — moderator parallelism
    "llm":   ba["llm_ms"].sum(),             # ~30 500 ms — all LLM API calls
}
T["plugins"] = T["gov"] + T["tool"]         # user-plugin contracts total ~38 ms

# ── colours ───────────────────────────────────────────────────────────────────
C = {
    "sys":     "#CCCCCC",   # grey — system (unobservable)
    "plugins": "#E8935A",   # orange — user-plugin contracts
    "gov":     "#5DBB63",   # green — governance contract
    "tool":    "#4C9BE8",   # blue  — tool contract
    "orch":    "#DDAA55",   # amber — orchestration wait
    "llm":     "#888888",   # mid-grey — LLM API
}

# ── x-axis range ──────────────────────────────────────────────────────────────
# Log scale from 0.02 ms to a bit beyond the full session width
XMIN  = 0.02
# Total width = all segments laid end-to-end (sys is shown as 0.05 ms placeholder)
SYS_W = 0.05
TOTAL = SYS_W + T["plugins"] + T["orch"] + T["llm"]
XMAX  = TOTAL * 1.15

# ── absolute left positions of each L0 segment ────────────────────────────────
# We lay segments from left to right: sys → plugins → orch → llm
# XMIN is the left edge of sys
pos = {}
cur = XMIN
for seg, w in [("sys", SYS_W), ("plugins", T["plugins"]),
               ("orch", T["orch"]), ("llm", T["llm"])]:
    pos[seg] = cur
    cur += w

# Gov and Tool sit inside the plugins region
pos["gov"]  = pos["plugins"]
pos["tool"] = pos["plugins"] + T["gov"]

print("Session totals:")
for k, v in T.items():
    print(f"  {k:10s}: {v:9.2f} ms  ({v/1000:.2f} s)")

# ═════════════════════════════════════════════════════════════════════════════
# DRAWING UTILITIES
# ═════════════════════════════════════════════════════════════════════════════

BAR_H  = 0.55   # bar height in axes-fraction units
BAR_Y  = 0.50   # bar centre (axes fraction)
GHOST_ALPHA = 0.10  # very pale ghost for context segments

def _setup_ax(ax, row_label, show_x=False, indent=0):
    """Common axis setup: log scale, grid, spine removal, row label."""
    ax.set_xscale("log")
    ax.set_xlim(XMIN * 0.4, XMAX)
    ax.set_ylim(0, 1)
    ax.set_yticks([])

    # Faint vertical gridlines at each decade
    for decade in [0.01, 0.1, 1, 10, 100, 1_000, 10_000, 100_000]:
        if XMIN * 0.4 < decade < XMAX:
            ax.axvline(decade, color="#EBEBEB", lw=0.6, zorder=0)

    # Hide top/right/left spines; soften bottom spine
    for sp in ["top", "right", "left"]:
        ax.spines[sp].set_visible(False)
    ax.spines["bottom"].set_color("#CCCCCC")

    if show_x:
        ax.xaxis.set_major_formatter(mticker.FuncFormatter(_fmt_ms))
        ax.set_xlabel("Time (log scale)", fontsize=7, color="#444")
        ax.tick_params(axis="x", labelsize=7, length=2)
    else:
        ax.tick_params(axis="x", which="both", bottom=False, labelbottom=False)

    # Row label with indent for child rows
    prefix = "  " * indent
    ax.set_ylabel(prefix + row_label, fontsize=7, rotation=0,
                  labelpad=74 - indent * 6, va="center", color="#333")


def _fmt_ms(x, _):
    """Format time values nicely on log axis."""
    if x >= 1_000:
        return f"{x/1000:.0f}s"
    elif x >= 1:
        return f"{x:.0f}ms"
    else:
        return f"{x:.2f}ms"


def _ghost(ax, segments):
    """Draw pale ghost bars for parent-context segments (not the zoomed one)."""
    for left, width, color in segments:
        # Use max(width, XMIN) so tiny segments are still visible as ghosts
        ax.barh(BAR_Y, max(width, XMIN), BAR_H,
                left=left, color=color, edgecolor="none",
                alpha=GHOST_ALPHA, zorder=1)


def _bar(ax, left, width, color, label=None, min_w_for_inside=None, small_label_side="right"):
    """
    Draw one coloured bar segment.
    - If width >= min_w_for_inside (in ms on log axis), label is centred inside.
    - Otherwise the label is placed to the right of the bar (or suppressed).
    """
    w = max(width, 1e-5)
    ax.barh(BAR_Y, w, BAR_H, left=left,
            color=color, edgecolor="white", linewidth=0.25, zorder=2)

    if label is None:
        return

    # Decide where to put the label based on visual width in log-pixels
    # log_span = decades spanned by this segment
    log_span  = np.log10(max(left + w, 1e-12)) - np.log10(max(left, 1e-12))
    log_total = np.log10(XMAX) - np.log10(XMIN * 0.4)
    frac = log_span / log_total  # fraction of the visible axis width

    if frac > 0.07:  # segment takes >7% of axis width → label inside
        ax.text(left + w / 2, BAR_Y, label,
                ha="center", va="center", fontsize=6, color="#111",
                clip_on=True, zorder=3)
    elif frac > 0.02 and small_label_side == "right":
        # narrow segment: short label to the right
        ax.text(left + w * 1.05, BAR_Y, label,
                ha="left", va="center", fontsize=5.5, color="#555",
                clip_on=True, zorder=3)
    # else: too tiny, skip label


def _zoom_marker(ax, left, width, color):
    """
    Draw a subtle coloured underline under the segment being zoomed,
    so the reader knows which part of the parent row this row decomposes.
    """
    right = left + width
    # Thin coloured span at the bottom of the axes
    ax.axvspan(left, right, ymin=0.0, ymax=0.08,
               color=color, alpha=0.4, zorder=4, linewidth=0)
    # Add a small label on the left: "zoom ▼"
    ax.text(left, 0.04, "▼", ha="left", va="center",
            fontsize=5, color=color, zorder=5, clip_on=True)


# ═════════════════════════════════════════════════════════════════════════════
# FIGURE LAYOUT
# ═════════════════════════════════════════════════════════════════════════════
# 6 rows: L0, L1a, L2a, L2b, L1b, then a thin x-axis row
# Height ratios make child rows same height, x-axis row thin
ROW_LABELS = [
    "L0  session",      # L0 — full session
    "↳ plugins",        # L1a — zoom into plugins
    "  ↳ gov",          # L2a — zoom into gov (inside plugins)
    "  ↳ tool",         # L2b — zoom into tool (inside plugins)
    "↳ orch.wait",      # L1b — zoom into orch
    "",                 # x-axis tick row
]
HR = [1.0, 1.0, 1.0, 1.0, 1.0, 0.08]  # relative row heights

fig, axes = plt.subplots(
    6, 1, figsize=(7.0, 5.2),
    gridspec_kw={"height_ratios": HR, "hspace": 0.18},
)
fig.suptitle(
    "Baseline — session latency hierarchy  (log time, mean over 13 items)",
    fontsize=8.5, fontweight="bold", y=1.01,
)

# ── Row 0 : L0 — full session breakdown ───────────────────────────────────────
# Shows: System(grey,⚠) | User-plugins(orange) | Orch.wait(amber) | LLM(grey)
ax = axes[0]
_bar(ax, pos["sys"],     SYS_W,       C["sys"],     None)          # system placeholder
_bar(ax, pos["plugins"], T["plugins"],C["plugins"],  "plugins")
_bar(ax, pos["orch"],    T["orch"],   C["orch"],     "Orch.wait")
_bar(ax, pos["llm"],     T["llm"],    C["llm"],      "LLM")
# Small ⚠ annotation on the system placeholder
ax.text(pos["sys"] + SYS_W / 2, BAR_Y + 0.38, "⚠ 0ms",
        ha="center", va="bottom", fontsize=5.5, color="#999")
# Value summary in the top-right corner (axes coordinates, never overlaps bars)
ax.text(0.995, 0.98,
        f"plugins {T['plugins']:.0f}ms  |  orch {T['orch']/1000:.1f}s  |  LLM {T['llm']/1000:.1f}s",
        transform=ax.transAxes, ha="right", va="top",
        fontsize=5.5, color="#777", clip_on=False)
_setup_ax(ax, ROW_LABELS[0], indent=0)

# ── Row 1 : L1a — zoom into User-plugins (gov + tool) ─────────────────────────
# Ghost: sys, orch, llm  |  Active: gov(green) + tool(blue)
ax = axes[1]
_ghost(ax, [
    (pos["sys"],  SYS_W,    C["sys"]),
    (pos["orch"], T["orch"],C["orch"]),
    (pos["llm"],  T["llm"], C["llm"]),
])
_bar(ax, pos["gov"],  T["gov"],  C["gov"],  "Gov")
_bar(ax, pos["tool"], T["tool"], C["tool"], "Tool")
ax.text(0.995, BAR_Y,
        f"Gov {T['gov']:.1f}ms  |  Tool {T['tool']:.0f}ms",
        transform=ax.transAxes, ha="right", va="center",
        fontsize=5.5, color="#777", clip_on=False)
_setup_ax(ax, ROW_LABELS[1], indent=1)

# ── Row 2 : L2a — zoom into GovernanceContract (5 hooks) ──────────────────────
# Ghost: sys, tool, orch, llm  |  Active: 5 hook segments (green shades)
ax = axes[2]
_ghost(ax, [
    (pos["sys"],  SYS_W,    C["sys"]),
    (pos["tool"], T["tool"],C["tool"]),
    (pos["orch"], T["orch"],C["orch"]),
    (pos["llm"],  T["llm"], C["llm"]),
])
left = pos["gov"]
for col, color, lbl in HOOKS:
    v = ba[col + "_ms"].sum()          # total ms for this hook across all agents
    _bar(ax, left, v, color, lbl)
    left += max(v, 1e-5)
ax.text(0.995, BAR_Y,
        "  ".join(f"{lbl} {ba[col+'_ms'].sum():.2f}ms" for col, _, lbl in HOOKS),
        transform=ax.transAxes, ha="right", va="center",
        fontsize=4.8, color="#777", clip_on=False)
_setup_ax(ax, ROW_LABELS[2], indent=2)

# ── Row 3 : L2b — zoom into ToolContract (per agent tool time) ────────────────
# Ghost: sys, gov, orch, llm  |  Active: 4 agents (blue shades)
ax = axes[3]
_ghost(ax, [
    (pos["sys"],  SYS_W,    C["sys"]),
    (pos["gov"],  T["gov"],  C["gov"]),
    (pos["orch"], T["orch"],C["orch"]),
    (pos["llm"],  T["llm"], C["llm"]),
])
left = pos["tool"]
for agent in AGENTS:
    v = ba.loc[agent, "tool_ms"]
    _bar(ax, left, v, AC[agent], AL[agent])
    left += max(v, 1e-5)
ax.text(0.995, BAR_Y,
        "  ".join(f"{AL[a]} {ba.loc[a,'tool_ms']:.1f}ms" for a in AGENTS),
        transform=ax.transAxes, ha="right", va="center",
        fontsize=5.0, color="#777", clip_on=False)
_setup_ax(ax, ROW_LABELS[3], indent=2)

# ── Row 4 : L1b — zoom into Orch.wait (per agent orchestration slack) ─────────
# Ghost: sys, plugins, llm  |  Active: 4 agents (blue shades, same palette)
# ⚠ moderator bar = parallelism slack (sub-agent wait), NOT framework overhead
ax = axes[4]
_ghost(ax, [
    (pos["sys"],     SYS_W,       C["sys"]),
    (pos["plugins"], T["plugins"],C["plugins"]),
    (pos["llm"],     T["llm"],    C["llm"]),
])
left = pos["orch"]
for agent in AGENTS:
    v = ba.loc[agent, "orch_ms"]
    _bar(ax, left, v, AC[agent], AL[agent])
    left += max(v, 1e-5)
# Footnote explaining the moderator bar
ax.text(0.995, 0.12,
        "⚠ Moderator bar = sub-agent parallelism slack (SM step timing not instrumented)",
        transform=ax.transAxes, ha="right", va="bottom",
        fontsize=5.0, color="#AAAAAA", style="italic", clip_on=False)
_setup_ax(ax, ROW_LABELS[4], indent=1)

# ── Row 5 : x-axis ticks only ─────────────────────────────────────────────────
ax = axes[5]
ax.set_xscale("log")
ax.set_xlim(XMIN * 0.4, XMAX)
ax.set_ylim(0, 1)
ax.set_yticks([])
ax.set_frame_on(False)
ax.xaxis.set_major_formatter(mticker.FuncFormatter(_fmt_ms))
ax.set_xlabel("Time (log scale)", fontsize=7, color="#444")
ax.tick_params(axis="x", labelsize=7, length=2, top=False)
ax.spines["bottom"].set_color("#CCCCCC")
for decade in [0.01, 0.1, 1, 10, 100, 1_000, 10_000, 100_000]:
    if XMIN * 0.4 < decade < XMAX:
        ax.axvline(decade, color="#EBEBEB", lw=0.6, zorder=0)

# ── Legend ────────────────────────────────────────────────────────────────────
# One patch per colour used in the figure, kept compact (2 columns)
legend_entries = [
    mpatches.Patch(facecolor=C["sys"],     label="System (not instrumented)"),
    mpatches.Patch(facecolor=C["plugins"], label="User-plugin contracts total"),
    mpatches.Patch(facecolor=C["gov"],     label="GovernanceContract"),
    mpatches.Patch(facecolor=C["tool"],    label="ToolContract"),
    mpatches.Patch(facecolor=C["orch"],    label="Orch. wait"),
    mpatches.Patch(facecolor=C["llm"],     label="LLM API calls"),
    # Agent shades (one representative per family)
    mpatches.Patch(facecolor=AC["concierge_agent"], label="Concierge (agent)"),
    mpatches.Patch(facecolor=AC["itinerary_agent"], label="Itinerary (agent)"),
    mpatches.Patch(facecolor=AC["schedule_agent"],  label="Schedule (agent)"),
    mpatches.Patch(facecolor=AC["moderator"],       label="Moderator (agent)"),
]

fig.legend(
    handles=legend_entries,
    loc="lower center",
    ncol=5,
    fontsize=6.0,
    bbox_to_anchor=(0.5, -0.09),
    framealpha=0.97,
    edgecolor="#DDDDDD",
    handlelength=1.0,
    handletextpad=0.5,
    columnspacing=1.0,
)

fig.savefig(OUT, dpi=300, bbox_inches="tight")
print(f"Saved → {OUT}")
