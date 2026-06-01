"""ComputeCIStep — aggregate a tidy CSV over N runs, computing confidence intervals.

Pure data-transform step: reads a ``collect_metrics`` output CSV, groups by
arbitrary columns, and writes a CI summary CSV.  Does not render any figure.

The output CSV is a tidy dataframe with all ``groupby`` columns preserved plus:

    mean      float   per-group mean of *value_col*
    std       float   sample standard deviation (ddof=1)
    n         int     number of non-null observations
    ci_low    float   lower bound of the confidence interval
    ci_high   float   upper bound of the confidence interval
    ci_half   float   half-width of the CI  (ci_high - ci_low) / 2
    ci_method str     method used ("t", "bootstrap", "normal")
    ci_level  float   confidence level (e.g. 0.95)

This output can be consumed directly by ``plotnine`` using ``y: mean``,
``ymin: ci_low``, ``ymax: ci_high`` in the mapping — plotnine will
automatically render error bars when those keys are present.

Statistical methods
-------------------
``t``           Student's t-distribution.  **Default — recommended for n < 30.**
                half-width = t(α/2, df=n-1) × SE,  SE = std / √n
``bootstrap``   Percentile bootstrap (2000 resamples, seed=42).  More accurate
                for skewed distributions.
``normal``      Normal approximation (z × SE).  Use for n ≥ 30 only.

Configuration
-------------
data         str            Path to input CSV (from collect_metrics).
value_col    str            Column to aggregate (default: "value").
metric_col   str            Column that names each metric (default: "metric").
metrics      list[str]      Optional: restrict to these metric values.
groupby      list[str]      Grouping columns (default: ["scenario", "metric"]).
ci_method    str            "t" | "bootstrap" | "normal" (default: "t").
ci_level     float          Confidence level (default: 0.95).
min_runs     int            Warn when a group has fewer runs (default: 2).
output       str            Output CSV path (default: data.parent/ci_summary.csv).

The ``data`` field accepts:

* a file path (CSV, Parquet, or JSON — format auto-detected from extension)
* ``@step-name`` — read the DataFrame from a prior step's in-memory output
  (key ``"df"`` by default)
* ``@step-name:field`` — read a specific named field from a prior step's output

The ``"df"`` key in ``StepOutput.data`` is the canonical in-memory channel.
The optional ``output`` file is a persistence copy for debugging; it is NOT
required by downstream steps — they should use ``@compute-ci`` instead.

Example YAML::

    # Step 1 — compute CI (reusable, format-agnostic)
    - name: compute-ci
      type: compute_ci
      config:
        data: "@collect-metrics"          # in-memory from prior step
        metrics: [goal_success_rate, response_completeness]
        groupby: [scenario, item_group, metric]
        ci_method: t
        ci_level: 0.95
        output: "{output_dir}/ci_summary.csv"   # optional persistence
      depends_on: [collect-metrics]

    # Step 2 — render (reads DataFrame from memory, not from disk)
    - name: ci-figure
      type: plotnine
      config:
        data: "@compute-ci"               # in-memory DataFrame
        mapping:
          x: scenario
          y: mean
          fill: scenario
          ymin: ci_low                    # auto-triggers geom_errorbar
          ymax: ci_high
        geom: col
        facet: "metric ~ item_group"
        labels:
          title: "Mean ± 95% CI across 3 runs"
          y: "MCE score"
        output: "{output_dir}/results/figure-ci.png"
      depends_on: [compute-ci]
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Optional

from mas.lab.benchmark.pipeline.pipeline import PipelineStep, StepOutput
from mas.lab.benchmark.pipeline.steps.data_source import resolve_dataframe, write_dataframe

logger = logging.getLogger(__name__)

_DEFAULT_GROUPBY = ["scenario", "metric"]
_DEFAULT_CI_METHOD = "t"
_DEFAULT_CI_LEVEL = 0.95
_DEFAULT_VALUE_COL = "value"
_DEFAULT_METRIC_COL = "metric"


def compute_ci(
    values,
    method: str = _DEFAULT_CI_METHOD,
    level: float = _DEFAULT_CI_LEVEL,
    n_bootstrap: int = 2000,
) -> tuple[float, float, int, float, float, float]:
    """Return ``(mean, std, n, ci_low, ci_high, ci_half)`` for *values*.

    Parameters
    ----------
    values      : array-like of float values (NaNs are dropped)
    method      : "t" | "bootstrap" | "normal"
    level       : confidence level in [0, 1]
    n_bootstrap : resamples for bootstrap method (ignored otherwise)

    This function is importable by any step that needs CI computation::

        from mas.lab.benchmark.pipeline.steps.compute_ci import compute_ci
    """
    import math
    import numpy as np

    arr = np.asarray(values, dtype=float)
    arr = arr[~np.isnan(arr)]
    n = int(len(arr))
    mean = float(np.mean(arr)) if n > 0 else float("nan")
    std = float(np.std(arr, ddof=1)) if n > 1 else 0.0

    if n == 0:
        nan = float("nan")
        return mean, std, n, nan, nan, nan
    if n == 1:
        return mean, std, n, mean, mean, 0.0

    alpha = 1.0 - level

    if method == "bootstrap":
        rng = np.random.default_rng(seed=42)
        samples = rng.choice(arr, size=(n_bootstrap, n), replace=True)
        boot_means = samples.mean(axis=1)
        ci_low = float(np.percentile(boot_means, 100 * alpha / 2))
        ci_high = float(np.percentile(boot_means, 100 * (1 - alpha / 2)))

    elif method == "normal":
        from scipy.stats import norm
        se = std / math.sqrt(n)
        z = float(norm.ppf(1 - alpha / 2))
        ci_low = mean - z * se
        ci_high = mean + z * se

    else:  # "t" — default
        from scipy.stats import t as t_dist
        se = std / math.sqrt(n)
        t_val = float(t_dist.ppf(1 - alpha / 2, df=n - 1))
        ci_low = mean - t_val * se
        ci_high = mean + t_val * se

    ci_half = (ci_high - ci_low) / 2
    return mean, std, n, float(ci_low), float(ci_high), float(ci_half)


class ComputeCIStep(PipelineStep):
    """Aggregate a tidy CSV over N runs, computing confidence intervals.

    Pure data-transform step — no rendering.  Outputs ``ci_summary.csv``
    which can be fed directly into ``plotnine`` (or any other step).
    """

    type = "compute_ci"

    async def execute(self, ctx: "ExecutionContext") -> StepOutput:
        import pandas as pd

        config = self.config

        # ── Input — file path or @step-name reference ──────────────────
        data_source: str = config.get("data", "")
        if not data_source:
            raise ValueError(f"ComputeCIStep '{self.name}': 'data' required")

        df = resolve_dataframe(data_source, ctx)
        logger.info("ComputeCIStep '%s': loaded %d rows from '%s'", self.name, len(df), data_source)

        # ── Config ─────────────────────────────────────────────────────
        value_col: str = config.get("value_col", _DEFAULT_VALUE_COL)
        metric_col: str = config.get("metric_col", _DEFAULT_METRIC_COL)
        metrics_filter: Optional[List[str]] = config.get("metrics")
        groupby: List[str] = list(config.get("groupby", _DEFAULT_GROUPBY))
        ci_method: str = config.get("ci_method", _DEFAULT_CI_METHOD)
        ci_level: float = float(config.get("ci_level", _DEFAULT_CI_LEVEL))
        min_runs: int = int(config.get("min_runs", 2))

        # ── Filter metrics ─────────────────────────────────────────────
        if metrics_filter and metric_col in df.columns:
            df = df[df[metric_col].isin(metrics_filter)]
            if df.empty:
                raise ValueError(
                    f"ComputeCIStep '{self.name}': no rows remain after filtering "
                    f"metrics={metrics_filter!r} on column '{metric_col}'"
                )

        # ── Validate columns ───────────────────────────────────────────
        missing_cols = [c for c in groupby if c not in df.columns]
        if missing_cols:
            raise ValueError(
                f"ComputeCIStep '{self.name}': groupby columns not in CSV: {missing_cols}"
            )
        if value_col not in df.columns:
            raise ValueError(
                f"ComputeCIStep '{self.name}': value column '{value_col}' not in CSV"
            )

        # ── Aggregate with CI ──────────────────────────────────────────
        rows = []
        for group_keys, group_df in df.groupby(groupby, sort=True):
            if not isinstance(group_keys, tuple):
                group_keys = (group_keys,)
            values = group_df[value_col].dropna()
            n = len(values)
            if n < min_runs:
                logger.warning(
                    "ComputeCIStep '%s': group %s has only %d run(s) — CI may be unreliable",
                    self.name,
                    dict(zip(groupby, group_keys)),
                    n,
                )
            mean, std, n_obs, ci_low, ci_high, ci_half = compute_ci(
                values, method=ci_method, level=ci_level
            )
            row = dict(zip(groupby, group_keys))
            row.update(
                mean=mean,
                std=std,
                n=int(n_obs),
                ci_low=ci_low,
                ci_high=ci_high,
                ci_half=ci_half,
                ci_method=ci_method,
                ci_level=ci_level,
            )
            rows.append(row)

        summary_df = pd.DataFrame(rows)

        # ── Write output (optional persistence) ───────────────────────
        output_raw = config.get("output", "")
        files = []
        if output_raw:
            output_path = Path(output_raw)
            write_dataframe(summary_df, output_path)
            files.append(output_path)
            logger.info(
                "ComputeCIStep '%s': persisted CI summary to %s (%d groups, method=%s, level=%s)",
                self.name, output_path, len(summary_df), ci_method, ci_level,
            )
        else:
            logger.info(
                "ComputeCIStep '%s': %d groups computed (no output path — use @%s in downstream steps)",
                self.name, len(summary_df), self.name,
            )

        return StepOutput(
            data={
                "df": summary_df,          # canonical in-memory key
            },
            files=files,
            metadata={
                "ci_method": ci_method,
                "ci_level": ci_level,
                "groups": len(summary_df),
                "output": str(files[0]) if files else "",
            },
        )
