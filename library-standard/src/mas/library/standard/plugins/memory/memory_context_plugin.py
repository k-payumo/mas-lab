"""MemoryContextPlugin — bridge between MemoryContract stores and prompt injection.

Role
----
``MemoryContract`` provides a read/write interface to memory stores (episodic,
semantic, procedural).  ``ContextContract`` provides the prompt-injection surface
(``collect_context() → List[ContextPart]``).  These two contracts handle separate
concerns on purpose; this plugin connects them.

How it works
------------
``collect_context(request)`` is called by the assembler once per turn.
``request.query`` carries the current user message, so semantic retrieval
works without any ``on_pre_llm_call`` step or ``_pending_query`` side-channel.
The plugin calls ``memory.read_memory(type, {limit, search})`` and returns a
``ContextPart.memory(...)`` item.

Registration order
------------------
No ordering constraint relative to ``ContextAssemblerPlugin``.
The assembler passes ``CollectContextRequest(query=<last_user_turn>)``
directly to every plugin's ``collect_context()`` call.

Example usage
-------------
.. code-block:: python

    from mas.runtime.plugins.memory_context_plugin import MemoryContextPlugin
    from my_app.memory import RedisEpisodicMemory

    memory = RedisEpisodicMemory(url="redis://localhost:6379")
    plugin = MemoryContextPlugin(memory=memory, memory_type="episodic", top_k=5)

    # Add to agent plugin registry BEFORE the assembler
    registry.register(plugin)
    registry.register(ContextAssemblerPlugin(token_budget=8000))
"""

from __future__ import annotations

import logging
import time as _time
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.context_contract import (
    CollectContextRequest,
    ContextContract,
    ContextPart,
    RetentionPolicy,
    WorkingMemoryAnnotation,
)
from mas.runtime.contracts.memory_contract import MemoryContract

logger = logging.getLogger(__name__)


