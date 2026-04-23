"""Summarizer abstraction — orthogonal logic axis (summarization).

Decouples HOW text is summarized from WHERE it's used.
Each implementation is tagged with a ``version`` string so
experiments can select and compare specific strategies.

Tagged implementations:
- ``PlaceholderSummarizer``     — truncation-based, no LLM (testing)

The OpenClaw-equivalent summarizer lives in ``mas.library.openclaw``.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any, Dict, List

logger = logging.getLogger(__name__)


class Summarizer(ABC):
    """Abstract text summarizer.

    Used by compactors to summarize chunks independently and merge
    multiple summaries into one.
    """

    #: Version tag for experiment tracking / ablation.
    version: str = "abstract"

    @abstractmethod
    def summarize(
        self, messages: List[Dict[str, Any]], instructions: str
    ) -> str:
        """Summarize a list of messages given instructions."""
        ...

    @abstractmethod
    def merge(self, summaries: List[str]) -> str:
        """Merge multiple summaries into a single coherent one."""
        ...


class PlaceholderSummarizer(Summarizer):
    """Truncation-based summarizer — no LLM required.

    Produces a deterministic placeholder by extracting the first N
    messages.  Suitable for tests and offline experiments.
    """

    version = "placeholder-v1"

    def __init__(self, max_preview: int = 8, max_chars: int = 120) -> None:
        self._max_preview = max_preview
        self._max_chars = max_chars

    def summarize(
        self, messages: List[Dict[str, Any]], instructions: str
    ) -> str:
        lines = []
        for m in messages[:self._max_preview]:
            role = m.get("role", "?")
            content = str(m.get("content", ""))[:self._max_chars]
            lines.append(f"[{role}] {content}...")
        if len(messages) > self._max_preview:
            lines.append(f"... ({len(messages) - self._max_preview} more messages)")
        return "\n".join(lines)

    def merge(self, summaries: List[str]) -> str:
        return "\n---\n".join(summaries)
