"""3-panel scientific figure for the vector-memory overlay smoke test.

(A) Ground-truth evaluation — per-query precision vs recall.
(B) Provenance / fact attribution — heatmap of which fact IDs each
    scenario actually retrieved per query (vs. expected GT).
(C) Trace decomposition — count of memory_search vs. other tool calls
    per scenario, demonstrating that the memory channel is cleanly
    isolated in the observability stream.

All inputs come from the smoke-test artifacts under
``~/.mas-lab/extensions-lab-smoke``.
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

ROOT = Path("~/.mas-lab/extensions-lab-smoke").expanduser()
RESULTS_CSV = ROOT / "results.csv"
RUNS_CSV = ROOT / "results" / "fact_recall_runs.csv"
OUT_DIR = Path(__file__).resolve().parents[1] / "figures"
OUT_DIR.mkdir(parents=True, exist_ok=True)
OUT_PNG = OUT_DIR / "smoke-overlay-evidence.png"

SCENARIOS = ["vector-baseline", "vector-multistep", "vector-bigk"]
COLORS = {
    "vector-baseline":  "#2b6cb0",
    "vector-multistep": "#dd6b20",
    "vector-bigk":      "#38a169",
}

# ----------------------------------------------------------------------
# Load
# ----------------------------------------------------------------------
runs = list(csv.DictReader(open(RUNS_CSV)))
benchmark_rows = list(csv.DictReader(open(RESULTS_CSV)))

# scenario -> item_id -> trace_path
trace_by_run = {
    (r["scenario"], r["item_id"]): r["trace_path"]
    for r in benchmark_rows
}

# Per-run retrieval evidence (already computed by eval_fact_recall step)
items_order: list[str] = []
for r in runs:
    if r["item_id"] not in items_order:
        items_order.append(r["item_id"])
items_order.sort()

# All fact-IDs that appear (expected OR retrieved) across the benchmark
all_fact_ids: set[str] = set()
for r in runs:
    for col in ("retrieved_ids", "expected_ids"):
        s = (r.get(col) or "").strip()
        if s:
            all_fact_ids.update(x for x in s.split(",") if x)
fact_axis = sorted(all_fact_ids)

# Trace decomposition: tool calls per scenario, partitioned memory vs other
tool_counts: dict[str, dict[str, int]] = {
    s: {"memory_search": 0, "other_tools": 0, "llm_calls": 0}
    for s in SCENARIOS
}
for (scenario, item_id), tp in trace_by_run.items():
    if scenario not in tool_counts or not tp or not Path(tp).exists():
        continue
    for line in open(tp):
        try:
            ev = json.loads(line)
        except Exception:
            continue
        k = ev.get("kind")
        tn = ev.get("tool_name") or ""
        if k == "tool_call_start":
            if tn == "memory_search":
                tool_counts[scenario]["memory_search"] += 1
            else:
                tool_counts[scenario]["other_tools"] += 1
        elif k == "llm_call_start":
            tool_counts[scenario]["llm_calls"] += 1

# ----------------------------------------------------------------------
# Plot
# ----------------------------------------------------------------------
fig = plt.figure(figsize=(15, 5.2))
gs = fig.add_gridspec(1, 3, width_ratios=[1.0, 1.5, 0.9], wspace=0.32)

# --- Panel A: precision vs recall scatter (GT-based) ----------------
axA = fig.add_subplot(gs[0, 0])
for s in SCENARIOS:
    xs, ys, sizes = [], [], []
    for r in runs:
        if r["scenario"] != s:
            continue
        # Skip k0 (precision==recall==1 by construction) — keeps the panel honest
        if r["group"] == "k0":
            continue
        xs.append(float(r["recall"]))
        ys.append(float(r["precision"]))
        sizes.append(40 + 20 * int(r["n_expected"]))
    axA.scatter(
        xs, ys, s=sizes, c=COLORS[s], alpha=0.75,
        edgecolors="white", linewidths=1.2, label=s,
    )
axA.plot([0, 1], [0, 1], "k--", lw=0.6, alpha=0.4)
axA.set_xlim(-0.05, 1.05); axA.set_ylim(-0.05, 1.05)
axA.set_xlabel("Recall  (|retrieved ∩ GT| / |GT|)")
axA.set_ylabel("Precision  (|retrieved ∩ GT| / |retrieved|)")
axA.set_title("(A) Ground-truth evaluation\nper-query P vs R (k1+k2)", fontsize=11)
axA.legend(loc="lower left", fontsize=8, framealpha=0.9)
axA.grid(True, alpha=0.25)

# --- Panel B: provenance heatmap of retrieved facts -----------------
axB = fig.add_subplot(gs[0, 1])
# Matrix: rows = (scenario, item_id) pairs in a sensible order, cols = fact_axis.
# Cell value: 0=not retrieved, 1=retrieved (FP), 2=expected & retrieved (TP),
# 3=expected & NOT retrieved (FN).
row_labels = []
matrix = []
for item_id in items_order:
    # group label suffix from runs
    grp = next((r["group"] for r in runs if r["item_id"] == item_id), "")
    for s in SCENARIOS:
        rec = next((r for r in runs
                    if r["scenario"] == s and r["item_id"] == item_id), None)
        if rec is None:
            continue
        retrieved = set((rec.get("retrieved_ids") or "").split(",")) - {""}
        expected  = set((rec.get("expected_ids")  or "").split(",")) - {""}
        row = []
        for fid in fact_axis:
            in_r = fid in retrieved
            in_e = fid in expected
            if in_e and in_r:        row.append(2)   # TP
            elif in_e and not in_r:  row.append(3)   # FN (missed)
            elif in_r and not in_e:  row.append(1)   # FP (noise)
            else:                    row.append(0)
        row_labels.append(f"{grp}:{item_id}  ·  {s.split('-')[1]}")
        matrix.append(row)

matrix = np.array(matrix)
# Discrete colormap: 0=white, 1=FP-grey, 2=TP-green, 3=FN-red
cmap = plt.matplotlib.colors.ListedColormap(
    ["#ffffff", "#cbd5e0", "#38a169", "#e53e3e"]
)
norm = plt.matplotlib.colors.BoundaryNorm([-0.5, 0.5, 1.5, 2.5, 3.5], cmap.N)
axB.imshow(matrix, aspect="auto", cmap=cmap, norm=norm, interpolation="nearest")

axB.set_xticks(range(len(fact_axis)))
axB.set_xticklabels(fact_axis, rotation=60, fontsize=7)
axB.set_yticks(range(len(row_labels)))
axB.set_yticklabels(row_labels, fontsize=7)
# Separators between item groups
for i in range(len(SCENARIOS), len(row_labels), len(SCENARIOS)):
    axB.axhline(i - 0.5, color="black", lw=0.6, alpha=0.4)
axB.set_title("(B) Provenance & attribution\nwhich fact IDs each run retrieved", fontsize=11)
# Legend patches
from matplotlib.patches import Patch
axB.legend(
    handles=[
        Patch(facecolor="#38a169", edgecolor="k", label="TP (expected & retrieved)"),
        Patch(facecolor="#e53e3e", edgecolor="k", label="FN (expected, missed)"),
        Patch(facecolor="#cbd5e0", edgecolor="k", label="FP (retrieved noise)"),
    ],
    loc="upper center", bbox_to_anchor=(0.5, -0.18),
    ncol=3, fontsize=7.5, frameon=False,
)

# --- Panel C: trace decomposition (stacked bars) --------------------
axC = fig.add_subplot(gs[0, 2])
x = np.arange(len(SCENARIOS))
mem = [tool_counts[s]["memory_search"] for s in SCENARIOS]
oth = [tool_counts[s]["other_tools"]   for s in SCENARIOS]
llm = [tool_counts[s]["llm_calls"]     for s in SCENARIOS]

w = 0.62
b1 = axC.bar(x, mem,           w, color="#3182ce", label="memory_search")
b2 = axC.bar(x, oth, w, bottom=mem, color="#a0aec0", label="other tools")
# Annotate memory ratio
for i, s in enumerate(SCENARIOS):
    total_tools = mem[i] + oth[i]
    pct = (mem[i] / total_tools * 100) if total_tools else 0
    axC.text(x[i], mem[i] + oth[i] + 0.4,
             f"{mem[i]}/{total_tools}\n({pct:.0f}% mem)",
             ha="center", va="bottom", fontsize=8)

axC.set_xticks(x)
axC.set_xticklabels([s.replace("vector-", "") for s in SCENARIOS], fontsize=9)
axC.set_ylabel("# tool_call events (sum over 4 items)")
axC.set_title("(C) Trace decomposition\nmemory channel isolated\nfrom other tool calls", fontsize=11)
axC.legend(loc="upper left", fontsize=8, framealpha=0.9)
axC.grid(True, axis="y", alpha=0.25)
ymax = max(mem[i] + oth[i] for i in range(len(SCENARIOS)))
axC.set_ylim(0, ymax * 1.35)

fig.suptitle(
    "Adding a vector memory via overlay: GT eval + provenance + clean observability  (smoke: 4 items × 3 scenarios × 1 run)",
    fontsize=12, y=1.02,
)
fig.savefig(OUT_PNG, dpi=140, bbox_inches="tight")
print(f"Wrote {OUT_PNG}")