class MemoryContextPlugin(ContextContract):
    """Retrieves memories from a ``MemoryContract`` backend and injects them
    into the assembled prompt as a ``SYSTEM_MEMORY`` context part.

    Parameters
    ----------
    memory:
        A concrete ``MemoryContract`` implementation (Redis, pgvector, MCP,
        in-memory, etc.).
    memory_type:
        Memory type passed to ``read_memory()``: ``"episodic"`` (recent
        conversation turns), ``"semantic"`` (factual knowledge), or
        ``"procedural"`` (skills / workflows).  Default: ``"episodic"``.
    top_k:
        Maximum number of memory items to retrieve per turn.  Default: 5.
    section_header:
        Header line inserted before the retrieved items in the prompt.
        Default: ``"## Retrieved Memory ({type})"`` (formatted at runtime).
    pinned:
        If True, the memory section is never evicted by budget strategies.
        Default: False (evictable — memory is best-effort context).
    """

    def __init__(
        self,
        memory: Optional[MemoryContract] = None,
        memory_type: str = "episodic",
        top_k: int = 5,
        section_header: Optional[str] = None,
        pinned: bool = False,
        retention_policy: Optional[RetentionPolicy] = None,
    ) -> None:
        super().__init__()
        self._memory = memory
        self._memory_type = memory_type
        self._top_k = top_k
        self._section_header = section_header or f"## Retrieved Memory ({memory_type})"
        self._pinned = pinned
        self._retention_policy = retention_policy or RetentionPolicy()

    # ------------------------------------------------------------------
    # ContextContract: retrieve and format memory as a ContextPart
    # ------------------------------------------------------------------

    def collect_context(
        self,
        request: Optional[CollectContextRequest] = None,
    ) -> List[ContextPart]:
        """Retrieve memories and return them as a single SYSTEM_MEMORY part.

        Uses ``request.query`` (the current user turn) for semantic search
        when provided.  No longer requires a ``_pending_query`` side-channel.

        Returns an empty list if no items are found or retrieval fails
        (memory failure must not crash the agent).
        """
        if self._memory is None:
            return []

        kw: Dict[str, Any] = {"limit": self._top_k}
        if request is not None:
            if request.query:
                kw["search"] = request.query
            if request.session_id:
                kw["session_id"] = request.session_id
            agent_id = request.metadata.get("agent_id")
            if agent_id:
                kw["agent_id"] = agent_id

        try:
            result = self._memory.read_memory(self._memory_type, **kw)
        except NotImplementedError:
            logger.debug(
                "MemoryContextPlugin(%s): read_memory not implemented — skipping",
                self._memory_type,
            )
            return []
        except Exception as exc:
            logger.warning(
                "MemoryContextPlugin(%s): read_memory raised %s — skipping",
                self._memory_type,
                exc,
            )
            return []

        if not isinstance(result, dict):
            return []

        items: List[Dict[str, Any]] = result.get("items", [])
        if not items:
            return []

        formatted_lines: List[str] = []
        for item in items:
            content = item.get("content", "")
            if isinstance(content, dict):
                content = str(content)
            formatted_lines.append(f"- {content}")

        body = "\n".join(formatted_lines)
        full_content = f"{self._section_header}\n{body}"

        # M5: compute freshness metadata from search results
        # M6: produce rich per-item annotations with policy verdicts
        now = _time.time()
        item_timestamps = []
        item_scores = []
        retention_reasons: Dict[int, str] = {}
        drop_reasons: Dict[int, str] = {}
        annotations: List[Dict[str, Any]] = []
        retained_lines: List[str] = []
        for idx, item in enumerate(items):
            score = item.get("score", 0.0)
            item_scores.append(score)
            created_at = None
            chunk = item.get("chunk")
            if isinstance(chunk, dict):
                created_at = chunk.get("created_at")
            if created_at is not None:
                item_timestamps.append(created_at)
            age_s = (now - created_at) if created_at is not None else None

            # M6: evaluate retention policy per item
            verdict = self._retention_policy.evaluate(age_s, score)
            ann = WorkingMemoryAnnotation(
                item_index=idx,
                source_type=self._memory_type,
                score=score if score else None,
                age_s=age_s,
                verdict=verdict,
                policy=self._retention_policy,
            )
            if verdict not in ("retain", "policy_pin"):
                ann.drop_reason = verdict
                drop_reasons[idx] = verdict
            else:
                # M7: track why this item was retained
                retention_reasons[idx] = f"score:{score:.3f}" if score else "retrieved"
                retained_lines.append(formatted_lines[idx])
            annotations.append(ann.to_dict())

        # If policy dropped all items, keep originals (graceful degradation)
        if not retained_lines:
            retained_lines = formatted_lines
            drop_reasons.clear()
            for idx in list(retention_reasons.keys()):
                pass  # keep existing
            if not retention_reasons:
                for idx in range(len(items)):
                    retention_reasons[idx] = "fallback:no_drops"

        body = "\n".join(retained_lines)
        full_content = f"{self._section_header}\n{body}"

        oldest_ts = min(item_timestamps) if item_timestamps else None
        newest_ts = max(item_timestamps) if item_timestamps else None
        staleness_seconds = (now - oldest_ts) if oldest_ts else None
        freshness_metadata: Dict[str, Any] = {
            "memory_type": self._memory_type,
            "items_count": len(items),
            "items_retained": len(retained_lines),
            "items_dropped": len(drop_reasons),
            "has_more": result.get("has_more", False),
            "oldest_item_age_s": round(staleness_seconds, 1) if staleness_seconds is not None else None,
            "newest_item_age_s": round(now - newest_ts, 1) if newest_ts is not None else None,
            "avg_score": round(sum(item_scores) / len(item_scores), 4) if item_scores else None,
            "min_score": round(min(item_scores), 4) if item_scores else None,
            "max_score": round(max(item_scores), 4) if item_scores else None,
            "retention_reasons": retention_reasons,
            "drop_reasons": drop_reasons,
            "annotations": annotations,
        }
        # M7: store last read metadata for provenance queries
        self.last_read_metadata = freshness_metadata

        return [
            ContextPart.memory(
                content=full_content,
                source=f"memory:{self._memory_type}",
                section_id=f"memory/{self._memory_type}",
                token_estimate=max(1, len(full_content) // 4),
                pinned=self._pinned,
                metadata=freshness_metadata,
                provenance={
                    "retrieval": "semantic_search",
                    "decision": "system:relevance",
                    "mechanism": "rag",
                    "trigger": "runtime_default",
                    "actor": "memory_context_plugin",
                    "source_type": "memory",
                    "source_id": f"memory_context_plugin/{self._memory_type}",
                    "via": "collect_context",
                    "enrichments": {
                        "retrieve.query": kw.get("search", ""),
                        "retrieve.k": self._top_k,
                        "retrieve.results": len(items),
                        "retrieve.retained": len(retained_lines),
                    },
                    "annotations": {
                        "oldest_created_at": oldest_ts,
                        "newest_created_at": newest_ts,
                        "items_created_at": item_timestamps,
                    },
                },
            )
        ]
