"""Contract mixins — composable access capabilities.

These mixins express HOW content flows to/from cognition.  A contract
composes one or more of these to declare its access capabilities:

    Searchable  — content is retrievable by semantic similarity
    Mutable     — content can be written/updated during execution
    Invocable   — actions can be triggered by the LLM at runtime

Every mixin maps to a ContextProvenance.mechanism:
    collect_context() alone  → mechanism="inject"   (static grounding)
    Searchable.search()      → mechanism="rag"      (retrieval)
    Invocable.invoke()       → mechanism="tool_call" (invocation)
    Mutable.write()          → (outbound, no mechanism — produces future context)

New content sources sharing the same capabilities get the same interface
automatically — extend the semantic without changing the contract.

Composition:
    ToolContract     = CapabilityContract + Invocable
    MemoryContract   = CapabilityContract + Searchable + Mutable
    SkillPlugin      = ContextContract + Searchable
    SessionContract  = BasePlugin + Mutable
    ContextContract  = BasePlugin (collect_context only — pure injection)

Note: these mixins describe the SEMANTIC capability of a content source,
not the transport protocol.  A tool served over MCP and a tool served as
a local Python class both implement Invocable — MCP is infrastructure.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


class Searchable:
    """Mixin for content sources that support semantic/similarity search.

    When a plugin inherits Searchable, the runtime knows it can issue
    relevance-based retrieval against it.  Results arrive as ContextPart
    with mechanism="rag".

    Examples: memory stores, skill indices, knowledge bases, document stores.
    """

    def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        filters: Optional[Dict[str, Any]] = None,
    ) -> list:
        """Retrieve content by semantic similarity.

        Returns items (ContextPart objects or raw dicts) with provenance
        mechanism="rag".
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} declares Searchable but does not implement search()"
        )


class Mutable:
    """Mixin for content sources that can be written during execution.

    When a plugin inherits Mutable, the runtime knows it maintains
    persistent state that can be updated.  Writes produce future context
    (the written content becomes available in subsequent collect_context calls).

    Examples: memory stores, session state, shared blackboards.
    """

    def read(self, key: str, **kwargs: Any) -> Any:
        """Read a value from the mutable store."""
        raise NotImplementedError(
            f"{self.__class__.__name__} declares Mutable but does not implement read()"
        )

    def write(self, key: str, value: Any, **kwargs: Any) -> None:
        """Write a value to the mutable store."""
        raise NotImplementedError(
            f"{self.__class__.__name__} declares Mutable but does not implement write()"
        )


class Invocable:
    """Mixin for content sources that expose actions the LLM can trigger.

    When a plugin inherits Invocable, the runtime knows it exposes
    a set of named actions.  Invocation results arrive as ContextPart
    with mechanism="tool_call".

    Examples: tools, agent delegates, external APIs, calculators.
    """

    def list_actions(self) -> List[Dict[str, Any]]:
        """List available actions with their schemas.

        Each dict should contain at minimum:
            {"name": str, "description": str, "parameters": dict}
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} declares Invocable but does not implement list_actions()"
        )

    def invoke(self, name: str, arguments: Dict[str, Any]) -> Any:
        """Invoke a named action with arguments.

        Returns the action result (will be wrapped in ContextPart by the runtime).
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} declares Invocable but does not implement invoke()"
        )
