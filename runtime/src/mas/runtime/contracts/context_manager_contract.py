"""ContextManagerContract — interface for conversation-history management strategies.

A context manager controls what happens to the *past* user/assistant turns
before each LLM call.  It does NOT touch context parts (ContextPart) or the
current user message — those are the ContextAssemblerPlugin's responsibility.

Contract
--------
One method: ``manage_history(past, budget_tokens) -> List[Dict]``

    past:
        All user/assistant messages *before* the current user turn, in
        chronological order.  The current user message is never passed here —
        the assembler handles it separately.

    budget_tokens:
        Hint from the assembler.  0 = unconstrained.  Implementations MAY use
        this to trigger early trimming even below ``max_messages``.

    returns:
        A (possibly shorter / compressed) version of ``past``.  The returned
        list must contain only ``{"role": …, "content": …}`` dicts.

Builtin implementations
-----------------------
Stack              — keep all messages (unbounded) or last N if max_messages set.
                     **This is the default.**
SlidingWindow      — keep last ``max_turns`` exchange *pairs* (user+assistant).
Summarising        — compress old turns into a condensed block via an LLM call.

Registration
------------
CMFactory._REGISTRY maps the names used in ``spec.context_manager.type``
to their implementation classes.  Call ``CMFactory.create(spec)`` to
instantiate the right strategy from a manifest ContextManagerSpec.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, List


class ContextManagerContract(ABC):
    """Abstract base for conversation-history management strategies.

    Subclasses must implement :meth:`manage_history`.

    Example::

        class StackConversation(ContextManagerContract):
            def __init__(self, max_messages: int | None = None):
                self.max_messages = max_messages

            def manage_history(self, past, budget_tokens):
                if self.max_messages is None:
                    return past
                return past[-self.max_messages:]
    """

    @abstractmethod
    def manage_history(
        self,
        past: List[Dict[str, Any]],
        budget_tokens: int,
    ) -> List[Dict[str, Any]]:
        """Trim or compress *past* conversation turns.

        Parameters
        ----------
        past:
            Chronological list of ``{"role": …, "content": …}`` dicts,
            excluding the current (live) user message.
        budget_tokens:
            Token budget hint from the assembler.  0 = unconstrained.

        Returns
        -------
        List[Dict[str, Any]]
            Possibly shorter version of *past*.
        """
