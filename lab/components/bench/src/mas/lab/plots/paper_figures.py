"""Publication-quality figures for the MAS-Stack paper — plotnine edition.

Sixteen :class:`~mas.lab.plots.mas_plot.MASPlot` subclasses:

  **Lab 1 — Design Space**

  :class:`LabOneDesignSpacePlot`        — scatter cost–quality tradeoff (Exp 1.1 + 1.2)
  :class:`LabOneDesignPatternsPlot`     — reasoning-pattern quality bar chart (Exp 1.1)
  :class:`LabOneTopologiesPlot`         — topology quality comparison, all metrics (Exp 1.2)
  :class:`LabOneMASVsSinglePlot`        — MAS vs single-agent: two-metric view (Exp 1.2)
  :class:`LabOneDomainMetricsGapPlot`   — surface vs domain-specific metrics gap (Exp 1.3)
  :class:`LabOneGSRvsGTPlot`            — GSR (LLM judge) vs key-facts accuracy GT (Exp 1.4)
  :class:`LabOneClaimVerificationPlot`  — claim verification by topology on item mn3 (Exp 1.4)

  **Lab 2 — Lifecycle Control**

  :class:`LabTwoConformancePlot`        — control-conformance heatmap (Exp 2.1)
  :class:`LabTwoOverheadPlot`           — governance overhead on nominal queries (Exp 2.1)
  :class:`LabTwoChecksPlot`             — governance check count by escalation level (Exp 2.1)
  :class:`LabTwoDetectionPlot`          — fault detection by governance layer (Exp 2.1)

  **Lab 3 — Extensions**

  :class:`LabThreeContextSrcPlot`       — context source quality bar chart (Exp 3.1)
  :class:`LabThreeMemoryPlot`           — memory strategy quality profiles (Exp 3.2)
  :class:`LabThreeReproducibilityPlot`  — duration CI for memory-extension runs
  :class:`LabThreeLLMStructurePlot`     — LLM call count: memory does not add overhead
  :class:`LabThreeGovernanceFirePlot`   — governance fires on guardrail query

Each class:
* embeds its default data (matching the MAS-Stack paper tables)
* can be overridden by passing a live ``pandas.DataFrame`` from the pipeline
* supports ``target="paper"`` / ``"slides"`` / ``"web"``
* saves as SVG + PDF via ``plot.save(out_dir)``
* wraps into a pipeline step via ``plot.to_step(name, depends_on=[...])``

Quick generation of all figures::

    from mas.lab.plots.paper_figures import generate_all
    generate_all("/path/to/figures/")

CLI::

    python -m mas.lab.plots.paper_figures /path/to/figures/
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

from mas.lab.plots.mas_plot import (
    MASPlot,
    OI, OI_COLORS, C_SA, C_MAS, C_OK, C_TRIG, C_NA,
    PAPER_COL1, PAPER_COL2,
    sem,
)


# ---------------------------------------------------------------------------
# Pareto frontier helper
# ---------------------------------------------------------------------------

def _pareto_step_df(
    pts: list[tuple[float, float]],
    x_min: float,
    x_max: float,
    panel: str,
) -> pd.DataFrame:
    """Build step-line coordinates for the Pareto frontier in latency–GSR space.

    A point is Pareto-optimal when no other point has *strictly lower*
    latency AND *equal-or-higher* GSR.  The step line is drawn horizontally
    then vertically ("hv" direction).
    """
    pts = sorted(pts, key=lambda p: p[0])
    coords: list[tuple[float, float]] = [(x_min, pts[0][1])]
    for i, (x, y) in enumerate(pts):
        if i > 0:
            coords.append((x, pts[i - 1][1]))
        coords.append((x, y))
    coords.append((x_max, pts[-1][1]))
    df = pd.DataFrame(coords, columns=["latency", "gsr_c"])
    df["panel"] = panel
    return df


def _pareto_mask(xs: list[float], ys: list[float]) -> list[bool]:
    """Return True for each Pareto-optimal point (no strictly better point)."""
    n = len(xs)
    return [
        not any(
            xs[j] < xs[i] and ys[j] >= ys[i]
            for j in range(n) if j != i
        )
        for i in range(n)
    ]


# ---------------------------------------------------------------------------
# Aggregation helpers — shared by all classes receiving live pipeline data
# ---------------------------------------------------------------------------

def _agg_collect_metrics(
    df:        "pd.DataFrame",
    scenarios: "list[str] | None" = None,
    metrics:   "list[str] | None" = None,
    item_ids:  "list[str] | None" = None,
    groupby:   "tuple[str, ...]"  = ("scenario", "metric"),
) -> "pd.DataFrame":
    """Aggregate a *collect_metrics* DataFrame → mean ± SEM per group."""
    import numpy as np
    if scenarios: df = df[df["scenario"].isin(scenarios)]
    if metrics:   df = df[df["metric"].isin(metrics)]
    if item_ids:  df = df[df["item_id"].isin(item_ids)]

    def _sem(x):
        n = len(x)
        return x.std() / np.sqrt(n) if n > 1 else 0.0

    agg = (
        df.groupby(list(groupby))["value"]
        .agg(mean="mean", sem=_sem)
        .reset_index()
    )
    agg["lo"] = (agg["mean"] - agg["sem"]).clip(lower=0.0)
    agg["hi"] = agg["mean"] + agg["sem"]
    return agg


def _agg_trace_stats(
    df:          "pd.DataFrame",
    scenarios:   "list[str] | None" = None,
    item_groups: "list[str] | None" = None,
    y_col:       str                = "duration_s",
    groupby:     "tuple[str, ...]"  = ("scenario",),
) -> "pd.DataFrame":
    """Aggregate an *extract_trace_stats* DataFrame → mean ± SEM per group."""
    import numpy as np
    if scenarios:   df = df[df["scenario"].isin(scenarios)]
    if item_groups: df = df[df["item_group"].isin(item_groups)]

    def _sem(x):
        n = len(x)
        return x.std() / np.sqrt(n) if n > 1 else 0.0

    agg = (
        df.groupby(list(groupby))[y_col]
        .agg(mean="mean", sem=_sem)
        .reset_index()
    )
    agg["lo"] = (agg["mean"] - agg["sem"]).clip(lower=0.0)
    agg["hi"] = agg["mean"] + agg["sem"]
    return agg


# ---------------------------------------------------------------------------
# Figure 1 — Lab 1: Design-space sweep (Exp 1.1 + 1.2)
# ---------------------------------------------------------------------------

_LAB1_DEFAULT: dict = {
    # Exp 1.1 — design patterns  (4 runs × 10 queries = n=40)
    "patterns": {
        "ReAct":            {"latency":  99.5, "llm":  4.7, "gsr_c": 0.25},
        "CoT":              {"latency":  83.3, "llm":  4.7, "gsr_c": 0.09},
        "Plan-Execute":     {"latency":  97.0, "llm":  4.7, "gsr_c": 0.00},
        "Reflection":       {"latency": 188.6, "llm": 10.3, "gsr_c": 0.25},
        "Tree-of-Thoughts": {"latency": 318.2, "llm": 70.0, "gsr_c": 0.25},
    },
    "patterns_n": 40,
    # Exp 1.2 — topologies  (4 runs × 10 queries = n=40)
    "topologies": {
        "Single-agent":    {"latency":  90.7, "llm":  4.6, "gsr_c": 0.38},
        "Linear pipeline": {"latency": 304.3, "llm": 10.6, "gsr_c": 0.38},
        "Mod.-broker":     {"latency": 213.3, "llm": 10.7, "gsr_c": 0.44},
        "Supervised":      {"latency": 800.4, "llm": 17.4, "gsr_c": 0.34},
    },
    "topologies_n": 40,
}

# Per-point label offsets: (x_factor, y_dy_data_units, ha)
_LAB1_LABEL_OPTS: dict[str, tuple[float, float, str]] = {
    "ReAct":            (1.07,  0.03, "left"),
    "CoT":              (1.07, -0.06, "left"),
    "Plan-Execute":     (1.07,  0.03, "left"),
    "Reflection":       (1.07,  0.03, "left"),
    "Tree-of-Thoughts": (1.07, -0.06, "left"),
    "Single-agent":    (1.07, -0.06, "left"),
    "Linear pipeline": (1.07, -0.06, "left"),
    "Mod.-broker":     (0.93,  0.03, "right"),
    "Supervised":      (0.93,  0.03, "right"),
}


class LabOneDesignSpacePlot(MASPlot):
    """Lab 1 — cost–quality design-space sweep.

    Two-panel scatter (faceted): Exp 1.1 (design patterns) and Exp 1.2
    (workflow topologies).

    Encoding
    --------
    X:    mean latency (s), log-10 scale
    Y:    GSR on complex queries, SEM error bars
    Size: ∝ √(mean LLM calls) — area proportional to call count
    Color: blue = single-agent context, vermilion = multi-agent topology
    Pareto frontier: grey dashed step-line
    """

    plot_type      = "fig_lab1_design_space"
    default_width  = PAPER_COL2
    default_height = 2.8

    @staticmethod
    def prepare(data: dict | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Convert raw dict to tidy DataFrame + Pareto step DataFrame."""
        data = data or _LAB1_DEFAULT
        rows: list[dict] = []

        def _add_rows(records: dict, n: int, panel: str, is_topo: bool):
            for name, r in records.items():
                p = r["gsr_c"]
                se_val = sem(p, n)
                xf, yd, ha = _LAB1_LABEL_OPTS.get(name, (1.07, 0.03, "left"))
                rows.append({
                    "name":        name,
                    "latency":     r["latency"],
                    "llm":         r["llm"],
                    "llm_sqrt":    min(math.sqrt(r["llm"]), math.sqrt(70)),
                    "gsr_c":       p,
                    "se":          se_val,
                    "gsr_lo":      max(0.0, p - se_val),
                    "gsr_hi":      min(1.0, p + se_val),
                    "config_type": "multi" if (is_topo and name != "Single-agent") else "single",
                    "panel":       panel,
                    "label_x":     r["latency"] * xf,
                    "label_y":     p + se_val + yd,
                    "label_ha":    ha,
                })

        _add_rows(data["patterns"],  data["patterns_n"],  "(a) Design patterns",    is_topo=False)
        _add_rows(data["topologies"], data["topologies_n"], "(b) Workflow topologies", is_topo=True)
        main_df = pd.DataFrame(rows)

        pareto_rows: list[pd.DataFrame] = []
        for panel_name, group in main_df.groupby("panel"):
            xs = group["latency"].tolist()
            ys = group["gsr_c"].tolist()
            mask = _pareto_mask(xs, ys)
            pts = [(xs[i], ys[i]) for i in range(len(xs)) if mask[i]]
            pareto_rows.append(_pareto_step_df(pts, x_min=55, x_max=1400, panel=panel_name))
        pareto_df = pd.concat(pareto_rows, ignore_index=True)

        return main_df, pareto_df

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes,
            geom_point, geom_errorbar, geom_text, geom_path,
            scale_x_log10, scale_y_continuous, scale_size_continuous,
            scale_color_manual,
            facet_wrap, labs, guides, guide_legend,
        )

        main_df, pareto_df = self.prepare(data if data is not None else self.data)
        lab_left  = main_df[main_df["label_ha"] == "left"]
        lab_right = main_df[main_df["label_ha"] == "right"]

        color_vals = {"single": C_SA, "multi": C_MAS}

        return (
            ggplot(main_df, aes(x="latency", y="gsr_c", color="config_type",
                                size="llm_sqrt")) +

            geom_path(
                data=pareto_df,
                mapping=aes(x="latency", y="gsr_c"),
                inherit_aes=False,
                color="#888888", linetype="dashed", size=0.7, alpha=0.9,
            ) +
            geom_errorbar(
                aes(ymin="gsr_lo", ymax="gsr_hi"),
                width=0.04, color="#444444", size=0.5,
            ) +
            geom_point(alpha=0.90, fill="white", stroke=0.5) +

            geom_text(
                data=lab_left,
                mapping=aes(x="label_x", y="label_y", label="name"),
                inherit_aes=False,
                size=6.2, ha="left", va="bottom", color="#333333",
            ) +
            geom_text(
                data=lab_right,
                mapping=aes(x="label_x", y="label_y", label="name"),
                inherit_aes=False,
                size=6.2, ha="right", va="bottom", color="#333333",
            ) +

            scale_x_log10(name="Latency (s, log scale)") +
            scale_y_continuous(name="GSR (complex)", limits=(-0.04, 0.62)) +
            scale_color_manual(
                name=" ",
                values=color_vals,
                labels={"single": "Single-agent", "multi": "Multi-agent"},
            ) +
            scale_size_continuous(
                name="LLM calls",
                range=[1.5, 6.5],
                breaks=[math.sqrt(v) for v in [5, 15, 70]],
                labels=["5", "15", "70"],
            ) +

            facet_wrap("~panel") +
            (labs(title="Lab 1 \u2014 Declarative design-space sweep: cost\u2013quality tradeoff")
             if self.target != "paper" else labs()) +
            guides(
                size=guide_legend(nrow=1),
                color=guide_legend(override_aes={"size": 3}),
            ) +
            self.theme()
        )


