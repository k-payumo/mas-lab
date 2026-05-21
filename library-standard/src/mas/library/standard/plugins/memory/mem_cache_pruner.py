"""CacheAwarePruner — Anthropic prompt-cache–aware context eviction.

OpenClaw equivalence
--------------------
Reproduces the behavior described in the OpenClaw context management
article (series 04 §3): the context engine maintains awareness of which
portions of the prompt are cached by the provider, and avoids evicting
those segments during budget trimming.

Design
------
Anthropic's prompt caching (and similar mechanisms in other providers)
allows the first N tokens of a stable prefix to be cached server-side.
When the runtime evicts context parts to stay within budget, removing
a cached segment is doubly wasteful:

1. The evicted tokens no longer contribute to the response.
2. The cache is invalidated, so the *next* call must re-process the
   full prefix from scratch.

``CacheAwarePruner`` extends ``MaxTokenStrategy`` by marking segments
that fall within the estimated cache window as higher-cost-to-evict.
During eviction, it removes uncached segments before touching cached
ones, even if the cached segments have lower priority.

Cache window estimation
-----------------------
The cache TTL and window size are configured at construction:

- ``cache_prefix_tokens`` — estimated number of tokens the provider
  caches from the start of the prompt.  Default: 4096 (Anthropic).
- ``cache_ttl_seconds`` — how long the cache remains valid.
  Default: 300 (5 min, Anthropic default).
- ``cache_bonus`` — extra priority points added to cached segments
  to discourage their eviction.  Default: 100.

Integration
-----------
Drop-in replacement for ``MaxTokenStrategy`` in ``ContextAssemblerPlugin``::

    assembler = ContextAssemblerPlugin(
        context_strategy=CacheAwarePruner(cache_prefix_tokens=4096),
    )
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.context_contract import ContextPart
from mas.library.standard.plugins.context.assembler import ContextStrategy, MaxTokenStrategy


class CacheAwarePruner(ContextStrategy):
    """Context budget strategy aware of provider-side prompt caching.

    Segments estimated to be within the provider's cache window receive
    a priority bonus, making them the last to be evicted.

    Parameters
    ----------
    cache_prefix_tokens:
        Number of tokens from the prompt start that the provider caches.
        Default: 4096 (Anthropic prompt caching).
    cache_ttl_seconds:
        Duration in seconds that the cache is valid.  After this TTL
        the cache bonus is no longer applied.  Default: 300.
    cache_bonus:
        Extra priority points to add to cached segments.  Higher values
        make cached segments harder to evict.  Default: 100.
    last_call_time:
        Timestamp of the last LLM call (for TTL tracking).  Updated
        automatically via ``record_call()``.
    """

    def __init__(
        self,
        cache_prefix_tokens: int = 4096,
        cache_ttl_seconds: float = 300.0,
        cache_bonus: int = 100,
    ) -> None:
        self.cache_prefix_tokens = cache_prefix_tokens
        self.cache_ttl_seconds = cache_ttl_seconds
        self.cache_bonus = cache_bonus
        self._last_call_time: float = 0.0

    def record_call(self) -> None:
        """Record that an LLM call was just made (resets the cache TTL clock)."""
        self._last_call_time = time.time()

    @property
    def cache_active(self) -> bool:
        """True if the cache is still within TTL."""
        if self._last_call_time == 0.0:
            return False
        return (time.time() - self._last_call_time) < self.cache_ttl_seconds

    def _estimate_cached_parts(
        self, parts: List[ContextPart]
    ) -> set[int]:
        """Return id(part) set for parts within the cache prefix window.

        Parts are processed in sorted order (as they would appear in the
        prompt).  Tokens accumulate; parts that fit entirely within the
        cache_prefix_tokens window are considered cached.
        """
        cached = set()
        accumulated = 0

        for part in parts:
            tok = part.token_estimate or 0
            if accumulated + tok <= self.cache_prefix_tokens:
                cached.add(id(part))
                accumulated += tok
            else:
                # Partial overlap: still mark if majority is cached
                if tok > 0 and accumulated < self.cache_prefix_tokens:
                    overlap = self.cache_prefix_tokens - accumulated
                    if overlap >= tok * 0.5:
                        cached.add(id(part))
                break  # Everything after is outside the cache window

        return cached

    def filter(  # noqa: A003
        self, parts: List[ContextPart], budget_tokens: int
    ) -> List[ContextPart]:
        """Filter parts respecting cache-awareness.

        When the cache is active:
        1. Identify which parts fall within the cache window.
        2. Temporarily boost their priority by ``cache_bonus``.
        3. Delegate to MaxTokenStrategy for the actual eviction.
        4. Restore original priorities.

        When the cache is not active (TTL expired or no prior call),
        falls back to standard MaxTokenStrategy behavior.
        """
        total = sum(p.token_estimate or 0 for p in parts)
        if total <= budget_tokens:
            return parts

        # If cache is not active, use standard eviction
        if not self.cache_active:
            return MaxTokenStrategy().filter(parts, budget_tokens)

        # Identify cached parts
        cached_ids = self._estimate_cached_parts(parts)

        # Temporarily boost cached parts (higher number = kept first by MaxTokenStrategy)
        original_priorities: Dict[int, int] = {}
        for part in parts:
            if id(part) in cached_ids:
                original_priorities[id(part)] = part.priority
                part.priority = part.priority + self.cache_bonus

        # Delegate eviction to MaxTokenStrategy
        result = MaxTokenStrategy().filter(parts, budget_tokens)

        # Restore original priorities on ALL parts (including evicted ones)
        for part in parts:
            if id(part) in original_priorities:
                part.priority = original_priorities[id(part)]

        return result

    @property
    def stats(self) -> Dict[str, Any]:
        """Return cache-aware pruner statistics."""
        return {
            "cache_prefix_tokens": self.cache_prefix_tokens,
            "cache_ttl_seconds": self.cache_ttl_seconds,
            "cache_bonus": self.cache_bonus,
            "cache_active": self.cache_active,
            "last_call_time": self._last_call_time,
        }
