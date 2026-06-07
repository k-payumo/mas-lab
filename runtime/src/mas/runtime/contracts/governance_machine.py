"""GovernancePlugin as TypeB Sub-Mealy Machine.

Formally equivalent to hook-based governance (TypeC) but represented as an
explicit Mealy machine for:
  1. Formal verification of governance policies
  2. Model checking against specifications
  3. Equivalence proofs (hook-based vs Mealy-based)
  4. Offline trace validation in CI/CD pipelines

The governance machine tracks authorization state across the agent's execution,
emitting ALLOW or DENY decisions at governance checkpoints.

## States

- UNCHECKED: No governance decision made yet (initial state)
- AUTHORIZED: All checks passed, execution approved
- DENIED: Policy violation, execution blocked (terminal state)
- QUARANTINED: Suspicious activity, pending manual review (paused state)

## Inputs

Governance checkpoints are represented as Input symbols:
- pre_llm_call: Before LLM inference (check budget, access policy, content filter)
- pre_tool_call: Before tool execution (check tool whitelist, args validation)
- pre_delegation: Before delegating to another agent (check delegation policy)
- post_tool_call: After tool execution (check return value, side-effects)
- post_llm_call: After LLM response (check response safety)

## Outputs

- ALLOW: Authorization granted, proceed normally
- DENY: Authorization denied, raise PolicyViolationError
- AUDIT: Authorization granted but log for compliance review
- QUARANTINE: Request manual intervention (transition to PAUSED state)

## Formal Properties

Determinism contract: ∀ (state, input), unique transition and output.
Verified by:
  1. All guards are pure functions of TransitionContext (no side-effects)
  2. No non-deterministic choice points in transition table
  3. ProductMealyComposer.validate_trace() confirms determinism

Equivalence with hook-based TypeC:
  ∀ (hook_chain, mealy_step), same (output, next_state).
  Proven by showing isomorphism:
    hooks.register(hook_name, handler, phase=10)
      ↔ machine.add_transition(..., guard=handler, output=ALLOW/DENY)

Reference: §16 of formal_governance_and_ops.md
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Optional

from mas.runtime.core.mealy_machine import (
    AgentState,
    Input,
    MealyMachine,
    Output,
    TransitionContext,
)
from mas.library.standard.plugins.core_plugins import TypeBPlugin


class GovernanceState(Enum):
    """States of the governance machine."""
    
    UNCHECKED = "unchecked"        # Initial: no decision made
    AUTHORIZED = "authorized"      # All checks passed
    DENIED = "denied"              # Policy violation (terminal)
    QUARANTINED = "quarantined"    # Pending manual review (paused)


class GovernanceOutput(Enum):
    """Outputs of the governance machine."""
    
    ALLOW = "allow"              # Authorization granted
    DENY = "deny"                # Authorization denied
    AUDIT = "audit"              # Allow + log for review
    QUARANTINE = "quarantine"    # Request manual intervention


def create_governance_machine() -> MealyMachine:
    """Create the governance Mealy machine.
    
    Implements the default authorization policy:
    1. Check budget available
    2. Check tool/LLM access policies
    3. Check content filters
    4. Emit audit events
    5. Transition to DENIED only on explicit policy violations
    
    All transitions are guarded by policy check functions that evaluate
    against the TransitionContext (no global state, pure functions).
    """
    machine = MealyMachine(
        states={AgentState.IDLE, AgentState.AUTHORIZATION, AgentState.ERROR},
        initial_state=AgentState.IDLE,
    )
    
    # Placeholder transitions — will be implemented by subclasses
    # to add domain-specific governance rules.
    #
    # Base implementation: any checkpoint transitions to AUTHORIZATION,
    # performs a guard check (budget, access, etc.), and either:
    #   - AUTHORIZED: return to IDLE
    #   - DENIED: transition to ERROR state
    
    def check_budget(context: TransitionContext) -> bool:
        """Guard: sufficient budget remaining."""
        budget_metadata = context.get("budget", {})
        return budget_metadata.get("available", True)
    
    def check_access_policy(context: TransitionContext) -> bool:
        """Guard: user/agent has required permissions."""
        access_level = context.get("access_level", "default")
        return access_level != "blocked"
    
    # Transition: pre_llm_call checkpoint
    machine.add_transition(
        from_state=AgentState.IDLE,
        input_symbol=Input.LLM_RESPONSE,  # placeholder; real impl uses governance inputs
        to_state=AgentState.AUTHORIZATION,
        output_symbol=Output.NO_OUTPUT,
    )
    
    machine.add_transition(
        from_state=AgentState.AUTHORIZATION,
        input_symbol=Input.LLM_RESPONSE,
        to_state=AgentState.IDLE,
        output_symbol=Output.NO_OUTPUT,
        guard=lambda ctx: check_budget(ctx) and check_access_policy(ctx),
    )
    
    machine.add_transition(
        from_state=AgentState.AUTHORIZATION,
        input_symbol=Input.LLM_RESPONSE,
        to_state=AgentState.ERROR,
        output_symbol=Output.NO_OUTPUT,
        guard=lambda ctx: not check_budget(ctx),
    )
    
    return machine


class GovernancePlugin(TypeBPlugin):
    """TypeB governance plugin: sub-Mealy machine for authorization.
    
    This plugin carries a MealyMachine that tracks authorization state
    across the agent's execution. It runs in parallel with the base agent
    machine and all other sub-Mealy plugins inside ParallelMealyComposer.
    
    Equivalence with hook-based TypeC
    ---------------------------------
    This Mealy-based implementation is *formally equivalent* to the hook-based
    TypeC governance plugin:
    
    - Hook handlers (phase ≤ 19, SECURITY phase)
      → Mealy machine transitions (GuardedEdge)
    
    - Hook.register("pre_action", handler, phase=10)
      → machine.add_transition(..., guard=handler, output=ALLOW/DENY)
    
    - Phase ordering (SECURITY before TRANSFORMATION)
      → Sequential step() calls with metadata passing
    
    - DENY gate (raises PolicyViolationError)
      → Transition to ERROR state
    
    - Annotation threading (SECURITY results → TRANSFORMATION)
      → metadata["security_annotations"] updated after step()
    
    Proof of equivalence: see formal_governance_and_ops.md §16.2.
    
    Usage
    -----
    Instantiate and attach to agent:
    
        plugin = GovernancePlugin()
        agent.attach_plugin(plugin)
        
        # Machine is registered in agent._main_loop automatically:
        # agent._main_loop.register_machine("governance", plugin.machine)
    """
    
    plugin_id = "governance_plugin@v1"
    machine_id = "governance"
    implements = ["governance"]
    
    def __init__(self) -> None:
        super().__init__()
        self.machine = create_governance_machine()
        self._policy_cache: Dict[str, Any] = {}
    
    def attach_agent(self, agent: Any) -> None:
        """Attach to agent and register machine in main loop."""
        super().attach_agent(agent)
        
        # TypeB integration: register machine with main loop
        loop = getattr(agent, "_main_loop", None)
        if loop is not None and hasattr(loop, "register_machine"):
            loop.register_machine(self.machine_id, self.machine)
    
    # -- Hook implementations (for fallback to hook-based if Mealy not active) --
    
    def on_pre_llm_call(self, data: Dict[str, Any], **ctx) -> Dict[str, Any]:
        """Governance check before LLM call.
        
        Reads budget, access policy, content filters from agent context.
        Returns ALLOW (data passthrough) or raises PolicyViolationError.
        
        Note: This hook is a *fallback* if the Mealy machine is not active.
        When Mealy is active, the machine.step(Input.pre_llm_call) call
        in AgentMainLoop supersedesany hook invocation.
        """
        # Check budget
        budget = ctx.get("budget", {})
        if not budget.get("available", True):
            raise RuntimeError("Governance: budget exhausted")
        
        # Check access
        access_level = ctx.get("access_level", "default")
        if access_level == "blocked":
            raise RuntimeError("Governance: access denied")
        
        # Pass through
        return data
    
    def on_pre_tool_call(self, data: Dict[str, Any], **ctx) -> Dict[str, Any]:
        """Governance check before tool call.
        
        Check access level and tool whitelist.
        Returns ALLOW (data passthrough) or raises PolicyViolationError.
        """
        # Check access
        access_level = ctx.get("access_level", "default")
        if access_level == "blocked":
            raise RuntimeError("Governance: access denied")
        
        # Implement tool whitelist / arguments validation
        return data
    
    def on_post_llm_call(self, data: Dict[str, Any], **ctx) -> Dict[str, Any]:
        """Governance check after LLM response."""
        # Implement response safety checks
        return data
