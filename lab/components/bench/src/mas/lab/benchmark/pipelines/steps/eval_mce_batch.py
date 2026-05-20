"""EvalMceBatchStep \u2014 MCE session metrics for all runs in a directory tree.

For every ``item*/r*/traces/events.jsonl`` found under ``runs_dir``,
compute all (or a subset of) MCE LLM-as-judge session metrics and write
a standalone ``item*/r*/metrics.json`` artefact in place.

``metrics.json`` is intentionally placed **next to** ``run_info.json``
(not in the pipeline\u2019s output directory) so it travels with
the run and is available to downstream analysis scripts.

Configuration
-------------
runs_dir       str           Path to the runs root
                             (e.g. ``output/01-semantic-grouping/baseline/``).
                             Relative paths are resolved from the pipeline
                             YAML\u2019s directory.
response_agent str           agent_id whose last ``execution_end`` is the
                             final session response.
                             Default: ``null`` — auto-detected from the trace
                             (root ``execution_start`` agent_id).
metrics        list[str]     MCE metric ids to compute.
                             Default: all four session-level metrics
                             (goal_success_rate, groundedness,
                             response_completeness, task_delegation).
overwrite      bool          Re-compute runs that already have metrics.json.
                             Default: ``false``.
validate       bool          Validate each metrics.json against its JSON
                             schema before writing.  Default: ``true``.

Step output
-----------
data:
  total          int   Runs discovered.
  computed       int   metrics.json files written.
  skipped        int   Runs skipped (metrics.json exists + overwrite=false).
  errors         int   Runs that failed.
files:
  (none \u2014 artefacts are written in-place next to run_info.json)
"""
from __future__ import annotations

import asyncio
import functools
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from mas.lab.benchmark.pipelines.pipeline import PipelineStep, StepOutput
from mas.lab.benchmark.pipelines.executor import ExecutionContext

logger = logging.getLogger(__name__)


