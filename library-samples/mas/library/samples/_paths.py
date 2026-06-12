"""Shared path helpers for library-samples resolvers."""
from __future__ import annotations

from pathlib import Path


def library_samples_root() -> Path:
    """Return the library-samples package root (source tree or installed wheel)."""
    here = Path(__file__).resolve().parent
    for parent in here.parents:
        if (parent / "apps").is_dir() and (parent / "datasets").is_dir():
            return parent
    raise FileNotFoundError(
        "library-samples root not found. Run: uv pip install -e library-samples/"
    )
