"""Standalone plot script — fact-recall provenance evaluation.

Compares two memory architectures on the fact-recall benchmark:
  - Vector Memory (ToolContract / active retrieval): SemanticMemoryPlugin
  - Letta (ContextContract / passive injection): LettaCoreMemoryWrapper

k0 queries (no fact needed) are shown as an "overhead" panel measuring how many
facts are unnecessarily retrieved/injected per query — a direct cost/context
proxy.  k1/k2/k3 carry the main precision/recall/F1 comparison.

Usage:
    cd labs/extensions.lab
    python plot_fact_recall.py                         # all scenarios
    python plot_fact_recall.py --output results/       # custom output dir
    python plot_fact_recall.py --n-seeded 100          # default

Output (in results/ by default):
    fact_recall_runs.csv      — per-run metrics
    fact_recall_summary.csv   — per-(scenario, group) mean ± std
    fig_comparison.pdf        — main 3-panel: recall / precision / F1 for k1-k3
    fig_overhead.pdf          — k=0 overhead: n_retrieved when no fact needed
    fig_dashboard.pdf         — 4-panel: recall / precision / F1 / hit@1 (k1-k3)
    fig_precision_recall.pdf  — precision vs recall scatter (k1-k3, both scenarios)
"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Paths & constants
# ---------------------------------------------------------------------------

LAB_ROOT = Path(__file__).parent
RUNS_DIR = Path.home() / ".mas-lab" / "extensions-lab-factrecall"
DATASET = LAB_ROOT / "datasets" / "fact-recall.yaml"
TRACE_CACHE = Path.home() / ".mas-lab" / "data" / "trace-cache"

SCENARIO_ORDER = ["with-vector-memory-factrecall", "with-letta-factrecall"]
SCENARIO_LABELS = {
    "with-vector-memory-factrecall": "Vector Memory\n(active retrieval)",
    "with-letta-factrecall": "Letta\n(passive inject)",
}
SCENARIO_COLORS = {
    "with-vector-memory-factrecall": "#2171b5",
    "with-letta-factrecall": "#d94701",
}

GROUP_ORDER = ["k0", "k1", "k2", "k3"]
GROUP_ORDER_MAIN = ["k1", "k2", "k3"]  # k0 is the overhead panel
GROUP_LABELS = {
    "k0": "k=0\n(neutral)",
    "k1": "k=1\n(single fact)",
    "k2": "k=2\n(two facts)",
    "k3": "k=3+\n(composite)",
}


# ---------------------------------------------------------------------------
# Dataset loading
# ---------------------------------------------------------------------------

def load_dataset(path: Path) -> tuple[dict[str, list[str]], dict[str, str]]:
    import yaml
    doc = yaml.safe_load(path.read_text("utf-8"))
    items = doc.get("spec", {}).get("items") or doc.get("items") or []
    expected: dict[str, list[str]] = {}
    groups: dict[str, str] = {}
    for it in items:
        iid = str(it.get("id") or it.get("item_id", ""))
        expected[iid] = [str(f) for f in (it.get("expected_facts") or [])]
        groups[iid] = str(it.get("group", "unknown"))
    return expected, groups


# ---------------------------------------------------------------------------
# Trace reading
# ---------------------------------------------------------------------------

def load_events(run_dir: Path) -> list[dict]:
    events_path = run_dir / "traces" / "events.jsonl"
    if not events_path.exists():
        run_ref = run_dir / ".run_ref"
        if run_ref.exists():
            h = run_ref.read_text("utf-8").strip()
            events_path = TRACE_CACHE / h / "traces" / "events.jsonl"
    if not events_path.exists():
        return []
    out = []
    for line in events_path.read_text("utf-8", errors="replace").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    return out


def _is_letta_run(events: list[dict], scenario: str = "") -> bool:
    """Return True if the run used passive Letta injection.

    Criteria (all must hold):
    1. No tool_call_end(memory_search) event — no active retrieval.
    2. At least one context event contains '<memory_blocks>' — the Letta
       wrapper signature injected by LettaCoreMemoryWrapper.collect_context().

    Using both criteria avoids false-positives on baseline or no-tool runs
    that happen to have context events without Letta blocks.
    """
    if "letta" in scenario.lower():
        return True  # scenario name is authoritative
    has_tool = any(
        ev.get("kind") == "tool_call_end"
        and ev.get("tool_name") in ("memory-search", "memory_search")
        for ev in events
    )
    if has_tool:
        return False
    return any(
        ev.get("kind") == "context_part_contributed"
        and "<memory_blocks>" in (ev.get("content") or ev.get("text") or "")
        for ev in events
    )


def extract_retrieved_keys(events: list[dict], all_seeded: list[str],
                           scenario: str = "") -> list[str]:
    """Return retrieved fact keys.

    - Letta run: returns all_seeded (all facts always in context).
    - Vector run: reads key from tool_call_end(memory_search) results.
    """
    if _is_letta_run(events, scenario):
        return list(all_seeded)

    keys: list[str] = []
    for ev in events:
        if ev.get("kind") != "tool_call_end":
            continue
        if ev.get("tool_name") not in ("memory-search", "memory_search"):
            continue
        result = ev.get("result", {})
        while isinstance(result, dict) and "result" in result and len(result) <= 5:
            result = result["result"]
        if not isinstance(result, dict):
            continue
        entries = result.get("results") or result.get("items") or []
        for item in entries:
            if not isinstance(item, dict):
                continue
            key = item.get("key") or item.get("doc_id")
            if not key:
                key = (item.get("metadata") or {}).get("key") or (item.get("metadata") or {}).get("doc_id")
            if key:
                _parts = str(key).rsplit(":", 1)
                if len(_parts) == 2 and _parts[1].isdigit():
                    key = _parts[0]
                keys.append(str(key))
    return keys


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

def compute_metrics(retrieved: list[str], expected: list[str]) -> dict:
    r_set, e_set = set(retrieved), set(expected)
    if not e_set:
        prec = 0.0 if r_set else 1.0
        return dict(precision=prec, recall=1.0, f1=prec, hit_at_1=int(not r_set),
                    n_retrieved=len(r_set), n_expected=0, n_correct=0)
    n_ok = len(r_set & e_set)
    prec = n_ok / len(r_set) if r_set else 0.0
    rec = n_ok / len(e_set)
    f1 = 2 * prec * rec / (prec + rec) if (prec + rec) > 0 else 0.0
    return dict(precision=prec, recall=rec, f1=f1, hit_at_1=int(n_ok >= 1),
                n_retrieved=len(r_set), n_expected=len(e_set), n_correct=n_ok)


# ---------------------------------------------------------------------------
# Collect runs
# ---------------------------------------------------------------------------

def collect_runs(runs_dir: Path, expected_by_item: dict, groups_by_item: dict,
                 all_seeded: list[str]) -> pd.DataFrame:
    rows = []
    for run_dir in sorted(runs_dir.glob("*/item*/r*")):
        if not run_dir.is_dir():
            continue
        parts = run_dir.parts
        scenario = parts[-3]
        item_raw = parts[-2]
        item_id = item_raw[len("item"):] if item_raw.startswith("item") else item_raw
        run_idx = parts[-1]
        if item_id not in expected_by_item:
            continue
        events = load_events(run_dir)
        retrieved = extract_retrieved_keys(events, all_seeded, scenario=scenario)
        metrics = compute_metrics(retrieved, expected_by_item[item_id])
        rows.append({
            "scenario": scenario,
            "item_id": item_id,
            "run_idx": run_idx,
            "group": groups_by_item.get(item_id, "unknown"),
            **metrics,
        })
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    logger.info("Collected %d runs: %s", len(df), df.groupby("scenario").size().to_dict())
    return df


def build_summary(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame()
    numeric_cols = ["precision", "recall", "f1", "hit_at_1", "n_retrieved", "n_expected", "n_correct"]
    rows = []
    for (scenario, group), gdf in df.groupby(["scenario", "group"]):
        row: dict = {"scenario": scenario, "group": group, "n_runs": len(gdf)}
        for col in numeric_cols:
            if col in gdf:
                row[f"{col}_mean"] = gdf[col].mean()
                row[f"{col}_std"] = gdf[col].std()
        rows.append(row)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Plot helpers
# ---------------------------------------------------------------------------

def _setup_ax(ax: plt.Axes) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.yaxis.grid(True, linestyle="--", alpha=0.4)
    ax.set_axisbelow(True)


def _bar_group_scenario(summary: pd.DataFrame, metric: str, ylabel: str,
                         title: str, subtitle: str, out_path: Path,
                         groups: list[str] | None = None,
                         figsize: tuple = (8, 4.5)) -> None:
    scenarios = [s for s in SCENARIO_ORDER if s in summary["scenario"].unique()]
    grps = groups or GROUP_ORDER_MAIN
    grps = [g for g in grps if g in summary["group"].unique()]
    x = np.arange(len(grps))
    width = 0.35
    offsets = np.linspace(-(len(scenarios) - 1) * width / 2,
                          (len(scenarios) - 1) * width / 2, len(scenarios))

    fig, ax = plt.subplots(figsize=figsize)
    fig.patch.set_facecolor("white")

    for i, scen in enumerate(scenarios):
        sub = summary[summary["scenario"] == scen].set_index("group")
        vals = [sub.loc[g, f"{metric}_mean"] if g in sub.index else 0.0 for g in grps]
        errs = [sub.loc[g, f"{metric}_std"] if g in sub.index else 0.0 for g in grps]
        errs = [e if not np.isnan(e) else 0.0 for e in errs]
        bars = ax.bar(x + offsets[i], vals, width, color=SCENARIO_COLORS.get(scen, "#888"),
                      label=SCENARIO_LABELS.get(scen, scen),
                      yerr=errs, capsize=4, error_kw={"linewidth": 1, "alpha": 0.7})
        for bar, v in zip(bars, vals):
            if v > 0.02:
                ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.02,
                        f"{v:.2f}", ha="center", va="bottom", fontsize=8.5, fontweight="bold")

    ax.set_ylim(0, 1.18)
    ax.set_xticks(x)
    ax.set_xticklabels([GROUP_LABELS.get(g, g) for g in grps], fontsize=10)
    ax.set_ylabel(ylabel, fontsize=11)
    ax.set_xlabel("Query group (k = number of facts required)", fontsize=10)
    ax.set_title(f"{title}\n{subtitle}", fontsize=11, pad=10)
    ax.legend(framealpha=0.9, fontsize=9)
    _setup_ax(ax)

    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    logger.info("Saved %s", out_path)


# ---------------------------------------------------------------------------
# Figure: overhead panel (k0)
# ---------------------------------------------------------------------------

def plot_overhead(summary: pd.DataFrame, out_path: Path) -> None:
    """Bar chart: n_retrieved for k=0 queries — shows context/cost overhead."""
    sub = summary[summary["group"] == "k0"].copy()
    if sub.empty:
        logger.warning("No k0 data for overhead panel")
        return

    scenarios = [s for s in SCENARIO_ORDER if s in sub["scenario"].unique()]
    vals = [sub[sub["scenario"] == s]["n_retrieved_mean"].iloc[0] if s in sub["scenario"].values else 0 for s in scenarios]
    errs = [sub[sub["scenario"] == s]["n_retrieved_std"].iloc[0] if s in sub["scenario"].values else 0 for s in scenarios]
    errs = [e if not np.isnan(e) else 0.0 for e in errs]

    colors = [SCENARIO_COLORS.get(s, "#888") for s in scenarios]
    xlabels = [SCENARIO_LABELS.get(s, s) for s in scenarios]

    fig, ax = plt.subplots(figsize=(5.5, 4.5))
    fig.patch.set_facecolor("white")

    bars = ax.bar(range(len(scenarios)), vals, color=colors,
                  yerr=errs, capsize=5, error_kw={"linewidth": 1.2, "alpha": 0.7})
    for bar, v in zip(bars, vals):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + max(vals) * 0.02,
                f"{v:.1f}", ha="center", va="bottom", fontsize=11, fontweight="bold")

    ax.set_xticks(range(len(scenarios)))
    ax.set_xticklabels(xlabels, fontsize=10)
    ax.set_ylabel("Facts in context per query (n_retrieved)", fontsize=10)
    ax.set_title("Context overhead — k=0 queries (no fact required)\n"
                 "Facts unnecessarily retrieved/injected per query", fontsize=11, pad=8)
    _setup_ax(ax)
    ax.set_xlabel("")

    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    logger.info("Saved %s", out_path)


# ---------------------------------------------------------------------------
# Figure: precision vs recall scatter (k1/k2/k3, both scenarios)
# ---------------------------------------------------------------------------

def plot_precision_recall_scatter(summary: pd.DataFrame, out_path: Path) -> None:
    sub = summary[summary["group"].isin(GROUP_ORDER_MAIN)].copy()
    if sub.empty:
        return

    GROUP_MARKERS = {"k1": "o", "k2": "s", "k3": "^"}
    GROUP_COLOR = {"k1": "#2ca25f", "k2": "#756bb1", "k3": "#d94801"}

    fig, ax = plt.subplots(figsize=(6, 5.5))
    fig.patch.set_facecolor("white")

    handles = []
    for scen in [s for s in SCENARIO_ORDER if s in sub["scenario"].unique()]:
        for grp in GROUP_ORDER_MAIN:
            row = sub[(sub["scenario"] == scen) & (sub["group"] == grp)]
            if row.empty:
                continue
            rec = row["recall_mean"].iloc[0]
            prec = row["precision_mean"].iloc[0]
            f1 = row["f1_mean"].iloc[0]
            marker = GROUP_MARKERS.get(grp, "o")
            edge = SCENARIO_COLORS.get(scen, "#888")
            fill = GROUP_COLOR.get(grp, "#888")
            ax.scatter(rec, prec, s=200, color=fill, edgecolors=edge, linewidths=2.5,
                       marker=marker, zorder=5)
            ax.annotate(f"{SCENARIO_LABELS.get(scen,'').split(chr(10))[0]}\n{GROUP_LABELS.get(grp,grp)}\nF1={f1:.2f}",
                        xy=(rec, prec), xytext=(7, 3), textcoords="offset points",
                        fontsize=7.5, color="#333")

    # Iso-F1 curves
    for f1v in [0.2, 0.4, 0.6, 0.8]:
        p_range = np.linspace(0.01, 1.0, 200)
        r_iso = f1v * p_range / (2 * p_range - f1v)
        mask = (r_iso >= 0) & (r_iso <= 1.0)
        ax.plot(r_iso[mask], p_range[mask], "--", color="#ccc", linewidth=0.8, zorder=1)
        p_label = f1v / (2 - f1v)
        if 0 < p_label < 1:
            ax.text(1.02, p_label, f"F1={f1v}", fontsize=7, color="#aaa", va="center")

    # Legend: scenario markers + group shapes
    for scen in [s for s in SCENARIO_ORDER if s in sub["scenario"].unique()]:
        handles.append(mpatches.Patch(color=SCENARIO_COLORS.get(scen, "#888"),
                                      label=SCENARIO_LABELS.get(scen, scen).replace("\n", " ")))
    ax.legend(handles=handles, fontsize=8.5, framealpha=0.9, loc="lower right")

    ax.set_xlim(-0.05, 1.15)
    ax.set_ylim(-0.05, 1.15)
    ax.set_xlabel("Recall", fontsize=11)
    ax.set_ylabel("Precision", fontsize=11)
    ax.set_title("Precision vs Recall — fact retrieval\nVector Memory vs Letta (k1/k2/k3)", fontsize=11, pad=8)
    _setup_ax(ax)
    ax.xaxis.grid(True, linestyle="--", alpha=0.4)

    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    logger.info("Saved %s", out_path)


# ---------------------------------------------------------------------------
# Figure: main comparison 3-panel (recall / precision / F1 for k1-k3)
# ---------------------------------------------------------------------------

def plot_comparison(summary: pd.DataFrame, out_path: Path) -> None:
    metrics_info = [
        ("recall",    "Recall",    "Fraction of expected facts retrieved"),
        ("precision", "Precision", "Fraction retrieved that were expected"),
        ("f1",        "F1 Score",  "Harmonic mean of precision & recall"),
    ]
    scenarios = [s for s in SCENARIO_ORDER if s in summary["scenario"].unique()]
    grps = [g for g in GROUP_ORDER_MAIN if g in summary["group"].unique()]
    x = np.arange(len(grps))
    width = 0.35
    offsets = np.linspace(-(len(scenarios) - 1) * width / 2,
                          (len(scenarios) - 1) * width / 2, len(scenarios))

    fig, axes = plt.subplots(1, 3, figsize=(15, 5), sharey=True)
    fig.patch.set_facecolor("white")
    fig.suptitle(
        "Memory Retrieval: Vector Memory (active) vs Letta (passive injection)\n"
        "Provenance-based evaluation — no LLM judge",
        fontsize=13, fontweight="bold",
    )

    for ax, (metric, ylabel, subtitle) in zip(axes, metrics_info):
        for i, scen in enumerate(scenarios):
            sub = summary[summary["scenario"] == scen].set_index("group")
            vals = [sub.loc[g, f"{metric}_mean"] if g in sub.index else 0.0 for g in grps]
            errs = [sub.loc[g, f"{metric}_std"] if g in sub.index else 0.0 for g in grps]
            errs = [e if not np.isnan(e) else 0.0 for e in errs]
            bars = ax.bar(x + offsets[i], vals, width,
                          color=SCENARIO_COLORS.get(scen, "#888"),
                          label=SCENARIO_LABELS.get(scen, scen),
                          yerr=errs, capsize=3, error_kw={"linewidth": 1, "alpha": 0.6})
            for bar, v in zip(bars, vals):
                if v > 0.03:
                    ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.02,
                            f"{v:.2f}", ha="center", va="bottom", fontsize=8, fontweight="bold")

        ax.set_ylim(0, 1.18)
        ax.set_xticks(x)
        ax.set_xticklabels([GROUP_LABELS.get(g, g) for g in grps], fontsize=9)
        ax.set_ylabel(ylabel if ax is axes[0] else "", fontsize=11)
        ax.set_title(subtitle, fontsize=10, color="#444")
        _setup_ax(ax)

    handles = [mpatches.Patch(color=SCENARIO_COLORS.get(s, "#888"),
                               label=SCENARIO_LABELS.get(s, s).replace("\n", " "))
               for s in scenarios]
    fig.legend(handles=handles, loc="lower center", ncol=2, fontsize=10,
               framealpha=0.9, bbox_to_anchor=(0.5, 0.01))

    n_runs = summary["n_runs"].sum()
    fig.text(0.99, 0.01, f"n_total={n_runs:.0f} runs · k1-k3 shown",
             ha="right", va="bottom", fontsize=7.5, color="#888")
    fig.tight_layout(rect=[0, 0.08, 1, 0.96])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    logger.info("Saved %s", out_path)


# ---------------------------------------------------------------------------
# Figure: dashboard (4-panel) — k1-k3 only
# ---------------------------------------------------------------------------

def plot_dashboard(summary: pd.DataFrame, df: pd.DataFrame, out_path: Path) -> None:
    metrics_info = [
        ("recall",    "Recall",    "Fraction of expected facts retrieved"),
        ("precision", "Precision", "Fraction retrieved that were expected"),
        ("f1",        "F1 Score",  "Harmonic mean of precision & recall"),
        ("hit_at_1",  "Hit@1",     "At least 1 expected fact retrieved"),
    ]
    sub_summary = summary[summary["group"].isin(GROUP_ORDER_MAIN)]
    scenarios = [s for s in SCENARIO_ORDER if s in sub_summary["scenario"].unique()]
    grps = [g for g in GROUP_ORDER_MAIN if g in sub_summary["group"].unique()]
    x = np.arange(len(grps))
    width = 0.35
    offsets = np.linspace(-(len(scenarios) - 1) * width / 2,
                          (len(scenarios) - 1) * width / 2, len(scenarios))

    fig, axes = plt.subplots(2, 2, figsize=(13, 9))
    fig.patch.set_facecolor("white")
    fig.suptitle(
        "Memory Retrieval Accuracy — Provenance-Based Evaluation\n"
        "Vector Memory (active retrieval) vs Letta (passive injection)",
        fontsize=13, fontweight="bold",
    )

    for ax, (metric, ylabel, subtitle) in zip(axes.flat, metrics_info):
        for i, scen in enumerate(scenarios):
            sub = sub_summary[sub_summary["scenario"] == scen].set_index("group")
            vals = [sub.loc[g, f"{metric}_mean"] if g in sub.index else 0.0 for g in grps]
            errs = [sub.loc[g, f"{metric}_std"] if g in sub.index else 0.0 for g in grps]
            errs = [e if not np.isnan(e) else 0.0 for e in errs]
            bars = ax.bar(x + offsets[i], vals, width,
                          color=SCENARIO_COLORS.get(scen, "#888"),
                          label=SCENARIO_LABELS.get(scen, scen),
                          yerr=errs, capsize=3, error_kw={"linewidth": 1, "alpha": 0.6})
            for bar, v in zip(bars, vals):
                if v > 0.03:
                    ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.02,
                            f"{v:.2f}", ha="center", va="bottom", fontsize=8, fontweight="bold")
        ax.set_ylim(0, 1.18)
        ax.set_xticks(x)
        ax.set_xticklabels([GROUP_LABELS.get(g, g) for g in grps], fontsize=9)
        ax.set_ylabel(ylabel, fontsize=10)
        ax.set_title(subtitle, fontsize=10, color="#555")
        _setup_ax(ax)

    handles = [mpatches.Patch(color=SCENARIO_COLORS.get(s, "#888"),
                               label=SCENARIO_LABELS.get(s, s).replace("\n", " "))
               for s in scenarios]
    fig.legend(handles=handles, loc="lower center", ncol=2, fontsize=10,
               framealpha=0.9, bbox_to_anchor=(0.5, 0.01))
    n_runs = len(df[df["group"].isin(GROUP_ORDER_MAIN)])
    fig.text(0.99, 0.01,
             f"n={n_runs} runs (k1-k3) · provenance-based (no LLM judge)",
             ha="right", va="bottom", fontsize=7.5, color="#888")
    fig.tight_layout(rect=[0, 0.06, 1, 0.97])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    logger.info("Saved %s", out_path)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs-dir", default=str(RUNS_DIR))
    parser.add_argument("--dataset", default=str(DATASET))
    parser.add_argument("--output", default=None)
    parser.add_argument("--n-seeded", type=int, default=100,
                        help="Number of seeded facts (default 100 → f001..f100)")
    args = parser.parse_args()

    runs_dir = Path(args.runs_dir).expanduser()
    dataset = Path(args.dataset).expanduser()
    out_dir = Path(args.output).expanduser() if args.output else (runs_dir / "results")
    out_dir.mkdir(parents=True, exist_ok=True)

    all_seeded = [f"f{i:03d}" for i in range(1, args.n_seeded + 1)]

    logger.info("Loading dataset from %s", dataset)
    expected_by_item, groups_by_item = load_dataset(dataset)

    logger.info("Scanning runs in %s", runs_dir)
    df = collect_runs(runs_dir, expected_by_item, groups_by_item, all_seeded)

    if df.empty:
        logger.error("No completed runs found in %s", runs_dir)
        return

    df.to_csv(out_dir / "fact_recall_runs.csv", index=False)
    logger.info("Wrote fact_recall_runs.csv (%d rows)", len(df))

    summary = build_summary(df)
    summary.to_csv(out_dir / "fact_recall_summary.csv", index=False)
    logger.info("Wrote fact_recall_summary.csv (%d rows)", len(summary))

    # Figures
    plot_comparison(summary, out_dir / "fig_comparison.pdf")
    plot_overhead(summary, out_dir / "fig_overhead.pdf")
    plot_precision_recall_scatter(summary, out_dir / "fig_precision_recall.pdf")
    plot_dashboard(summary, df, out_dir / "fig_dashboard.pdf")

    # Summary table
    print("\n=== SUMMARY (k1-k3) ===")
    for _, row in summary[summary["group"].isin(GROUP_ORDER_MAIN)].sort_values(["scenario", "group"]).iterrows():
        print(f"  {row['scenario']:42s}  {row['group']}  "
              f"recall={row['recall_mean']:.3f}  prec={row['precision_mean']:.3f}  "
              f"F1={row['f1_mean']:.3f}  n={int(row['n_runs'])}")
    print("\n=== OVERHEAD (k0) ===")
    for _, row in summary[summary["group"] == "k0"].sort_values("scenario").iterrows():
        print(f"  {row['scenario']:42s}  k0  "
              f"n_retrieved={row.get('n_retrieved_mean', 0):.1f}  "
              f"(±{row.get('n_retrieved_std', 0):.1f})")
    print(f"\nFigures: {out_dir}/")


if __name__ == "__main__":
    main()

