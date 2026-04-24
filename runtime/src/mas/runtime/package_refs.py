"""Helpers for resolving package-backed resource references."""

from __future__ import annotations

import importlib.resources
from pathlib import Path


def resolve_path_ref(ref: str, base_dir: Path) -> Path:
    """Resolve a relative filesystem path or a pkg:// resource reference.

    Supported package URI format:
        pkg://python.package/path/to/resource.yaml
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

    p = Path(ref)
    return p if p.is_absolute() else (base_dir / ref).resolve()
