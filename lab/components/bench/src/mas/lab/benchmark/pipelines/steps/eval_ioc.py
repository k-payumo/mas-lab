"""EvalIoCStep — IoC cognitive-challenge scoring as a benchmark pipeline step.

Runs IoCEvalPlugin on a trace log produced by a preceding MAS run step and
writes per-challenge scores to ``ioc_scores.json``.

Configuration
-------------
log_path        str   Path to the JSONL or OTel trace file.
                      May reference a preceding step output:
                        "@run_baseline.trace_log"  (resolved from step data)
source          str   "jsonl" | "otel" | "auto" (default: auto)
overlay         str   Display label for the run (e.g. "baseline", "full").
fixture_path    str   Optional: path to incident fixture YAML for C2 calibration.

Step output
-----------
data:
  metrics      dict   {metric_name: MetricValue}
  scores       dict   {metric_name: float}   (plain values, easy to plot)
  overlay      str    Display label
files:
  ioc_scores.json

Dependency protocol
-------------------
A preceding step can pass the trace log path by including in its StepOutput.data:
  ``{"trace_log": "/path/to/traces/events.jsonl"}``
EvalIoCStep checks all dependencies for this key before falling back to the
``log_path`` config key.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

from mas.lab.benchmark.pipelines.pipeline import PipelineStep, StepOutput
from mas.lab.benchmark.pipelines.executor import ExecutionContext
from mas.lab.eval_ioc_runner import run_ioc_eval, format_ioc_table

logger = logging.getLogger(__name__)


class EvalIoCStep(PipelineStep):
    """Score a MAS run trace against the 7 IoC cognitive challenges.

    Reads a JSONL or OTel trace file, runs IoCEvalPlugin, and writes
    per-challenge scores to ioc_scores.json.
    """

    type = "eval_ioc"

    async def execute(self, ctx: ExecutionContext) -> StepOutput:
        config = self.config
        output_dir = ctx.get_step_output_dir(self.name)
        output_dir.mkdir(parents=True, exist_ok=True)

        # ----------------------------------------------------------------
        # Resolve log path — from dependency output or config
        # ----------------------------------------------------------------
        log_path: Optional[Path] = None

        for dep_name in self.depends_on:
            dep_out = ctx.step_outputs.get(dep_name)
            if dep_out and "trace_log" in dep_out.data:
                log_path = Path(dep_out.data["trace_log"])
                logger.info(f"EvalIoCStep '{self.name}': trace_log from step '{dep_name}'")
                break

        if log_path is None:
            raw = config.get("log_path")
            if not raw:
                raise ValueError(
                    f"EvalIoCStep '{self.name}': no log_path in config and no dependency "
                    "provided a trace_log."
                )
            log_path = Path(raw)
            if not log_path.is_absolute() and ctx.pipeline.config_path:
                log_path = ctx.pipeline.config_path.parent / log_path

        if not log_path.exists():
            raise FileNotFoundError(
                f"EvalIoCStep '{self.name}': trace log not found: {log_path}"
            )

        # ----------------------------------------------------------------
        # Resolve fixture path (relative to pipeline YAML)
        # ----------------------------------------------------------------
        fixture_path: Optional[Path] = None
        fixture_raw = config.get("fixture_path")
        if fixture_raw:
            fixture_path = Path(fixture_raw)
            if not fixture_path.is_absolute() and ctx.pipeline.config_path:
                fixture_path = ctx.pipeline.config_path.parent / fixture_path

        # ----------------------------------------------------------------
        # Run via shared eval brick
        # ----------------------------------------------------------------
        logger.info(f"EvalIoCStep '{self.name}': scoring {log_path}")

        # Optional search_from: anchor directory for IoCEvalPlugin discovery.
        # Set this to the directory containing mas.yaml / evaluations/ when the
        # pipeline is not run from inside that directory.
        search_from_raw = config.get("search_from")
        search_from = None
        if search_from_raw:
            search_from = Path(search_from_raw)
            if not search_from.is_absolute() and ctx.pipeline.config_path:
                search_from = (ctx.pipeline.config_path.parent / search_from).resolve()

        result = run_ioc_eval(
            log_path,
            source=config.get("source", "auto"),
            fixture_path=fixture_path,
            plugin_config=config.get("plugin_config"),
            overlay=config.get("overlay", ""),
            search_from=search_from,
        )
        metrics = result.metrics
        scores = result.scores
        details = result.details
        overlay = result.overlay

        result_data = {
            "overlay": overlay,
            "log_path": str(log_path),
            "source": result.source,
            "scores": scores,
            "details": details,
        }

        scores_file = output_dir / "ioc_scores.json"
        scores_file.write_text(json.dumps(result_data, indent=2))

        # Pretty-print via shared formatter
        print(f"\n[eval_ioc] {overlay}")
        print(format_ioc_table(result))

        return StepOutput(
            data={"metrics": metrics, "scores": scores, "overlay": overlay},
            files=[scores_file],
            metadata={"overlay": overlay, "log_path": str(log_path), "scores": scores},
        )

    def outputs_exist(self, output_dir: Path) -> bool:
        """Return True if ioc_scores.json already exists (enables caching)."""
        step_output_dir = output_dir / "data" / self.name
        return (step_output_dir / "ioc_scores.json").exists()
