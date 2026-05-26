"""CMFactory — factory for conversation-history (context manager) strategies.

Analogous to ``DPFactory`` for design patterns, ``CMFactory`` maps the
``spec.context_manager.type`` / ``ref`` name from an agent manifest to a
``ConversationStrategy`` (i.e. ``ContextManagerContract``) instance.

Builtin registry
----------------
    stack          — StackConversation (unbounded by default, optional max_messages)
    sliding-window — SlidingWindowConversation (last N exchange pairs)
    summarising    — SummarizingConversation (LLM-based compression)
    full-history   — ConversationStrategy (no-op, keep everything)

Usage::

    from mas.runtime.contracts.cm_factory import CMFactory
    from mas.runtime.manifest.schema.agent import ContextManagerSpec

    spec = ContextManagerSpec(type="stack", params={"max_messages": 40})
    strategy = CMFactory.create(spec)
    # → StackConversation(max_messages=40)
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional, Type

from .context_manager_contract import ContextManagerContract

_log = logging.getLogger(__name__)


class CMFactory:
    """Factory for instantiating context-manager (ConversationStrategy) instances."""

    # Populated lazily in _ensure_registry() to avoid circular imports at
    # module load time (context_assembler imports from contracts which would
    # then need to import back here).
    _REGISTRY: Dict[str, Type[ContextManagerContract]] = {}

    # ------------------------------------------------------------------
    # Registry management
    # ------------------------------------------------------------------

    @classmethod
    def _ensure_registry(cls) -> None:
        """Lazily populate the registry on first use."""
        if cls._REGISTRY:
            return
        from mas.library.standard.plugins.context.assembler import (
            ConversationStrategy,
            SlidingWindowConversation,
            StackConversation,
            SummarizingConversation,
        )
        cls._REGISTRY = {
            # Default
            "stack": StackConversation,
            # Explicit aliases
            "sliding-window": SlidingWindowConversation,
            "sliding_window": SlidingWindowConversation,
            "summarising": SummarizingConversation,
            "summarizing": SummarizingConversation,
            # No-op / keep everything (explicit full history)
            "full-history": ConversationStrategy,
            "full_history": ConversationStrategy,
            "noop": ConversationStrategy,
        }

    @classmethod
    def register(cls, name: str, cls_: Type[ContextManagerContract]) -> None:
        """Register a custom context manager under *name*."""
        cls._ensure_registry()
        cls._REGISTRY[name] = cls_
        _log.debug("CMFactory: registered '%s' → %s", name, cls_.__name__)

    # ------------------------------------------------------------------
    # Factory method
    # ------------------------------------------------------------------

    @classmethod
    def create(
        cls,
        spec: Optional[Any] = None,
        *,
        name: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> "ContextManagerContract":
        """Instantiate a ConversationStrategy from a ContextManagerSpec or kwargs.

        Parameters
        ----------
        spec:
            A ``ContextManagerSpec`` instance (from the agent manifest).
            When *None* the factory uses *name* + *params*.
        name:
            Name override.  Falls back to ``spec.resolved_ref()`` if *spec*
            is provided.  ``"stack"`` if neither is set.
        params:
            Constructor keyword arguments.  Falls back to ``spec.params`` if
            *spec* is provided.

        Returns
        -------
        ContextManagerContract
            Ready-to-use strategy instance.

        Examples
        --------
        ::

            # From manifest spec
            CMFactory.create(ContextManagerSpec(type="stack", params={"max_messages": 20}))

            # Explicit kwargs
            CMFactory.create(name="sliding-window", params={"max_turns": 15})

            # Default (stack, unbounded)
            CMFactory.create()
        """
        cls._ensure_registry()

        resolved_name: str
        resolved_params: Dict[str, Any]

        if spec is not None:
            resolved_name = name or spec.resolved_ref()
            resolved_params = {**spec.params, **(params or {})}
        else:
            resolved_name = name or "stack"
            resolved_params = params or {}

        cls_ = cls._REGISTRY.get(resolved_name)
        if cls_ is None:
            _log.warning(
                "CMFactory: unknown context manager '%s', falling back to 'stack'.",
                resolved_name,
            )
            cls._ensure_registry()
            from mas.library.standard.plugins.context.assembler import StackConversation
            cls_ = StackConversation

        try:
            instance = cls_(**resolved_params)  # type: ignore[call-arg]
        except TypeError as exc:
            _log.warning(
                "CMFactory: failed to instantiate %s with params %s: %s. "
                "Falling back to defaults.",
                cls_.__name__,
                resolved_params,
                exc,
            )
            instance = cls_()  # type: ignore[call-arg]

        _log.debug(
            "CMFactory: created %s(params=%s)",
            instance.__class__.__name__,
            resolved_params,
        )
        return instance

    @classmethod
    def default(cls) -> "ContextManagerContract":
        """Return the default context manager (Stack, unbounded)."""
        cls._ensure_registry()
        from mas.library.standard.plugins.context.assembler import StackConversation
        return StackConversation()