class EvalMceBatchStep(PipelineStep):
    """Compute MCE session metrics for every run in a directory tree.

    Writes a standalone ``metrics.json`` artefact per run folder.
    """

    type = "eval_mce_batch"

    async def execute(self, ctx: ExecutionContext) -> StepOutput:
        from mas.lab.eval.mce.runner import (
            ALL_SESSION_METRICS,
            build_metrics_document,
            compute_session_metrics,
            install_openai_llm_service,
        )

        config = self.config

        # ----------------------------------------------------------------
        # Resolve runs_dir
        # ----------------------------------------------------------------
        runs_dir_raw: Optional[str] = config.get("runs_dir")
        if not runs_dir_raw:
            raise ValueError(
                f"EvalMceBatchStep '{self.name}': 'runs_dir' is required in config."
            )
        runs_dir = Path(runs_dir_raw)
        if not runs_dir.is_absolute() and ctx.pipeline.config_path:
            runs_dir = (ctx.pipeline.config_path.parent / runs_dir).resolve()

        if not runs_dir.exists():
            raise FileNotFoundError(
                f"EvalMceBatchStep '{self.name}': runs_dir not found: {runs_dir}"
            )

        # ----------------------------------------------------------------
        # Config
        # ----------------------------------------------------------------
        response_agent: Optional[str] = config.get("response_agent") or None
        metric_names: List[str] = config.get("metrics") or ALL_SESSION_METRICS
        overwrite: bool = bool(config.get("overwrite", False))
        do_validate: bool = bool(config.get("validate", True))
        max_workers: int = int(config.get("max_workers", 4))

        # ----------------------------------------------------------------
        # Install MCE LLM service (once per process)
        # ----------------------------------------------------------------
        install_openai_llm_service()

        # ----------------------------------------------------------------
        # Load JSON schema for validation
        # ----------------------------------------------------------------
        schema = _load_metrics_schema() if do_validate else None

        # ----------------------------------------------------------------
        # Discover runs (recursive: works both with per-scenario runs_dir and
        # with the experiment output root containing multiple scenario dirs)
        # ----------------------------------------------------------------
        trace_paths = sorted(runs_dir.glob("**/item*/r*/traces/events.jsonl"))
        if not trace_paths:
            logger.warning(
                "EvalMceBatchStep '%s': no traces found under %s", self.name, runs_dir
            )

        total    = len(trace_paths)
        computed = 0
        skipped  = 0
        errors   = 0

        logger.info(
            "EvalMceBatchStep '%s': %d runs in %s — metrics: %s (max_workers=%d)",
            self.name, total, runs_dir, metric_names, max_workers,
        )

        # ------------------------------------------------------------------
        # Split into already-done (skip) vs to-compute
        # ------------------------------------------------------------------
        todo: List[Path] = []
        for trace_path in trace_paths:
            metrics_file = trace_path.parent.parent / "metrics.json"
            if metrics_file.exists() and not overwrite:
                skipped += 1
            else:
                todo.append(trace_path)

        # ------------------------------------------------------------------
        # Process pending runs concurrently via ThreadPoolExecutor
        # compute_session_metrics is synchronous (LLM HTTP calls) so we
        # offload each run to a thread and gather results with a semaphore.
        # ------------------------------------------------------------------
        loop = asyncio.get_event_loop()
        semaphore = asyncio.Semaphore(max_workers)

        async def _process_one(trace_path: Path) -> Tuple[int, int]:  # (computed, errors)
            run_folder = trace_path.parent.parent
            metrics_file = run_folder / "metrics.json"
            try:
                item_dir  = run_folder.parent
                rel_parts = run_folder.relative_to(runs_dir).parts
                # Nested layout: {scenario}/item{id}/r{N}  → rel_parts has ≥3 parts
                # Flat layout:   item{id}/r{N}             → rel_parts has 2 parts
                if len(rel_parts) >= 3:
                    scenario    = rel_parts[0]
                    item_id_raw = rel_parts[1]
                else:
                    scenario    = runs_dir.name
                    item_id_raw = item_dir.name
                item_id = item_id_raw.replace("item", "") if item_id_raw.startswith("item") else item_id_raw
            except Exception:
                item_id  = run_folder.parent.name
                scenario = runs_dir.name

            async with semaphore:
                try:
                    fn = functools.partial(
                        compute_session_metrics,
                        trace_path,
                        metric_names,
                        response_agent_id=response_agent,
                    )
                    session_scores = await loop.run_in_executor(None, fn)
                    doc = build_metrics_document(
                        item_id=item_id,
                        scenario=scenario,
                        session_scores=session_scores,
                    )
                    if schema is not None:
                        _validate_document(doc, schema, trace_path)
                    metrics_file.write_text(
                        json.dumps(doc, indent=2, ensure_ascii=False),
                        encoding="utf-8",
                    )
                    logger.debug("Written %s", metrics_file)
                    return 1, 0
                except Exception as exc:
                    logger.error("EvalMceBatchStep: failed on %s — %s", trace_path, exc)
                    return 0, 1

        if todo:
            results = await asyncio.gather(*[_process_one(p) for p in todo])
            for c, e in results:
                computed += c
                errors   += e

        summary = {
            "total":    total,
            "computed": computed,
            "skipped":  skipped,
            "errors":   errors,
        }
        logger.info(
            "EvalMceBatchStep '%s' done — %s", self.name, summary
        )

        return StepOutput(
            data=summary,
            files=[],
            metadata={"runs_dir": str(runs_dir), **summary},
        )

    def outputs_exist(self, output_dir: Path) -> bool:
        """Caching not supported for batch steps (always re-check via overwrite flag)."""
        return False


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

def _load_metrics_schema() -> Optional[Dict[str, Any]]:
    """Load the JSON schema for metrics.json artefacts."""
    schema_path = (
        Path(__file__).parent.parent.parent.parent  # mas.lab package root
        / "manifests" / "schema" / "artefacts" / "metrics.schema.json"
    )
    if not schema_path.exists():
        logger.debug("metrics.schema.json not found at %s — skipping validation", schema_path)
        return None
    try:
        return json.loads(schema_path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Could not load metrics schema: %s", exc)
        return None


def _validate_document(doc: Dict[str, Any], schema: Dict[str, Any], trace_path: Path) -> None:
    """Validate *doc* against *schema* using jsonschema (soft failure)."""
    try:
        import jsonschema
        jsonschema.validate(doc, schema)
    except ImportError:
        pass  # jsonschema not installed — skip silently
    except Exception as exc:
        logger.warning("metrics.json validation failed for %s: %s", trace_path, exc)