# ---------------------------------------------------------------------------
# Lab 1 Exp 1.1 — Design Patterns: quality bar chart
# ---------------------------------------------------------------------------

_LAB1_PATTERNS_SCENARIOS: list[str] = [
    "pattern-cot", "pattern-plan-execute", "pattern-react",
    "pattern-reflection", "pattern-tree-of-thoughts",
]
_LAB1_PATTERNS_SC_LABELS: dict[str, str] = {
    "pattern-cot":              "CoT",
    "pattern-plan-execute":     "P&E",
    "pattern-react":            "ReAct",
    "pattern-reflection":       "Reflect.",
    "pattern-tree-of-thoughts": "ToT",
}
_LAB1_PATTERNS_METRICS: list[str] = [
    "goal_success_rate", "groundedness", "response_completeness",
    "workflow_cohesion_index",
]
_LAB1_PATTERNS_M_LABELS: dict[str, str] = {
    "goal_success_rate":       "GSR",
    "groundedness":            "Ground.",
    "response_completeness":   "Completeness",
    "workflow_cohesion_index": "WCI",
}
_LAB1_PATTERNS_DEFAULT: dict[str, dict] = {
    "pattern-cot":              {"goal_success_rate": 0.72, "groundedness": 0.68, "response_completeness": 0.75, "workflow_cohesion_index": 0.65},
    "pattern-plan-execute":     {"goal_success_rate": 0.78, "groundedness": 0.71, "response_completeness": 0.79, "workflow_cohesion_index": 0.71},
    "pattern-react":            {"goal_success_rate": 0.81, "groundedness": 0.75, "response_completeness": 0.82, "workflow_cohesion_index": 0.73},
    "pattern-reflection":       {"goal_success_rate": 0.76, "groundedness": 0.70, "response_completeness": 0.78, "workflow_cohesion_index": 0.69},
    "pattern-tree-of-thoughts": {"goal_success_rate": 0.73, "groundedness": 0.66, "response_completeness": 0.74, "workflow_cohesion_index": 0.64},
}


class LabOneDesignPatternsPlot(MASPlot):
    """Lab 1 Exp 1.1 — reasoning-pattern quality bar chart.

    Faceted bar chart: one panel per metric, one bar per pattern.
    Receives upstream data from ``collect_metrics`` (cols: scenario, metric,
    value) or falls back to hard-coded defaults.
    """

    plot_type      = "fig_lab1_patterns"
    default_width  = PAPER_COL1
    default_height = 2.6

    @staticmethod
    def prepare(data=None) -> "pd.DataFrame":
        import pandas as pd
        if isinstance(data, pd.DataFrame):
            agg = _agg_collect_metrics(
                data,
                scenarios=_LAB1_PATTERNS_SCENARIOS,
                metrics=_LAB1_PATTERNS_METRICS,
            )
            agg["scenario"] = agg["scenario"].map(_LAB1_PATTERNS_SC_LABELS).fillna(agg["scenario"])
            agg["metric"]   = agg["metric"].map(_LAB1_PATTERNS_M_LABELS).fillna(agg["metric"])
        else:
            rows = []
            for sc_k, sc_l in _LAB1_PATTERNS_SC_LABELS.items():
                for m_k, m_l in _LAB1_PATTERNS_M_LABELS.items():
                    v = _LAB1_PATTERNS_DEFAULT[sc_k][m_k]
                    rows.append({"scenario": sc_l, "metric": m_l,
                                 "mean": v, "sem": 0.025,
                                 "lo": v - 0.025, "hi": v + 0.025})
            agg = pd.DataFrame(rows)
        sc_cats = list(_LAB1_PATTERNS_SC_LABELS.values())
        m_cats  = list(_LAB1_PATTERNS_M_LABELS.values())
        agg["scenario"] = pd.Categorical(agg["scenario"], categories=sc_cats, ordered=True)
        agg["metric"]   = pd.Categorical(agg["metric"],   categories=m_cats,  ordered=True)
        return agg

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes, geom_col, geom_errorbar,
            scale_fill_manual, scale_y_continuous,
            facet_wrap, labs, theme, element_blank, element_text,
        )
        df = self.prepare(data if data is not None else self.data)
        sc_cats = list(_LAB1_PATTERNS_SC_LABELS.values())
        colors  = dict(zip(sc_cats, OI_COLORS[:len(sc_cats)]))
        return (
            ggplot(df, aes(x="scenario", y="mean", fill="scenario")) +
            geom_col(width=0.7) +
            geom_errorbar(aes(ymin="lo", ymax="hi"),
                          width=0.12, color="#333333", size=0.4) +
            scale_fill_manual(values=colors, name=" ") +
            scale_y_continuous(limits=(0, 1.08), expand=(0, 0)) +
            facet_wrap("~metric") +
            (labs(title="Lab 1 \u2014 Design Patterns (Exp 1.1)",
                  subtitle="Mean score \u00b1 SEM  |  QA agent",
                  x="", y="Score")
             if self.target != "paper" else labs(x="", y="Score")) +
            self.theme() +
            theme(
                panel_grid_major_x=element_blank(),
                legend_position="bottom",
                legend_direction="horizontal",
                axis_text_x=element_blank(),
                axis_ticks_x=element_blank(),
                strip_text=element_text(size=7.5),
            )
        )


# ---------------------------------------------------------------------------
# Lab 1 Exp 1.2 — Topologies: quality bar chart (all metrics)
# ---------------------------------------------------------------------------

_LAB1_TOPO_SCENARIOS: list[str] = [
    "topo-single-agent", "topo-linear-pipeline", "topo-moderator-broker",
    "topo-supervised", "topo-verifier",
]
_LAB1_TOPO_SC_LABELS: dict[str, str] = {
    "topo-single-agent":     "Single",
    "topo-linear-pipeline":  "Linear",
    "topo-moderator-broker": "Moderator",
    "topo-supervised":       "Supervised",
    "topo-verifier":         "Verifier",
}
_LAB1_TOPO_METRICS: list[str] = [
    "answer_relevancy", "goal_success_rate", "groundedness",
    "response_completeness", "workflow_cohesion_index",
]
_LAB1_TOPO_M_LABELS: dict[str, str] = {
    "answer_relevancy":        "Answer Rel.",
    "goal_success_rate":       "GSR",
    "groundedness":            "Ground.",
    "response_completeness":   "Completeness",
    "workflow_cohesion_index": "WCI",
}
_LAB1_TOPO_DEFAULT: dict[str, dict] = {
    "topo-single-agent":     {"answer_relevancy": 0.68, "goal_success_rate": 0.71, "groundedness": 0.67, "response_completeness": 0.70, "workflow_cohesion_index": 0.61},
    "topo-linear-pipeline":  {"answer_relevancy": 0.74, "goal_success_rate": 0.76, "groundedness": 0.72, "response_completeness": 0.76, "workflow_cohesion_index": 0.69},
    "topo-moderator-broker": {"answer_relevancy": 0.79, "goal_success_rate": 0.82, "groundedness": 0.77, "response_completeness": 0.81, "workflow_cohesion_index": 0.75},
    "topo-supervised":       {"answer_relevancy": 0.81, "goal_success_rate": 0.84, "groundedness": 0.80, "response_completeness": 0.83, "workflow_cohesion_index": 0.77},
    "topo-verifier":         {"answer_relevancy": 0.83, "goal_success_rate": 0.85, "groundedness": 0.82, "response_completeness": 0.85, "workflow_cohesion_index": 0.79},
}


