"""Few-Shot Examples Plugin.

Injects declarative few-shot examples from ``spec.examples[]`` into the LLM
``messages[]`` array before the first user message of each turn.

The examples are inserted as user/assistant message pairs **after** the system
message and **before** the actual user query.  This mimics the standard
few-shot prompting pattern used by OpenAI, Anthropic, and compatible APIs.

Implementation
--------------
Uses ``ContextContract.collect_context()`` with ``ContextPlacement.CONVERSATION_PREPEND``
so the assembler injects the role-bearing message objects at the right position
(before the first user message) without direct ``messages[]`` mutation via a hook.

Architecture
------------
- Loaded by :func:`AgentBuilder.from_manifest` (section 5b) when the agent
  manifest contains a non-empty ``spec.examples`` list.
- Refs (``bundle://`` or local file) are resolved at build time by
  :mod:`mas.runtime.manifest.bundle_loader`; this plugin receives an
  already-resolved flat list of ``{prompt, response, tags?}`` dicts.
- Injection is idempotent: the assembler only injects CONVERSATION_PREPEND
  parts on the first turn (step 0) when they haven't been inserted yet.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.context_contract import (
    CollectContextRequest,
    ContextContract,
    ContextPart,
    ContextPlacement,
)

logger = logging.getLogger(__name__)


class FewShotPlugin(ContextContract):
    """Injects few-shot examples before the first user message via
    ``ContextPlacement.CONVERSATION_PREPEND``.

    The assembler handles this placement by inserting the role-bearing
    message objects (user/assistant pairs) before the first user message
    in ``messages[]``.  No direct mutation via ``on_pre_llm_call`` needed.

    Parameters
    ----------
    examples:
        Flat list of ``{prompt, response, tags?}`` dicts, already resolved
        from the manifest.  Each element produces two messages:
        ``{role: user, content: <prompt>}`` and
        ``{role: assistant, content: <response>}``.
    """

    def __init__(self, examples: List[Dict[str, Any]]) -> None:
        super().__init__()
        self.examples: List[Dict[str, Any]] = [
            ex for ex in (examples or [])
            if ex.get("prompt") or ex.get("response")
        ]

    # ------------------------------------------------------------------
    # ContextContract
    # ------------------------------------------------------------------

    def collect_context(
        self,
        request: Optional[CollectContextRequest] = None,
    ) -> List[ContextPart]:
        """Return few-shot examples as a CONVERSATION_PREPEND context part.

        The assembler inserts these as user/assistant message objects before
        the first user message (idempotent per turn).
        """
        if not self.examples:
            return []

        pairs: List[Dict[str, str]] = []
        for ex in self.examples:
            p = ex.get("prompt", "")
            r = ex.get("response", "")
            if p:
                pairs.append({"role": "user", "content": p})
            if r:
                pairs.append({"role": "assistant", "content": r})

        if not pairs:
            return []

        logger.debug(
            "FewShotPlugin: contributing %d example messages via CONVERSATION_PREPEND",
            len(pairs),
        )
        return [
            ContextPart(
                content=f"Few-shot examples ({len(self.examples)} example(s))",
                placement=ContextPlacement.CONVERSATION_PREPEND,
                source="few_shot",
                section_id="few_shot/examples",
                priority=10,
                pinned=True,
                metadata={"examples": pairs},
                provenance={
                    "mechanism": "few_shot_injection",
                    "trigger": "runtime_default",
                    "actor": "few_shot",
                    "source_type": "few_shot",
                },
            )
        ]
