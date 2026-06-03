"""Resource emulation plugin — LLM response cache with seed-based segmentation.

Cache design
-----------
Each LLM call is identified by a SHA-256 hash of the serialised message list.
Responses are stored under:

    <cache_root>/seed-<seed>/<messages_hash>.json

The *seed* maps directly to the benchmark ``run_idx``, so:
- Run 0 always gets the same cached response (deterministic replay).
- Run 1 hits a different cache slot → first time calls the LLM fresh and stores
  the result; subsequent replays return the stored response.
- All runs are individually reproducible, and collectively diverse.

The ``_cached_response`` key injected into ``hook_data`` is checked by the
runtime's step loop (``AgentRuntime.run``) to bypass the live LLM call.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .core_plugins import TypeAPlugin

logger = logging.getLogger(__name__)


class ResourceEmulationPlugin(TypeAPlugin):
    """LLM response cache plugin, segmented by seed = run_idx.

    Parameters
    ----------
    cache_root:
        Root directory for the per-seed cache trees.  When ``None`` the plugin
        is a no-op (backward-compatible with the previous shim behaviour).
    seed:
        Integer seed that segments the cache.  Pass ``run_idx`` (0-based) from
        the benchmark runner so each repetition occupies a distinct cache slot.
        Default 0 preserves backward-compatible single-run caching.
    """

    plugin_id = "resource_emulation@v1"
    implements = ["resource_emulation"]

    def __init__(self, cache_root: Optional[Path] = None, seed: int = 0):
        self.cache_root = Path(cache_root) if cache_root else None
        self.seed = seed
        # Pending store: set by on_pre_llm_call on cache miss so that
        # on_post_llm_call can write the response to disk.
        self._pending_store: Optional[Path] = None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _seed_dir(self) -> Optional[Path]:
        """Return (and create) the per-seed cache directory, or None."""
        if self.cache_root is None:
            return None
        d = self.cache_root / f"seed-{self.seed}"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @staticmethod
    def _messages_hash(messages: list) -> str:
        """Stable 24-hex SHA-256 prefix of the serialised message list."""
        payload = json.dumps(messages, sort_keys=True, default=str)
        return hashlib.sha256(payload.encode()).hexdigest()[:24]

    # ------------------------------------------------------------------
    # Hook implementations
    # ------------------------------------------------------------------

    def on_pre_llm_call(self, data: Any, **ctx: Any) -> Any:
        """Check the per-seed LLM cache.

        Cache HIT  → injects ``_cached_response`` into *data*; the runtime
                     step loop will use it instead of calling the LLM.
        Cache MISS → sets ``_pending_store`` so that ``on_post_llm_call``
                     writes the live response to disk after the LLM call.
        """
        self._pending_store = None
        if not isinstance(data, dict):
            return data
        seed_dir = self._seed_dir()
        if seed_dir is None:
            return data

        messages = data.get("messages") or []
        key = self._messages_hash(messages)
        cache_file = seed_dir / f"{key}.json"

        if cache_file.exists():
            try:
                cached: Dict[str, Any] = json.loads(
                    cache_file.read_text(encoding="utf-8")
                )
                from mas.runtime.contracts.model_contract import LLMResponse
                response = LLMResponse(
                    content=cached.get("content", ""),
                    usage=cached.get("usage") or {},
                    tool_calls=cached.get("tool_calls"),
                    thinking=cached.get("thinking"),
                    finish_reason=cached.get("finish_reason"),
                )
                data = dict(data)
                data["_cached_response"] = response
                logger.debug(
                    "LLM cache HIT  seed=%d key=%s", self.seed, key
                )
                return data
            except Exception as exc:
                logger.debug(
                    "LLM cache read error (seed=%d key=%s): %s — falling through",
                    self.seed, key, exc,
                )

        # Cache miss: mark for storage after the live call.
        self._pending_store = cache_file
        logger.debug("LLM cache MISS seed=%d key=%s", self.seed, key)
        return data

    def on_post_llm_call(self, data: Any, **ctx: Any) -> Any:
        """Persist the LLM response on a cache miss."""
        if self._pending_store is None:
            return data
        cache_file = self._pending_store
        self._pending_store = None
        if not isinstance(data, dict):
            return data
        try:
            to_store = {
                k: data[k]
                for k in ("content", "usage", "tool_calls", "thinking",
                          "model", "finish_reason")
                if k in data
            }
            cache_file.write_text(
                json.dumps(to_store, indent=2, default=str),
                encoding="utf-8",
            )
            logger.debug("LLM cache WRITE %s", cache_file)
        except Exception as exc:
            logger.debug("LLM cache write error: %s", exc)
        return data
