"""Publication-quality figures for the MAS-Stack paper — plotnine edition.

Four :class:`~mas.lab.plots.mas_plot.MASPlot` subclasses, one per lab:

  :class:`LabOneDesignSpacePlot`   — scatter cost–quality tradeoff (Exp 1.1 + 1.2)
  :class:`LabTwoConformancePlot`   — control-conformance heatmap (Exp 2.1)
  :class:`LabThreeContextSrcPlot`  — context source quality bar chart (Exp 3.1)
  :class:`LabThreeMemoryPlot`      — memory strategy quality profiles (Exp 3.2)

Each class:
* embeds its default data (matching the MAS-Stack paper tables)
* can be overridden by passing a custom ``pandas.DataFrame`` (tidy format)
* supports ``target="paper"`` / ``"slides"`` / ``"web"``
* saves as SVG + PDF via ``plot.save(out_dir)``
* wraps into a pipeline step via ``plot.to_step(name, depends_on=[...])``

Quick generation of all four figures::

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
    OI, C_SA, C_MAS, C_OK, C_TRIG, C_NA,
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

        main_df, pareto_df = self.prepare(data or self.data)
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

        df = self.prepare(data or self.data)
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

        df = self.prepare(data or self.data)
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

        df = self.prepare(data or self.data)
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
        LabTwoConformancePlot,
        LabThreeContextSrcPlot,
        LabThreeMemoryPlot,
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
