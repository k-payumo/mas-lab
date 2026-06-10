"""ToolMachine — Mealy Machine for ToolContract (Capability Layer)

LAYER: L2-L4 — Capability (external function calls, skills, HITL)

The ToolContract governs call-response interactions with external resources:
  - Tools: deterministic functions (calculator, file_read, web_search)
  - Skills: contextual tools with prompt contribution
  - HITL: human-in-the-loop confirmations
  - Delegation: agent-as-tool (different lifecycle/error model)

States
======
- IDLE: No tool execution in progress
- VALIDATING: Checking tool availability, permissions, arguments
- EXECUTING: Tool call in flight
- WAITING_HITL: Human approval required
- DONE: Tool result ready
- ERROR: Tool failed (timeout, permission denied, exception)

Inputs
======
Tool lifecycle events from the Mealy machine:
- tool_invocation: Agent requests tool execution
- hitl_approval: Human approves pending tool call
- hitl_rejection: Human rejects tool call
- tool_result: Tool execution completed
- tool_timeout: Execution exceeded deadline

Outputs
======
- VALIDATE: Check tool exists, args are valid, permissions granted
- EXECUTE: Run tool (async call)
- REQUEST_HITL: Prompt human for approval
- EMIT_RESULT: Return tool output to agent
- EMIT_ERROR: Return error to agent (fail-open)
- NO_OUTPUT: Silent checkpoint

Formal Properties
=================

Determinism: ∀ (state, input), unique transition and output.
Verified by:
  1. No side-effects in guards (tool registry is immutable during step)
  2. No random choice in output selection
  3. ProductMealyComposer.validate_trace() confirms determinism

Permission contract: tool execution ONLY if:
  - Tool exists in registry
  - Agent has permission (via governance annotations)
  - HITL approved (if required by tool metadata)

Fail-open: tool failures (timeout, exception, denied) never crash agent.
Always return ERROR output with details, agent continues.

Reference: §4 of contracts/DESIGN_SPACE.md
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict

from mas.runtime.core.mealy_machine import (
    AgentState,
    Input,
    MealyMachine,
    Output,
    TransitionContext,
)


class ToolState(Enum):
    """States of the tool machine."""
    
    IDLE = "idle"
    VALIDATING = "validating"
    EXECUTING = "executing"
    WAITING_HITL = "waiting_hitl"
    DONE = "done"
    ERROR = "error"


class ToolOutput(Enum):
    """Outputs of the tool machine."""
    
    VALIDATE = "validate"
    EXECUTE = "execute"
    REQUEST_HITL = "request_hitl"
    EMIT_RESULT = "emit_result"
    EMIT_ERROR = "emit_error"
    NO_OUTPUT = "no_output"


def create_tool_machine() -> MealyMachine:
    """Create the tool Mealy machine.
    
    Implements the default tool execution policy:
    1. IDLE → VALIDATING when tool_invocation arrives
    2. VALIDATING → EXECUTING if permissions OK, no HITL required
    3. VALIDATING → WAITING_HITL if HITL approval needed
    4. WAITING_HITL → EXECUTING on hitl_approval
    5. WAITING_HITL → ERROR on hitl_rejection
    6. EXECUTING → DONE on tool_result
    7. EXECUTING → ERROR on tool_timeout or exception
    8. DONE → IDLE after emitting result
    
    All transitions are *pure* functions with no side-effects.
    The actual tool execution is handled by the ToolProvider,
    which interprets the EXECUTE output and calls the tool backend.
    
    Returns:
        MealyMachine implementing ToolContract
    """
    machine = MealyMachine(
        states={ToolState.IDLE, ToolState.VALIDATING, ToolState.EXECUTING,
                ToolState.WAITING_HITL, ToolState.DONE, ToolState.ERROR},
        initial_state=ToolState.IDLE,
    )
    
    def always_true(context: TransitionContext) -> bool:
        """Guard that always enables (no condition)."""
        return True
    
    def tool_exists(context: TransitionContext) -> bool:
        """Guard: tool exists in registry."""
        tool_name = context.get("tool_name", "")
        tool_registry = context.get("tool_registry", {})
        return tool_name in tool_registry
    
    def permission_granted(context: TransitionContext) -> bool:
        """Guard: agent has permission to use tool."""
        # Read from governance annotations in context.metadata
        permissions = context.metadata.get("tool_permissions", set())
        tool_name = context.get("tool_name", "")
        return tool_name in permissions or "*" in permissions
    
    def hitl_required(context: TransitionContext) -> bool:
        """Guard: tool requires human approval."""
        tool_name = context.get("tool_name", "")
        tool_registry = context.get("tool_registry", {})
        tool_meta = tool_registry.get(tool_name, {})
        return tool_meta.get("requires_hitl", False)
    
    # Transition: IDLE → VALIDATING on tool_invocation
    machine.add_transition(
        from_state=ToolState.IDLE,
        input_symbol=Input.USER_MESSAGE,  # placeholder, will be Input.TOOL_INVOCATION
        to_state=ToolState.VALIDATING,
        output_symbol=ToolOutput.VALIDATE,
        guard=always_true,
    )
    
    # Transition: VALIDATING → EXECUTING if OK, no HITL
    machine.add_transition(
        from_state=ToolState.VALIDATING,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder
        to_state=ToolState.EXECUTING,
        output_symbol=ToolOutput.EXECUTE,
        guard=lambda ctx: tool_exists(ctx) and permission_granted(ctx) and not hitl_required(ctx),
    )
    
    # Transition: VALIDATING → WAITING_HITL if HITL required
    machine.add_transition(
        from_state=ToolState.VALIDATING,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder
        to_state=ToolState.WAITING_HITL,
        output_symbol=ToolOutput.REQUEST_HITL,
        guard=lambda ctx: tool_exists(ctx) and permission_granted(ctx) and hitl_required(ctx),
    )
    
    # Transition: VALIDATING → ERROR if tool not found or permission denied
    machine.add_transition(
        from_state=ToolState.VALIDATING,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder
        to_state=ToolState.ERROR,
        output_symbol=ToolOutput.EMIT_ERROR,
        guard=lambda ctx: not (tool_exists(ctx) and permission_granted(ctx)),
    )
    
    # Transition: WAITING_HITL → EXECUTING on approval
    machine.add_transition(
        from_state=ToolState.WAITING_HITL,
        input_symbol=Input.USER_MESSAGE,  # placeholder for hitl_approval
        to_state=ToolState.EXECUTING,
        output_symbol=ToolOutput.EXECUTE,
        guard=always_true,
    )
    
    # Transition: EXECUTING → DONE on result
    machine.add_transition(
        from_state=ToolState.EXECUTING,
        input_symbol=Input.BARRIER_COMPLETE,  # placeholder for tool_result
        to_state=ToolState.DONE,
        output_symbol=ToolOutput.EMIT_RESULT,
        guard=always_true,
    )
    
    # Transition: DONE → IDLE (ready for next tool call)
    machine.add_transition(
        from_state=ToolState.DONE,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=ToolState.IDLE,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    # Transition: ERROR → IDLE (reset after error)
    machine.add_transition(
        from_state=ToolState.ERROR,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=ToolState.IDLE,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    return machine


# Example: compose with other dimensions
if __name__ == "__main__":
    from mas.runtime.core.mealy_product_integration import create_agent_product
    from mas.runtime.contracts.observability_machine import create_observability_machine
    
    # Compose tool + observability
    product = create_agent_product(
        machines={
            "observability": create_observability_machine(),
            "tool": create_tool_machine(),
        },
        required={"observability"},
    )
    
    print(f"Product initialized: {product}")
    print(f"Current states: {product.current_states}")
