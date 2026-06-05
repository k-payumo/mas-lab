"""
Fig 2b — What-if trajectory fork: governance policy fires, everything else continues.

Data: lifecycle-control-whatif-smoke — 2 scenarios × 1 item (f-guardrail):
  - baseline:       no policy → all agents complete their trajectory
  - with-guardrail: forbidden-destination policy → itinerary_agent blocked

Design: per-agent event strip, two columns (baseline | guardrail).
  - Each row = one agent; each block = one event in that agent's sub-sequence
  - LLM calls: blue rectangles; tool calls: green rectangles; gov fire: red X
  - Shared events (same type & position) are shaded identically
  - Diverging events are highlighted

Cache note: LLM responses are shared via MAS_LLM_CACHE_DIR so the governance
policy is the ONLY cause of trajectory differences.
"""

import json
import numpy as np
import matplotlib
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from pathlib import Path

matplotlib.rcParams.update({
    "font.family": "sans-serif", "font.size": 8,
    "axes.titlesize": 8, "xtick.labelsize": 7,
})

SMOKE_ROOT = Path("~/.mas-lab/labs/lifecycle-control/lifecycle-control-whatif-smoke").expanduser()
OUT = Path("labs/results/lifecycle-new/fig-fork.png")
OUT.parent.mkdir(parents=True, exist_ok=True)

ITEM = "f-guardrail"
AGENT_ORDER  = ["moderator", "concierge_agent", "schedule_agent", "itinerary_agent"]
AGENT_LABELS = {
    "moderator":       "Orchestrator",
    "concierge_agent": "Concierge",
    "schedule_agent":  "Schedule",
    "itinerary_agent": "Itinerary",
}

COLORS = {
    "llm_call":   "#4C9BE8",   # blue
    "tool_call":  "#5DBB63",   # green
    "gov_fire":   "#E53935",   # red
    "shared_edge": "#888",
    "diff_edge":  "#E53935",
}
TOOL_SHORT = {
    "query_graph_database": "graph DB",
    "lookup_schedule":      "schedule",
    "get_fares":            "fares",
}


def load_trace(scenario, item_id):
    run_dir = SMOKE_ROOT / scenario / f"item{item_id}" / "r1"
    return [json.loads(l) for l in open((run_dir / "traces").resolve() / "events.jsonl")]


def extract_agent_seqs(events):
    """Return dict: agent → list of {kind, tool, label, fired}."""
    seqs = {a: [] for a in AGENT_ORDER}
    gov_fires = {}  # agent → list of positions

    # We track "pending" tool_call_start and llm_call_start per agent
    # Each agent gets one llm slot or tool slot per invocation
    open_llm  = {}  # agent → True
    open_tool = {}  # (agent, tool) → True

    for e in events:
        k     = e.get("kind", "")
        agent = e.get("agent_id") or "unknown"
        tool  = e.get("tool_name") or ""

        if agent not in AGENT_ORDER:
            continue

        if k == "llm_call_start":
            if agent not in open_llm:
                open_llm[agent] = True
                seqs[agent].append({"kind": "llm_call", "tool": "", "label": "LLM", "fired": False})
        elif k == "llm_call_end":
            open_llm.pop(agent, None)
        elif k == "tool_call_start":
            key = (agent, tool)
            if key not in open_tool:
                open_tool[key] = True
                short = TOOL_SHORT.get(tool, tool.replace("_", " ")[:8])
                seqs[agent].append({"kind": "tool_call", "tool": tool, "label": short, "fired": False})
        elif k == "tool_call_end":
            open_tool.pop((agent, tool), None)
        elif (k == "governance_event"
              and e.get("governance_kind") == "governance_policy"
              and e.get("outcome") == "fired"):
            seqs[agent].append({"kind": "gov_fire", "tool": "", "label": "BLOCKED", "fired": True})
            if agent not in gov_fires:
                gov_fires[agent] = len(seqs[agent]) - 1

    return seqs, gov_fires


base_events  = load_trace("baseline",       ITEM)
guard_events = load_trace("with-guardrail", ITEM)

base_seqs,  base_fires  = extract_agent_seqs(base_events)
guard_seqs, guard_fires = extract_agent_seqs(guard_events)

print("=== Per-agent sequences ===")
for a in AGENT_ORDER:
    bs = [(e["kind"][:3], e["label"]) for e in base_seqs[a]]
    gs = [(e["kind"][:3], e["label"]) for e in guard_seqs[a]]
    print(f"  {a:<20}: base={bs}  guard={gs}")
print(f"\nGov fires: {guard_fires}")


