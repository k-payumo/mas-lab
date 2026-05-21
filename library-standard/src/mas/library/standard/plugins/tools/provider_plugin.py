"""Tool Provider Plugin - Abstract tool execution interface.

Base plugin for tool execution, independent of backend implementation.
Different backends (MCP, local registry, HTTP) implement this interface.

Implementations:
- MCPPlugin: MCP protocol implementation (see mcp_plugin.py)
- LocalToolProvider: Local registry (future)
- HTTPToolProvider: HTTP API (future)
"""

from typing import Any, Dict, List, Optional

from ..core_plugins import BasePlugin


class ToolProviderPlugin(BasePlugin):
    """Base plugin for tool execution.

    Abstracts tool calls from their source (MCP, local, HTTP, etc.).
    Subclasses must implement ``list_tools()`` and ``call_tool()``.

    The ``on_collect_tools`` / ``on_execute_tool`` hook methods bridge this
    plugin into the ``PluginRegistry`` hook pipeline so the runtime's
    ``_CompositeToolProvider`` can discover and dispatch to these tools.
    """

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute a tool with given arguments."""
        raise NotImplementedError

    def list_tools(self) -> List[Dict[str, Any]]:
        """List available tools (name, description, parameters)."""
        raise NotImplementedError

    # ------------------------------------------------------------------
    # PluginRegistry hook bridge
    # ------------------------------------------------------------------

    def on_collect_tools(self, **kwargs) -> List[Dict[str, Any]]:
        """Hook: expose this provider's tools to the registry.

        Each tool dict is tagged with ``_provenance`` (T5 evidence metadata)
        so downstream consumers know which plugin provided it.
        """
        provenance = getattr(self, "plugin_id", None) or type(self).__name__
        tools = self.list_tools()
        for t in tools:
            t.setdefault("_provenance", provenance)
        return tools

    def on_execute_tool(
        self, tool_name: str, arguments: Dict[str, Any], **kwargs
    ) -> Optional[Dict[str, Any]]:
        """Hook: execute *tool_name* if this provider owns it, else return None."""
        tools = self.list_tools()
        if any(t.get("name") == tool_name for t in tools):
            return self.call_tool(tool_name, arguments)
        return None
