"""Letta block-memory plugin — thin adapter around upstream Letta classes.

Implements :class:`~mas.runtime.contracts.context_contract.ContextContract`
by wrapping Letta's ``Block`` / ``BasicBlockMemory`` primitives.  The traveler
profile (or any structured in-context memory) is stored as typed blocks and
rendered into every LLM prompt via ``collect_context()``.

Usage (declarative overlay)
---------------------------
::

    spec:
      memory: letta-core
      memory_params:
        blocks:
          - label: persona
            value: "I am a travel planning assistant."
            limit: 8000
          - label: human
            value: |
              Traveler profile — Alex: interests: cultural activities.
            limit: 8000

The ``letta`` package must be installed::

    uv pip install letta
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.context_contract import ContextContract, ContextPart

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Lazy imports — letta is an optional dependency
# ---------------------------------------------------------------------------
_letta_block_cls = None
_letta_memory_cls = None


def _ensure_letta() -> None:
    """Lazy-import letta Block and BasicBlockMemory (once per process)."""
    global _letta_block_cls, _letta_memory_cls
    if _letta_block_cls is not None:
        return
    try:
        from letta.schemas.block import Block
        from letta.schemas.memory import BasicBlockMemory

        _letta_block_cls = Block
        _letta_memory_cls = BasicBlockMemory
    except ImportError as exc:
        raise ImportError(
            "The 'letta' package is required for LettaCoreMemoryPlugin. "
            "Install it with:  uv pip install letta"
        ) from exc


class LettaCoreMemoryPlugin(ContextContract):
    """Passive-injection memory via Letta's BasicBlockMemory.

    Renders all blocks as ``<memory_blocks>`` XML and injects the result
    into the LLM prompt before every call (access_mechanism = inject).

    Parameters
    ----------
    blocks:
        Initial block definitions.  Each dict must have ``label`` and
        ``value``; ``limit`` (default 8000) and ``description`` are
        optional.  If omitted, two empty default blocks (``persona``,
        ``human``) are created.
    """

    plugin_id = "letta_core_memory@v1"

    def __init__(self, blocks: Optional[List[Dict[str, Any]]] = None) -> None:
        _ensure_letta()

        block_objs = []
        for bdef in blocks or []:
            block_objs.append(
                _letta_block_cls(
                    label=bdef["label"],
                    value=bdef.get("value", ""),
                    limit=bdef.get("limit", 8000),
                    description=bdef.get("description"),
                    read_only=bdef.get("read_only", False),
                )
            )
        if not block_objs:
            block_objs = [
                _letta_block_cls(label="persona", value="", limit=8000),
                _letta_block_cls(label="human", value="", limit=8000),
            ]

        self._letta_memory = _letta_memory_cls(blocks=block_objs)

    # ------------------------------------------------------------------
    # Block accessors (convenience)
    # ------------------------------------------------------------------

    def get_block(self, label: str):
        """Return the Letta Block with the given label."""
        block = self._letta_memory.get_block(label)
        if block is None:
            available = [b.label for b in self._letta_memory.get_blocks()]
            raise KeyError(
                f"No memory block '{label}'. Available: {available}"
            )
        return block

    def list_blocks(self) -> list:
        return self._letta_memory.get_blocks()

    @property
    def letta_memory(self):
        return self._letta_memory

    # ------------------------------------------------------------------
    # ContextContract
    # ------------------------------------------------------------------

    def collect_context(self, request: Optional[Any] = None) -> List[ContextPart]:
        """Render all blocks as XML and return a single memory ContextPart."""
        blocks = self._letta_memory.get_blocks()
        if not blocks:
            return []

        lines = ["<memory_blocks>"]
        for block in blocks:
            label = block.label or "unnamed"
            chars = len(block.value) if block.value else 0
            lines.append(f"  <{label}>")
            lines.append(
                f"    <metadata>chars_current={chars}, "
                f"chars_limit={block.limit}, "
                f"read_only={block.read_only}</metadata>"
            )
            lines.append(f"    <value>{block.value or ''}</value>")
            lines.append(f"  </{label}>")
        lines.append("</memory_blocks>")

        return [ContextPart.memory("\n".join(lines))]
