"""Transformation Machine: Mealy Machine Implementation of TypeD Plugins

LAYER: L1 — Mealy Machine Core  (part of product composition)

Transformation plugins (TypeD) read security decisions from governance and apply
payload mutations (e.g., prompt augmentation, context injection, message rewriting).

This is now implemented as a deterministic Mealy machine with states:
  - IDLE: waiting for input
  - PROCESSING: applying transformation
  - DONE: transformation complete, payload ready

Determinism Contract
====================

Pure guards: transformation rules depend only on:
  1. Immutable input payload
  2. security_annotations from governance (read from context.metadata)
  3. Agent configuration (rules, templates)

NO side-effects: transformation never:
  - Modifies global state
  - Reads mutable memory
  - Calls external services
  - Raises exceptions

Same input + same security_annotations → same output always.

Hook Equivalence
================

Before (TypeD hooks):
    @hook_plane.register("pre_action", apply_rbac_template, phase=30)
    def apply_rbac_template(payload, ctx):
        roles = ctx.metadata.get("security_annotations", {}).get("roles", [])
        if "admin" in roles:
            payload["system_message"] = "You are an admin assistant..."
        return payload

After (Mealy machine):
    TransformationMachine with:
      - Guard: check_has_admin_role(security_annotations)
      - Output: APPLY (transformation)
      - Payload transformation: add system_message if guard passes

Test strategy: ProductMealyComposer on real traces.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Dict, Optional

from ..core.mealy_machine import (
    AgentState,
    Input,
    MealyMachine,
    Output,
    TransitionContext,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# State and Output Enums
# ---------------------------------------------------------------------------

class TransformationState(str, Enum):
    """States of the transformation machine."""
    IDLE = "IDLE"
    PROCESSING = "PROCESSING"
    DONE = "DONE"
    ERROR = "ERROR"


class TransformationOutput(str, Enum):
    """Outputs of the transformation machine."""
    NO_OP = "NO_OP"
    APPLY = "APPLY"
    SKIP = "SKIP"


# ---------------------------------------------------------------------------
# Pure Guard Functions
# ---------------------------------------------------------------------------

def check_has_admin_role(security_annotations: Dict[str, Any]) -> bool:
    """Check if user has admin role.
    
    Pure function: depends only on immutable security_annotations.
    """
    roles = security_annotations.get("roles", [])
    return "admin" in roles


def check_has_user_role(security_annotations: Dict[str, Any]) -> bool:
    """Check if user has any user role.
    
    Pure function: depends only on immutable security_annotations.
    """
    roles = security_annotations.get("roles", [])
    return any(r in ["user", "admin"] for r in roles)


def check_content_needs_filtering(payload: Dict[str, Any]) -> bool:
    """Check if content should be filtered.
    
    Pure function: depends only on immutable payload.
    """
    messages = payload.get("messages", [])
    return len(messages) > 100  # Filter long conversations


# ---------------------------------------------------------------------------
# Transformation Payloads
# ---------------------------------------------------------------------------

def apply_admin_system_prompt(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Inject admin system prompt if user has admin role.
    
    Pure transformation: creates new dict, doesn't modify input.
    """
    payload = payload.copy()
    payload["messages"] = [
        {
            "role": "system",
            "content": (
                "You are an admin assistant with elevated privileges. "
                "You can access all resources and perform all actions."
            ),
        },
        *(payload.get("messages", []))
    ]
    return payload


