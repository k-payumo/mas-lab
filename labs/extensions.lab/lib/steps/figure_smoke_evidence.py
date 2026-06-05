"""FigureSmokeEvidenceStep — 3-panel scientific figure from pipeline artifacts.

Reads the outputs of ``eval_fact_recall`` (fact_recall_runs.csv) and the
raw trace events (via results.csv → trace_path) already collected by the
benchmark loop.

Panel (A) — Ground-truth evaluation
    Per-query precision vs recall scatter, coloured by scenario.
    Each point is one (scenario, item_id) pair; k0 items excluded because
    they are vacuously perfect for all scenarios.
    Expected: multistep upper-right, baseline lower-left, bigk right/middle.

Panel (B) — Provenance & attribution heatmap
    Rows = (item_id, scenario); columns = every fact-ID that appears as
    expected or retrieved across the whole smoke run.
    Colours: green=TP, red=FN, grey=FP.
    Shows that observability gives us *exact* fact-level attribution, not
    just an aggregate score.

Panel (C) — Trace decomposition
    Stacked bar per scenario: blue = memory_search calls, grey = other tool
    calls (get_fares, lookup_schedule, delegate_to_*…).
    Demonstrates that the memory channel is cleanly isolated in the
    observability stream — not mixed with domain tools.

Configuration
-------------
runs_csv    str   Path to fact_recall_runs.csv.
                  Default: "{output_dir}/results/fact_recall_runs.csv"
results_csv str   Path to benchmark results.csv (contains trace_path column).
                  Default: "{output_dir}/results.csv"
output      str   Output PNG path.
                  Default: "{output_dir}/results/fig_smoke_evidence.png"
dpi         int   DPI for PNG. Default: 150
"""
from __future__ import annotations

import csv
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List

from mas.lab.benchmark.pipeline.pipeline import PipelineStep, StepOutput, register_step_type

if TYPE_CHECKING:
    from mas.lab.benchmark.pipeline.executor import ExecutionContext

logger = logging.getLogger(__name__)

SCENARIOS = ["vector-baseline", "vector-multistep", "vector-bigk"]
COLORS = {
    "vector-baseline":  "#2b6cb0",
    "vector-multistep": "#dd6b20",
    "vector-bigk":      "#38a169",
}
LABELS = {
    "vector-baseline":  "baseline\n(k=6, single)",
    "vector-multistep": "multistep\n(k=6, multi-call)",
    "vector-bigk":      "bigk\n(k=20, single)",
}


def _resolve(raw: str, output_dir: Path) -> Path:
    """Substitute {output_dir} and resolve."""
    return Path(str(raw).replace("{output_dir}", str(output_dir))).expanduser()


def _load_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    return list(csv.DictReader(path.open()))


def _build_tool_counts(
    benchmark_rows: List[Dict[str, str]],
) -> Dict[str, Dict[str, int]]:
    """Count memory_search vs other tool calls per scenario from trace files."""
    counts: Dict[str, Dict[str, int]] = {
        s: {"memory_search": 0, "other_tools": 0}
        for s in SCENARIOS
    }
    seen: set[str] = set()
    for row in benchmark_rows:
        scenario = row.get("scenario", "")
        tp = row.get("trace_path", "")
        key = (scenario, tp)
        if scenario not in counts or not tp or not Path(tp).exists() or key in seen:
            continue
        seen.add(key)
        for line in open(tp):
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if ev.get("kind") == "tool_call_start":
                tn = ev.get("tool_name", "") or ""
                if tn == "memory_search":
                    counts[scenario]["memory_search"] += 1
                else:
                    counts[scenario]["other_tools"] += 1
    return counts


