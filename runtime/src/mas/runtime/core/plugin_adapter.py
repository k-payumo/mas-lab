"""
Phase 2.3: Integration Adapter for Runtime.py

This module provides a hybrid execution mode where runtime.py can route
execution through either the Mealy product machine OR the classic hook
system, depending on availability and configuration.

The adapter handles:
1. Converting hook_context (dict) → TransitionContext (Mealy formal type)
2. Extracting guard metadata from hook_data
3. Falling back to hooks if product is unavailable
4. Logging divergence for debugging

Usage:
    from mas.runtime.core.plugin_adapter import execute_with_product_fallback
    
    # In runtime.py pre_llm_call:
    hook_data = execute_with_product_fallback(
        plugins,
        "pre_llm_call",
        hook_data,
        Input.USER_MESSAGE,  # Mealy input
        hook_context,
    )
"""

import logging
from typing import Any, Dict, Optional

from .mealy_machine import Input, TransitionContext

logger = logging.getLogger(__name__)


def context_from_hook(
    hook_context: Dict[str, Any],
    hook_data: Optional[Dict[str, Any]] = None,
) -> TransitionContext:
    """
    Convert hook_context (plain dict) → TransitionContext (Mealy type).
    
    Maps hook_context keys to TransitionContext fields and embeds hook_data
    in the metadata dict for guard evaluation.
    
    Args:
        hook_context: Dict with "agent_id", "checkpoint", etc. from runtime
        hook_data: Optional hook data dict (messages, model, tools, etc.)
        
    Returns:
        TransitionContext ready for product.step()
    """
    agent_id = hook_context.get("agent_id", "unknown")
    checkpoint = hook_context.get("checkpoint", "unknown")
    
    # Extract security metadata from hook_context if present
    metadata = {
        "checkpoint": checkpoint,
        "payload": hook_data or {},
        "budget": hook_context.get("budget", {}),
        "access_level": hook_context.get("access_level", "default"),
        "security_annotations": hook_context.get("security_annotations", {}),
    }
    
    # Add any other hook context fields prefixed with underscore (for internal use)
    for key, value in hook_context.items():
        if key.startswith("_") and key not in metadata:
            metadata[key] = value
    
    return TransitionContext(
        agent_id=agent_id,
        current_input=Input.USER_MESSAGE,  # Will be set by caller
        metadata=metadata,
    )


def execute_with_product_fallback(
    plugins: Any,  # PluginRegistry instance
    hook_name: str,
    hook_data: Optional[Dict[str, Any]],
    mealy_input: Input,
    hook_context: Dict[str, Any],
    enable_product: bool = True,
) -> Optional[Dict[str, Any]]:
    """
    Execute a hook checkpoint with optional Mealy product composition.
    
    Strategy:
    1. If enable_product=True and product exists on agent:
       a. Convert hook_context → TransitionContext
       b. Step product on mealy_input
       c. Log outputs for debugging
       d. Fall back to hooks if product.step() fails
    2. If no product or enable_product=False:
       a. Execute hooks normally
    
    Args:
        plugins: PluginRegistry instance with registered plugins
        hook_name: Hook name (e.g., "pre_llm_call", "post_context_assembly")
        hook_data: Hook data dict (will be modified in-place if hooks fire)
        mealy_input: Mealy Input enum (e.g., Input.LLM_RESPONSE)
        hook_context: Context dict with agent_id, checkpoint, etc.
        enable_product: Whether to attempt product execution
        
    Returns:
        Modified hook_data (or original if no hooks fired)
        
    Raises:
        Any exception raised by hook plugins (falls open on product failures)
    """
    if enable_product and hasattr(plugins, "step_product"):
        # Try to step product machine
        ctx = context_from_hook(hook_context, hook_data)
        ctx.current_input = mealy_input
        
        try:
            product_result = plugins.step_product(mealy_input, ctx)
            if product_result is not None:
                logger.debug(
                    f"[{hook_context.get('agent_id', '?')}] "
                    f"Product execution for {hook_name}: {product_result}"
                )
                # Product succeeded; we could log divergence here if hooks also fired
                # For now, just return original hook_data (product acts on side effects)
                return hook_data
        except Exception as e:
            logger.warning(
                f"Product execution failed for {hook_name}: {e}. "
                f"Falling back to hooks.",
                exc_info=True
            )
    
    # Fallback: execute hooks normally
    return plugins.execute_hooks(hook_name, hook_data, **hook_context)


def select_input_for_checkpoint(checkpoint_name: str) -> Input:
    """
    Map hook checkpoint name → Mealy Input enum.
    
    This provides a deterministic mapping from L5 hook names to L1 Mealy
    input symbols, enabling correct state transitions in the product machine.
    
    Args:
        checkpoint_name: Hook name (e.g., "pre_llm_call", "post_llm_call")
        
    Returns:
        Input enum (e.g., Input.USER_MESSAGE, Input.LLM_RESPONSE)
    """
    mapping = {
        "pre_llm_call": Input.USER_MESSAGE,
        "post_llm_call": Input.LLM_RESPONSE,
        "pre_tool_call": Input.USER_MESSAGE,
        "post_tool_result": Input.TOOL_RESULT,
        "post_context_assembly": Input.USER_MESSAGE,  # Observability checkpoint
        "on_checkpoint": Input.BARRIER_COMPLETE,
        "on_error": Input.ERROR_SIGNAL,
        "on_shutdown": Input.SHUTDOWN,
    }
    return mapping.get(checkpoint_name, Input.USER_MESSAGE)


if __name__ == "__main__":
    # Quick doctest
    ctx = context_from_hook(
        {"agent_id": "test-agent", "checkpoint": "pre_llm_call"},
        {"messages": [], "model": "gpt-4"},
    )
    print(f"Context: {ctx}")
    assert ctx.agent_id == "test-agent"
    assert ctx.metadata["checkpoint"] == "pre_llm_call"
    print("✅ Plugin adapter tests passed")
