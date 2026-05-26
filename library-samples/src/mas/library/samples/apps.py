"""Path resolvers for community sample apps.

Each public function is referenced by a ``mas.apps`` entry-point and returns
the root :class:`~pathlib.Path` of the app directory.
"""
from __future__ import annotations

from pathlib import Path


def echo_bot_path() -> Path:
    """Return the root path of the echo-bot app."""
    # __file__ = .../library-samples/src/mas/library/samples/apps.py
    # .parent⁴ → .../library-samples/src/
    # We want .../library-samples/apps/echo-bot/
    _here = Path(__file__).parent
    _pkg_root = _here.parent.parent.parent.parent  # .../library-samples/
    _candidate = _pkg_root / "apps" / "echo-bot"
    if _candidate.is_dir() and (_candidate / "mas.yaml").exists():
        return _candidate.resolve()

    # Installed wheel fallback
    try:
        from importlib.resources import files as _files

        _data = Path(str(_files("mas.library.samples").joinpath("_data", "echo_bot")))
        if (_data / "mas.yaml").exists():
            return _data
    except Exception:
        pass

    raise FileNotFoundError(
        "echo-bot app data not found. "
        f"Expected at {_candidate} (source tree) or as installed package data. "
        "Run: uv pip install -e library-samples/"
    )


def trip_planner_v1_path() -> Path:
    """Return the root path of the trip-planner-v1 app.

    This is the canonical four-agent Arborian Network trip planner (v1
    baseline — no memory or ontology enhancement).
    """
    _here = Path(__file__).parent
    _pkg_root = _here.parent.parent.parent.parent  # .../library-samples/
    _candidate = _pkg_root / "apps" / "trip-planner-v1"
    if _candidate.is_dir() and (_candidate / "mas.yaml").exists():
        return _candidate.resolve()

    # Installed wheel fallback
    try:
        from importlib.resources import files as _files

        _data = Path(str(_files("mas.library.samples").joinpath("_data", "trip_planner_v1")))
        if (_data / "mas.yaml").exists():
            return _data
    except Exception:
        pass

    raise FileNotFoundError(
        "trip-planner-v1 app data not found. "
        f"Expected at {_candidate} (source tree) or as installed package data. "
        "Run: uv pip install -e library-samples/"
    )


def trip_planner_path() -> Path:
    """Return the root path of the trip-planner app.

    This is the full Arborian Network trip planner with five agents
    (moderator, schedule_agent, itinerary_agent, concierge_agent,
    generalist), skills, tools, overlays, pipeline, and the complete
    250-item benchmark.
    """
    _here = Path(__file__).parent
    _pkg_root = _here.parent.parent.parent.parent  # .../library-samples/
    _candidate = _pkg_root / "apps" / "trip-planner"
    if _candidate.is_dir() and (_candidate / "mas.yaml").exists():
        return _candidate.resolve()

    # Installed wheel fallback
    try:
        from importlib.resources import files as _files

        _data = Path(str(_files("mas.library.samples").joinpath("_data", "trip_planner")))
        if (_data / "mas.yaml").exists():
            return _data
    except Exception:
        pass

    raise FileNotFoundError(
        "trip-planner app data not found. "
        f"Expected at {_candidate} (source tree) or as installed package data. "
        "Run: uv pip install -e library-samples/"
    )