class FigureSmokeEvidenceStep(PipelineStep):
    """3-panel evidence figure for the vector-memory overlay smoke test."""

    type = "figure_smoke_evidence"

    async def execute(self, ctx: "ExecutionContext") -> StepOutput:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.colors as mcolors
        import matplotlib.patches as mpatches
        import numpy as np

        cfg = self.config
        output_dir = ctx.output_dir

        runs_csv     = _resolve(cfg.get("runs_csv",     "{output_dir}/results/fact_recall_runs.csv"), output_dir)
        results_csv  = _resolve(cfg.get("results_csv",  "{output_dir}/results.csv"),                   output_dir)
        output_path  = _resolve(cfg.get("output",       "{output_dir}/results/fig_smoke_evidence.png"), output_dir)
        dpi          = int(cfg.get("dpi", 150))

        runs            = _load_csv(runs_csv)
        benchmark_rows  = _load_csv(results_csv)

        if not runs:
            raise RuntimeError(f"No rows in {runs_csv} — run eval-fact-recall first")

        # ── collect all fact IDs ──────────────────────────────────────────
        all_fact_ids: set[str] = set()
        for r in runs:
            for col in ("retrieved_ids", "expected_ids"):
                s = (r.get(col) or "").strip()
                if s:
                    all_fact_ids.update(x for x in s.split(",") if x)
        fact_axis = sorted(all_fact_ids)

        # ── items order ───────────────────────────────────────────────────
        items_order: list[str] = []
        for r in runs:
            if r["item_id"] not in items_order:
                items_order.append(r["item_id"])
        items_order.sort()

        # ── tool counts from traces ───────────────────────────────────────
        tool_counts = _build_tool_counts(benchmark_rows)

        # ─────────────────────────────────────────────────────────────────
        # Plot — 2 panels: provenance heatmap + trace decomposition
        # ─────────────────────────────────────────────────────────────────
        fig = plt.figure(figsize=(13, 5.5))
        gs  = fig.add_gridspec(1, 2, width_ratios=[1.9, 0.9], wspace=0.34)

        # ── Panel A: provenance heatmap ───────────────────────────────────
        axB = fig.add_subplot(gs[0, 0])
        row_labels: list[str] = []
        matrix_rows: list[list[int]] = []
        for item_id in items_order:
            grp = next((r["group"] for r in runs if r["item_id"] == item_id), "")
            for s in SCENARIOS:
                rec = next((r for r in runs
                            if r["scenario"] == s and r["item_id"] == item_id), None)
                if rec is None:
                    continue
                retrieved = set((rec.get("retrieved_ids") or "").split(",")) - {""}
                expected  = set((rec.get("expected_ids")  or "").split(",")) - {""}
                row: list[int] = []
                for fid in fact_axis:
                    in_r, in_e = fid in retrieved, fid in expected
                    if   in_e and in_r:         row.append(2)  # TP
                    elif in_e and not in_r:      row.append(3)  # FN
                    elif in_r and not in_e:      row.append(1)  # FP
                    else:                        row.append(0)  # TN
                row_labels.append(f"{grp}:{item_id}  ·  {s.replace('vector-','')}")
                matrix_rows.append(row)

        import numpy as np
        matrix = np.array(matrix_rows)
        cmap = mcolors.ListedColormap(["#f0f4f8", "#a0aec0", "#38a169", "#e53e3e"])
        norm = mcolors.BoundaryNorm([-0.5, 0.5, 1.5, 2.5, 3.5], cmap.N)
        axB.imshow(matrix, aspect="auto", cmap=cmap, norm=norm, interpolation="nearest")
        axB.set_xticks(range(len(fact_axis)))
        axB.set_xticklabels(fact_axis, rotation=60, fontsize=7)
        axB.set_yticks(range(len(row_labels)))
        axB.set_yticklabels(row_labels, fontsize=7)
        for i in range(len(SCENARIOS), len(row_labels), len(SCENARIOS)):
            axB.axhline(i - 0.5, color="black", lw=0.8, alpha=0.5)
        axB.set_title(
            "(A) Provenance — which facts were retrieved vs expected",
            fontsize=10, fontweight="bold",
        )
        legend_patches = [
            mpatches.Patch(facecolor="#38a169", edgecolor="k", label="TP — expected & retrieved"),
            mpatches.Patch(facecolor="#e53e3e", edgecolor="k", label="FN — expected, missed"),
            mpatches.Patch(facecolor="#a0aec0", edgecolor="k", label="FP — retrieved noise"),
        ]
        axB.legend(handles=legend_patches, loc="upper center",
                   bbox_to_anchor=(0.5, -0.20), ncol=3, fontsize=7.5, frameon=False)

        # ── Panel B: trace decomposition ──────────────────────────────────
        axC = fig.add_subplot(gs[0, 1])
        x   = np.arange(len(SCENARIOS))
        w   = 0.60
        mem = [tool_counts[s]["memory_search"] for s in SCENARIOS]
        oth = [tool_counts[s]["other_tools"]   for s in SCENARIOS]
        axC.bar(x, mem, w, color="#3182ce", label="memory_search")
        axC.bar(x, oth, w, bottom=mem, color="#a0aec0", label="other tools")
        for i, s in enumerate(SCENARIOS):
            total = mem[i] + oth[i]
            pct   = (mem[i] / total * 100) if total else 0
            axC.text(x[i], total + 0.3,
                     f"{mem[i]}/{total}\n({pct:.0f}%)",
                     ha="center", va="bottom", fontsize=8)
        tick_labels = [s.replace("vector-", "") for s in SCENARIOS]
        axC.set_xticks(x)
        axC.set_xticklabels(tick_labels, fontsize=9)
        axC.set_ylabel("# tool_call_start events\n(sum over all items)", fontsize=9)
        axC.set_title(
            "(B) Did the strategy actually fire?\nmemory_search calls vs other tools",
            fontsize=10, fontweight="bold",
        )
        axC.legend(loc="upper right", fontsize=8, framealpha=0.9)
        axC.grid(True, axis="y", alpha=0.22)
        ymax = max(mem[i] + oth[i] for i in range(len(SCENARIOS)))
        axC.set_ylim(0, max(ymax * 1.4, 4))

        fig.suptitle(
            "Vector memory overlay — exact provenance attribution · strategy verification from traces"
            "\n(smoke: 4 items × 3 overlays × 1 run)",
            fontsize=11, y=1.01,
        )

        output_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(output_path, dpi=dpi, bbox_inches="tight")
        plt.close(fig)
        logger.info("FigureSmokeEvidenceStep: wrote %s", output_path)

        return StepOutput(
            data={"output": str(output_path)},
            files=[output_path],
            metadata={"output": str(output_path)},
        )


register_step_type("figure_smoke_evidence", FigureSmokeEvidenceStep)
