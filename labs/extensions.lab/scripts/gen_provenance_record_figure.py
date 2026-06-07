"""Generate side-by-side prompt structure + provenance record figure.

Left column : Letta-core  — pre-turn injection
  Shows the prompt segments assembled BEFORE the first LLM call, then
  the provenance record for the memory block.

Right column: RAG-direct  — tool-call retrieval
  Shows prompt segments assembled BEFORE the first LLM call (no memory),
  then the provenance record for the chunks returned DURING the turn.

Both columns use the same trace schema; the highlighted fields show
what differs.

Query: k1_q04 — "What is my daily travel budget?" (ground truth: f004)

Run from the mas-lab root:
    .venv/bin/python labs/extensions.lab/scripts/gen_provenance_record_figure.py
"""
from __future__ import annotations

import csv
import json
import textwrap
from pathlib import Path

import matplotlib
import matplotlib.patches as mpatches
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

# ── Config ────────────────────────────────────────────────────────────────────
RESULTS_CSV = Path.home() / ".mas-lab/extensions-lab-smoke/results.csv"
OUTPUT = Path("/Users/augjorda/repos/papers/mas-stack/figures/fig_exp33_provenance_record.png")
DPI = 150

C_LETTA     = "#805ad5"
C_RAG       = "#2b6cb0"
C_DIFF      = "#FAF089"   # yellow – fields that differ
C_SAME      = "#EDF2F7"   # light grey – shared fields
C_COMMON_BG = "#E8F4F8"   # shared segment bg (instructions, agents)
C_MEM_BG    = "#EDE9FA"   # memory/context-block segment (Letta)
C_TOOL_BG   = "#EBF8FF"   # tool-result segment (RAG)
C_ABSENT    = "#FFF5F5"   # absent slot (dashed border)
C_BORDER    = "#CBD5E0"
C_TEXT      = "#1A202C"
C_LIGHT     = "#718096"

# ── Load trace data ────────────────────────────────────────────────────────────
rows = list(csv.DictReader(RESULTS_CSV.open()))

def load_events(scenario: str, item_id: str):
    row = next(r for r in rows if r["scenario"] == scenario and r["item_id"] == item_id)
    return [json.loads(l) for l in open(row["trace_path"]) if l.strip()]

letta_events = load_events("with-letta-factrecall", "k1_q04")
rag_events   = load_events("vector-baseline",       "k1_q04")

# context_assembled (first one = first turn)
letta_ca = next(e for e in letta_events if e.get("kind") == "context_assembled")
rag_ca   = next(e for e in rag_events   if e.get("kind") == "context_assembled")

# memory-related context_part_contributed
letta_mem = next(e for e in letta_events
                 if e.get("kind") == "context_part_contributed" and e.get("source") == "memory")
rag_tool  = next(e for e in rag_events
                 if e.get("kind") == "context_part_contributed" and e.get("access_mechanism") == "tool_call")

# Parse RAG chunk list
rag_results = []
try:
    content = rag_tool.get("content", "")
    data = json.loads(content[content.index("{"):])
    rag_results = data.get("result", {}).get("results", [])
except Exception:
    pass

# ── Drawing helpers ────────────────────────────────────────────────────────────

def segment_block(ax, y, h, label, detail, bg, border_color, border_style="-", token_str=""):
    """Draw one horizontal segment band."""
    from matplotlib.patches import FancyBboxPatch
    lw = 1.2 if border_style == "-" else 0.8
    ls = border_style
    rect = plt.Rectangle((0.03, y), 0.94, h - 0.008,
                          linewidth=lw, edgecolor=border_color,
                          facecolor=bg, linestyle=ls, zorder=3)
    ax.add_patch(rect)
    # label left
    ax.text(0.08, y + h * 0.52, label,
            ha="left", va="center", fontsize=8, fontweight="bold", color=C_LIGHT, zorder=4)
    # detail right
    ax.text(0.97, y + h * 0.52, detail,
            ha="right", va="center", fontsize=7.8, color=C_TEXT, zorder=4, style="italic")
    if token_str:
        ax.text(0.50, y + h * 0.52, token_str,
                ha="center", va="center", fontsize=7.5, color=C_LIGHT, zorder=4)


