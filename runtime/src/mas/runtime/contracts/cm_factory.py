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
    """Factory for instantiating context-manager (ConversationStrategy) instances.
    
    Migrated to use centralized registry at mas.runtime.registry.
    """

    _initialized = False

    # ------------------------------------------------------------------
    # Registry management
    # ------------------------------------------------------------------

    @classmethod
    def _ensure_registry(cls) -> None:
        """Ensure the central registry is initialized."""
        if not cls._initialized:
            from mas.runtime.registry import get_registry
            get_registry()
            cls._initialized = True

    @classmethod
    def register(cls, name: str, cls_: Type[ContextManagerContract]) -> None:
        """Register a custom context manager under *name*.
        
        Delegates to central registry.
        """
        cls._ensure_registry()
        from mas.runtime.registry import register_plugin
        urn = f"mas.cm.{name}" if not name.startswith("mas.") else name
        register_plugin(urn, cls_, shortcuts=[name])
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

        # Resolve from central registry using type-based lookup
        # This matches the manifest schema: spec.context_manager.type="stack"
        from mas.runtime.registry import get_registry
        registry = get_registry()
        
        # Try type-based resolution first (matches manifest structure)
        variant_info = registry.resolve_by_type("cm", resolved_name)
        
        # Fallback to generic resolution
        if variant_info is None:
            variant_info = registry.resolve(resolved_name)
        
        if variant_info is None:
            _log.warning(
                "CMFactory: unknown context manager '%s', falling back to 'stack'.",
                resolved_name,
            )
            variant_info = get_registry().resolve("stack")
            if variant_info is None:
                from mas.library.standard.plugins.context.assembler import StackConversation
                cls_ = StackConversation
            else:
                cls_ = variant_info.load_class()
        else:
            cls_ = variant_info.load_class()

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
