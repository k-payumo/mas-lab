"""
Unified caching for agent execution and evaluation results.

Provides:
- Content-addressed storage keyed by (manifest, overlays, dataset_item)
- Deterministic key computation with reproducible hashing
- Backend abstraction for file-based and future DB storage
- Atomic writes and cache invalidation

Usage:
    # Compute cache key
    key = compute_cache_key(
        manifest_path="path/to/agent.yaml",
        overlay_paths=["path/to/overlay-1.yaml", "path/to/overlay-2.yaml"],
        item_id="dataset-item-123",
        base_dir=Path.cwd()
    )
    
    # Get/put from store
    store = UnifiedCacheStore(Path("~/.mas-lab/cache"))
    
    entry = store.get(key)
    if entry:
        print(f"Cache hit: {entry.trace_path}")
    else:
        # Execute, then store
        store.put(
            cache_key=key,
            manifest_hash="abc123...",
            overlay_hashes=["def456...", "ghi789..."],
            item_id="dataset-item-123",
            trace_path="/path/to/trace.jsonl",
            evaluation_results={"ar": 0.95, "gsr": 0.88},
            metadata={"latency_ms": 5000, "status": "success"}
        )
"""

from .key_scheme import compute_cache_key, CacheKeyInfo
from .store import UnifiedCacheStore, CacheEntry

__all__ = [
    "compute_cache_key",
    "CacheKeyInfo",
    "UnifiedCacheStore",
    "CacheEntry",
]