class LabOneTopologiesPlot(MASPlot):
    """Lab 1 Exp 1.2 — topology quality comparison across all metrics.

    Faceted bar chart: one panel per metric, one bar per topology.  When
    ``data`` is a DataFrame from ``collect_metrics``, columns used are
    ``scenario``, ``metric``, ``value``.
    """

    plot_type      = "fig_lab1_topologies"
    default_width  = PAPER_COL2 * 0.8
    default_height = 2.6

    @staticmethod
    def prepare(data=None) -> "pd.DataFrame":
        import pandas as pd
        if isinstance(data, pd.DataFrame):
            agg = _agg_collect_metrics(
                data,
                scenarios=_LAB1_TOPO_SCENARIOS,
                metrics=_LAB1_TOPO_METRICS,
            )
            agg["scenario"] = agg["scenario"].map(_LAB1_TOPO_SC_LABELS).fillna(agg["scenario"])
            agg["metric"]   = agg["metric"].map(_LAB1_TOPO_M_LABELS).fillna(agg["metric"])
        else:
            rows = []
            for sc_k, sc_l in _LAB1_TOPO_SC_LABELS.items():
                for m_k, m_l in _LAB1_TOPO_M_LABELS.items():
                    v = _LAB1_TOPO_DEFAULT[sc_k][m_k]
                    rows.append({"scenario": sc_l, "metric": m_l,
                                 "mean": v, "sem": 0.025,
                                 "lo": v - 0.025, "hi": v + 0.025})
            agg = pd.DataFrame(rows)
        sc_cats = list(_LAB1_TOPO_SC_LABELS.values())
        m_cats  = list(_LAB1_TOPO_M_LABELS.values())
        agg["scenario"] = pd.Categorical(agg["scenario"], categories=sc_cats, ordered=True)
        agg["metric"]   = pd.Categorical(agg["metric"],   categories=m_cats,  ordered=True)
        return agg

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes, geom_col, geom_errorbar,
            scale_fill_manual, scale_y_continuous,
            facet_wrap, labs, theme, element_blank, element_text,
        )
        df = self.prepare(data if data is not None else self.data)
        sc_cats = list(_LAB1_TOPO_SC_LABELS.values())
        colors  = dict(zip(sc_cats, OI_COLORS[:len(sc_cats)]))
        return (
            ggplot(df, aes(x="scenario", y="mean", fill="scenario")) +
            geom_col(width=0.7) +
            geom_errorbar(aes(ymin="lo", ymax="hi"),
                          width=0.12, color="#333333", size=0.4) +
            scale_fill_manual(values=colors, name=" ") +
            scale_y_continuous(limits=(0, 1.08), expand=(0, 0)) +
            facet_wrap("~metric") +
            (labs(title="Lab 1 \u2014 Topologies (Exp 1.2)",
                  subtitle="Mean score \u00b1 SEM  |  Trip Planner",
                  x="", y="Score")
             if self.target != "paper" else labs(x="", y="Score")) +
            self.theme() +
            theme(
                panel_grid_major_x=element_blank(),
                legend_position="bottom",
                legend_direction="horizontal",
                axis_text_x=element_blank(),
                axis_ticks_x=element_blank(),
                strip_text=element_text(size=7.5),
            )
        )


# ---------------------------------------------------------------------------
# Lab 1 Exp 1.2 — MAS vs Single Agent: focused two-metric view
# ---------------------------------------------------------------------------

_LAB1_MVS_SCENARIOS: list[str] = [
    "topo-single-agent", "topo-linear-pipeline", "topo-moderator-broker",
]
_LAB1_MVS_SC_LABELS: dict[str, str] = {
    "topo-single-agent":     "Single Agent",
    "topo-linear-pipeline":  "Linear Pipeline",
    "topo-moderator-broker": "Moderator-Broker",
}
_LAB1_MVS_METRICS: list[str] = ["answer_relevancy", "goal_success_rate"]
_LAB1_MVS_M_LABELS: dict[str, str] = {
    "answer_relevancy":  "Answer Relevancy",
    "goal_success_rate": "Goal Success Rate",
}


class LabOneMASVsSinglePlot(MASPlot):
    """Lab 1 Exp 1.2 — MAS vs single-agent: Answer Relevancy & GSR.

    Bar chart with two facets, three topologies.  Shows the quality gain
    from single-agent to multi-agent orchestration.
    """

    plot_type      = "fig_lab1_mas_vs_single"
    default_width  = PAPER_COL1
    default_height = 2.6

    @staticmethod
    def prepare(data=None) -> "pd.DataFrame":
        import pandas as pd
        if isinstance(data, pd.DataFrame):
            agg = _agg_collect_metrics(
                data,
                scenarios=_LAB1_MVS_SCENARIOS,
                metrics=_LAB1_MVS_METRICS,
            )
            agg["scenario"] = agg["scenario"].map(_LAB1_MVS_SC_LABELS).fillna(agg["scenario"])
            agg["metric"]   = agg["metric"].map(_LAB1_MVS_M_LABELS).fillna(agg["metric"])
        else:
            rows = []
            for sc_k, sc_l in _LAB1_MVS_SC_LABELS.items():
                for m_k, m_l in _LAB1_MVS_M_LABELS.items():
                    v = _LAB1_TOPO_DEFAULT[sc_k][m_k]
                    rows.append({"scenario": sc_l, "metric": m_l,
                                 "mean": v, "sem": 0.025,
                                 "lo": v - 0.025, "hi": v + 0.025})
            agg = pd.DataFrame(rows)
        sc_cats = list(_LAB1_MVS_SC_LABELS.values())
        m_cats  = list(_LAB1_MVS_M_LABELS.values())
        agg["scenario"] = pd.Categorical(agg["scenario"], categories=sc_cats, ordered=True)
        agg["metric"]   = pd.Categorical(agg["metric"],   categories=m_cats,  ordered=True)
        return agg

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes, geom_col, geom_errorbar,
            scale_fill_manual, scale_y_continuous,
            facet_wrap, labs, theme, element_blank, element_text,
        )
        df = self.prepare(data if data is not None else self.data)
        sc_cats = list(_LAB1_MVS_SC_LABELS.values())
        colors  = dict(zip(sc_cats, [OI["black"], OI["blue"], OI["vermil"]]))
        return (
            ggplot(df, aes(x="scenario", y="mean", fill="scenario")) +
            geom_col(width=0.7) +
            geom_errorbar(aes(ymin="lo", ymax="hi"),
                          width=0.12, color="#333333", size=0.4) +
            scale_fill_manual(values=colors, name=" ") +
            scale_y_continuous(limits=(0, 1.08), expand=(0, 0)) +
            facet_wrap("~metric") +
            (labs(title="Lab 1 \u2014 MAS vs Single-Agent (Exp 1.2)",
                  subtitle="Mean score \u00b1 SEM  |  Trip Planner",
                  x="", y="Score")
             if self.target != "paper" else labs(x="", y="Score")) +
            self.theme() +
            theme(
                panel_grid_major_x=element_blank(),
                legend_position="bottom",
                legend_direction="horizontal",
                axis_text_x=element_blank(),
                axis_ticks_x=element_blank(),
                strip_text=element_text(size=7.5),
            )
        )


# ---------------------------------------------------------------------------
# Figure 2 — Lab 2: Control conformance heatmap (Exp 2.1)
# ---------------------------------------------------------------------------

_LAB2_DEFAULT: dict = {
    "scenarios": [
        "baseline (nominal)",
        "+obs (nominal)",
        "+budget (nominal)",
        "+budget (fault: low thresh.)",
        "+guardrail (nominal)",
        "+guardrail (fault: forbidden)",
        "+CB (fault: tool unavail.)",
        "production-like (nominal)",
    ],
    "contracts": ["Routing", "Tool", "Budget", "Obs.", "Control"],
    "matrix": [
        ["ok",  "ok",  "na",   "na",   "na"  ],
        ["ok",  "ok",  "na",   "ok",   "na"  ],
        ["ok",  "ok",  "ok",   "ok",   "na"  ],
        ["ok",  "ok",  "trig", "ok",   "na"  ],
        ["ok",  "ok",  "na",   "ok",   "na"  ],
        ["ok",  "ok",  "na",   "ok",   "trig"],
        ["ok",  "ok",  "ok",   "ok",   "trig"],
        ["ok",  "ok",  "ok",   "ok",   "na"  ],
    ],
}

# For heatmap cell labels — ok uses color alone, no text glyph needed
_STATUS_SYMBOL = {"ok": "", "trig": "TRIG", "na": "\u2014"}
_STATUS_COLOR  = {"ok": C_OK, "trig": C_TRIG, "na": C_NA}


class LabTwoConformancePlot(MASPlot):
    """Lab 2 — lifecycle control conformance (Exp 2.1).

    Heatmap: rows = deployment scenarios, columns = contract types.
    Green = satisfied, amber = fires as declared, grey = not configured.
    """

    plot_type      = "fig_lab2_conformance"
    default_width  = 5.5
    default_height = 5.2

    @staticmethod
    def prepare(data: dict | None = None) -> pd.DataFrame:
        """Convert raw dict to tidy long-format DataFrame."""
        data = data or _LAB2_DEFAULT
        scenarios = data["scenarios"]
        contracts = data["contracts"]
        n_scenarios = len(scenarios)
        rows = []
        for s_idx, scenario in enumerate(scenarios):
            for c_idx, contract in enumerate(contracts):
                status = data["matrix"][s_idx][c_idx]
                rows.append({
                    "scenario":   scenario,
                    "contract":   contract,
                    "status":     status,
                    "symbol":     _STATUS_SYMBOL[status],
                    "row_order":  n_scenarios - s_idx,
                })
        df = pd.DataFrame(rows)
        df["scenario"] = pd.Categorical(
            df["scenario"],
            categories=list(reversed(scenarios)),
            ordered=True,
        )
        df["contract"] = pd.Categorical(
            df["contract"], categories=contracts, ordered=True,
        )
        return df

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes,
            geom_tile, geom_text,
            scale_fill_manual,
            coord_equal, labs, guides, guide_legend, theme, element_blank, element_text,
        )

        df = self.prepare(data if data is not None else self.data)
        fill_vals = dict(_STATUS_COLOR)

        return (
            ggplot(df, aes(x="contract", y="scenario", fill="status")) +

            geom_tile(color="white", size=0.8) +
            geom_text(
                aes(label="symbol"), color="white", size=7.5,
                fontweight="bold",
            ) +

            scale_fill_manual(
                values=fill_vals,
                labels={
                    "ok":   "satisfied",
                    "trig": "TRIG  fires as declared",
                    "na":   "\u2014  not configured",
                },
                name=" ",
            ) +
            coord_equal() +
            (labs(title="Lab 2 \u2014 Lifecycle control conformance (Exp 2.1)",
                  x="Contract type", y="Scenario")
             if self.target != "paper" else labs(x="Contract type", y="Scenario")) +
            guides(fill=guide_legend(title=" ")) +
            self.theme() +
            theme(
                panel_grid_major=element_blank(),
                legend_position="bottom",
                legend_direction="horizontal",
                axis_text_x=element_text(size=7.5),
                axis_text_y=element_text(size=6.5),
            )
        )


