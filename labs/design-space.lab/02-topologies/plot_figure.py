"""Generate figure-02-overhead-quality.png for the topologies design-space experiment.

Source data: orthogonality-matrix (has answer_relevancy by topology×pattern).
The topologies-trip-planner benchmark runs only record goal_success_rate, so we
use the richer orthogonality-matrix dataset and aggregate per topology by
averaging over all patterns.

Pre-aggregation strategy (consistent with compute_ci pre_aggregate behaviour):
  1. Compute item-level means: mean over (patterns × runs) per (topology, item_id)
     → 10 item means per topology
  2. CI is computed over those 10 item means (t-distribution, 95%)

Usage:
    uv run python labs/design-space.lab/02-topologies/plot_figure.py \\
        [--output-dir ~/.mas-lab/labs/design-space/topologies-trip-planner]
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats


# ── Config ────────────────────────────────────────────────────────────────────

SOURCE_CSV = Path.home() / ".mas-lab/labs/orthogonality-matrix/orthogonality-matrix/results.csv"

SCENARIO_LABELS = {
    "topo-parallel": "Parallel",
    "topo-linear-pipeline": "Linear Pipeline",
    "topo-moderator-broker": "Moderator-Broker",
    "topo-supervised": "Supervised",
    "topo-verifier": "Verifier",
}


def load_and_aggregate(source_csv: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (ci_df, scatter_df) where scatter_df holds item-level means."""
    df = pd.read_csv(source_csv)
    df[["topology", "pattern"]] = df["scenario"].str.rsplit("_", n=1, expand=True)
    ar = df[df["metric"] == "answer_relevancy"].copy()
    ar["scenario"] = "topo-" + ar["topology"]

    # Item-level means (average over patterns × runs)
    scatter = (
        ar.groupby(["scenario", "item_id"])[["value", "latency_s"]]
        .mean()
        .reset_index()
    )

    rows = []
    for scen, g in scatter.groupby("scenario"):
        v, l = g["value"].dropna(), g["latency_s"].dropna()
        n = len(v)
        t = stats.t.ppf(0.975, df=n - 1)
        se_v, se_l = stats.sem(v), stats.sem(l)
        rows.append(
            {
                "scenario": scen,
                "mean": v.mean(),
                "ci_low": v.mean() - t * se_v,
                "ci_high": v.mean() + t * se_v,
                "latency_s_mean": l.mean(),
                "latency_s_ci_low": l.mean() - t * se_l,
                "latency_s_ci_high": l.mean() + t * se_l,
                "n": n,
            }
        )

    ci_df = pd.DataFrame(rows)
    ci_df["Topology"] = ci_df["scenario"].map(SCENARIO_LABELS)
    scatter["Topology"] = scatter["scenario"].map(SCENARIO_LABELS)
    return ci_df, scatter


def make_figure(ci_df: pd.DataFrame, scatter: pd.DataFrame):
    import warnings

    warnings.filterwarnings("ignore")
    from plotnine import (
        aes,
        geom_errorbar,
        geom_errorbarh,
        geom_point,
        ggplot,
        labs,
        scale_y_continuous,
        theme,
        theme_bw,
        element_blank,
    )

    return (
        ggplot()
        # Faint background: per-item means (10 per topology)
        + geom_point(
            data=scatter,
            mapping=aes(x="latency_s", y="value", color="Topology"),
            alpha=0.25,
            size=2.0,
            stroke=0.0,
        )
        # Vertical quality CI
        + geom_errorbar(
            data=ci_df,
            mapping=aes(
                x="latency_s_mean", ymin="ci_low", ymax="ci_high", color="Topology"
            ),
            width=0.0,
        )
        # Horizontal latency CI with visible end caps (height in y-axis units)
        + geom_errorbarh(
            data=ci_df,
            mapping=aes(
                y="mean",
                xmin="latency_s_ci_low",
                xmax="latency_s_ci_high",
                color="Topology",
            ),
            height=0.02,
        )
        # Group mean point
        + geom_point(
            data=ci_df,
            mapping=aes(x="latency_s_mean", y="mean", color="Topology"),
            alpha=0.92,
            size=3.5,
        )
        + scale_y_continuous(limits=[0, 1])
        + labs(
            title="Overhead / Quality Tradeoff — Topologies",
            subtitle=(
                "Points: group mean ± 95% CI (t-dist, over items). "
                "Faint dots: per-item means."
            ),
            x="Session Latency (s)",
            y="Answer Relevancy",
            color="Topology",
        )
        + theme_bw()
        + theme(panel_grid_minor=element_blank(), figure_size=(8, 5))
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        default=str(Path.home() / ".mas-lab/labs/design-space/topologies-trip-planner"),
    )
    parser.add_argument("--source-csv", default=str(SOURCE_CSV))
    args = parser.parse_args()

    source = Path(args.source_csv)
    if not source.exists():
        raise FileNotFoundError(f"Source CSV not found: {source}")

    ci_df, scatter = load_and_aggregate(source)

    out_dir = Path(args.output_dir) / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "figure-02-overhead-quality.png"

    p = make_figure(ci_df, scatter)
    p.save(str(out_path), dpi=150, verbose=False)
    print(f"Saved: {out_path}")


if __name__ == "__main__":
    main()
