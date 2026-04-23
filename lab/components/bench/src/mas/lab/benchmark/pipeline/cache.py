"""Re-export CacheManager from the canonical pipelines package.

``mas.lab.benchmark.pipeline`` (singular) is the modern package name;
``mas.lab.benchmark.pipelines`` (plural) is the legacy name that still holds
the full implementation.  This shim lets both spellings work during the
migration period.
"""
from mas.lab.benchmark.pipelines.cache import CacheManager  # noqa: F401

__all__ = ["CacheManager"]