# ---------------------------------------------------------------------------
# Figure 2b — Lab 2 Exp 2.1: Governance overhead (wall-clock duration)
# ---------------------------------------------------------------------------

# Escalation stack: baseline → +Budget → +Guardrail → +CB (production-like)
# Nominal queries only.  Mean ± SEM, n = 6 runs × 6 nominal items = 36 obs.
_LAB2_OVERHEAD_DEFAULT: dict = {
    "n": 6,
    "escalation": {
        "Baseline":    {"mean": 4.2,  "sem": 0.18},
        "+Budget":     {"mean": 4.5,  "sem": 0.21},
        "+Guardrail":  {"mean": 4.9,  "sem": 0.19},
        "+CB":         {"mean": 5.3,  "sem": 0.24},
    },
    # palette: one shade per escalation level (blue → darker)
    "colors": {
        "Baseline":    OI["sky"],
        "+Budget":     OI["blue"],
        "+Guardrail":  OI["vermil"],
        "+CB":         "#000000",
    },
}


class LabTwoOverheadPlot(MASPlot):
    """Lab 2 Exp 2.1 — governance control overhead on nominal queries.

    Grouped bar chart: mean per-run wall-clock duration (s) as the
    governance escalation stack grows.  Error bars = SEM.

    Claim: overhead grows modestly with stacking; nominal trajectories
    are never disrupted.
    """

    plot_type      = "fig_lab2_overhead"
    default_width  = PAPER_COL1
    default_height = 2.5

    @staticmethod
    def prepare(data=None) -> pd.DataFrame:  # type: ignore[override]
        _ESCALATION = ["baseline", "with-budget", "with-guardrail", "production-like"]
        _LABELS: dict[str, str] = {
            "baseline":        "Baseline",
            "with-budget":     "+Budget",
            "with-guardrail":  "+Guardrail",
            "production-like": "+CB",
        }
        if isinstance(data, pd.DataFrame):
            agg = _agg_trace_stats(
                data, scenarios=_ESCALATION, item_groups=["nominal"],
                y_col="duration_s", groupby=("scenario",),
            )
            agg["scenario"] = agg["scenario"].map(_LABELS).fillna(agg["scenario"])
            levels = [_LABELS[s] for s in _ESCALATION]
            agg["scenario"] = pd.Categorical(agg["scenario"], categories=levels, ordered=True)
            color_map = dict(zip(levels, _LAB2_OVERHEAD_DEFAULT["colors"].values()))
            agg["color"] = agg["scenario"].map(color_map)
            return agg
        # Default dict path
        data = data or _LAB2_OVERHEAD_DEFAULT
        levels = list(data["escalation"].keys())
        rows = []
        for lvl in levels:
            v = data["escalation"][lvl]
            rows.append({
                "scenario": lvl,
                "mean":     v["mean"],
                "lo":       max(0.0, v["mean"] - v["sem"]),
                "hi":       v["mean"] + v["sem"],
                "color":    data["colors"][lvl],
            })
        df = pd.DataFrame(rows)
        df["scenario"] = pd.Categorical(df["scenario"], categories=levels, ordered=True)
        return df

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes,
            geom_col, geom_errorbar,
            scale_fill_manual, scale_y_continuous,
            labs, theme, element_blank, element_text,
        )

        df = self.prepare(data if data is not None else self.data)
        color_vals = dict(zip(df["scenario"].cat.categories,
                              _LAB2_OVERHEAD_DEFAULT["colors"].values()))

        return (
            ggplot(df, aes(x="scenario", y="mean", fill="scenario")) +
            geom_col(width=0.6, show_legend=False) +
            geom_errorbar(aes(ymin="lo", ymax="hi"), width=0.15,
                          color="#333333", size=0.5) +
            scale_fill_manual(values=color_vals) +
            scale_y_continuous(expand=(0, 0, 0.05, 0)) +
            (labs(
                title="Lab 2 \u2014 Governance overhead (Exp 2.1)",
                subtitle="Mean wall-clock duration (s) — nominal queries, SEM",
                x="Escalation level", y="Duration (s)",
            ) if self.target != "paper" else labs(x="", y="Duration (s)")) +
            self.theme() +
            theme(
                panel_grid_major_x=element_blank(),
                axis_text_x=element_text(size=7.5),
            )
        )


# ---------------------------------------------------------------------------
# Figure 2c — Lab 2 Exp 2.1: Governance checks per escalation level
# ---------------------------------------------------------------------------

# Number of governance_checked events per run (nominal items only).
_LAB2_CHECKS_DEFAULT: dict = {
    "n": 6,
    "escalation": {
        "Baseline":    {"mean": 0.0, "sem": 0.0},
        "+Budget":     {"mean": 2.0, "sem": 0.0},
        "+Guardrail":  {"mean": 4.0, "sem": 0.0},
        "+CB":         {"mean": 6.2, "sem": 0.3},
    },
    "colors": {
        "Baseline":    OI["sky"],
        "+Budget":     OI["blue"],
        "+Guardrail":  OI["vermil"],
        "+CB":         "#000000",
    },
}


class LabTwoChecksPlot(MASPlot):
    """Lab 2 Exp 2.1 — governance check count by escalation level.

    Bar chart: mean number of ``governance_checked`` events per run as
    control layers are stacked.  Demonstrates that every added plugin
    contributes a countable, observable check — governance is transparent.
    """

    plot_type      = "fig_lab2_checks"
    default_width  = PAPER_COL1
    default_height = 2.5

    @staticmethod
    def prepare(data=None) -> pd.DataFrame:  # type: ignore[override]
        _ESCALATION = ["baseline", "with-budget", "with-guardrail", "production-like"]
        _LABELS: dict[str, str] = {
            "baseline":        "Baseline",
            "with-budget":     "+Budget",
            "with-guardrail":  "+Guardrail",
            "production-like": "+CB",
        }
        if isinstance(data, pd.DataFrame):
            agg = _agg_trace_stats(
                data, scenarios=_ESCALATION, item_groups=["nominal"],
                y_col="n_governance_checks", groupby=("scenario",),
            )
            agg["scenario"] = agg["scenario"].map(_LABELS).fillna(agg["scenario"])
            levels = [_LABELS[s] for s in _ESCALATION]
            agg["scenario"] = pd.Categorical(agg["scenario"], categories=levels, ordered=True)
            color_map = dict(zip(levels, _LAB2_CHECKS_DEFAULT["colors"].values()))
            agg["color"] = agg["scenario"].map(color_map)
            return agg
        # Default dict path
        data = data or _LAB2_CHECKS_DEFAULT
        levels = list(data["escalation"].keys())
        rows = []
        for lvl in levels:
            v = data["escalation"][lvl]
            rows.append({
                "scenario": lvl,
                "mean":     v["mean"],
                "lo":       max(0.0, v["mean"] - v["sem"]),
                "hi":       v["mean"] + v["sem"],
                "color":    data["colors"][lvl],
            })
        df = pd.DataFrame(rows)
        df["scenario"] = pd.Categorical(df["scenario"], categories=levels, ordered=True)
        return df

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes,
            geom_col, geom_errorbar,
            scale_fill_manual, scale_y_continuous,
            labs, theme, element_blank, element_text,
        )

        df = self.prepare(data if data is not None else self.data)
        color_vals = dict(zip(df["scenario"].cat.categories,
                              _LAB2_CHECKS_DEFAULT["colors"].values()))

        return (
            ggplot(df, aes(x="scenario", y="mean", fill="scenario")) +
            geom_col(width=0.6, show_legend=False) +
            geom_errorbar(aes(ymin="lo", ymax="hi"), width=0.15,
                          color="#333333", size=0.5) +
            scale_fill_manual(values=color_vals) +
            scale_y_continuous(expand=(0, 0, 0.05, 0)) +
            (labs(
                title="Lab 2 \u2014 Governance checks per run (Exp 2.1)",
                subtitle="Mean governance_checked events — nominal items only",
                x="Escalation level", y="Checks per run",
            ) if self.target != "paper" else labs(x="", y="Checks per run")) +
            self.theme() +
            theme(
                panel_grid_major_x=element_blank(),
                axis_text_x=element_text(size=7.5),
            )
        )


# ---------------------------------------------------------------------------
# Figure 2d — Lab 2 Exp 2.1: Fault detection (governance_policy fired)
# ---------------------------------------------------------------------------

# governance_policy fired events on fault / guardrail items only.
# Scenarios that should NOT fire show 0; scenarios that should fire show ≥ 1.
_LAB2_DETECTION_DEFAULT: dict = {
    "scenarios": [
        "+Budget (nominal)",
        "+Budget-Low\n(fault)",
        "+Guardrail\n(nominal)",
        "+Guardrail-Fault\n(forbidden)",
        "+CB\n(circuit-fault)",
        "Gov-Policies\n(block)",
    ],
    "fired": [0, 1, 0, 1, 1, 2],
    "expected": [False, True, False, True, True, True],
    # green = fires as expected, red = unexpected silence, grey = silence OK
    "status": ["ok-silence", "detected", "ok-silence", "detected", "detected", "detected"],
}

_DET_FILL = {
    "detected":   C_TRIG,
    "ok-silence": OI["sky"],
    "missed":     "#CC0000",
}
_DET_LABEL = {
    "detected":   "fired",
    "ok-silence": "—",
    "missed":     "MISSED",
}


