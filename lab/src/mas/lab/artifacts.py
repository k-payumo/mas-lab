"""mas-lab artifact types.

Artifacts are typed data containers passed between
:class:`~mas.lab.processor.Processor` instances in a pipeline.

Currently defined:

- :class:`Artifact`       — abstract base
- :class:`Trajectory`     — raw / annotated MAS execution trace
- :class:`PlotFile`       — rendered visualisation (HTML / SVG / PNG …)
- :class:`SessionMetrics` — per-run metric scores (metrics.json)

File-level artifact type registry
----------------------------------
:data:`FILE_ARTIFACT_TYPES` maps file extensions / names to a
``FileArtifactType`` descriptor.  Use :func:`classify_file` to look up
a file by :class:`~pathlib.Path`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# File-level artifact type registry
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FileArtifactType:
    """Descriptor for a file-based artifact type.

    Attributes
    ----------
    abbrev      : Short tag shown in ``show -r`` brackets, e.g. ``CSV``.
    label       : Human-readable full name, e.g. ``Tabular results (CSV)``.
    description : One-sentence explanation of what this artifact contains.
    extensions  : File extensions (without leading dot) that match this type.
    exact_names : Exact filenames that take priority over extension matching.
    produced_by : Step types that typically produce this artifact.
    """

    abbrev:      str
    label:       str
    description: str
    extensions:  tuple[str, ...]  = ()
    exact_names: tuple[str, ...]  = ()
    produced_by: tuple[str, ...]  = ()


# Ordered — first match wins when using classify_file()
FILE_ARTIFACT_TYPES: list[FileArtifactType] = [
    FileArtifactType(
        abbrev      = "CSV",
        label       = "Tabular results (CSV)",
        description = "Comma-separated values table aggregating per-run metrics across all scenarios and items.",
        exact_names = ("results.csv",),
        produced_by = ("collect_metrics",),
    ),
    FileArtifactType(
        abbrev      = "CSV",
        label       = "Tabular data (CSV)",
        description = "Comma-separated values table.",
        extensions  = ("csv",),
        produced_by = ("collect_metrics", "to_dataframe", "join_dataframe"),
    ),
    FileArtifactType(
        abbrev      = "PNG",
        label       = "Figure (PNG)",
        description = "Raster plot image rendered by the pipeline figure step.",
        extensions  = ("png",),
        produced_by = ("plotnine", "metrics_comparison_plot"),
    ),
    FileArtifactType(
        abbrev      = "SVG",
        label       = "Figure (SVG)",
        description = "Vector plot image rendered by the pipeline figure step.",
        extensions  = ("svg",),
        produced_by = ("plotnine",),
    ),
    FileArtifactType(
        abbrev      = "HTML",
        label       = "Interactive report (HTML)",
        description = "Browser-viewable interactive visualisation or report.",
        extensions  = ("html",),
        produced_by = ("multilevel_trajectory_plotter",),
    ),
    FileArtifactType(
        abbrev      = "Metrics",
        label       = "Session metrics (JSON)",
        description = "Per-run metric scores written by the eval step (metrics.json).",
        exact_names = ("metrics.json",),
        produced_by = ("eval_mce", "eval_mce_batch", "eval_batch"),
    ),
    FileArtifactType(
        abbrev      = "RunInfo",
        label       = "Run info (JSON)",
        description = "Execution metadata for a single MAS run (scenario, item, overlays, run hash).",
        exact_names = ("run_info.json",),
        produced_by = ("mas_runtime",),
    ),
    FileArtifactType(
        abbrev      = "JSON",
        label       = "JSON data",
        description = "Structured JSON data file.",
        extensions  = ("json",),
        produced_by = (),
    ),
    FileArtifactType(
        abbrev      = "SpanSet",
        label       = "Span set (JSONL)",
        description = "Newline-delimited JSON event/span log from a MAS execution trace.",
        extensions  = ("jsonl",),
        produced_by = ("normalize_events", "normalize_otel", "normalize_observe"),
    ),
    FileArtifactType(
        abbrev      = "FP",
        label       = "Pipeline fingerprint",
        description = "Content hash of a pipeline step's inputs/outputs used for incremental execution.",
        extensions  = ("fingerprint",),
        produced_by = (),
    ),
    FileArtifactType(
        abbrev      = "Ref",
        label       = "Run reference",
        description = "Content-addressed pointer to the trace-cache entry for this run.",
        exact_names = (".run_ref",),
        produced_by = ("mas_runtime",),
    ),
]

# Lookup helpers
_BY_EXACT: dict[str, FileArtifactType] = {
    nm: t for t in FILE_ARTIFACT_TYPES for nm in t.exact_names
}
_BY_EXT: dict[str, FileArtifactType] = {}
for _t in FILE_ARTIFACT_TYPES:
    for _ext in _t.extensions:
        _BY_EXT.setdefault(_ext, _t)

_UNKNOWN_TYPE = FileArtifactType(
    abbrev      = "?",
    label       = "Unknown",
    description = "Unrecognised file type.",
)


def classify_file(path: Path) -> FileArtifactType:
    """Return the :class:`FileArtifactType` for *path*.

    Exact filename matches take priority over extension matches.
    """
    name = path.name
    if name in _BY_EXACT:
        return _BY_EXACT[name]
    ext  = path.suffix.lstrip(".")
    return _BY_EXT.get(ext, _UNKNOWN_TYPE)


# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------

class Artifact:
    """Base class for all mas-lab artifacts."""

    @property
    def kind(self) -> str:
        return self.__class__.__name__.lower()


# ---------------------------------------------------------------------------
# Trajectory
# ---------------------------------------------------------------------------

@dataclass
class Trajectory(Artifact):
    """A MAS execution trace loaded from a ``.jsonl`` events file.

    Parameters
    ----------
    path    : optional path to the ``events.jsonl`` file.
    run_id  : optional run-id string; used to resolve the path when
              *path* is ``None`` (looks under ``~/.mas-lab/data/runs/<run_id>``).
    events  : pre-loaded list of event dicts (skips :meth:`load` if provided).
    """

    path:   Path | None = None
    run_id: str | None  = None
    events: list[dict]  = field(default_factory=list)

    @property
    def kind(self) -> str:  # type: ignore[override]
        return "trajectory"

    def load(self) -> "Trajectory":
        """Load events from ``self.path``, resolving it from ``run_id`` if needed.

        Idempotent: returns immediately if ``events`` is already populated.
        """
        if self.events:
            return self

        # Try run_id resolution
        if self.path is None and self.run_id:
            self.path = _resolve_run_id(self.run_id)

        if self.path is None:
            raise FileNotFoundError(
                "Trajectory has no path and could not resolve run_id "
                f"{self.run_id!r}"
            )

        jsonl = Path(self.path)
        if not jsonl.exists():
            raise FileNotFoundError(f"Trajectory file not found: {jsonl}")

        self.events = _load_jsonl(jsonl)
        return self


def _resolve_run_id(run_id: str) -> Path | None:
    """Best-effort: look for events.jsonl under the data root."""
    try:
        from mas.lab import paths as _paths
        candidates = [
            _paths.runs_root() / run_id / "traces" / "events.jsonl",
            _paths.runs_root() / run_id / "events.jsonl",
            _paths.trace_cache() / run_id / "traces" / "events.jsonl",
            _paths.trace_cache() / run_id / "events.jsonl",
        ]
    except ImportError:
        data_root = Path.home() / ".mas-lab" / "data"
        candidates = [
            data_root / "runs" / run_id / "traces" / "events.jsonl",
            data_root / "runs" / run_id / "events.jsonl",
        ]

    for p in candidates:
        if p.exists():
            return p
    return None


def _load_jsonl(path: Path) -> list[dict]:
    events: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return events


# ---------------------------------------------------------------------------
# PlotFile
# ---------------------------------------------------------------------------

@dataclass
class PlotFile(Artifact):
    """A rendered visualisation file.

    Either *path* (written to disk) or *data* (in-memory string) will be set.
    """

    path:   Path | None = None
    data:   str | None  = None
    format: str         = "html"
    meta:   dict        = field(default_factory=dict)

    @property
    def kind(self) -> str:  # type: ignore[override]
        return "plot_file"


# ---------------------------------------------------------------------------
# AnnotatedTrajectory (lightweight alias for forward-compat)
# ---------------------------------------------------------------------------

@dataclass
class AnnotatedTrajectory(Trajectory):
    """A trajectory with additional annotation data attached."""

    annotations: dict[str, Any] = field(default_factory=dict)

    @property
    def kind(self) -> str:  # type: ignore[override]
        return "annotated_trajectory"


# ---------------------------------------------------------------------------
# SessionMetrics
# ---------------------------------------------------------------------------

@dataclass
class SessionMetrics(Artifact):
    """MCE metric scores for one MAS session.

    Written as ``metrics.json`` next to ``run_info.json`` in each run folder
    (``item{N}/r{K}/metrics.json``) by :class:`EvalMceBatchStep`.

    ``session`` maps metric_id → ``{"value": float|None, "reasoning": str, "error": str|None}``.
    ``agents`` is empty in schema_version="1" — reserved for per-agent metrics.
    """

    item_id:        str       = ""
    scenario:       str       = ""
    session:        dict      = field(default_factory=dict)
    agents:         dict      = field(default_factory=dict)
    schema_version: str       = "1"

    @property
    def kind(self) -> str:  # type: ignore[override]
        return "session_metrics"

    @classmethod
    def from_json(cls, path: "Path") -> "SessionMetrics":
        """Load a ``metrics.json`` file from *path*."""
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            path=path,
            item_id=doc.get("item_id", ""),
            scenario=doc.get("scenario", ""),
            session=doc.get("session", {}),
            agents=doc.get("agents", {}),
            schema_version=doc.get("schema_version", "1"),
        )
