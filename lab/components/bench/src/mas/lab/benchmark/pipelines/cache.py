"""
Re-export from the canonical pipeline package.

``mas.lab.benchmark.pipeline`` (singular) is the modern package name;
``mas.lab.benchmark.pipelines`` (plural) is the legacy name kept for
backward compatibility.  The implementation lives in ``pipeline/cache.py``.
"""
from mas.lab.benchmark.pipeline.cache import CacheManager  # noqa: F401

__all__ = ["CacheManager"]