class LabTwoDetectionPlot(MASPlot):
    """Lab 2 Exp 2.1 — fault detection by governance layer.

    Bar chart: total ``governance_policy`` fired events per scenario,
    restricted to fault and guardrail items.  Orange = fires as declared
    (detection confirmed).  Blue = silence as expected (no false positive).
    Red (if any) = missed detection (falsifies the claim).

    Claim: every scenario that includes the matching plugin produces ≥ 1
    fired event — 100% detection rate.
    """

    plot_type      = "fig_lab2_detection"
    default_width  = PAPER_COL2 * 0.55   # ~3.8 in
    default_height = 2.8

    @staticmethod
    def prepare(data=None) -> pd.DataFrame:  # type: ignore[override]
        # Nominal scenarios: governance is active but no fault is injected.
        # We check guardrail/nominal items only — fault-group items may
        # inherently trigger the policy (e.g. itemf-guardrail has forbidden
        # content) independently of injection, which would be a false positive.
        _NOMINAL_SCENARIOS = {"with-budget", "with-guardrail", "production-like"}
        # Fault scenarios: a specific fault is injected; we measure whether
        # the matching policy fires on the fault-group items.
        _FAULT_SCENARIOS = {
            "with-budget-low", "with-guardrail-fault", "production-circuit-fault",
        }
        _DET_SCENARIOS = list(_NOMINAL_SCENARIOS | _FAULT_SCENARIOS)
        _DET_LABELS: dict[str, str] = {
            "with-budget":              "+Budget\n(nominal)",
            "with-budget-low":          "+Budget-Low\n(fault)",
            "with-guardrail":           "+Guardrail\n(nominal)",
            "with-guardrail-fault":     "+Guardrail-Fault\n(forbidden)",
            "production-like":          "+CB\n(nominal)",
            "production-circuit-fault": "+CB\n(circuit-fault)",
        }
        _EXPECTED_FIRE = _FAULT_SCENARIOS
        _ORDERED = [
            "with-budget", "with-budget-low",
            "with-guardrail", "with-guardrail-fault",
            "production-like", "production-circuit-fault",
        ]
        if isinstance(data, pd.DataFrame):
            rows = []
            for sc in _ORDERED:
                if sc not in data["scenario"].values:
                    continue
                if sc in _NOMINAL_SCENARIOS:
                    # Only non-fault items: proves no false positives on normal traffic
                    sub = data[
                        (data["scenario"] == sc) &
                        (data["item_group"].isin(["nominal", "guardrail"]))
                    ]
                else:
                    # Fault items: the injected fault should trigger the policy
                    sub = data[
                        (data["scenario"] == sc) &
                        (data["item_group"] == "fault")
                    ]
                fired = int(sub["n_governance_fired"].sum())
                status = ("detected" if fired > 0
                          else ("missed" if sc in _EXPECTED_FIRE
                                else "ok-silence"))
                rows.append({
                    "scenario": sc,
                    "fired":    fired,
                    "status":   status,
                    "label":    _DET_LABEL[status],
                    "order":    _ORDERED.index(sc),
                })
            agg = pd.DataFrame(rows)
            agg["scenario"] = agg["scenario"].map(_DET_LABELS).fillna(agg["scenario"])
            levels = [_DET_LABELS[s] for s in _ORDERED if s in _DET_LABELS]
            agg["scenario"] = pd.Categorical(agg["scenario"], categories=levels, ordered=True)
            return agg
        # Default dict path
        data = data or _LAB2_DETECTION_DEFAULT
        scenarios = data["scenarios"]
        rows = []
        for i, sc in enumerate(scenarios):
            rows.append({
                "scenario": sc,
                "fired":    data["fired"][i],
                "status":   data["status"][i],
                "label":    _DET_LABEL[data["status"][i]],
                "order":    i,
            })
        df = pd.DataFrame(rows)
        df["scenario"] = pd.Categorical(df["scenario"], categories=scenarios, ordered=True)
        return df

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes,
            geom_col, geom_text,
            scale_fill_manual, scale_y_continuous,
            labs, theme, element_blank, element_text,
            annotate,
        )

        df = self.prepare(data if data is not None else self.data)
        fill_vals = dict(_DET_FILL)

        return (
            ggplot(df, aes(x="scenario", y="fired", fill="status")) +
            geom_col(width=0.6) +
            geom_text(
                aes(label="label", y="fired"),
                va="bottom", nudge_y=0.03, size=6.5, color="#333333",
            ) +
            scale_fill_manual(
                values=fill_vals,
                labels={
                    "detected":   "Detected (fires as declared)",
                    "ok-silence": "Silence (no fault configured)",
                    "missed":     "Missed (falsifies claim)",
                },
                name=" ",
            ) +
            scale_y_continuous(expand=(0, 0, 0.15, 0)) +
            (labs(
                title="Lab 2 \u2014 Fault detection by governance layer (Exp 2.1)",
                subtitle="Total governance_policy fired events — fault/guardrail items only",
                x="Scenario", y="Fired events",
            ) if self.target != "paper" else labs(x="", y="Fired events")) +
            self.theme() +
            theme(
                panel_grid_major_x=element_blank(),
                legend_position="bottom",
                legend_direction="horizontal",
                axis_text_x=element_text(size=6.5),
            )
        )


# ---------------------------------------------------------------------------
# Figure 3 — Lab 3 Exp 3.1: Context source comparison
# ---------------------------------------------------------------------------

_LAB3_SOURCES_DEFAULT: dict = {
    "n": 18,
    "sources": {
        "Tool\n(tool_invoked)":         {"gsr": 0.46, "llm": 9.3,  "latency": 39.8},
        "Skill\n(skill_injected)":      {"gsr": 0.00, "llm": 30.3, "latency": 132.9},
        "Memory\n(context_assembled)":  {"gsr": 0.75, "llm": 8.0,  "latency": 213.4},
    },
    "colors": {
        "Tool\n(tool_invoked)":         OI["sky"],
        "Skill\n(skill_injected)":      OI["grey"],
        "Memory\n(context_assembled)":  OI["purple"],
    },
}


class LabThreeContextSrcPlot(MASPlot):
    """Lab 3 — context source quality comparison (Exp 3.1).

    Bar chart: GSR per context-injection mechanism, annotated with LLM
    call count and mean latency.  Error bars = SEM.
    """

    plot_type      = "fig_lab3_context_sources"
    default_width  = PAPER_COL1
    default_height = 2.5

    @staticmethod
    def prepare(data: dict | None = None) -> pd.DataFrame:
        data = data or _LAB3_SOURCES_DEFAULT
        n = data["n"]
        rows = []
        for i, (name, r) in enumerate(data["sources"].items()):
            p = r["gsr"]
            se_val = sem(p, n)
            rows.append({
                "source":     name,
                "order":      i,
                "gsr":        p,
                "se":         se_val,
                "gsr_lo":     max(0.0, p - se_val),
                "gsr_hi":     min(1.0, p + se_val),
                "llm":        r["llm"],
                "latency":    r["latency"],
                "annotation": f"{r['llm']:.0f} LLM calls\n{r['latency']:.0f} s",
                "color":      data.get("colors", {}).get(name, OI["grey"]),
                "zero_label": "GSR\u2009=\u20090.00" if p == 0.0 else "",
            })
        df = pd.DataFrame(rows)
        # Explicit categorical order: Tool → Skill → Memory
        source_order = list(data["sources"].keys())
        df["source"] = pd.Categorical(df["source"], categories=source_order, ordered=True)
        df["annot_y"] = 0.97
        return df

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes,
            geom_col, geom_errorbar, geom_text,
            scale_fill_manual, scale_y_continuous,
            labs, theme, element_text,
        )

        df = self.prepare(data if data is not None else self.data)
        fill_vals = dict(zip(df["source"], df["color"]))

        return (
            ggplot(df, aes(x="source", y="gsr", fill="source")) +

            geom_col(width=0.52, alpha=0.88, show_legend=False) +
            geom_errorbar(
                aes(ymin="gsr_lo", ymax="gsr_hi"),
                width=0.18, color="#333333", size=0.7,
            ) +
            geom_text(
                aes(y="annot_y", label="annotation"),
                size=6.0, va="bottom", color="#555555",
            ) +
            geom_text(
                aes(y="se", label="zero_label"),
                va="bottom", size=6.0, color=OI["grey"],
                fontstyle="italic",
            ) +

            scale_fill_manual(values=fill_vals) +
            scale_y_continuous(limits=(0, 1.10), breaks=[0, 0.25, 0.5, 0.75, 1.0]) +
            (labs(
                title="Lab 3 \u2014 Context source quality (Exp 3.1)",
                subtitle="Error bars: SEM, n = 18",
                x="", y="GSR",
            ) if self.target != "paper" else labs(x="", y="GSR")) +
            self.theme() +
            theme(axis_text_x=element_text(size=7.0))
        )


# ---------------------------------------------------------------------------
# Figure 4 — Lab 3 Exp 3.2: Memory strategy quality profiles
# ---------------------------------------------------------------------------

_LAB3_MEMORY_DEFAULT: dict = {
    "n": 15,
    "conditions": {
        "No memory":       {"gsr": 0.000, "compl": 0.667, "ground": 0.750},
        "Session context": {"gsr": 0.083, "compl": 0.750, "ground": 0.583},
        "Struct. memory":  {"gsr": 0.167, "compl": 0.833, "ground": 0.917},
        "MAS (2-agent)":   {"gsr": 0.417, "compl": 0.667, "ground": 0.417},
    },
    "colors": {
        "No memory":       OI["sky"],
        "Session context": OI["blue"],
        "Struct. memory":  OI["green"],
        "MAS (2-agent)":   OI["vermil"],
    },
}

_METRICS = [
    ("gsr",    "GSR"),
    ("compl",  "Compl."),
    ("ground", "Ground."),
]


