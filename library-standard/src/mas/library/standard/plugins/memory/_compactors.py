"""Compactor abstraction — orthogonal logic axis (conversation compaction).

Decouples the compaction *algorithm* (chunking, budget calculation) from
the summarization *strategy* (how each chunk is condensed).  A compactor
composes with a ``Summarizer``.

OpenClaw constants (from compaction.ts) are defined here for backward
compatibility.  The OpenClaw implementation lives in ``mas.library.openclaw``.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ._summarizers import (
    PlaceholderSummarizer,
    Summarizer,
)


@dataclass
class CompactionMetadata:
    """Structured evidence metadata for a compaction operation (C5).

    Tracks *why* each message was retained or dropped, enabling
    L6 governance annotation of L5 trajectory events.
    """

    total_messages: int = 0
    compressed_count: int = 0
    verbatim_count: int = 0
    chunks_created: int = 0
    tokens_before: int = 0
    tokens_after: int = 0
    skipped: bool = False
    drop_policy: str = "chunked_summary"
    retention_policy: str = "recency_window"
    keep_recent_ratio: float = 0.0
    retention_reasons: Dict[int, str] = field(default_factory=dict)
    drop_reasons: Dict[int, str] = field(default_factory=dict)
    # C6: quality validation + retry policy
    quality_score: Optional[float] = None
    retry_count: int = 0
    retry_reason: Optional[str] = None

logger = logging.getLogger(__name__)

# OpenClaw constants (from compaction.ts) — re-exported at package level
BASE_CHUNK_RATIO = 0.4
MIN_CHUNK_RATIO = 0.15
SAFETY_MARGIN = 1.2
DEFAULT_RESERVE_TOKENS_FLOOR = 20_000

# OpenClaw identifier preservation prompt (from compaction.ts L25-30)
IDENTIFIER_PRESERVATION_INSTRUCTIONS = (
    "Preserve all opaque identifiers exactly as written (no shortening), "
    "including UUIDs, hashes, IDs, tokens, API keys, hostnames, IPs, ports, "
    "URLs, file names."
)

# OpenClaw default summarization instructions (from compaction.ts L19-29)
DEFAULT_SUMMARY_INSTRUCTIONS = """\
Summarize the following conversation section. Rules:
- Preserve active tasks and status (in-progress, blocked, pending)
- Track batch operation progress (e.g. 5/17 items)
- Keep last user request and agent action
- Preserve decisions and rationale
- List TODOs, constraints, commitments
- Prioritize recent context over older history
"""


class Compactor(ABC):
    """Abstract conversation compactor.

    Given a message history and a token budget, produce a compacted
    history where older messages are summarized.
    """

    #: Version tag for experiment tracking / ablation.
    version: str = "abstract"

    @abstractmethod
    def compact(
        self,
        messages: List[Dict[str, Any]],
        budget_tokens: int,
    ) -> List[Dict[str, Any]]:
        """Compact conversation history within the given token budget."""
        ...
