"""
PlotStep — declarative plot pipeline step.

Uses the plot library (``plot_lib.py``) for YAML-spec–driven rendering.  Falls
back to the legacy ``ResultVisualizer`` for the four original plot types when no
``spec`` key is provided.

Config
------
spec : str
    Name of a plot spec in ``plot_library/`` (e.g. ``ioc_radar``).
    If omitted the legacy ``type`` / ``params`` path is used.

data_key : str
    Override the data key defined in the spec.  Useful when the same spec
    is wired to different upstream steps.

params : dict
    Deep-merged into the spec before rendering.  Can override title, marks,
    aesthetics, layout, output, etc.

filename : str
    Override the output filename.

Legacy config (when ``spec`` is absent)
----------------------------------------
type : str
    One of ``latency_distribution``, ``success_rate``, ``pattern_comparison``,
    ``pareto_frontier``.
params : dict
    Forwarded to the matching ``ResultVisualizer`` method.

Example YAML
-----------
.. code-block:: yaml

    - name: radar
      type: plot
      depends_on: [annotate]
      config:
        spec: ioc_radar
        params:
          title: "SRE-Triage IoC radar"

    - name: shapley-chart
      type: plot
      depends_on: [shapley]
      config:
        spec: shapley_bars

    - name: gantt
      type: plot
      depends_on: [normalize]
      config:
        spec: trajectory_gantt
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional

from mas.lab.benchmark.pipelines.pipeline import PipelineStep, StepOutput
from mas.lab.benchmark.pipelines.executor import ExecutionContext

logger = logging.getLogger(__name__)


class PlotStep(PipelineStep):
    """Generate a visualisation from upstream step data.

    Supports both the declarative plot-library path (``config.spec``) and the
    legacy ``ResultVisualizer`` path (``config.type``).
    """

    type = "plot"

    async def execute(self, ctx: ExecutionContext) -> StepOutput:
        config = self.config
        spec_name: Optional[str] = config.get("spec")

        if spec_name:
            return await self._execute_spec(spec_name, config, ctx)
        else:
            return await self._execute_legacy(config, ctx)

    # ------------------------------------------------------------------
    # Declarative path
    # ------------------------------------------------------------------

    async def _execute_spec(
        self,
        spec_name: str,
        config: Dict[str, Any],
        ctx: ExecutionContext,
    ) -> StepOutput:
        from mas.lab.benchmark.pipelines.steps.plot_lib import PlotRegistry, render_plot

        # Load and apply overrides
        spec = PlotRegistry.load(spec_name)
        params = config.get("params", {})
        if params:
            spec = spec.override(params)

        # Override data_key if provided
        data_key_override = config.get("data_key")
        if data_key_override:
            spec.data["key"] = data_key_override

        # Gather data from the first dependency that has something useful
        data: Any = None
        for dep_name in self.depends_on:
            dep_out = ctx.step_outputs.get(dep_name)
            if dep_out and dep_out.data:
                data = dep_out.data
                logger.info(
                    "Step '%s': using data from dependency '%s'",
                    self.name, dep_name,
                )
                break

        if data is None:
            logger.warning(
                "Step '%s': no dependency data found — rendering with empty dataset",
                self.name,
            )
            data = {}

        output_dir = ctx.output_dir / "plots"
        filename   = config.get("filename")

        output_file = render_plot(spec, data, output_dir, filename=filename)

        return StepOutput(
            data={"plot_path": str(output_file)},
            files=[output_file],
            metadata={
                "spec":      spec_name,
                "plot_type": spec.plot_type,
                "title":     spec.title,
            },
        )

    # ------------------------------------------------------------------
    # Legacy path (ResultVisualizer)
    # ------------------------------------------------------------------

    async def _execute_legacy(
        self,
        config: Dict[str, Any],
        ctx: ExecutionContext,
    ) -> StepOutput:
        # Find analysis dependency with a dataframe
        df = None
        analysis_step = None
        for dep_name in self.depends_on:
            dep_output = ctx.step_outputs.get(dep_name)
            if dep_output and "dataframe" in dep_output.data:
                df = dep_output.data["dataframe"]
                analysis_step = dep_name
                break

        if df is None or df.empty:
            raise ValueError(
                f"Step '{self.name}': No dataframe found in dependencies "
                "(legacy path requires a dependency with 'dataframe' key)"
            )

        logger.info(
            "Step '%s': legacy visualizer using data from '%s' (%d rows)",
            self.name, analysis_step, len(df),
        )

        output_dir = ctx.output_dir / "plots"
        output_dir.mkdir(parents=True, exist_ok=True)

        try:
            from mas.lab.benchmark import ResultVisualizer
            visualizer = ResultVisualizer(output_dir)
        except ImportError as e:
            logger.warning("ResultVisualizer not available: %s", e)
            placeholder = output_dir / f"{self.name}.txt"
            placeholder.write_text(f"Plot: {config.get('type', '?')}\n")
            return StepOutput(
                data={},
                files=[placeholder],
                metadata={"plot_type": config.get("type"), "placeholder": True},
            )

        plot_type = config["type"]
        params    = config.get("params", {})
        _LEGACY_METHODS = {
            "latency_distribution": "plot_latency_distribution",
            "success_rate":         "plot_success_rate",
            "pattern_comparison":   "plot_pattern_comparison",
            "pareto_frontier":      "plot_pareto_frontier",
        }
        method_name = _LEGACY_METHODS.get(plot_type)
        if not method_name:
            raise ValueError(
                f"Step '{self.name}': unknown plot type '{plot_type}'.  "
                f"Use config.spec for declarative plots.  "
                f"Legacy types: {list(_LEGACY_METHODS)}"
            )

        output_file = getattr(visualizer, method_name)(df, **params)
        logger.info("Generated legacy plot: %s", output_file)

        return StepOutput(
            data={},
            files=[output_file],
            metadata={"plot_type": plot_type, "rows_plotted": len(df)},
        )

    def outputs_exist(self, output_dir: Path) -> bool:
        plot_dir = output_dir / "plots"
        if not plot_dir.exists():
            return False
        return len(list(plot_dir.glob(f"{self.name}.*"))) > 0