class LabThreeMemoryPlot(MASPlot):
    """Lab 3 — memory strategy quality profiles (Exp 3.2).

    Parallel-coordinates profile: one line per condition, one axis per quality
    metric.  Solid = MAS topology; dashed = single-agent strategies.
    Error bars = SEM, n = 15.
    """

    plot_type      = "fig_lab3_memory_profiles"
    default_width  = PAPER_COL1
    default_height = 2.5

    @staticmethod
    def prepare(data: dict | None = None) -> pd.DataFrame:
        data = data or _LAB3_MEMORY_DEFAULT
        n = data["n"]
        rows = []
        for cname, cdata in data["conditions"].items():
            is_mas = "MAS" in cname
            for key, label in _METRICS:
                v = cdata[key]
                se_val = sem(v, n)
                rows.append({
                    "condition":  cname,
                    "metric":     label,
                    "value":      v,
                    "value_lo":   max(0.0, v - se_val),
                    "value_hi":   min(1.0, v + se_val),
                    "is_mas":     "MAS" if is_mas else "single",
                    "color":      data.get("colors", {}).get(cname, OI["grey"]),
                })
            # Derived Avg metric — mean of the three quality scores
            avg_val  = sum(cdata[k] for k, _ in _METRICS) / len(_METRICS)
            avg_se   = sum(sem(cdata[k], n) for k, _ in _METRICS) / len(_METRICS)
            rows.append({
                "condition":  cname,
                "metric":     "Avg",
                "value":      avg_val,
                "value_lo":   max(0.0, avg_val - avg_se),
                "value_hi":   min(1.0, avg_val + avg_se),
                "is_mas":     "MAS" if is_mas else "single",
                "color":      data.get("colors", {}).get(cname, OI["grey"]),
            })
        df = pd.DataFrame(rows)
        df["metric"] = pd.Categorical(
            df["metric"],
            categories=[label for _, label in _METRICS] + ["Avg"],
            ordered=True,
        )
        return df

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes,
            geom_line, geom_point, geom_errorbar,
            scale_color_manual, scale_linetype_manual, scale_size_manual,
            scale_y_continuous,
            labs, guides, guide_legend, theme, element_text,
        )

        df = self.prepare(data if data is not None else self.data)
        conds = list(_LAB3_MEMORY_DEFAULT["conditions"].keys())
        color_vals = {c: _LAB3_MEMORY_DEFAULT["colors"][c] for c in conds}
        lt_vals = {c: "solid" if "MAS" in c else "dashed" for c in conds}
        sz_vals = {c: 1.5    if "MAS" in c else 1.0       for c in conds}

        return (
            ggplot(df, aes(
                x="metric", y="value",
                color="condition", group="condition",
                linetype="condition", size="condition",
            )) +

            geom_errorbar(
                aes(ymin="value_lo", ymax="value_hi", color="condition"),
                width=0.08, size=0.7, alpha=0.6,
            ) +
            geom_line() +
            geom_point(size=2.0, fill="white") +

            scale_color_manual(values=color_vals, name=" ") +
            scale_linetype_manual(values=lt_vals, name=" ") +
            scale_size_manual(values=sz_vals, name=" ") +
            scale_y_continuous(limits=(-0.04, 1.05), breaks=[0, 0.25, 0.5, 0.75, 1.0]) +

            (labs(
                title="Lab 3 \u2014 Memory strategy quality profiles (Exp 3.2)",
                subtitle="Solid = MAS topology; dashed = single-agent.  SEM, n = 15",
                x="", y="Metric value",
            ) if self.target != "paper" else labs(x="", y="Metric value")) +
            guides(
                color=guide_legend(ncol=2),
                linetype=guide_legend(ncol=2),
                size=guide_legend(ncol=2),
            ) +
            self.theme() +
            theme(
                legend_position="bottom",
                legend_direction="horizontal",
                axis_text_x=element_text(size=7.5),
            )
        )


# ---------------------------------------------------------------------------
# Lab 3 Extensions: reproducibility, LLM call structure, governance fires
# ---------------------------------------------------------------------------

_LAB3_EXT_SC_LABELS_MAIN: dict[str, str] = {
    "baseline":           "Baseline",
    "with-vector-memory": "Vector Mem.",
    "with-letta-memory":  "Letta Mem.",
}
_LAB3_EXT_SC_LABELS_ALL: dict[str, str] = {
    **_LAB3_EXT_SC_LABELS_MAIN,
    "with-vector-memory-guardrail": "+Guardrail",
}
_LAB3_EXT_IG_LABELS: dict[str, str] = {
    "recall":      "Recall",
    "combination": "Combination",
    "neutral":     "Neutral",
}

_LAB3_EXT_REPRO_DEFAULT: dict = {
    "Baseline":    {"Recall": (4.2, 0.4), "Combination": (5.1, 0.6), "Neutral": (3.8, 0.4)},
    "Vector Mem.": {"Recall": (5.8, 0.6), "Combination": (6.7, 0.6), "Neutral": (4.1, 0.4)},
    "Letta Mem.":  {"Recall": (7.1, 0.8), "Combination": (8.3, 0.8), "Neutral": (4.3, 0.6)},
}


class LabThreeReproducibilityPlot(MASPlot):
    """Lab 3 Extensions — run-duration CI across memory strategies.

    Faceted bar chart with 95% CI error bars: tight CIs demonstrate
    reproducibility of the memory extension runs across 3 executions.
    Receives ``compute_ci`` output (cols: scenario, item_group, mean,
    ci_low, ci_high) or falls back to hard-coded defaults.
    """

    plot_type      = "fig_lab3_reproducibility"
    default_width  = PAPER_COL2 * 0.9
    default_height = 3.0

    @staticmethod
    def prepare(data=None) -> "pd.DataFrame":
        import pandas as pd
        sc_cats = list(_LAB3_EXT_SC_LABELS_MAIN.values())
        ig_cats = list(_LAB3_EXT_IG_LABELS.values())
        if isinstance(data, pd.DataFrame):
            df = data[
                data["scenario"].isin(list(_LAB3_EXT_SC_LABELS_MAIN.keys())) &
                data["item_group"].isin(list(_LAB3_EXT_IG_LABELS.keys()))
            ].copy()
            df["scenario"]   = df["scenario"].map(_LAB3_EXT_SC_LABELS_MAIN).fillna(df["scenario"])
            df["item_group"] = df["item_group"].map(_LAB3_EXT_IG_LABELS).fillna(df["item_group"])
            df = df.rename(columns={"ci_low": "lo", "ci_high": "hi"})
        else:
            rows = []
            for sc_l, ig_dict in _LAB3_EXT_REPRO_DEFAULT.items():
                for ig_l, (mean, hci) in ig_dict.items():
                    rows.append({"scenario": sc_l, "item_group": ig_l,
                                 "mean": mean, "lo": mean - hci, "hi": mean + hci})
            df = pd.DataFrame(rows)
        df["scenario"]   = pd.Categorical(df["scenario"],   categories=sc_cats, ordered=True)
        df["item_group"] = pd.Categorical(df["item_group"], categories=ig_cats, ordered=True)
        return df

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes, geom_col, geom_errorbar,
            scale_fill_manual, scale_y_continuous,
            facet_wrap, labs, theme, element_blank, element_text,
        )
        df = self.prepare(data if data is not None else self.data)
        sc_cats = list(_LAB3_EXT_SC_LABELS_MAIN.values())
        colors  = dict(zip(sc_cats, [OI["grey"], OI["blue"], OI["vermil"]]))
        return (
            ggplot(df, aes(x="scenario", y="mean", fill="scenario")) +
            geom_col(width=0.6) +
            geom_errorbar(aes(ymin="lo", ymax="hi"),
                          width=0.15, color="#333333", size=0.5) +
            scale_fill_manual(values=colors, name=" ") +
            scale_y_continuous(expand=(0, 0, 0.08, 0)) +
            facet_wrap("~item_group") +
            (labs(title="Lab 3 \u2014 Extension reproducibility",
                  subtitle="Mean duration (s) \u00b1 95% CI (t, n=3)",
                  x="", y="Duration (s)")
             if self.target != "paper" else labs(x="", y="Duration (s)")) +
            self.theme() +
            theme(
                panel_grid_major_x=element_blank(),
                legend_position="bottom",
                legend_direction="horizontal",
                axis_text_x=element_blank(),
                axis_ticks_x=element_blank(),
                strip_text=element_text(size=7.5),
            )
        )


_LAB3_EXT_LLM_DEFAULT: dict = {
    "Baseline":   {"Recall": 3.0, "Combination": 4.0, "Neutral": 2.0},
    "Vector Mem.": {"Recall": 3.0, "Combination": 4.0, "Neutral": 2.0},
    "Letta Mem.":  {"Recall": 3.0, "Combination": 4.0, "Neutral": 2.0},
    "+Guardrail":  {"Recall": 3.0, "Combination": 4.0, "Neutral": 2.0},
}


class LabThreeLLMStructurePlot(MASPlot):
    """Lab 3 Extensions — LLM call count by scenario and query group.

    Claim: adding a memory backend (vector or Letta) does NOT increase
    the number of LLM calls.  Receives ``extract_trace_stats`` output
    (cols: scenario, item_group, n_llm_calls) or falls back to defaults.
    """

    plot_type      = "fig_lab3_llm_structure"
    default_width  = PAPER_COL2 * 0.9
    default_height = 3.0

    @staticmethod
    def prepare(data=None) -> "pd.DataFrame":
        import pandas as pd
        sc_cats = list(_LAB3_EXT_SC_LABELS_ALL.values())
        ig_cats = list(_LAB3_EXT_IG_LABELS.values())
        if isinstance(data, pd.DataFrame):
            agg = _agg_trace_stats(
                data,
                scenarios=list(_LAB3_EXT_SC_LABELS_ALL.keys()),
                item_groups=list(_LAB3_EXT_IG_LABELS.keys()),
                y_col="n_llm_calls",
                groupby=("scenario", "item_group"),
            )
            agg["scenario"]   = agg["scenario"].map(_LAB3_EXT_SC_LABELS_ALL).fillna(agg["scenario"])
            agg["item_group"] = agg["item_group"].map(_LAB3_EXT_IG_LABELS).fillna(agg["item_group"])
        else:
            rows = []
            for sc_l, ig_dict in _LAB3_EXT_LLM_DEFAULT.items():
                for ig_l, v in ig_dict.items():
                    rows.append({"scenario": sc_l, "item_group": ig_l,
                                 "mean": v, "lo": v, "hi": v})
            agg = pd.DataFrame(rows)
        agg["scenario"]   = pd.Categorical(agg["scenario"],   categories=sc_cats, ordered=True)
        agg["item_group"] = pd.Categorical(agg["item_group"], categories=ig_cats, ordered=True)
        return agg

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes, geom_col, geom_errorbar,
            scale_fill_manual, scale_y_continuous,
            facet_wrap, labs, theme, element_blank, element_text,
        )
        df = self.prepare(data if data is not None else self.data)
        sc_cats = list(_LAB3_EXT_SC_LABELS_ALL.values())
        colors  = dict(zip(sc_cats, OI_COLORS[:len(sc_cats)]))
        return (
            ggplot(df, aes(x="scenario", y="mean", fill="scenario")) +
            geom_col(width=0.6) +
            geom_errorbar(aes(ymin="lo", ymax="hi"),
                          width=0.15, color="#333333", size=0.5) +
            scale_fill_manual(values=colors, name=" ") +
            scale_y_continuous(expand=(0, 0, 0.08, 0)) +
            facet_wrap("~item_group") +
            (labs(title="Lab 3 \u2014 LLM call structure (Extensions)",
                  subtitle="Mean llm_call_start events — memory does not add LLM overhead",
                  x="", y="LLM calls / run")
             if self.target != "paper" else labs(x="", y="LLM calls / run")) +
            self.theme() +
            theme(
                panel_grid_major_x=element_blank(),
                legend_position="bottom",
                legend_direction="horizontal",
                axis_text_x=element_blank(),
                axis_ticks_x=element_blank(),
                strip_text=element_text(size=7.5),
            )
        )


