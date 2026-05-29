"""RoleInstructionsProvider — bridges ManifestPromptProvider → ContextPart(SYSTEM_HEADER).

This plugin fixes the gap where ``ManifestPromptProvider.fetch_prompt()`` was
registered but never called, meaning the system prompt was dormant.

How it works
------------
1. At construction, receives a reference to a ``PromptContract`` (typically
   ``ManifestPromptProvider``).
2. In ``collect_context()``, calls ``prompt_contract.fetch_prompt({})`` to
   resolve the system prompt (from manifest inline, legacy field, or external ref).
3. Returns a ``ContextPart`` at ``SYSTEM_HEADER`` with priority 0 (first thing
   the LLM sees).

Registration
-----------
Must be registered BEFORE ``ContextAssemblerPlugin`` so the assembler can
collect the role instructions part.  The builder does this automatically.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.context_contract import (
    ContextContract,
    ContextPart,
    ContextPlacement,
)
from mas.runtime.contracts.prompt_contract import PromptContract

logger = logging.getLogger(__name__)


class RoleInstructionsProvider(ContextContract):
    """Injects the agent's role instructions (system prompt) into context.

    Consumes a ``PromptContract`` (typically ``ManifestPromptProvider``) and
    contributes a ``SYSTEM_HEADER`` context part with the resolved prompt text.

    Parameters
    ----------
    prompt_provider:
        A ``PromptContract`` instance whose ``fetch_prompt()`` returns the
        system prompt text.  If None, this plugin is a no-op.
    pinned:
        Pin the role instructions (never evicted by budget).  Default: True.
    """

    def __init__(
        self,
        prompt_provider: Optional[PromptContract] = None,
        pinned: bool = True,
    ) -> None:
        super().__init__()
        self._prompt_provider = prompt_provider
        self._pinned = pinned
        self._cached_prompt: Optional[str] = None

    def collect_context(self, request: Any = None, **_kwargs: Any) -> List[ContextPart]:
        if self._prompt_provider is None:
            return []

        # Cache the prompt — it doesn't change within a session
        if self._cached_prompt is None:
            try:
                self._cached_prompt = self._prompt_provider.fetch_prompt({})
            except (ValueError, FileNotFoundError, NotImplementedError) as exc:
                logger.warning(
                    "RoleInstructionsProvider: fetch_prompt failed (%s) — no system prompt",
                    exc,
                )
                return []

        if not self._cached_prompt:
            return []

        return [
            ContextPart(
                content=self._cached_prompt,
                placement=ContextPlacement.SYSTEM_HEADER,
                priority=0,
                source="role_instructions",
                section_id="role/instructions",
                role="instruction",
                pinned=self._pinned,
                metadata={"provider": type(self._prompt_provider).__name__},
            )
        ]