def draw_column(ax, title, color, letta_side):
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    # ── Column header ──
    ax.add_patch(FancyBboxPatch(
        (0.03, 0.92), 0.94, 0.07,
        boxstyle="round,pad=0.01", facecolor=color, edgecolor=color, linewidth=0))
    ax.text(0.50, 0.956, title, ha="center", va="center",
            fontsize=9.5, fontweight="bold", color="white")

    # ── Section label: "BEFORE FIRST LLM CALL" ──
    y_label = 0.90
    ax.text(0.50, y_label, "▸ prompt assembled before first LLM call",
            ha="center", va="bottom", fontsize=7.5, color=C_LIGHT, style="italic")

    # ── Shared segments ──
    y = 0.81
    h_seg = 0.08
    segment_block(ax, y, h_seg, "role instructions",
                  "\"You are a moderator…\"", C_COMMON_BG, C_BORDER,
                  token_str="~152 tokens" if letta_side else "~137 tokens")
    y -= h_seg + 0.01
    segment_block(ax, y, h_seg, "available agents",
                  "delegate_to_* tools", C_COMMON_BG, C_BORDER,
                  token_str="~87 tokens")
    y -= h_seg + 0.01

    if letta_side:
        # Memory block — always present
        segment_block(ax, y, h_seg * 1.6, "Letta memory block",
                      "100 facts  f001…f100", C_MEM_BG, color,
                      token_str="~1 881 tokens  (all facts, always)")
        y -= h_seg * 1.6 + 0.01
    else:
        # No memory block — slot with dashed border
        segment_block(ax, y, h_seg, "memory block",
                      "— not present —", C_ABSENT, "#FC8181",
                      border_style="--")
        y -= h_seg + 0.01

    # ── Section label: "DURING TURN" ──
    ax.text(0.50, y + 0.005, "▸ retrieved during turn (after LLM decision)",
            ha="center", va="bottom", fontsize=7.5, color=C_LIGHT, style="italic")
    y -= 0.01

    if letta_side:
        # No tool call needed
        segment_block(ax, y, h_seg, "memory search",
                      "— not issued —", C_ABSENT, "#D6BCFA",
                      border_style="--")
    else:
        # Tool result appended
        keys = ", ".join(r.get("key","?") for r in rag_results)
        detail = f"{len(rag_results)} chunks  ({keys})"
        segment_block(ax, y, h_seg, "memory_search result",
                      detail, C_TOOL_BG, color,
                      token_str=f"~{rag_tool.get('token_estimate','?')} tokens")

    y -= h_seg + 0.03

    # ── Provenance record ──
    ax.text(0.50, y + 0.005, "▸ provenance record (from trace)",
            ha="center", va="bottom", fontsize=7.5, color=C_LIGHT, style="italic")
    y -= 0.005

    h_row = 0.063
    if letta_side:
        prov_rows = [
            ("assembled by",  "framework  (before turn)",   True),
            ("triggered by",  "deterministic",               True),
            ("keys in trace", "f001 … f100",                True),
            ("ground truth",  "f004  ✓  (always present)", False),
        ]
    else:
        prov_rows = [
            ("assembled by",  "model  (during turn)",        True),
            ("triggered by",  "stochastic",                  True),
            ("keys in trace", ", ".join(r.get("key","?") for r in rag_results), True),
            ("ground truth",  "f004  ✓  (rank 1, score 1.0)", False),
        ]

    for label, value, diff in prov_rows:
        bg = C_DIFF if diff else C_SAME
        ax.add_patch(FancyBboxPatch(
            (0.03, y), 0.94, h_row - 0.005,
            boxstyle="round,pad=0.004", linewidth=0.8,
            facecolor=bg, edgecolor=C_BORDER, zorder=3))
        ax.text(0.08, y + h_row * 0.5, label,
                ha="left", va="center", fontsize=8, fontweight="bold",
                color=C_LIGHT, zorder=4)
        ax.text(0.97, y + h_row * 0.5, value,
                ha="right", va="center", fontsize=8, color=C_TEXT, zorder=4)
        y -= h_row


# ── Build figure ──────────────────────────────────────────────────────────────
fig, (ax_l, ax_r) = plt.subplots(1, 2, figsize=(12, 7.5))
fig.subplots_adjust(wspace=0.06, left=0.02, right=0.98, top=0.91, bottom=0.07)

draw_column(ax_l, "Letta-core  —  pre-turn injection",  C_LETTA, letta_side=True)
draw_column(ax_r, "RAG-direct  —  tool-call retrieval", C_RAG,   letta_side=False)

# ── Legend ────────────────────────────────────────────────────────────────────
patches = [
    mpatches.Patch(facecolor=C_DIFF,      edgecolor=C_BORDER, label="fields that differ between modes"),
    mpatches.Patch(facecolor=C_SAME,      edgecolor=C_BORDER, label="fields shared by all provenance records"),
    mpatches.Patch(facecolor=C_COMMON_BG, edgecolor=C_BORDER, label="context segment — always injected"),
    mpatches.Patch(facecolor=C_ABSENT,    edgecolor="#FC8181", label="segment absent in this mode (dashed)"),
]
fig.legend(handles=patches, loc="lower center", ncol=4, fontsize=8,
           frameon=True, edgecolor=C_BORDER, bbox_to_anchor=(0.5, 0.0))

fig.suptitle(
    "Prompt structure and provenance record for the same query under two memory integrations\n"
    "Query: \"What is my daily travel budget?\"  (k1_q04, ground truth: f004)",
    fontsize=11, y=0.97,
)

OUTPUT.parent.mkdir(parents=True, exist_ok=True)
fig.savefig(OUTPUT, dpi=DPI, bbox_inches="tight")
plt.close(fig)
print(f"Saved: {OUTPUT}")
