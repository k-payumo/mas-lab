"""ExportOtelStep — pipeline step that converts benchmark run traces to OTel
spans and optionally pushes them to an OTLP collector.

Storage layout (same as ExtractTrajectoriesStep)::

    output/benchmark/
      {scenario}/
        {item_id}/
          {run}/
            traces/
              events.jsonl          ← input
              otel_spans.jsonl      ← written when destination=json

Config keys::

    runs_dir    str   relative path to the runs/ subdir (default: "runs")
    destination str   json | otlp | mock (default: "json")
    endpoint    str   OTLP HTTP endpoint; required for destination=otlp;
                      defaults to http://localhost:4318 for destination=mock
    service_name str  OTel service.name attribute (default: "agent-runtime")
    dry_run     bool  convert but do not push for destination=otlp/mock
    overwrite   bool  re-export even if output already exists (default: false)
    batch_size  int   spans per HTTP request for destination=otlp/mock (default: 200)

Destinations
------------
* ``json``  — Writes ``traces/otel_spans.jsonl`` next to each ``events.jsonl``.
  No network access required.  Use this as a baseline or for offline analysis.

* ``otlp``  — Pushes each run's spans to the configured OTel collector (e.g.
  the Claris OTel server).  Requires ``endpoint`` to be set in the config or
  via the ``OTEL_EXPORTER_OTLP_ENDPOINT`` environment variable.

* ``mock``  — Same as ``otlp`` but targets the local Docker collector at
  ``http://localhost:4318``.  Start the collector with::

      docker compose -p mas-benchmark-otel \\
          -f infra/docker-compose.otel.yml up -d --wait
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from mas.lab.benchmark.pipelines.pipeline import PipelineStep, StepOutput
from mas.lab.benchmark.pipelines.executor import ExecutionContext

logger = logging.getLogger(__name__)

_MOCK_ENDPOINT = "http://localhost:4318"
_OTLP_ENDPOINT_ENV = "OTEL_EXPORTER_OTLP_ENDPOINT"


class ExportOtelStep(PipelineStep):
    """Convert run traces to OTel spans and route to the configured destination.

    Iterates every run directory under ``{bench_dir}/{runs_dir}/``, finds
    ``traces/events.jsonl``, and exports it.  Already-exported runs are
    skipped unless ``overwrite: true`` is set.
    """

    type = "export_otel"

    async def execute(self, ctx: ExecutionContext) -> StepOutput:
        from mas.lab.telemetry.otlp_push import convert_to_jsonl, push_file

        bench_dir = ctx.output_dir
        runs_dir = self.config.get("runs_dir", "runs")
        destination = self.config.get("destination", "json").lower()
        service_name = self.config.get("service_name", "agent-runtime")
        dry_run = bool(self.config.get("dry_run", False))
        overwrite = bool(self.config.get("overwrite", False))
        batch_size = int(self.config.get("batch_size", 200))

        endpoint = _resolve_endpoint(destination, self.config)

        runs_base = bench_dir / runs_dir
        if not runs_base.is_dir():
            logger.warning("export_otel: runs_dir %s not found — nothing to export", runs_base)
            return StepOutput(metadata={"exported": 0, "skipped": 0, "errors": 0})

        exported = skipped = errors = 0
        output_files: list[Path] = []

        for run_dir in sorted(runs_base.rglob("traces")):
            events_file = run_dir / "events.jsonl"
            if not events_file.exists():
                continue

            if destination == "json":
                out_file = run_dir / "otel_spans.jsonl"
                if out_file.exists() and not overwrite:
                    skipped += 1
                    continue
                result = convert_to_jsonl(events_file, out_file, service_name)
                if result["status"] == "ok":
                    logger.debug("export_otel[json]: %s → %s (%d spans)", events_file, out_file, result["spans"])
                    exported += 1
                    output_files.append(out_file)
                else:
                    logger.error("export_otel[json] failed for %s: %s", events_file, result.get("detail"))
                    errors += 1
            else:
                # otlp or mock — use push_file which auto-detects format
                result = push_file(
                    path=events_file,
                    endpoint=endpoint,
                    service_name=service_name,
                    dry_run=dry_run,
                    batch_size=batch_size,
                )
                if result["status"] in ("ok", "dry-run"):
                    logger.debug(
                        "export_otel[%s]: %s → %s (%d spans, %s)",
                        destination, events_file, endpoint, result["spans"], result["status"],
                    )
                    exported += 1
                else:
                    logger.error(
                        "export_otel[%s] failed for %s: %s",
                        destination, events_file, result.get("detail"),
                    )
                    errors += 1

        summary = {
            "destination": destination,
            "endpoint": endpoint if destination != "json" else "local",
            "exported": exported,
            "skipped": skipped,
            "errors": errors,
            "dry_run": dry_run,
        }
        level = logging.WARNING if errors else logging.INFO
        logger.log(
            level,
            "export_otel done: %d exported, %d skipped, %d errors [destination=%s]",
            exported, skipped, errors, destination,
        )
        return StepOutput(files=output_files, metadata=summary)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _resolve_endpoint(destination: str, config: dict[str, Any]) -> str:
    """Return the OTLP endpoint URL for the given destination."""
    if destination == "json":
        return ""
    if destination == "mock":
        return config.get("endpoint", _MOCK_ENDPOINT)
    # destination == "otlp"
    endpoint = config.get("endpoint", "")
    if not endpoint:
        endpoint = os.environ.get(_OTLP_ENDPOINT_ENV, "")
    if not endpoint:
        raise ValueError(
            "export_otel: destination=otlp requires 'endpoint' in config "
            f"or the {_OTLP_ENDPOINT_ENV} environment variable."
        )
    return endpoint