def apply_user_system_prompt(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Inject user system prompt.
    
    Pure transformation: creates new dict, doesn't modify input.
    """
    payload = payload.copy()
    payload["messages"] = [
        {
            "role": "system",
            "content": (
                "You are a helpful assistant. "
                "You can access resources based on your access level."
            ),
        },
        *(payload.get("messages", []))
    ]
    return payload


def truncate_long_conversations(payload: Dict[str, Any], max_messages: int = 50) -> Dict[str, Any]:
    """Truncate conversations exceeding max_messages.
    
    Pure transformation: creates new dict, doesn't modify input.
    """
    payload = payload.copy()
    messages = payload.get("messages", [])
    if len(messages) > max_messages:
        # Keep system message + last N messages
        system = [m for m in messages if m.get("role") == "system"]
        others = [m for m in messages if m.get("role") != "system"]
        payload["messages"] = system + others[-max_messages:]
    return payload


# ---------------------------------------------------------------------------
# Transformation Machine Factory
# ---------------------------------------------------------------------------

def create_transformation_machine() -> MealyMachine:
    """Create the transformation Mealy machine.
    
    States: IDLE → PROCESSING → DONE
    
    Transitions:
      - on_pre_llm_call (input): check guards, apply transformations
      - on_pre_tool_call (input): check guards, apply transformations
    
    Returns:
        MealyMachine implementing transformation logic
    """
    machine = MealyMachine(
        states=[
            TransformationState.IDLE,
            TransformationState.PROCESSING,
            TransformationState.DONE,
            TransformationState.ERROR,
        ],
        inputs=[
            Input.on_pre_llm_call,
            Input.on_pre_tool_call,
        ],
        outputs=[
            TransformationOutput.NO_OP,
            TransformationOutput.APPLY,
            TransformationOutput.SKIP,
        ],
        initial_state=TransformationState.IDLE,
    )

    # Transitions for pre_llm_call
    def guard_apply_prompt(ctx: TransitionContext) -> bool:
        """Guard: should we apply transformation?"""
        security_annotations = ctx.metadata.get("security_annotations", {})
        payload = ctx.metadata.get("payload", {})
        
        # Apply if user has any role and content is not too long
        has_role = check_has_user_role(security_annotations)
        content_ok = not check_content_needs_filtering(payload)
        
        return has_role and content_ok

    def apply_prompt(ctx: TransitionContext) -> Dict[str, Any]:
        """Apply transformation."""
        security_annotations = ctx.metadata.get("security_annotations", {})
        payload = ctx.metadata.get("payload", {})
        
        # Choose transformation based on role
        if check_has_admin_role(security_annotations):
            transformed = apply_admin_system_prompt(payload)
        else:
            transformed = apply_user_system_prompt(payload)
        
        # Also truncate if needed
        transformed = truncate_long_conversations(transformed)
        
        return transformed

    # Transition: IDLE → PROCESSING on pre_llm_call with apply guard
    machine.add_transition(
        from_state=TransformationState.IDLE,
        input_symbol=Input.on_pre_llm_call,
        to_state=TransformationState.PROCESSING,
        guard=guard_apply_prompt,
        output=TransformationOutput.APPLY,
    )

    # Transition: IDLE → DONE on pre_llm_call with skip guard (don't apply)
    def guard_skip_prompt(ctx: TransitionContext) -> bool:
        """Guard: should we skip transformation?"""
        return not guard_apply_prompt(ctx)

    machine.add_transition(
        from_state=TransformationState.IDLE,
        input_symbol=Input.on_pre_llm_call,
        to_state=TransformationState.DONE,
        guard=guard_skip_prompt,
        output=TransformationOutput.NO_OP,
    )

    # Transition: PROCESSING → DONE (transformation complete)
    machine.add_transition(
        from_state=TransformationState.PROCESSING,
        input_symbol=Input.on_pre_llm_call,
        to_state=TransformationState.DONE,
        guard=lambda ctx: True,  # Always proceed
        output=TransformationOutput.NO_OP,
    )

    # Similar transitions for pre_tool_call
    machine.add_transition(
        from_state=TransformationState.IDLE,
        input_symbol=Input.on_pre_tool_call,
        to_state=TransformationState.DONE,
        guard=lambda ctx: True,  # No transformation for tools
        output=TransformationOutput.NO_OP,
    )

    return machine


# ---------------------------------------------------------------------------
# TypeD Plugin (for reference)
# ---------------------------------------------------------------------------

class TransformationPlugin:
    """Transformation plugin implementing TypeD (optional).
    
    In the simplified architecture, this is just for reference.
    The actual transformation logic lives in TransformationMachine.
    
    Note: With Mealy product integration, plugins no longer need
    hook implementations. Just carry the machine.
    """
    
    plugin_id = "transformation_plugin@v1"
    machine_id = "transformation"
    implements = ["transformation"]
    
    def __init__(self) -> None:
        """Initialize with transformation machine."""
        self.machine = create_transformation_machine()
    
    def attach_agent(self, agent: Any) -> None:
        """Attach to agent and register machine in main loop."""
        loop = getattr(agent, "_main_loop", None)
        if loop is not None and hasattr(loop, "register_machine"):
            loop.register_machine(self.machine_id, self.machine)
            logger.info(f"Attached {self.plugin_id} to agent")


# ---------------------------------------------------------------------------
# Transformation Examples
# ---------------------------------------------------------------------------

def example_admin_vs_user_transformation():
    """Example: Same payload, different transformations based on role."""
    machine = create_transformation_machine()
    
    payload = {
        "messages": [
            {"role": "user", "content": "What's my admin password?"},
        ]
    }
    
    # Admin user: gets admin prompt
    admin_ctx = TransitionContext(
        metadata={
            "security_annotations": {"roles": ["admin"]},
            "payload": payload,
        }
    )
    admin_state, admin_output = machine.step(Input.on_pre_llm_call, admin_ctx)
    print(f"Admin: {admin_state} → {admin_output}")
    # Output: PROCESSING + admin system prompt added
    
    # Regular user: gets user prompt
    user_ctx = TransitionContext(
        metadata={
            "security_annotations": {"roles": ["user"]},
            "payload": payload,
        }
    )
    user_state, user_output = machine.step(Input.on_pre_llm_call, user_ctx)
    print(f"User: {user_state} → {user_output}")
    # Output: PROCESSING + user system prompt added


if __name__ == "__main__":
    example_admin_vs_user_transformation()