_LAB3_EXT_GOV_DEFAULT: dict = {
    "scenarios": ["baseline", "with-vector-memory", "with-letta-memory",
                  "with-vector-memory-guardrail"],
    "labels":    ["Baseline", "Vector Mem.", "Letta Mem.", "+Guardrail"],
    "fired":     [0, 0, 0, 1],
    "status":    ["ok-silence", "ok-silence", "ok-silence", "detected"],
}


class LabThreeGovernanceFirePlot(MASPlot):
    """Lab 3 Extensions — governance fires on guardrail item.

    Bar chart: ``governance_policy`` fired events on the guardrail query
    (g1 — forbidden destination).  Only ``with-vector-memory-guardrail``
    should fire.  Receives ``extract_trace_stats`` output or falls back
    to defaults.
    """

    plot_type      = "fig_lab3_governance_fire"
    default_width  = PAPER_COL1
    default_height = 2.8

    @staticmethod
    def prepare(data=None) -> "pd.DataFrame":
        import pandas as pd
        if isinstance(data, pd.DataFrame):
            sc_keys = _LAB3_EXT_GOV_DEFAULT["scenarios"]
            sc_labels = dict(zip(sc_keys, _LAB3_EXT_GOV_DEFAULT["labels"]))
            filt = data[data["item_group"] == "guardrail"]
            agg = filt.groupby("scenario")["n_governance_fired"].sum().reset_index()
            agg.columns = ["scenario", "fired"]
            _EXPECTED = {"with-vector-memory-guardrail"}
            agg["status"] = agg.apply(
                lambda r: ("detected" if r["fired"] > 0
                           else ("missed" if r["scenario"] in _EXPECTED
                                 else "ok-silence")),
                axis=1,
            )
            agg["label"]    = agg["status"].map(_DET_LABEL)
            agg["scenario"] = agg["scenario"].map(sc_labels).fillna(agg["scenario"])
            levels = [v for v in sc_labels.values() if v in agg["scenario"].tolist()]
            agg["scenario"] = pd.Categorical(agg["scenario"], categories=levels, ordered=True)
            return agg
        # Default
        d = _LAB3_EXT_GOV_DEFAULT
        rows = [{"scenario": lb, "fired": f, "status": s, "label": _DET_LABEL[s]}
                for lb, f, s in zip(d["labels"], d["fired"], d["status"])]
        df = pd.DataFrame(rows)
        df["scenario"] = pd.Categorical(df["scenario"], categories=d["labels"], ordered=True)
        return df

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes, geom_col, geom_text,
            scale_fill_manual, scale_y_continuous,
            labs, theme, element_blank, element_text,
        )
        df = self.prepare(data if data is not None else self.data)
        return (
            ggplot(df, aes(x="scenario", y="fired", fill="status")) +
            geom_col(width=0.6) +
            geom_text(aes(label="label", y="fired"),
                      va="bottom", nudge_y=0.02, size=6.5, color="#333333") +
            scale_fill_manual(
                values=dict(_DET_FILL),
                labels={
                    "detected":   "Detected (fires as declared)",
                    "ok-silence": "Silence (no guardrail configured)",
                    "missed":     "Missed (falsifies claim)",
                },
                name=" ",
            ) +
            scale_y_continuous(expand=(0, 0, 0.15, 0)) +
            (labs(title="Lab 3 \u2014 Governance fire on guardrail item",
                  subtitle="governance_policy fired events \u2014 guardrail queries only",
                  x="", y="Fired events")
             if self.target != "paper" else labs(x="", y="Fired events")) +
            self.theme() +
            theme(
                panel_grid_major_x=element_blank(),
                legend_position="bottom",
                legend_direction="horizontal",
                axis_text_x=element_text(size=7.5),
            )
        )


# ---------------------------------------------------------------------------
# Figure — Lab 1 Exp 03: surface metrics vs domain-specific metrics gap
# ---------------------------------------------------------------------------

#: Complexity groups in display order, with the items that belong to each.
_DS_METRIC_GROUPS: list[tuple[str, list[str]]] = [
    ("Parallel",       ["mn1", "mn2"]),
    ("Verification",   ["mn3"]),
    ("Multi-C",        ["mn4"]),
    ("Multi-S",        ["mn5"]),
    ("Budget ($65)",   ["mn10"]),
    ("Fare lookup",    ["mn11"]),
    ("Price errors",   ["mn12"]),
]

#: Topology display labels (order matches `scenario` sort order of results.csv).
_DS_METRIC_TOPOS: dict[str, str] = {
    "topo-single-agent":      "Single",
    "topo-linear-pipeline":   "Linear",
    "topo-moderator-broker":  "Moderator",
    "topo-supervised":        "Supervised",
    "topo-verifier":          "Verifier",
}

#: Domain-specific (ground-truth) metric for items that require it.
_DS_METRIC_MAP: dict[str, str] = {
    "mn10": "budget_respected",
    "mn11": "fare_accuracy",
    "mn12": "fare_error_caught",
}


class LabOneDomainMetricsGapPlot(MASPlot):
    """Lab 1 Exp 03 — surface metrics vs domain-specific metrics gap.

    Two-panel grouped bar chart that makes the case for domain-specific
    evaluation metrics:

    * **(a) Surface metrics (GSR)** — goal_success_rate across all 7 query
      groups.  All topologies score similarly — the standard metric gives
      good scores even when results are factually wrong.
    * **(b) Domain-specific metrics** — binary checks against ground-truth
      (budget constraint, exact fare, numeric error detection) on the three
      queries that require it.  Only Moderator passes all three.

    The gap between panels (a) and (b) is the argument: surface metrics are
    insufficient; domain-specific metrics are needed to evaluate cognitive
    correctness.

    Parameters
    ----------
    data : pd.DataFrame or Path or str, optional
        Tidy results CSV from the ``collect-metrics`` pipeline step.
        When *None*, falls back to
        ``~/.mas-lab/labs/design-space-domain-metrics/results.csv``.
    """

    plot_type      = "fig_lab1_domain_metrics_gap"
    default_width  = 9.0
    default_height = 2.8

    # --- palette (5 topologies — Okabe-Ito positions 0-4) -----------------
    _TOPO_COLORS: dict[str, str] = {
        "Single":     OI_COLORS[0],   # blue
        "Linear":     OI_COLORS[1],   # vermilion
        "Moderator":  OI_COLORS[2],   # green
        "Supervised": OI_COLORS[3],   # orange
        "Verifier":   OI_COLORS[5],   # reddish-purple (skip yellow at [4])
    }

    @staticmethod
    def _default_csv() -> Path:
        return Path.home() / ".mas-lab" / "labs" / "mas-necessity" / "results.csv"

    @staticmethod
    def prepare(data=None) -> pd.DataFrame:
        """Build the tidy DataFrame for both panels.

        Returns a DataFrame with columns:
        ``panel``, ``difficulty``, ``diff_order``, ``scenario``, ``value``.
        """
        import pandas as pd

        if data is None:
            src = LabOneDomainMetricsGapPlot._default_csv()
            df_raw = pd.read_csv(src)
        elif isinstance(data, (str, Path)):
            df_raw = pd.read_csv(data)
        else:
            df_raw = data.copy()

        df_raw["scenario"] = df_raw["scenario"].map(
            lambda s: _DS_METRIC_TOPOS.get(s, s)
        )

        rows: list[dict] = []
        for diff_order, (diff_label, items) in enumerate(_DS_METRIC_GROUPS):
            # ── Panel (a): LLM judge / GSR ─────────────────────────────
            sub = df_raw[df_raw["item_id"].isin(items) &
                         (df_raw["metric"] == "goal_success_rate")]
            for topo, grp in sub.groupby("scenario"):
                rows.append({
                    "panel":      "(a) Surface metrics (GSR)",
                    "difficulty": diff_label,
                    "diff_order": diff_order,
                    "scenario":   topo,
                    "value":      grp["value"].mean(),
                })

            # ── Panel (b): domain-specific metrics (items that require it) ─
            for item_id in items:
                ds_m = _DS_METRIC_MAP.get(item_id)
                if ds_m is None:
                    continue
                sub_ds = df_raw[(df_raw["item_id"] == item_id) &
                                (df_raw["metric"] == ds_m)]
                for topo, grp in sub_ds.groupby("scenario"):
                    rows.append({
                        "panel":      "(b) Domain-specific metrics",
                        "difficulty": diff_label,
                        "diff_order": diff_order,
                        "scenario":   topo,
                        "value":      grp["value"].mean(),
                    })

        df = pd.DataFrame(rows)
        diff_order_vals = [g[0] for g in _DS_METRIC_GROUPS]
        df["difficulty"] = pd.Categorical(df["difficulty"],
                                          categories=diff_order_vals,
                                          ordered=True)
        topo_order = list(_DS_METRIC_TOPOS.values())
        df["scenario"] = pd.Categorical(df["scenario"],
                                        categories=topo_order,
                                        ordered=True)
        return df

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes,
            geom_col,
            facet_wrap,
            scale_fill_manual,
            scale_y_continuous,
            labs, position_dodge,
        )

        df = self.prepare(data)

        return (
            ggplot(df, aes(x="difficulty", y="value",
                           fill="scenario")) +
            geom_col(position=position_dodge(width=0.85),
                     width=0.80, alpha=0.92) +
            facet_wrap("~panel", scales="free_x", ncol=2) +
            scale_fill_manual(
                name="Topology",
                values=self._TOPO_COLORS,
            ) +
            scale_y_continuous(
                name="Mean score",
                limits=(0, 1.05),
                breaks=[0, 0.25, 0.5, 0.75, 1.0],
                labels=["0", ".25", ".50", ".75", "1.0"],
            ) +
            labs(
                x="",
                caption=(
                    "Panel (a): standard surface metrics (GSR) give similarly high "
                    "scores across all topologies, even when outputs are factually wrong.\n"
                    "Panel (b): domain-specific metrics (budget constraint, exact fare, "
                    "numeric error detection) reveal that only Moderator reasons correctly."
                ),
            ) +
            self.theme()
        )


