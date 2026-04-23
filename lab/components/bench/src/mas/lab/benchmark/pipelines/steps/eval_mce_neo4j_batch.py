"""EvalMceNeo4jBatchStep — compute MCE metrics for sessions stored in Neo4j.

Unlike ``eval_mce_batch`` (which reads local ``events.jsonl`` files), this
step works entirely through the Neo4j knowledge graph:
- reads session data via ``Neo4jGraphProvider``
- uses the full ``MetricEngine`` pipeline (topological scheduler, KG cache)
- writes ``hasMetric`` relationships back to Neo4j via ``KnowledgeGraphCache``

The upstream step (e.g. ``list_neo4j_sessions``) must provide a
``session_ids`` list in its output.

Configuration
-------------
sessions_from  str          Name of the upstream step that produced
                            ``session_ids``.  Default: first item in
                            ``depends_on``.
metrics        list[str]    MCE metric ids / ontology class names to compute.
                            Example: [Duration, Cost, GoalSuccessRate,
                            Groundedness, ToolUtilizationAccuracy,
                            TaskDelegationAccuracy]
concurrency    int          Max parallel ``compute_session`` calls.  Default 4.
overwrite      bool         If ``true``, recompute even when ``hasMetric``
                            already exists (sets no_cache_read=True).
                            Default ``false``.
data_source    str          Data provider for session traces.
                            ``"neo4j"`` (default) — Neo4jGraphProvider.
                            ``"legacy"``           — LegacyApiProvider (ClickHouse
                            telemetry-hub, port 8081).  Use only when traces
                            are NOT stored in Neo4j.
flush_every    int          Checkpoint flush interval: flush to Neo4j every N
                            buffered results (0 = final bulk flush only).
                            Default: 5 × concurrency.
runs_dir       str          Directory for per-session metrics artefacts (local
                            cache shared across re-runs).
                            Default: ``{output_dir}/runs/`` (stable for the same
                            pipeline.yaml across all executions).
                            Mirrors benchmark run artefact structure exactly:
                            ``runs/{session_id}/metrics.json``.
                            Read on startup as first-priority cache to avoid
                            recomputing sessions already evaluated.

Step output
-----------
data:
  total       int   Sessions attempted.
  computed    int   Sessions where metrics were written.
  skipped     int   Sessions skipped (already had metrics and overwrite=false).
  errors      int   Sessions that raised an exception.
  results     list  Per-session outcome dicts.
files:
  data/eval-mce/metrics.json     Per-session summary {session_id → [metric dicts]}.
  runs/{session_id}/metrics.json One file per session; all computed metrics inside.
"""
from __future__ import annotations

import asyncio
import json
import logging
import pathlib
from typing import Any, Dict, List, Optional

from mas.lab.benchmark.pipelines.pipeline import BatchPipelineStep, StepOutput
from mas.lab.benchmark.pipelines.executor import ExecutionContext

logger = logging.getLogger(__name__)


