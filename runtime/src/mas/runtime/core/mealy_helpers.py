"""Mealy product execution helpers for AgentRuntime.

Extracted from runtime.py to simplify llm_call/tool_call methods.
"""
import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


def execute_mealy_pre_llm(
    mealy_product: Any,
    agent_id: str,
    messages: list,
    model: str,
) -> tuple[list, str]:
    """Execute Mealy product pre-LLM phase (governance + transformation).
    
    Returns:
        (transformed_messages, transformed_model)
    """
    if not mealy_product:
        return messages, model
    
    try:
        from mas.runtime.core.plugin_adapter import select_input_for_checkpoint, context_from_hook
        mealy_input = select_input_for_checkpoint("pre_llm_call")
        hook_context = {"agent_id": agent_id}
        hook_data = {
            "messages": messages,
            "model": model,
        }
        ctx = context_from_hook(hook_context, hook_data)
        ctx.current_input = mealy_input
        
        product_result = mealy_product.step(mealy_input, ctx)
        
        # Log Mealy transitions at DEBUG level
        if logger.isEnabledFor(logging.DEBUG):
            machine_count = len(product_result)
            logger.debug("[%s] ⏱ pre_llm_call (%d sub-machines):", agent_id, machine_count)
            for machine_id, (state, output) in product_result.items():
                logger.debug("[%s]   %s: → %s", agent_id, machine_id, state)
        
        # Apply transformations from product result
        messages = ctx.metadata.get("messages", messages)
        model = ctx.metadata.get("model", model)
        return messages, model
    except Exception as e:
        logger.error("[%s] Mealy product pre-LLM execution failed: %s", agent_id, e)
        raise


def execute_mealy_post_llm(
    mealy_product: Any,
    agent_id: str,
    response: Any,
    model: str,
) -> None:
    """Execute Mealy product post-LLM phase (observability)."""
    if not mealy_product:
        return
    
    try:
        from mas.runtime.core.plugin_adapter import select_input_for_checkpoint, context_from_hook
        mealy_input = select_input_for_checkpoint("post_llm_call")
        post_data = {
            "content": response.content,
            "usage": response.usage,
            "tool_calls": response.tool_calls,
            "model": model,
        }
        if hasattr(response, 'thinking') and response.thinking:
            post_data["thinking"] = response.thinking
            
        ctx = context_from_hook({"agent_id": agent_id}, post_data)
        ctx.current_input = mealy_input
        
        product_result = mealy_product.step(mealy_input, ctx)
        
        # Log Mealy transitions at DEBUG level
        if logger.isEnabledFor(logging.DEBUG):
            machine_count = len(product_result)
            logger.debug("[%s] ⏱ post_llm_call (%d sub-machines):", agent_id, machine_count)
            for machine_id, (state, output) in product_result.items():
                logger.debug("[%s]   %s: → %s", agent_id, machine_id, state)
    except Exception as e:
        logger.warning("[%s] Mealy product post-LLM execution failed: %s", agent_id, e)


def execute_mealy_pre_tool(
    mealy_product: Any,
    agent_id: str,
    tool_name: str,
    arguments: dict,
) -> None:
    """Execute Mealy product pre-tool phase (governance)."""
    if not mealy_product:
        return
    
    try:
        from mas.runtime.core.plugin_adapter import select_input_for_checkpoint, context_from_hook
        mealy_input = select_input_for_checkpoint("pre_tool_call")
        ctx = context_from_hook(
            {"agent_id": agent_id},
            {"tool_name": tool_name, "arguments": arguments}
        )
        ctx.current_input = mealy_input
        
        product_result = mealy_product.step(mealy_input, ctx)
        
        if logger.isEnabledFor(logging.DEBUG):
            machine_count = len(product_result)
            logger.debug("[%s] ⏱ pre_tool_call (%d sub-machines):", agent_id, machine_count)
            for machine_id, (state, output) in product_result.items():
                logger.debug("[%s]   %s: → %s", agent_id, machine_id, state)
    except Exception as e:
        logger.error("[%s] Mealy product pre-tool execution failed: %s", agent_id, e)
        raise


def execute_mealy_post_tool(
    mealy_product: Any,
    agent_id: str,
    tool_name: str,
    result: Any,
) -> None:
    """Execute Mealy product post-tool phase (observability)."""
    if not mealy_product:
        return
    
    try:
        from mas.runtime.core.plugin_adapter import select_input_for_checkpoint, context_from_hook
        mealy_input = select_input_for_checkpoint("post_tool_call")
        ctx = context_from_hook(
            {"agent_id": agent_id},
            {"tool_name": tool_name, "result": result}
        )
        ctx.current_input = mealy_input
        
        product_result = mealy_product.step(mealy_input, ctx)
        
        if logger.isEnabledFor(logging.DEBUG):
            machine_count = len(product_result)
            logger.debug("[%s] ⏱ post_tool_call (%d sub-machines):", agent_id, machine_count)
            for machine_id, (state, output) in product_result.items():
                logger.debug("[%s]   %s: → %s", agent_id, machine_id, state)
    except Exception as e:
        logger.warning("[%s] Mealy product post-tool execution failed: %s", agent_id, e)
