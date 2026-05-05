"""Few-Shot Examples Plugin.

Injects declarative few-shot examples from ``spec.examples[]`` into the LLM
``messages[]`` array before the first LLM call of each turn.

The examples are inserted as user/assistant message pairs **after** the system
message and **before** the actual user query.  This mimics the standard
few-shot prompting pattern used by OpenAI, Anthropic, and compatible APIs.

Structural note — why this plugin does NOT use ContextContract
--------------------------------------------------------------
Few-shot examples are role-bearing message objects (``{role: user}``,
``{role: assistant}``), not system-role text sections.  ``ContextContract``
and the ``ContextAssemblerPlugin`` only manage system-message content and
user-message wrappers (``USER_PREPEND`` / ``USER_APPEND`` placements).
They cannot inject conversation-role message objects into the middle of the
history.

This plugin is therefore a deliberate structural exception: it injects
directly into ``messages[]`` at step 0 only (idempotent), before the
assembler runs.  It must be registered with a lower priority number than
``ContextAssemblerPlugin`` (i.e. earlier in the pipeline) so the assembler
sees the examples as part of the existing history.

Architecture
------------
- Loaded by :func:`AgentBuilder.from_manifest` (section 5b) when the agent
  manifest contains a non-empty ``spec.examples`` list.
- Refs (``bundle://`` or local file) are resolved at build time by
  :mod:`mas.runtime.manifest.bundle_loader`; this plugin receives an
  already-resolved flat list of ``{prompt, response, tags?}`` dicts.
- Injection happens on the **first step only** (``step == 0``) to avoid
  duplicating the examples on every loop iteration.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from .core_plugins import BasePlugin

logger = logging.getLogger(__name__)


class FewShotPlugin(BasePlugin):
    """Injects few-shot examples into ``messages[]`` before the first LLM call.

    Parameters
    ----------
    examples:
        Flat list of ``{prompt, response, tags?}`` dicts, already resolved
        from the manifest.  Each element produces two messages:
        ``{role: user, content: <prompt>}`` and
        ``{role: assistant, content: <response>}``.

    Injection position
    ------------------
    The examples are inserted after the last ``system`` message (index 0 in
    practice) and before the first ``user`` message.  If no ``user`` message
    is found, they are appended at the end of the list.

    Example — messages before injection::

        [
            {"role": "system",    "content": "You are a helpful assistant."},
            {"role": "user",      "content": "What is 2 + 2?"},
        ]

    After injection with one example ``{prompt: "1 + 1?", response: "2"}``::

        [
            {"role": "system",    "content": "You are a helpful assistant."},
            {"role": "user",      "content": "1 + 1?"},
            {"role": "assistant", "content": "2"},
            {"role": "user",      "content": "What is 2 + 2?"},
        ]
    """

    def __init__(self, examples: List[Dict[str, Any]]) -> None:
        super().__init__()
        # Filter out empty entries at construction time.
        self.examples: List[Dict[str, Any]] = [
            ex for ex in (examples or [])
            if ex.get("prompt") or ex.get("response")
        ]

    # ------------------------------------------------------------------
    # Hook
    # ------------------------------------------------------------------

    def on_pre_llm_call(
        self,
        data: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Optional[Dict[str, Any]]:
        """Inject few-shot examples into messages[] on step 0.

        Only fires on the first LLM call (``step == 0``) to avoid injecting
        examples on every reasoning iteration.
        """
        if data is None:
            return data

        # Guard: skip on all steps except the first.
        step = kwargs.get("step", 0)
        if step != 0:
            return data

        messages: List[Dict[str, Any]] = list(data.get("messages") or [])
        if not messages or not self.examples:
            return data

        # Find the insertion point: just before the first "user" message.
        first_user_idx = next(
            (i for i, m in enumerate(messages) if m.get("role") == "user"),
            len(messages),
        )

        # Build flat user/assistant pairs for all examples.
        injected: List[Dict[str, str]] = []
        for ex in self.examples:
            p = ex.get("prompt", "")
            r = ex.get("response", "")
            if p:
                injected.append({"role": "user", "content": p})
            if r:
                injected.append({"role": "assistant", "content": r})

        if not injected:
            return data

        new_messages = messages[:first_user_idx] + injected + messages[first_user_idx:]
        logger.debug(
            "FewShotPlugin: injected %d example messages before user message (step 0)",
            len(injected),
        )
        return {**data, "messages": new_messages}
