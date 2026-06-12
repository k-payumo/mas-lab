"""Path resolvers for community sample datasets.

Each public function is referenced by a ``mas.datasets`` entry-point and
returns the :class:`~pathlib.Path` of the dataset YAML file.

Layout::

    library-samples/datasets/
      generic/          # cross-app evaluation datasets
      trip-planner/     # app-specific evaluation datasets
"""
from __future__ import annotations

from pathlib import Path


from mas.library.samples._paths import library_samples_root


def _datasets_root() -> Path:
    return library_samples_root() / "datasets"


def _resolve(relative: str) -> Path:
    candidate = _datasets_root() / relative
    if candidate.exists():
        return candidate.resolve()

    # Installed wheel fallback
    try:
        from importlib.resources import files as _files

        _data = Path(str(_files("mas.library.samples").joinpath("_data", "datasets", relative)))
        if _data.exists():
            return _data
    except Exception:
        pass

    raise FileNotFoundError(
        f"Dataset '{relative}' not found at {_datasets_root() / relative}. "
        "Run: uv pip install -e library-samples/"
    )


def trip_planner_queries_path() -> Path:
    """Return the path of the trip-planner-queries dataset YAML."""
    return _resolve("trip-planner/queries.yaml")


def trip_planner_benchmark_path() -> Path:
    """Return Dataset B — full 250-item trip-planner benchmark manifest."""
    return _resolve("trip-planner/benchmark.yaml")


def trip_planner_benchmark_100_path() -> Path:
    """Return Dataset A — 100-item trip-planner benchmark slice."""
    return _resolve("trip-planner/benchmark-100.yaml")


def qa_reasoning_queries_path() -> Path:
    """Return the path of the qa-reasoning-queries dataset YAML."""
    return _resolve("generic/qa-reasoning-queries.yaml")


def qa_reasoning_queries_100_path() -> Path:
    """Return the path of the qa-reasoning-queries-100 dataset YAML."""
    return _resolve("generic/qa-reasoning-queries-100.yaml")


def mas_necessity_path() -> Path:
    """Return the path of the mas-necessity dataset YAML."""
    return _resolve("generic/mas-necessity.yaml")
