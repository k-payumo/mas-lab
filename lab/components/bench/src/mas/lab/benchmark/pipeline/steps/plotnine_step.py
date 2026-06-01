"""PlotNineStep — render a plotnine (ggplot2-style) chart from a DataFrame.

The ``data`` field accepts a file path (CSV, Parquet, JSON) or an in-memory
reference to a prior step's DataFrame output::

    data: "@compute-ci"          # read df from ctx.step_outputs["compute-ci"]
    data: "@step-name:my_field"  # read a specific field
    data: "{output_dir}/results.csv"   # file path (legacy)

Error bars are added automatically when the mapping contains ``ymin``
and ``ymax`` — no ``error_bars: true`` flag needed::

    mapping:
      x: scenario
      y: mean
      fill: scenario
      ymin: ci_low     # ← auto-triggers geom_errorbar
      ymax: ci_high

Configuration
-------------
data         str            DataFrame source (see above).
output       str            Path to output file (png/svg/pdf).
mapping      dict           aes() mapping: {x, y, fill, color, ymin, ymax, ...}.
geom         str            Geometry: "bar", "col", "point", "boxplot", "line".
                            Default: "col".
stat         str            "summary" → stat_summary(mean).  Omit for pre-aggregated data.
facet        str            Optional facet formula: "~ metric" or "metric ~ .".
labels       dict           {title, subtitle, x, y, fill, ...}.
scales       dict           Optional scale overrides.
width        float          Figure width in inches (default: 8).
height       float          Figure height in inches (default: 5).
dpi          int            DPI for raster output (default: 150).

Example YAML — CI figure from compute_ci step::

    - name: ci-figure
      type: plotnine
      config:
        data: "@compute-ci"
        mapping:
          x: scenario
          y: mean
          fill: scenario
          ymin: ci_low
          ymax: ci_high
        geom: col
        facet: "metric ~ item_group"
        labels:
          title: "Mean ± 95% CI across 3 runs"
          y: "MCE score"
        output: "{output_dir}/results/figure-ci.png"
      depends_on: [compute-ci]

Example YAML — raw tidy CSV with stat_summary::

    - name: quality-plot
      type: plotnine
      config:
        data: "@collect-metrics"
        mapping: { x: scenario, y: value, fill: scenario }
        geom: col
        stat: summary
        facet: "~ metric"
        labels:
          title: "Topology Comparison"
          x: ""
          y: "Score"
        output: "{output_dir}/results/figure-quality.png"
      depends_on: [collect-metrics]
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from mas.lab.benchmark.pipeline.pipeline import PipelineStep, StepOutput
from mas.lab.benchmark.pipeline.steps.data_source import resolve_dataframe

logger = logging.getLogger(__name__)


class PlotNineStep(PipelineStep):
    """Render a plotnine chart from a file or in-memory DataFrame."""

    type = "plotnine"

    async def execute(self, ctx: "ExecutionContext") -> StepOutput:
        import numpy as np
        from plotnine import (
            ggplot, aes,
            geom_col, geom_bar, geom_point, geom_boxplot, geom_jitter,
            geom_errorbar, geom_line,
            facet_wrap, facet_grid,
            labs, theme_minimal, theme, element_text,
            scale_fill_brewer,
            stat_summary,
        )

        config = self.config

        # ── Input — file path or @step-name reference ──────────────────
        data_source: str = config.get("data", "")
        if not data_source:
            raise ValueError(f"PlotNineStep '{self.name}': 'data' required")

        df = resolve_dataframe(data_source, ctx)
        logger.info("PlotNineStep '%s': loaded %d rows from '%s'", self.name, len(df), data_source)

        # ── Output path ────────────────────────────────────────────────
        output_raw = config.get("output", "plot.png")
        output_path = Path(output_raw)
        # When relative, anchor next to the data file if it's a real file;
        # otherwise anchor at the executor output_dir (available via ctx).
        if not output_path.is_absolute():
            if not data_source.startswith("@"):
                output_path = Path(data_source).parent / output_path
            elif ctx is not None and hasattr(ctx, "output_dir"):
                output_path = ctx.output_dir / output_path

        # ── Mapping ────────────────────────────────────────────────────
        mapping_cfg: dict = config.get("mapping", {})
        if not mapping_cfg:
            raise ValueError(
                f"PlotNineStep '{self.name}': 'mapping' required "
                "(e.g. {x: scenario, y: value})"
            )

        # Separate ymin/ymax from the base aes — they go to geom_errorbar only
        has_errorbars = "ymin" in mapping_cfg and "ymax" in mapping_cfg
        base_mapping = {k: v for k, v in mapping_cfg.items() if k not in ("ymin", "ymax")}
        error_mapping = {k: v for k, v in mapping_cfg.items() if k not in ("y",)}

        p = ggplot(df, aes(**base_mapping))

        # ── Geometry ───────────────────────────────────────────────────
        geom_name: str = config.get("geom", "col")
        use_stat_summary: bool = config.get("stat", "") == "summary"

        _GEOMS = {
            "col": geom_col,
            "bar": geom_bar,
            "point": geom_point,
            "boxplot": geom_boxplot,
            "jitter": geom_jitter,
            "line": geom_line,
        }

        if use_stat_summary:
            import pandas as pd
            p = p + stat_summary(fun_y=np.mean, geom="col", alpha=0.85, position="dodge")
        else:
            geom_cls = _GEOMS.get(geom_name, geom_col)
            p = p + geom_cls(alpha=0.85, stat="identity")

        # Auto-add error bars when ymin/ymax are in the mapping
        if has_errorbars:
            p = p + geom_errorbar(aes(**error_mapping), width=0.3)

        # ── Facet ──────────────────────────────────────────────────────
        facet_spec: str = config.get("facet", "")
        if facet_spec:
            if "~" in facet_spec and facet_spec.strip().split("~")[0].strip():
                p = p + facet_grid(facet_spec, scales="free_y")
            else:
                var = facet_spec.replace("~", "").strip()
                p = p + facet_wrap(var, scales="free_y")

        # ── Labels ─────────────────────────────────────────────────────
        labels_cfg: dict = config.get("labels", {})
        if labels_cfg:
            p = p + labs(**labels_cfg)

        # ── Theme ──────────────────────────────────────────────────────
        p = p + theme_minimal()
        p = p + theme(
            figure_size=(config.get("width", 8), config.get("height", 5)),
            axis_text_x=element_text(rotation=30, ha="right"),
        )

        scale_cfg: dict = config.get("scales", {})
        if scale_cfg.get("fill") == "brewer":
            p = p + scale_fill_brewer(type="qual", palette="Set2")

        # ── Save ───────────────────────────────────────────────────────
        output_path.parent.mkdir(parents=True, exist_ok=True)
        dpi: int = config.get("dpi", 150)
        p.save(str(output_path), dpi=dpi, verbose=False)

        logger.info("PlotNineStep '%s': saved %s", self.name, output_path)
        return StepOutput(
            data={"output": str(output_path)},
            files=[output_path],
            metadata={"output": str(output_path), "rows": len(df)},
        )
