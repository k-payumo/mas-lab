"""PlotNineStep — render a plotnine (ggplot2-style) chart from a CSV dataframe.

Takes a tidy CSV as input and produces a PNG/SVG/PDF plot.
The plot spec is declarative YAML that maps to plotnine calls.

Configuration
-------------
data         str            Path to input CSV.
output       str            Path to output file (png/svg/pdf).
mapping      dict           aes() mapping: {x, y, fill, color, ...}.
geom         str | list     Geometry: "bar", "point", "boxplot", "col", ...
facet        str            Optional facet formula: "~ metric" or "metric ~ .".
labels       dict           {title, x, y, fill, ...}.
scales       dict           Optional scale overrides.
width        float          Figure width in inches (default: 8).
height       float          Figure height in inches (default: 5).

Example YAML::

    - name: plot
      type: plotnine
      in: results
      out: comparison
      config:
        mapping: { x: scenario, y: value, fill: scenario }
        geom: col
        stat: summary          # stat_summary(fun_y=np.mean)
        error_bars: true       # geom_errorbar from std
        facet: "~ metric"
        labels:
          title: "Topology Comparison"
          x: ""
          y: "Score"
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from mas.lab.benchmark.pipeline.pipeline import PipelineStep, StepOutput

logger = logging.getLogger(__name__)


class PlotNineStep(PipelineStep):
    """Render a plotnine chart from a CSV dataframe."""

    type = "plotnine"

    async def execute(self, ctx: "ExecutionContext") -> StepOutput:
        import pandas as pd
        import numpy as np
        from plotnine import (
            ggplot, aes,
            geom_col, geom_bar, geom_point, geom_boxplot, geom_jitter,
            geom_errorbar, geom_line,
            facet_wrap, facet_grid,
            labs, theme_minimal, theme, element_text,
            scale_fill_brewer, scale_y_continuous,
            stat_summary,
        )

        config = self.config

        # ── Input CSV ──────────────────────────────────────────────────
        data_path_raw = config.get("data", "")
        if not data_path_raw:
            raise ValueError(f"PlotNineStep '{self.name}': 'data' (CSV path) required")
        data_path = Path(data_path_raw)
        if not data_path.exists():
            raise FileNotFoundError(f"PlotNineStep '{self.name}': {data_path} not found")

        df = pd.read_csv(data_path)
        logger.info("PlotNineStep '%s': loaded %d rows from %s", self.name, len(df), data_path)

        # ── Output path ────────────────────────────────────────────────
        output_raw = config.get("output", "plot.png")
        output_path = Path(output_raw)
        if not output_path.is_absolute():
            output_path = data_path.parent / output_path

        # ── Mapping ────────────────────────────────────────────────────
        mapping_cfg = config.get("mapping", {})
        if not mapping_cfg:
            raise ValueError(f"PlotNineStep '{self.name}': 'mapping' required (e.g. {{x: scenario, y: value}})")
        p = ggplot(df, aes(**mapping_cfg))

        # ── Geometry ───────────────────────────────────────────────────
        geom_name = config.get("geom", "col")
        use_stat_summary = config.get("stat", "") == "summary"
        error_bars = config.get("error_bars", False)

        _GEOMS = {
            "col": geom_col,
            "bar": geom_bar,
            "point": geom_point,
            "boxplot": geom_boxplot,
            "jitter": geom_jitter,
            "line": geom_line,
        }

        if use_stat_summary:
            # stat_summary with mean + error bars
            p = p + stat_summary(fun_y=np.mean, geom="col", alpha=0.85, position="dodge")
            if error_bars:
                def _mean_se(x):
                    m = np.mean(x)
                    se = np.std(x)
                    return pd.DataFrame({"y": [m], "ymin": [m - se], "ymax": [m + se]})

                p = p + stat_summary(
                    fun_data=_mean_se, geom="errorbar",
                    width=0.3, position="dodge",
                )
        else:
            geom_cls = _GEOMS.get(geom_name, geom_col)
            p = p + geom_cls(alpha=0.85, stat="identity")

        # ── Facet ──────────────────────────────────────────────────────
        facet_spec = config.get("facet", "")
        if facet_spec:
            if "~" in facet_spec and facet_spec.strip().split("~")[0].strip():
                p = p + facet_grid(facet_spec, scales="free_y")
            else:
                # facet_wrap: "~ metric" or just "metric"
                var = facet_spec.replace("~", "").strip()
                p = p + facet_wrap(var, scales="free_y")

        # ── Labels ─────────────────────────────────────────────────────
        labels_cfg = config.get("labels", {})
        if labels_cfg:
            p = p + labs(**labels_cfg)

        # ── Theme ──────────────────────────────────────────────────────
        p = p + theme_minimal()
        p = p + theme(
            figure_size=(config.get("width", 8), config.get("height", 5)),
            axis_text_x=element_text(rotation=30, ha="right"),
        )

        # ── Scale ──────────────────────────────────────────────────────
        scale_cfg = config.get("scales", {})
        if scale_cfg.get("fill") == "brewer":
            p = p + scale_fill_brewer(type="qual", palette="Set2")

        # ── Save ───────────────────────────────────────────────────────
        output_path.parent.mkdir(parents=True, exist_ok=True)
        dpi = config.get("dpi", 150)
        p.save(str(output_path), dpi=dpi, verbose=False)

        logger.info("PlotNineStep '%s': saved %s", self.name, output_path)
        return StepOutput(
            data={"output": str(output_path)},
            files=[output_path],
            metadata={"output": str(output_path), "rows": len(df)},
        )