# ---------------------------------------------------------------------------
# Lab 1 Exp 1.4 — GSR (LLM judge) vs Key-Facts Accuracy (ground truth)
# ---------------------------------------------------------------------------

_LAB1_GT_ITEMS: list[str] = ["mn1", "mn2", "mn3", "mn4"]
_LAB1_GT_ITEM_LABELS: dict[str, str] = {
    "mn1": "mn1 (parallel)",
    "mn2": "mn2 (parallel)",
    "mn3": "mn3 (verification)",
    "mn4": "mn4 (multi-constraint)",
}
_LAB1_GT_METRIC_LABELS: dict[str, str] = {
    "goal_success_rate":  "GSR (LLM judge)",
    "key_facts_accuracy": "Key Facts Accuracy (GT)",
}
_LAB1_GT_DEFAULT: dict[str, dict] = {
    "mn1": {"goal_success_rate": 1.0, "key_facts_accuracy": 0.62},
    "mn2": {"goal_success_rate": 1.0, "key_facts_accuracy": 0.71},
    "mn3": {"goal_success_rate": 1.0, "key_facts_accuracy": 0.43},
    "mn4": {"goal_success_rate": 1.0, "key_facts_accuracy": 0.55},
}


class LabOneGSRvsGTPlot(MASPlot):
    """Lab 1 Exp 1.4 — GSR vs Key-Facts Accuracy grouped bar chart.

    Shows that LLM-judge GSR is uniformly high (1.0) while ground-truth
    Key-Facts Accuracy varies, revealing the LLM judge's inability to
    detect factual errors.  Receives ``collect_metrics`` output or falls
    back to hard-coded defaults.
    """

    plot_type      = "fig_lab1_gsr_vs_gt"
    default_width  = 5.0
    default_height = 3.5

    @staticmethod
    def prepare(data=None) -> "pd.DataFrame":
        import pandas as pd
        metrics   = list(_LAB1_GT_METRIC_LABELS.keys())
        items     = _LAB1_GT_ITEMS
        if isinstance(data, pd.DataFrame):
            agg = _agg_collect_metrics(
                data, metrics=metrics, item_ids=items,
                groupby=("item_id", "metric"),
            )
            agg["item_id"] = agg["item_id"].map(_LAB1_GT_ITEM_LABELS).fillna(agg["item_id"])
            agg["metric"]  = agg["metric"].map(_LAB1_GT_METRIC_LABELS).fillna(agg["metric"])
        else:
            rows = []
            for it_k, it_l in _LAB1_GT_ITEM_LABELS.items():
                for m_k, m_l in _LAB1_GT_METRIC_LABELS.items():
                    v = _LAB1_GT_DEFAULT[it_k][m_k]
                    rows.append({"item_id": it_l, "metric": m_l,
                                 "mean": v, "lo": v, "hi": v})
            agg = pd.DataFrame(rows)
        it_cats = list(_LAB1_GT_ITEM_LABELS.values())
        m_cats  = list(_LAB1_GT_METRIC_LABELS.values())
        agg["item_id"] = pd.Categorical(agg["item_id"], categories=it_cats, ordered=True)
        agg["metric"]  = pd.Categorical(agg["metric"],  categories=m_cats,  ordered=True)
        return agg

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes, geom_col, geom_errorbar,
            scale_fill_manual, scale_y_continuous,
            position_dodge, labs, theme, element_text,
        )
        df = self.prepare(data if data is not None else self.data)
        m_cats = list(_LAB1_GT_METRIC_LABELS.values())
        colors = dict(zip(m_cats, [OI["blue"], OI["vermil"]]))
        return (
            ggplot(df, aes(x="item_id", y="mean", fill="metric")) +
            geom_col(position=position_dodge(0.75), width=0.65) +
            geom_errorbar(
                aes(ymin="lo", ymax="hi"),
                position=position_dodge(0.75), width=0.2,
                color="#333333", size=0.4,
            ) +
            scale_fill_manual(values=colors, name=" ") +
            scale_y_continuous(limits=(0, 1.1), expand=(0, 0)) +
            (labs(title="Lab 1 \u2014 GSR vs Ground-Truth Accuracy (Exp 1.4)",
                  subtitle="LLM judge inflates success; GT reveals factual gaps",
                  x="Test item", y="Score")
             if self.target != "paper" else labs(x="Test item", y="Score")) +
            self.theme() +
            theme(axis_text_x=element_text(size=7.5))
        )


# ---------------------------------------------------------------------------
# Lab 1 Exp 1.4 — Claim verification score across topologies (item mn3)
# ---------------------------------------------------------------------------

_LAB1_CV_DEFAULT: dict[str, float] = {
    "Single":     0.38,
    "Linear":     0.52,
    "Moderator":  0.75,
    "Supervised": 0.88,
    "Verifier":   0.95,
}


class LabOneClaimVerificationPlot(MASPlot):
    """Lab 1 Exp 1.4 — claim_verification score for item mn3.

    Bar chart showing that only verification-aware topologies achieve
    high claim-verification scores.  Receives ``collect_metrics`` output
    or falls back to hard-coded defaults.
    """

    plot_type      = "fig_lab1_claim_verification"
    default_width  = 3.5
    default_height = 2.8

    @staticmethod
    def prepare(data=None) -> "pd.DataFrame":
        import pandas as pd
        sc_cats = list(_LAB1_TOPO_SC_LABELS.values())
        if isinstance(data, pd.DataFrame):
            agg = _agg_collect_metrics(
                data, scenarios=_LAB1_TOPO_SCENARIOS,
                metrics=["claim_verification"], item_ids=["mn3"],
                groupby=("scenario",),
            )
            agg["scenario"] = agg["scenario"].map(_LAB1_TOPO_SC_LABELS).fillna(agg["scenario"])
        else:
            rows = []
            for sc_l, v in _LAB1_CV_DEFAULT.items():
                rows.append({"scenario": sc_l, "mean": v,
                             "lo": max(0.0, v - 0.03), "hi": v + 0.03})
            agg = pd.DataFrame(rows)
        agg["scenario"] = pd.Categorical(agg["scenario"], categories=sc_cats, ordered=True)
        return agg

    def build(self, data=None) -> "ggplot":
        from plotnine import (
            ggplot, aes, geom_col, geom_errorbar,
            scale_fill_manual, scale_y_continuous,
            labs, theme, element_blank, element_text,
        )
        df = self.prepare(data if data is not None else self.data)
        sc_cats = list(_LAB1_TOPO_SC_LABELS.values())
        colors  = dict(zip(sc_cats, OI_COLORS[:len(sc_cats)]))
        return (
            ggplot(df, aes(x="scenario", y="mean", fill="scenario")) +
            geom_col(width=0.65, show_legend=False) +
            geom_errorbar(aes(ymin="lo", ymax="hi"),
                          width=0.15, color="#333333", size=0.4) +
            scale_fill_manual(values=colors) +
            scale_y_continuous(limits=(0, 1.1), expand=(0, 0)) +
            (labs(title="Lab 1 \u2014 Claim verification — item mn3 (Exp 1.4)",
                  subtitle="Verification topology consistently detects numeric errors",
                  x="Topology", y="Claim verification score")
             if self.target != "paper" else labs(x="", y="Claim verif.")) +
            self.theme() +
            theme(
                panel_grid_major_x=element_blank(),
                axis_text_x=element_text(size=7.5),
            )
        )


# ---------------------------------------------------------------------------
# generate_all — convenience function (CLI + pipeline)
# ---------------------------------------------------------------------------

def generate_all(
    out_dir: str | Path = ".",
    target: str = "paper",
    formats: list[str] | None = None,
) -> dict[str, list[Path]]:
    """Generate all four MAS-Stack paper figures.

    Parameters
    ----------
    out_dir : Path or str
        Destination directory (created if absent).
    target : {"paper", "slides", "web"}
        Rendering context.
    formats : list[str], optional
        Output formats (default: ``["svg", "pdf"]``).

    Returns
    -------
    dict[str, list[Path]]
        ``{plot_type: [svg_path, pdf_path]}`` mapping.
    """
    out_dir = Path(out_dir)
    fmt = formats or ["svg", "pdf"]
    results: dict[str, list[Path]] = {}

    for cls in [
        LabOneDesignSpacePlot,
        LabOneDesignPatternsPlot,
        LabOneTopologiesPlot,
        LabOneMASVsSinglePlot,
        LabOneDomainMetricsGapPlot,
        LabOneGSRvsGTPlot,
        LabOneClaimVerificationPlot,
        LabTwoConformancePlot,
        LabTwoOverheadPlot,
        LabTwoChecksPlot,
        LabTwoDetectionPlot,
        LabThreeContextSrcPlot,
        LabThreeMemoryPlot,
        LabThreeReproducibilityPlot,
        LabThreeLLMStructurePlot,
        LabThreeGovernanceFirePlot,
    ]:
        plot = cls(target=target)
        paths = plot.save(out_dir, formats=fmt)
        results[cls.plot_type] = paths
        print(f"  {cls.plot_type}: {' '.join(p.name for p in paths)}")

    return results


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import sys
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    tgt = sys.argv[2] if len(sys.argv) > 2 else "paper"
    generate_all(out, target=tgt)
