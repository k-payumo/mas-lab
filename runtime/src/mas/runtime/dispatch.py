"""Contract dispatch — generic hook-wrapped execution.

Eliminates boilerplate in the runtime by providing a single dispatch
pattern that wraps any contract call with pre/post hooks.

Every capability call follows the same structure:
    1. Build hook_data from arguments
    2. Execute pre_{operation} hooks (governance + transformation)
    3. Execute the actual contract operation
    4. Execute post_{operation} hooks (observability + post-processing)
    5. Return the result

This module codifies that pattern so the runtime doesn't repeat it
for every contract type.

Architecture alignment:
    Manifest section  →  Contract  →  dispatch()  →  Plugin
    ─────────────────────────────────────────────────────────
    spec.models       →  ModelContract    →  llm dispatch
    spec.tools        →  ToolContract     →  tool dispatch
    spec.memory       →  MemoryContract   →  memory dispatch
    flavour.budget    →  BudgetContract   →  governance (via hooks)
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)


def dispatch_with_hooks(
    plugins: Any,
    pre_hook: str,
    post_hook: str,
    execute_fn: Callable[[Dict[str, Any]], Any],
    hook_data: Dict[str, Any],
    *,
    post_transform: Optional[Callable[[Any, Any], Any]] = None,
    **hook_context: Any,
) -> Any:
    """Execute a contract operation wrapped with pre/post hooks.

    Args:
        plugins: The plugin registry (provides execute_hooks).
        pre_hook: Name of the pre-operation hook (e.g. "pre_tool_call").
        post_hook: Name of the post-operation hook (e.g. "post_tool_call").
        execute_fn: Callable that receives the (possibly modified) hook_data
                    and executes the actual operation.
        hook_data: Initial data passed to the pre-hook.
        post_transform: Optional callable(result, post_hook_data) → final_result.
                        When None, uses the default: return post_data.get("result", result).
        **hook_context: Additional context kwargs passed to both hooks.

    Returns:
        The final result after post-hook processing.
    """
    # Pre-hook: governance and transformation plugins may modify the data
    hook_data = plugins.execute_hooks(pre_hook, hook_data, **hook_context)

    # Execute the contract operation
    result = execute_fn(hook_data or {})

    # Post-hook: observability and post-processing
    post_data = plugins.execute_hooks(post_hook, result, **hook_context)

    # Apply transformation
    if post_transform is not None:
        return post_transform(result, post_data)
    return post_data if post_data is not None else result


def dispatch_tool(
    plugins: Any,
    tool_provider: Any,
    tool_name: str,
    arguments: Dict[str, Any],
    **hook_context: Any,
) -> Any:
    """Dispatch a tool call with pre/post hooks.

    Convenience wrapper for the common tool dispatch pattern.
    """
    hook_context.setdefault("tool_name", tool_name)

    def _execute(hd: Dict[str, Any]) -> Any:
        return tool_provider.call_tool(
            tool_name,
            hd.get("arguments", arguments),
        )

    def _post_transform(result: Any, post_data: Any) -> Any:
        return (post_data or {}).get("result", result)

    return dispatch_with_hooks(
        plugins,
        pre_hook="pre_tool_call",
        post_hook="post_tool_call",
        execute_fn=_execute,
        hook_data={"arguments": arguments},
        post_transform=_post_transform,
        **hook_context,
    )


def dispatch_memory_read(
    plugins: Any,
    memory_provider: Any,
    key: str,
    agent_id: str,
    **query: Any,
) -> Any:
    """Dispatch a memory read with pre/post hooks."""

    def _execute(hd: Dict[str, Any]) -> Any:
        final_key = hd.get("key", key)
        final_query = hd.get("query", query)
        try:
            return memory_provider.read_memory(final_key, **final_query)
        except RuntimeError:
            return None

    result = dispatch_with_hooks(
        plugins,
        pre_hook="pre_memory_read",
        post_hook="post_memory_read",
        execute_fn=_execute,
        hook_data={"key": key, "query": query},
        agent_id=agent_id,
    )
    return result


def dispatch_memory_write(
    plugins: Any,
    memory_provider: Any,
    key: str,
    value: Any,
    agent_id: str,
    **metadata: Any,
) -> None:
    """Dispatch a memory write with pre/post hooks."""

    def _execute(hd: Dict[str, Any]) -> None:
        final_value = value
        if isinstance(hd, dict):
            final_value = hd.get("value", value)
        try:
            memory_provider.write_memory(key, {"value": final_value})
            plugins.execute_hooks(
                "post_memory_store",
                {"key": key, "value": final_value},
                agent_id=agent_id,
                memory_type=key,
                status="success",
            )
        except RuntimeError:
            pass

    plugins.execute_hooks(
        "pre_memory_store",
        {"key": key, "value": value, "metadata": metadata},
        agent_id=agent_id,
        memory_type=key,
    )
    _execute({})
