"""EventsToOtelStep — pipeline step that converts events.jsonl to OTel spans.

Shipped in ``mas-library-standard`` alongside ``MasOtelConverter`` and
``MasOtelPlugin`` because it directly depends on ``MasOtelConverter.replay_file``
to do its work.  Pipeline infrastructure (``PipelineStep``, ``StepOutput``,
``ExecutionContext``) is imported lazily inside ``execute()`` so
``mas-library-standard`` gains no hard dependency on ``mas-lab-bench``.

See ``converter.py`` for the full architecture.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional

from mas.library.standard.lib.observability.otel.converter import (
    OTEL_AVAILABLE,
    MasOtelConverter,
)

logger = logging.getLogger(__name__)


def _get_trace_cache_roots() -> list[Path]:
    """Get trace cache root directories (new location + legacy fallbacks).
    
    Returns list with new unified location first, then old locations for backward compat.
    """
    roots = []
    
    # New unified location (preferred)
    try:
        from mas.runtime.user_config import get_user_config
        user_config = get_user_config()
        roots.append(user_config.cache_dir / "traces")
    except ImportError:
        roots.append(Path("~/.mas/cache/traces").expanduser())
    
    # Legacy fallbacks (for existing data)
    roots.extend([
        Path("~/.mas-lab/data/trace-cache").expanduser(),
        Path("~/.mas/trace-cache").expanduser(),
        Path("~/mas-data/trace-cache").expanduser(),
        Path("~/.mas-lab/trace-cache").expanduser(),
    ])
    
    return roots


_CACHE_ROOTS = _get_trace_cache_roots()


class EventsToOtelStep:
    """Convert ``events.jsonl`` → ``otel_sdk_spans.jsonl`` using MasOtelConverter.

    Duck-typed to match the PipelineStep interface (``type``, ``__init__``,
    ``outputs_exist``, ``execute``).  No inheritance from ``PipelineStep``
    so ``mas-library-standard`` does not depend on ``mas-lab-bench``.

    Config keys::

        output_filename: str   Output file name (default: "otel_sdk_spans.jsonl")
        log_path:        str   Explicit path to events.jsonl.
                               When omitted, the step discovers events.jsonl via
                               dependency outputs or .run_ref indirection.

    Example pipeline YAML::

        run:
          pipeline:
            - name: otel
              type: events_to_otel
              depends_on: [run]
              config:
                output_filename: otel_sdk_spans.jsonl
    """

    type = "events_to_otel"

    def __init__(
        self,
        name: str,
        config: Dict[str, Any],
        depends_on: list | None = None,
        phase: str = "post",
    ) -> None:
        self.name = name
        self.config = config
        self.depends_on = depends_on or []
        self.phase = phase

    def outputs_exist(self, output_dir: Path) -> bool:
        output_filename = self.config.get("output_filename", "otel_sdk_spans.jsonl")
        return (output_dir / "traces" / output_filename).exists()

    def _resolve_events_path(
        self,
        ctx: Any,
        config_base: Optional[Path] = None,
    ) -> Optional[Path]:
        """Resolve events.jsonl from config, dependency outputs, or .run_ref."""
        log_path_str: Optional[str] = self.config.get("log_path")

        # 1. Explicit config path
        if log_path_str:
            candidate = Path(log_path_str).expanduser()
            if not candidate.is_absolute() and config_base:
                candidate = (config_base / candidate).resolve()
            if candidate.exists():
                return candidate

        # 2. Dependency output (trace_path key)
        for dep_name in self.depends_on:
            dep_out = ctx.step_outputs.get(dep_name)
            if dep_out:
                data = dep_out.data if hasattr(dep_out, "data") else dep_out
                for key in ("trace_path", "events_path", "log_path"):
                    trace_str = data.get(key)
                    if trace_str:
                        p = Path(trace_str)
                        if p.is_dir():
                            p = p / "events.jsonl"
                        if p.exists():
                            logger.debug(
                                "Step '%s': found events.jsonl via dep '%s'.%s: %s",
                                self.name, dep_name, key, p,
                            )
                            return p

        # 3. run_dir / traces / events.jsonl  (direct or via .run_ref)
        if hasattr(ctx, "run_dir") and ctx.run_dir:
            run_dir = Path(ctx.run_dir)
            direct = run_dir / "traces" / "events.jsonl"
            if direct.exists():
                return direct
            ref_file = run_dir / ".run_ref"
            if ref_file.exists():
                run_ref = ref_file.read_text().strip()
                for cache_root in _CACHE_ROOTS:
                    candidate = cache_root / run_ref / "traces" / "events.jsonl"
                    if candidate.exists():
                        return candidate

        return None

    async def execute(self, ctx: Any) -> Any:
        from mas.lab.benchmark.pipelines.pipeline import StepOutput  # lazy

        if not OTEL_AVAILABLE:
            raise RuntimeError(
                "EventsToOtelStep: opentelemetry-sdk is not installed.  "
                "Run: uv add opentelemetry-sdk opentelemetry-exporter-otlp-proto-grpc"
            )

        config_base: Optional[Path] = (
            ctx.pipeline.config_path.parent
            if ctx.pipeline is not None and getattr(ctx.pipeline, "config_path", None)
            else None
        )

        events_path = self._resolve_events_path(ctx, config_base)
        if events_path is None:
            raise ValueError(
                f"Step '{self.name}': could not find events.jsonl.  "
                "Provide 'log_path' in config or depend on a step that "
                "exposes 'trace_path' in its StepOutput."
            )

        output_filename: str = self.config.get("output_filename", "otel_sdk_spans.jsonl")
        output_path = events_path.parent / output_filename

        logger.info("Step '%s': replaying %s → %s", self.name, events_path, output_path)

        MasOtelConverter.replay_file(events_path, output_path)

        span_count = 0
        if output_path.exists():
            with open(output_path, encoding="utf-8") as fh:
                span_count = sum(1 for line in fh if line.strip())

        logger.info("Step '%s': wrote %d OTel spans to %s", self.name, span_count, output_path)

        return StepOutput(
            data={
                "otel_spans_path": str(output_path),
                "span_count": span_count,
                "source_events": str(events_path),
            },
        )
