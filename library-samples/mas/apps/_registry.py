"""App registry — discover installed apps via the ``mas.apps`` entry-point group."""
from __future__ import annotations

import importlib.metadata
from pathlib import Path
from typing import Callable, Dict


class AppNotFoundError(KeyError):
    """Raised when a named app is not registered in the ``mas.apps`` group."""


def _discover_apps() -> Dict[str, Path]:
    """Return a mapping of app name → Path by scanning ``mas.apps`` entry points."""
    apps: Dict[str, Path] = {}
    for ep in importlib.metadata.entry_points(group="mas.apps"):
        try:
            fn: Callable[[], Path] = ep.load()
            path = fn() if callable(fn) else Path(str(fn))
            if path.exists():
                apps[ep.name] = path
        except Exception:
            # A broken entry point must not abort discovery.
            pass
    return apps


def get_app(name: str) -> Path:
    """Return the root :class:`~pathlib.Path` of the named app.

    Parameters
    ----------
    name:
        The registered app name, e.g. ``"trip-planner"``.

    Raises
    ------
    AppNotFoundError
        If no installed package registers *name* under ``mas.apps``.
    """
    apps = _discover_apps()
    if name not in apps:
        available = ", ".join(sorted(apps)) or "(none installed)"
        raise AppNotFoundError(
            f"App '{name}' not found. Available: {available}. "
            "Install mas-library-samples or another package that registers "
            "'mas.apps' entry points."
        )
    return apps[name]


def list_apps() -> list[str]:
    """Return names of all installed apps."""
    return sorted(_discover_apps())