class EvalMceNeo4jBatchStep(BatchPipelineStep):
    """Compute MCE metrics for every session ID, writing results to Neo4j."""

    type = "eval_mce_neo4j_batch"

    # ------------------------------------------------------------------ #
    # Internal engine state — initialised once per execute() call         #
    # ------------------------------------------------------------------ #
    _engine: Any = None
    _cache_mgr: Any = None
    _jsonl_cache: Any = None
    _overwrite: bool = False

    # ------------------------------------------------------------------ #
    # BatchPipelineStep hooks                                              #
    # ------------------------------------------------------------------ #

    def _get_items(self, ctx: ExecutionContext) -> List[str]:
        """Return the list of session IDs from the upstream step."""
        config = self.config

        # Determine which upstream step holds the session list
        source_step: Optional[str] = config.get("sessions_from")
        if not source_step:
            if not self.depends_on:
                raise ValueError(
                    f"EvalMceNeo4jBatchStep '{self.name}': no 'sessions_from' "
                    "config and no depends_on steps."
                )
            source_step = self.depends_on[0]

        dep_data = ctx.get_dependency_output(source_step)
        session_ids: List[str] = dep_data.get("session_ids", [])

        if not session_ids:
            logger.warning(
                "EvalMceNeo4jBatchStep '%s': upstream step '%s' returned "
                "no session_ids — nothing to compute.",
                self.name,
                source_step,
            )

        return session_ids

    async def process_one(self, item: str, ctx: ExecutionContext) -> StepOutput:
        """Compute MCE metrics for a single session ID.

        Uses the engine initialised in :meth:`execute`.
        """
        session_id = item
        engine = self._engine

        if ctx.dry_run:
            logger.info("[dry-run] Would compute metrics for session %s", session_id)
            return StepOutput(
                data={"session_id": session_id, "status": "dry_run"},
                files=[],
                metadata={},
            )

        try:
            loop = asyncio.get_event_loop()
            results = await loop.run_in_executor(
                None,
                lambda: engine.compute_session(session_id),
            )
            n_metrics = len(results) if results else 0
            logger.debug(
                "Session %s: computed %d metric(s)", session_id, n_metrics
            )
            metric_dicts = [
                {
                    "metric_id":  r.metric_id,
                    "score":      getattr(r, "score", None) if getattr(r, "score", None) is not None else getattr(r, "value", None),
                    "reasoning":  getattr(r, "reasoning", ""),
                    "error":      getattr(r, "error", None),
                }
                for r in (results or [])
            ]
            return StepOutput(
                data={
                    "session_id":      session_id,
                    "status":          "computed",
                    "metrics_written": n_metrics,
                    "metrics":         metric_dicts,
                },
                files=[],
                metadata={},
            )
        except Exception as exc:
            logger.error("Session %s: error — %s", session_id, exc)
            return StepOutput(
                data={"session_id": session_id, "status": "error", "error": str(exc)},
                files=[],
                metadata={"error": str(exc)},
            )

    def _merge_results(
        self,
        items: List[str],
        results: List[StepOutput],
        ctx: ExecutionContext,
    ) -> StepOutput:
        """Aggregate per-session results into a summary."""
        computed = sum(1 for r in results if r.data.get("status") == "computed")
        skipped  = sum(1 for r in results if r.data.get("status") == "skipped")
        errors   = sum(1 for r in results if r.data.get("status") == "error")
        dry_runs = sum(1 for r in results if r.data.get("status") == "dry_run")

        return StepOutput(
            data={
                "total":    len(items),
                "computed": computed,
                "skipped":  skipped,
                "errors":   errors,
                "dry_runs": dry_runs,
                "results":  [r.data for r in results],
            },
            files=[],
            metadata={"item_count": len(items)},
        )

    # ------------------------------------------------------------------ #
    # Override execute() for engine setup + progress reporting            #
    # ------------------------------------------------------------------ #

    async def execute(self, ctx: ExecutionContext) -> StepOutput:
        """Fan-out with engine setup and live progress reporting."""
        from mce.cli.helpers.compute_setup import (
            setup_data_provider,
            setup_cache_manager,
            setup_engine,
            select_and_resolve_metrics,
        )

        config = self.config
        overwrite: bool = bool(config.get("overwrite", False))
        metric_names: List[str] = config.get("metrics") or []
        concurrency: int = int(config.get("concurrency", 4))
        data_source: str = str(config.get("data_source", "neo4j")).lower()
        flush_every: int = int(config.get("flush_every", 5 * concurrency))
        # runs_dir: stable per-session local cache, shared across re-runs.
        # Defaults to {output_dir}/runs/ — same path for all runs of this pipeline.
        _runs_dir_cfg: Optional[str] = config.get("runs_dir")
        runs_dir: pathlib.Path = (
            pathlib.Path(_runs_dir_cfg).expanduser()
            if _runs_dir_cfg
            else ctx.output_dir / "runs"
        )

        if ctx.dry_run:
            logger.info("[dry-run] EvalMceNeo4jBatchStep skipping engine init")
        else:
            # --- One-time engine setup ---
            provider  = setup_data_provider(legacy=(data_source == "legacy"))
            cache_mgr = setup_cache_manager(
                provider,
                no_cache_read=overwrite,
                no_cache_write=False,
                flush_every=flush_every,
            )
            # Wire local session cache as first backend (checked before KG).
            # read_enabled=False when overwrite=True (force recompute).
            from mce.engine.caching import SessionMetricsCache  # lazy import
            session_cache = SessionMetricsCache(
                runs_dir,
                read_enabled=not overwrite,
                write_enabled=True,
            )
            cache_mgr.backends.insert(0, session_cache)
            # Expose for use in prefetch backfill below
            self._jsonl_cache = session_cache
            logger.info(
                "[CACHE] SessionMetricsCache: %d entries pre-loaded, dir=%s",
                len(session_cache._data), runs_dir,
            )
            engine = setup_engine(provider, cache_mgr)

            # Register requested metrics (with auto-dependency resolution)
            if metric_names:
                selected, err = select_and_resolve_metrics(metric_names, log_info=True)
                if err:
                    raise ValueError(
                        f"EvalMceNeo4jBatchStep '{self.name}': {err}"
                    )
                for metric in selected:
                    engine.register_metric(metric)
            else:
                # Register all default metrics
                _, err = select_and_resolve_metrics([], compute_all=True, log_info=True)
                from mce.core.registry import get_default_metrics
                for metric in get_default_metrics():
                    engine.register_metric(metric)

            self._engine = engine
            self._cache_mgr = cache_mgr

        self._overwrite = overwrite

        # --- Fan-out with progress ---
        items = self._get_items(ctx)
        total = len(items)
        done = 0
        errors = 0

        def _emit(status: str, session_id: str, extra: Optional[Dict] = None):
            if hasattr(ctx, "emit_progress"):
                payload: Dict[str, Any] = {
                    "type":       "fanout_progress",
                    "step":       self.name,
                    "total":      total,
                    "done":       done,
                    "errors":     errors,
                    "last_item":  session_id,
                    "last_status": status,
                }
                if extra:
                    payload.update(extra)
                ctx.emit_progress(payload)

        # Emit start
        _emit("start", "", {})

        if total == 0:
            return self._merge_results([], [], ctx)

        # --- Batch prefetch + deferred flush ---
        # One Neo4j UNWIND per metric_id across ALL sessions (vs N×M individual
        # queries), then one bulk save_metrics() for the entire batch.
        if not ctx.dry_run and self._engine is not None and self._cache_mgr is not None:
            metric_ids = [m.metric_id for m in self._engine._all_metrics]
            prefetch_items = [(sid, mid) for sid in items for mid in metric_ids]
            if prefetch_items and hasattr(self._cache_mgr, 'prefetch'):
                logger.info(
                    "[BATCH] Prefetching %d (session, metric) pairs (%d sessions × %d metrics)",
                    len(prefetch_items), len(items), len(metric_ids),
                )
                self._cache_mgr.prefetch(prefetch_items)
            # Backfill jsonl from KG prefetch hits (entries in KG but not yet
            # in local jsonl files).  Free — no LLM calls, runs once.
            _jc = getattr(self, '_jsonl_cache', None)
            _kg = next(
                (b for b in self._cache_mgr.backends if hasattr(b, '_prefetch')),
                None,
            ) if self._cache_mgr else None
            if _jc and _kg and hasattr(_jc, 'backfill_from_kg') and _kg._prefetch:
                _jc.backfill_from_kg(_kg._prefetch)
            # Defer per-session flushes; one bulk flush happens in the finally.
            self._engine._defer_flush = True

        sem = asyncio.Semaphore(concurrency)

        async def _bounded(session_id: str) -> StepOutput:
            nonlocal done, errors
            async with sem:
                result = await self.process_one(session_id, ctx)
                done += 1
                if result.data.get("status") == "error":
                    errors += 1
                _emit(result.data.get("status", "unknown"), session_id)
                return result

        try:
            results = list(await asyncio.gather(*[_bounded(sid) for sid in items]))
        finally:
            # Always restore the engine and flush — even if gather raised.
            if not ctx.dry_run and self._engine is not None:
                self._engine._defer_flush = False
                if self._cache_mgr is not None and hasattr(self._cache_mgr, 'flush'):
                    logger.info("[BATCH] Flushing all buffered metric results to Neo4j...")
                    self._cache_mgr.flush()

        # Final progress event
        _emit("done", "", {})

        # --- Write metrics.json summary to step output dir ---
        metrics_json_path: Optional[str] = None
        if not ctx.dry_run and results:
            try:
                out_dir = pathlib.Path(ctx.get_step_output_dir(self.name))
                out_dir.mkdir(parents=True, exist_ok=True)
                metrics_path = out_dir / "metrics.json"
                payload = {
                    r.data["session_id"]: r.data.get("metrics", [])
                    for r in results
                    if r.data.get("session_id") and r.data.get("metrics")
                }
                with open(metrics_path, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, indent=2, default=str)
                metrics_json_path = str(metrics_path)
                logger.info("[OUTPUT] metrics.json written (%d sessions): %s", len(payload), metrics_path)
            except Exception as exc:
                logger.warning("Could not write metrics.json: %s", exc)

        summary = self._merge_results(items, results, ctx)
        if metrics_json_path:
            summary.files.append(metrics_json_path)
        # Report runs dir in files list (one metrics.json per session inside)
        if not ctx.dry_run and runs_dir.exists():
            n_sessions = sum(1 for _ in runs_dir.glob("*/metrics.json"))
            if n_sessions:
                summary.files.append(str(runs_dir))
                logger.info("[OUTPUT] %d session metrics.json in: %s", n_sessions, runs_dir)
        return summary
