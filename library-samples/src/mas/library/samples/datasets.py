"""Path resolvers for community sample datasets.

Each public function is referenced by a ``mas.datasets`` entry-point and
returns the :class:`~pathlib.Path` of the dataset YAML file.
"""
from __future__ import annotations

from pathlib import Path


def _datasets_root() -> Path:
    _here = Path(__file__).parent
    _pkg_root = _here.parent.parent.parent.parent  # .../library-samples/
    return _pkg_root / "datasets"


def _resolve(name: str) -> Path:
    candidate = _datasets_root() / name
    if candidate.exists():
        return candidate.resolve()

    # Installed wheel fallback
    try:
        from importlib.resources import files as _files
        stem = name.removesuffix(".yaml").replace("-", "_")
        _data = Path(str(_files("mas.library.samples").joinpath("_data", "datasets", name)))
        if _data.exists():
            return _data
    except Exception:
        pass

    raise FileNotFoundError(
        f"Dataset '{name}' not found at {_datasets_root() / name}. "
        "Run: uv pip install -e library-samples/"
    )


def trip_planner_queries_path() -> Path:
    """Return the path of the trip-planner-queries dataset YAML."""
    return _resolve("trip-planner-queries.yaml")


def qa_reasoning_queries_path() -> Path:
    """Return the path of the qa-reasoning-queries dataset YAML."""
    return _resolve("qa-reasoning-queries.yaml")


def mas_necessity_path() -> Path:
    """Return the path of the mas-necessity dataset YAML."""
    return _resolve("mas-necessity.yaml")
