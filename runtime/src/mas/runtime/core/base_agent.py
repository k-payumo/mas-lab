# LAYER: L1 — Mealy Machine Core  (OS analogue: Kernel / Scheduler)
# BaseAgent is the minimal execution unit that the main loop drives.
# It holds identity, recorder, and plugin registry — nothing else.
"""
BaseAgent - Minimal agent skeleton.

This is the absolute minimum required for an agent to run with plugins.
All other functionality is added via plugins or specialized subclasses.

Design Philosophy:
- Agent = ID + optional recorder + plugin registry
- Behavior is composed via plugin registration
- AgentRuntime adds production infrastructure (config, mcp, middleware)
"""

from typing import Any, Optional

from .plugin_registry import PluginRegistry


class BaseAgent:
    """
    Minimal agent skeleton.

    This is the foundation for all agents. It provides:
    1. Agent identity (agent_id)
    2. Optional event recording (recorder)
    3. Plugin registry for composition

    Example:
        agent = BaseAgent(agent_id="my-agent")
        agent.register_plugin(MyPlugin())
    """
    
    def __init__(self, agent_id: str, recorder: Optional[Any] = None, **kwargs):
        """
        Initialize minimal agent.
        
        Args:
            agent_id: Unique identifier for this agent
            recorder: Optional event recorder (for observability)
            **kwargs: Additional arguments (ignored, for cooperative inheritance)
        """
        self.agent_id = agent_id
        self.recorder = recorder
        self.plugins = PluginRegistry(self)

    @property
    def registry(self) -> PluginRegistry:
        """Alias for ``self.plugins`` — many plugins use ``agent.registry``."""
        return self.plugins

    def register_plugin(self, instance: Any, name: str = "", priority: int = 100) -> None:
        """Register a plugin instance on this agent (idempotent by name)."""
        self.plugins.register_plugin(instance, name=name, priority=priority)

    def unregister_plugin(self, name: str) -> bool:
        """Deregister a plugin by name.  Returns True if found and removed."""
        return self.plugins.unregister_plugin(name)

    # -- Base functions (§16.1 / RUNTIME_ARCHITECTURE_REFERENCE §5) -----------
    # These are the five atomic operations that design-pattern plugins call on
    # the agent.  Subclasses (e.g. AgentRuntime) must override every method.
    # Keeping them here on BaseAgent makes the contract visible at L1 and
    # prevents pattern plugins from reaching down to LLM/tool providers directly.

    def llm_call(
        self,
        messages: list,
        *,
        model: Optional[str] = None,
        **kwargs: Any,
    ) -> Any:
        """Issue a synchronous LLM completion call.

        Args:
            messages: List of ``{role, content}`` dicts.
            model:    Optional model override (resolved from config if None).

        Returns:
            An LLM response object (shape defined by ModelAccessContract).

        Raises:
            NotImplementedError: Must be overridden by AgentRuntime / subclass.
        """
        raise NotImplementedError(
            f"{type(self).__name__} must override llm_call().  "
            "Implement it by delegating to a ModelAccessContract plugin."
        )

    def tool_call(self, tool_name: str, arguments: dict, **kwargs: Any) -> Any:
        """Invoke a registered tool by name.

        Args:
            tool_name:  Tool identifier as declared in ToolContract.
            arguments:  Keyword arguments forwarded to the tool implementation.

        Returns:
            Serialisable tool result.

        Raises:
            NotImplementedError: Must be overridden by AgentRuntime / subclass.
        """
        raise NotImplementedError(
            f"{type(self).__name__} must override tool_call()."
        )

    def memory_read(self, key: str, **kwargs: Any) -> Any:
        """Read a value from the agent's memory store.

        Args:
            key: Memory key (namespace semantics defined by MemoryContract).

        Returns:
            The stored value, or ``None`` if the key does not exist.

        Raises:
            NotImplementedError: Must be overridden by AgentRuntime / subclass.
        """
        raise NotImplementedError(
            f"{type(self).__name__} must override memory_read()."
        )

    def memory_write(self, key: str, value: Any, **kwargs: Any) -> None:
        """Write a value to the agent's memory store.

        Args:
            key:   Memory key.
            value: Serialisable value to store.

        Raises:
            NotImplementedError: Must be overridden by AgentRuntime / subclass.
        """
        raise NotImplementedError(
            f"{type(self).__name__} must override memory_write()."
        )

    def send_message(self, recipient_id: str, message: Any, **kwargs: Any) -> None:
        """Send a message to another agent (MAS coordination, L6).

        Args:
            recipient_id: Target agent identifier.
            message:      Message payload (shape defined by TransportContract).

        Raises:
            NotImplementedError: Must be overridden by AgentRuntime / subclass.
        """
        raise NotImplementedError(
            f"{type(self).__name__} must override send_message()."
        )

    def __repr__(self) -> str:
        return f"BaseAgent(agent_id={self.agent_id!r})"
