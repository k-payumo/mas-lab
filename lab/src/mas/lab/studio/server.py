"""Compatibility shim for legacy imports from ``mas.lab.studio.server``.

The benchmark UI server now lives under ``mas.lab.benchmark.ui.server``.
This module re-exports the public and test-used symbols to avoid breaking
older callers and tests.
"""

from mas.lab.benchmark.ui.server import (  # type: ignore[F401]
    BenchmarkUIServer,
    FileBenchmarkDataSource,
    _Handler,
    _ReusableServer,
    _discover_labs,
    _list_experiments,
    _parse_env_manifest,
)

__all__ = [
    "BenchmarkUIServer",
    "FileBenchmarkDataSource",
    "_Handler",
    "_ReusableServer",
    "_discover_labs",
    "_list_experiments",
    "_parse_env_manifest",
]
