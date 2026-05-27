"""Helpers for resolving package-backed resource references."""

from __future__ import annotations

import importlib.resources
import importlib.metadata
from pathlib import Path


def _manifest_library_root(scheme: str) -> Path | None:
    """Return the root Path for a registered manifest library scheme.

    Manifest libraries are registered via the ``mas.runtime.manifest_libraries``
    entry-point group.  Each entry point maps a scheme name to a Python package:

        [project.entry-points."mas.runtime.manifest_libraries"]
        claris = "mas.library.claris"

    The root is resolved as ``importlib.resources.files(package)``.
    Returns *None* when no matching entry point is found.
    """
    try:
        eps = importlib.metadata.entry_points(group="mas.runtime.manifest_libraries")
    except Exception:
        return None
    for ep in eps:
        if ep.name == scheme:
            try:
                return Path(importlib.resources.files(ep.value))
            except Exception:
                return None
    return None


def resolve_path_ref(ref: str, base_dir: Path) -> Path:
    """Resolve a relative filesystem path or a pkg:// resource reference.

    Supported formats:

    ``pkg://python.package/path/to/resource.yaml``
        Resolved via :func:`importlib.resources.files`.

    ``<scheme>:path/within/library``
        Resolved via the ``mas.runtime.manifest_libraries`` entry-point.
        Example: ``claris:apps/trip-planner/overlays``
        resolves to ``<mas.library.claris package root>/apps/trip-planner/overlays``.

    Relative or absolute filesystem path
        Resolved relative to *base_dir* when not absolute.
    """
    if ref.startswith("pkg://"):
        package_path = ref[len("pkg://"):]
        package, sep, resource_rel = package_path.partition("/")
        if not sep:
            raise ValueError(f"Invalid package ref without resource path: {ref}")
        resource = importlib.resources.files(package)
        for part in resource_rel.split("/"):
            if part:
                resource = resource.joinpath(part)
        return Path(resource)

    # Detect <scheme>:<path> format (e.g. claris:apps/trip-planner/overlays)
    if ":" in ref and not ref.startswith("/"):
        scheme, _, rel_path = ref.partition(":")
        # Only treat as a manifest library ref when the scheme looks like an
        # identifier (no path separators).
        if scheme and "/" not in scheme and "\\" not in scheme:
            lib_root = _manifest_library_root(scheme)
            if lib_root is not None:
                return lib_root / rel_path

    p = Path(ref)
    return p if p.is_absolute() else (base_dir / ref).resolve()
