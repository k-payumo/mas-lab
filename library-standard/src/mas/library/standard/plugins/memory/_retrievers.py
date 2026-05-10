"""Retriever abstraction — orthogonal search axis.

Decouples HOW chunks are retrieved and scored from the storage backend.

Tagged implementations:
- ``FTSRetriever``             — SQLite FTS5 only (no embeddings)

The OpenClaw hybrid retriever lives in ``mas.library.openclaw``.

Each retriever operates on a sqlite3.Connection that already has the
``chunks`` + ``chunks_fts`` + ``documents`` schema initialized.
The ``SemanticMemoryPlugin`` owns schema init; retrievers just query.
"""

from __future__ import annotations

import json
import logging
import math
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

# OpenClaw defaults (from memory-search.ts)
DEFAULT_CHUNK_TOKENS = 400
DEFAULT_CHUNK_OVERLAP = 80
DEFAULT_MAX_RESULTS = 6
DEFAULT_MIN_SCORE = 0.35
DEFAULT_HYBRID_VECTOR_WEIGHT = 0.7
DEFAULT_HYBRID_TEXT_WEIGHT = 0.3
DEFAULT_MMR_LAMBDA = 0.7
DEFAULT_TEMPORAL_DECAY_HALF_LIFE_DAYS = 30


def _cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class Retriever(ABC):
    """Abstract memory retriever — search + rank chunks."""

    #: Version tag for experiment tracking / ablation.
    version: str = "abstract"

    @abstractmethod
    def search(
        self,
        conn: Any,  # sqlite3.Connection
        query: str,
        max_results: int = DEFAULT_MAX_RESULTS,
        min_score: float = DEFAULT_MIN_SCORE,
        sources: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Search chunks and return scored results."""
        ...


class FTSRetriever(Retriever):
    """SQLite FTS5 full-text retriever (no embeddings needed)."""

    version = "fts-v1"

    def search(
        self,
        conn: Any,
        query: str,
        max_results: int = DEFAULT_MAX_RESULTS,
        min_score: float = DEFAULT_MIN_SCORE,
        sources: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        fts_query = " OR ".join(f'"{w}"' for w in query.split() if w.strip())
        if not fts_query:
            fts_query = f'"{query}"'

        try:
            rows = conn.execute(
                "SELECT c.id, c.text, c.created_at, d.source, d.metadata, "
                "f.rank FROM chunks_fts f "
                "JOIN chunks c ON c.rowid = f.rowid "
                "JOIN documents d ON c.doc_id = d.id "
                "WHERE chunks_fts MATCH ? "
                "ORDER BY f.rank LIMIT ?",
                (fts_query, max_results * 3),
            ).fetchall()
        except Exception as exc:
            logger.debug("FTSRetriever: search failed (%s)", exc)
            return []

        if not rows:
            return []

        max_rank = max(abs(r[5]) for r in rows) or 1
        results = []
        for row in rows:
            chunk_id, text, created_at, source, meta_json, rank = row
            if sources and not any(source.startswith(s) for s in sources):
                continue
            score = abs(rank) / max_rank  # full weight (1.0) in FTS-only mode
            if score < min_score:
                continue
            results.append({
                "id": chunk_id,
                "source": source,
                "text": text,
                "score": round(score, 4),
                "metadata": json.loads(meta_json) if meta_json else {},
                "chunk": {"created_at": created_at},
            })

        results.sort(key=lambda x: -x["score"])
        return results[:max_results]
