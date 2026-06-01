"""mas.registry — unified object factory for MAS manifests.

Resolves named MAS objects (apps, datasets, tools, …) via the corresponding
``mas.<kind>s`` entry-point group.  Any installed package can extend the
registry by declaring its own entry points in the same group.

Usage
-----
::

    from mas.registry import get, list_names, resolve_locator, NotFoundError

    # By kind + name
    app_root = get("app",     "trip-planner")           # → Path to app root
    dataset  = get("dataset", "trip-planner-queries")   # → Path to .yaml
    tool     = get("tool",    "calculator")             # → Path to tool root

    # By YAML locator dict (the form used in experiment manifests)
    app_root = resolve_locator({"app": "trip-planner"},      kind="app")
    dataset  = resolve_locator({"name": "trip-planner-queries"}, kind="dataset")
    dataset  = resolve_locator({"app": "trip-planner", "name": "benchmark"},
                               kind="dataset")
    tool_dir = resolve_locator({"name": "calculator"},       kind="tool")

    # String shorthand
    app_root = resolve_locator("trip-planner", kind="app")

Entry-point groups
------------------
* ``mas.apps``     — callable → Path to the app root directory
* ``mas.datasets`` — callable → Path to a dataset YAML file
* ``mas.tools``    — callable → Path to the tool root directory

New groups are additive: a third-party package that registers
``mas.datasets`` entry points automatically shows up in this factory.
"""
from __future__ import annotations

import importlib.metadata
from pathlib import Path
from typing import Dict, Optional, Union


# ---------------------------------------------------------------------------
# Public exception
# ---------------------------------------------------------------------------

class NotFoundError(KeyError):
    """Raised when a named object is not found in the registry."""


# ---------------------------------------------------------------------------
# Internal discovery
# ---------------------------------------------------------------------------

def _ep_group(kind: str) -> str:
    """Map kind → entry-point group name.

    "app"     → "mas.apps"
    "dataset" → "mas.datasets"
    "tool"    → "mas.tools"
    """
    return f"mas.{kind}s"


def _discover(kind: str) -> Dict[str, Path]:
    """Scan the ``mas.<kind>s`` entry-point group and return name → Path."""
    result: Dict[str, Path] = {}
    for ep in importlib.metadata.entry_points(group=_ep_group(kind)):
        try:
            fn = ep.load()
            path = fn() if callable(fn) else Path(str(fn))
            if path.exists():
                result[ep.name] = path
        except Exception:
            # A broken entry point must not abort discovery.
            pass
    return result


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def get(kind: str, name: str) -> Path:
    """Return the :class:`~pathlib.Path` for *name* of *kind*.

    Parameters
    ----------
    kind:
        Object type: ``"app"``, ``"dataset"``, or ``"tool"``.
    name:
        Registered name, e.g. ``"trip-planner"`` or ``"trip-planner-queries"``.

    Raises
    ------
    NotFoundError
        If no installed package registers *name* under ``mas.<kind>s``.
    """
    objects = _discover(kind)
    if name not in objects:
        available = ", ".join(sorted(objects)) or f"(no {kind}s installed)"
        raise NotFoundError(
            f"{kind.capitalize()} '{name}' not found in registry. "
            f"Available: {available}."
        )
    return objects[name]


def list_names(kind: str) -> list[str]:
    """Return sorted names of all installed objects of *kind*."""
    return sorted(_discover(kind))


def resolve_locator(
    locator: Union[str, dict],
    kind: str,
    *,
    base_dir: Optional[Path] = None,
) -> Path:
    """Resolve a YAML locator to a :class:`~pathlib.Path`.

    Handles all locator forms used in experiment manifests:

    * ``"trip-planner"``  — string name, equivalent to ``{"name": "..."}``
    * ``{"name": "trip-planner-queries"}`` — registry lookup; falls back to
      ``{base_dir}/{kind}s/{name}.yaml`` if not in the global registry and
      *base_dir* is provided.
    * ``{"app": "trip-planner"}`` — app root (when *kind* is ``"app"``) or
      ``{app_root}/{kind}s/{name}.yaml`` (for dataset/tool within an app).
    * ``{"path": "./datasets/custom.yaml"}`` — explicit relative or absolute
      path (relative paths resolved against *base_dir* when given).

    Parameters
    ----------
    locator:
        String name or dict locator from the experiment YAML.
    kind:
        What to resolve: ``"app"``, ``"dataset"``, or ``"tool"``.
    base_dir:
        Base directory for relative ``path:`` resolution and local-folder
        fallback when a dataset name is not in the global registry.

    Raises
    ------
    NotFoundError
        If the named object is not found in the registry and no local fallback
        exists.
    ValueError
        If the locator dict does not contain any recognised key.
    """
    # String shorthand: resolve as a plain name
    if isinstance(locator, str):
        return get(kind, locator)

    # Explicit path: skip the registry entirely
    if "path" in locator:
        p = Path(locator["path"])
        if not p.is_absolute() and base_dir is not None:
            p = (base_dir / p).resolve()
        return p

    # Cross-app lookup: {app: <app-name>, name: <item-name>}
    # Returns {app_root}/{kind}s/{name}.yaml
    if "app" in locator:
        app_root = get("app", locator["app"])
        if kind == "app":
            return app_root
        name = locator.get("name", kind)
        return (app_root / f"{kind}s" / f"{name}.yaml").resolve()

    # Name-only: try global registry, fall back to local folder
    if "name" in locator:
        name = locator["name"]
        try:
            return get(kind, name)
        except NotFoundError:
            if base_dir is not None:
                candidate = base_dir / f"{kind}s" / f"{name}.yaml"
                if candidate.exists():
                    return candidate.resolve()
            raise

    raise ValueError(
        f"Cannot resolve {kind} from locator {locator!r}. "
        "Expected one of: 'path', 'app', or 'name'."
    )
