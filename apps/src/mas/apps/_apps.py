"""Path resolvers for apps bundled with mas-apps.

Each public function is referenced by a ``mas.apps`` entry-point and returns
the root :class:`~pathlib.Path` of the app directory.
"""
from __future__ import annotations

from pathlib import Path


def trip_planner_path() -> Path:
    """Return the root path of the trip-planner app.

    Resolution strategy
    -------------------
    1. **Editable / source install** (dev mode):
       Navigate from this file (``apps/src/mas/apps/_apps.py``) up four
       levels to reach the ``apps/`` directory, then down into
       ``trip-planner/``.

    2. **Installed wheel**:
       App data was bundled into ``mas/apps/_data/trip_planner/`` by
       hatchling's ``force-include``.  Resolve via ``importlib.resources``.
    """
    # ── 1. Editable install ──────────────────────────────────────────────
    #   __file__ = .../apps/src/mas/apps/_apps.py
    #   .parent   → .../apps/src/mas/apps/
    #   .parent   → .../apps/src/mas/
    #   .parent   → .../apps/src/
    #   .parent   → .../apps/
    _here = Path(__file__).parent
    _apps_root = _here.parent.parent.parent  # .../apps/
    _candidate = _apps_root / "trip-planner"
    if _candidate.is_dir() and (_candidate / "mas.yaml").exists():
        return _candidate.resolve()

    # ── 2. Installed wheel ───────────────────────────────────────────────
    try:
        from importlib.resources import files as _files

        _data = Path(str(_files("mas.apps").joinpath("_data", "trip_planner")))
        if (_data / "mas.yaml").exists():
            return _data
    except Exception:
        pass

    raise FileNotFoundError(
        "trip-planner app data not found. "
        f"Expected at {_candidate} (source tree) or as installed package data. "
        "Run: uv pip install -e apps/"
    )