# ── Figure ────────────────────────────────────────────────────────────────────
fig, axes = plt.subplots(4, 2, figsize=(7.0, 4.2),
                          gridspec_kw={"hspace": 0.08, "wspace": 0.12})

# Max steps across all agents & scenarios (for shared X scale per row)
# Actually, each row has its own scale

for row, agent in enumerate(AGENT_ORDER):
    for col, (sc_id, sc_seqs) in enumerate([("baseline", base_seqs), ("with-guardrail", guard_seqs)]):
        ax = axes[row, col]
        seq = sc_seqs[agent]
        fire_pos = guard_fires.get(agent) if sc_id == "with-guardrail" else None

        BOX_H = 0.6
        BW    = 0.85

        for i, ev in enumerate(seq):
            color = COLORS.get(ev["kind"], "#999")
            is_divergent = (fire_pos is not None and i >= fire_pos)
            alpha = 0.9 if is_divergent or ev["kind"] == "gov_fire" else 0.60

            rect = mpatches.FancyBboxPatch(
                (i, -BOX_H / 2), BW, BOX_H,
                boxstyle="round,pad=0.05",
                linewidth=1.0 if is_divergent else 0.5,
                edgecolor=COLORS["diff_edge"] if is_divergent else COLORS["shared_edge"],
                facecolor=color, alpha=alpha, zorder=3,
            )
            ax.add_patch(rect)
            # Label
            ax.text(i + BW / 2, 0, ev["label"],
                    ha="center", va="center", fontsize=5.5,
                    color="white" if alpha > 0.5 else "#555",
                    fontweight="bold" if ev["kind"] == "gov_fire" else "normal")

        # Shared-prefix vertical line (just before the fire)
        if fire_pos is not None:
            ax.axvline(fire_pos, color="#E53935", linewidth=1.2,
                       linestyle="--", zorder=5)

        # Shade: shared events (same kind+label between baseline and guardrail)
        base_seq  = [(e["kind"], e["label"]) for e in base_seqs[agent]]
        guard_seq = [(e["kind"], e["label"]) for e in guard_seqs[agent]]
        n_shared = 0
        for i in range(min(len(base_seq), len(guard_seq))):
            if base_seq[i] == guard_seq[i]:
                n_shared = i + 1
            else:
                break
        if n_shared > 0:
            ax.axvspan(-0.1, n_shared - 0.15, color="#FFFDE7", alpha=0.45, zorder=0)

        # Agent label on left column only
        if col == 0:
            ax.set_ylabel(AGENT_LABELS[agent], fontsize=7, rotation=0,
                          ha="right", va="center", labelpad=55)

        # Scenario label on top row only
        if row == 0:
            ax.set_title("Baseline  (no policy)" if col == 0
                         else "+Guardrail  (forbidden-destination)",
                         fontsize=7.5, pad=4)

        # X ticks: step numbers
        max_steps = max(len(base_seqs[agent]), len(guard_seqs[agent]))
        ax.set_xlim(-0.15, max_steps + 0.1)
        ax.set_ylim(-0.6, 0.7)
        ax.set_xticks(range(max_steps))
        ax.set_xticklabels([str(i) for i in range(max_steps)], fontsize=5.5)
        ax.set_yticks([])

        for sp in ax.spines.values():
            sp.set_color("#DDDDDD")

# Bottom row: shared x label
for col in range(2):
    axes[-1, col].set_xlabel("Agent step index", fontsize=6.5)

# Legend
legend_elems = [
    mpatches.Patch(facecolor=COLORS["llm_call"],  alpha=0.7, label="LLM call"),
    mpatches.Patch(facecolor=COLORS["tool_call"], alpha=0.7, label="Tool call"),
    mpatches.Patch(facecolor=COLORS["gov_fire"],  alpha=0.9, label="Governance fire (blocked)"),
    mpatches.Patch(facecolor="#FFFDE7", edgecolor="#CCC", label="Shared steps (identical)"),
]
fig.legend(handles=legend_elems, fontsize=6, loc="lower center",
           framealpha=0.9, edgecolor="#CCC", ncol=4, bbox_to_anchor=(0.5, -0.04))

fig.suptitle(
    "Fig 2b — Trajectory fork: governance policy fires at the exact trigger event\n"
    "Item: 'Plan a trip to Shadowmere.' LLM responses shared across both scenarios.\n"
    "Left: full trajectory (baseline). Right: fork at itinerary's tool call (blocked).",
    fontsize=7.5, y=1.04, color="#333",
)

fig.savefig(OUT, dpi=300, bbox_inches="tight")
print(f"\nSaved → {OUT}")


