"""Path resolvers for community sample tools.

Each public function is referenced by a ``mas.tools`` entry-point and returns
the root :class:`~pathlib.Path` of the tool directory.
"""
from __future__ import annotations

from pathlib import Path

from mas.library.samples._paths import library_samples_root


def calculator_path() -> Path:
    """Return the root path of the calculator tool."""
    _pkg_root = library_samples_root()
    _candidate = _pkg_root / "tools" / "calculator"
    if _candidate.is_dir() and (_candidate / "calc.tool.yaml").exists():
        return _candidate.resolve()

    # Installed wheel fallback
    try:
        from importlib.resources import files as _files

        _data = Path(str(_files("mas.library.samples").joinpath("_data", "calculator")))
        if (_data / "calc.tool.yaml").exists():
            return _data
    except Exception:
        pass

    raise FileNotFoundError(
        "calculator tool data not found. "
        f"Expected at {_candidate} (source tree) or as installed package data. "
        "Run: uv pip install -e library-samples/"
    )
