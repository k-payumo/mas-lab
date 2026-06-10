"""DPMachine — Mealy Machine for DPContract (Orchestration Layer)

LAYER: L5 — Orchestration (intra-agent reasoning, per-turn)

The DPContract (Design Pattern Contract) governs single-agent reasoning:
  - ReAct: Reason → Act → Observe loop
  - CoT: Chain-of-Thought reasoning
  - Accumulator: Collect → Decide → Finalize
  - Plan-Execute: Plan → Execute steps → Verify

States
======
- IDLE: No reasoning in progress
- REASONING: Agent thinking (LLM call)
- ACTING: Agent executing tool/action
- OBSERVING: Agent processing tool result
- PLANNING: Agent creating execution plan
- DECIDING: Agent making decision (LLM call)
- FINALIZING: Agent preparing final response
- DONE: Turn complete
- ERROR: Reasoning failed (budget exhausted, infinite loop)

Inputs
======
DP lifecycle events:
- user_message: User provides input
- llm_response: LLM returns reasoning
- tool_result: Tool execution completed
- plan_ready: Plan created
- budget_exhausted: Token/step limit reached
- turn_complete: Agent finishes turn

Outputs
======
- THINK: Initiate LLM reasoning call
- ACT: Execute tool/action
- OBSERVE: Process tool result
- PLAN: Create execution plan
- DECIDE: Make decision (LLM call)
- FINALIZE: Prepare final response
- EMIT_RESPONSE: Return response to user
- EMIT_ERROR: Return error (fail-open)
- NO_OUTPUT: Silent checkpoint

Formal Properties
=================

Determinism: ∀ (state, input, history), unique (action, next_state).
Verified by:
  1. No side-effects in guards (DP config immutable)
  2. Deterministic action selection (no random choice)
  3. Same history → same action sequence

Termination contract: DP MUST reach DONE state within budget:
  - Step budget: max N actions per turn
  - Token budget: max M tokens per turn
  - Time budget: max T seconds per turn

Fail-open: DP failures (budget exhausted, loop detected) never crash agent.
Always return partial response with ERROR annotation.

Reference: §8 of contracts/DESIGN_SPACE.md (Orchestration)

Integration with dp_phase_machine.py:
  - dp_phase_machine defines the phase graph (COLLECT → DECIDE → etc.)
  - DPMachine is the Mealy wrapper around the phase graph
  - Use create_dp_machine(pattern="ReAct") to get the corresponding machine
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


class DPState(Enum):
    """States of the DP machine (maps to DPPhase)."""
    
    IDLE = "idle"
    REASONING = "reasoning"
    ACTING = "acting"
    OBSERVING = "observing"
    PLANNING = "planning"
    DECIDING = "deciding"
    FINALIZING = "finalizing"
    DONE = "done"
    ERROR = "error"


class DPOutput(Enum):
    """Outputs of the DP machine."""
    
    THINK = "think"
    ACT = "act"
    OBSERVE = "observe"
    PLAN = "plan"
    DECIDE = "decide"
    FINALIZE = "finalize"
    EMIT_RESPONSE = "emit_response"
    EMIT_ERROR = "emit_error"
    NO_OUTPUT = "no_output"


def create_dp_machine(pattern: str = "ReAct") -> MealyMachine:
    """Create the DP Mealy machine for a specific design pattern.
    
    Implements the reasoning policy for the given pattern:
    
    ReAct (Reason-Act-Observe):
      1. IDLE → REASONING on user_message
      2. REASONING → ACTING on llm_response (action decided)
      3. ACTING → OBSERVING on tool_result
      4. OBSERVING → REASONING (loop) or FINALIZING (done)
      5. FINALIZING → DONE on final response ready
    
    CoT (Chain-of-Thought):
      1. IDLE → REASONING on user_message
      2. REASONING → REASONING (self-loop, multi-step thinking)
      3. REASONING → FINALIZING on reasoning complete
      4. FINALIZING → DONE on final response ready
    
    Accumulator (Collect-Decide-Finalize):
      1. IDLE → DECIDING on user_message
      2. DECIDING → ACTING on llm_response (tool to invoke)
      3. ACTING → DECIDING on tool_result (collect more)
      4. DECIDING → FINALIZING on llm_response (ready)
      5. FINALIZING → DONE
    
    Plan-Execute:
      1. IDLE → PLANNING on user_message
      2. PLANNING → ACTING on plan_ready
      3. ACTING → ACTING (self-loop, execute plan steps)
      4. ACTING → FINALIZING on plan complete
      5. FINALIZING → DONE
    
    All transitions are *pure* functions with no side-effects.
    The actual LLM/tool calls are handled by ModelProvider/ToolProvider,
    which interpret the THINK/ACT/etc. outputs.
    
    Args:
        pattern: Design pattern name
                 - "ReAct": Reason-Act-Observe loop
                 - "CoT": Chain-of-Thought
                 - "Accumulator": Collect-Decide-Finalize
                 - "PlanExecute": Plan-Execute-Verify
    
    Returns:
        MealyMachine implementing DPContract for the given pattern
    
    Note:
        For more complex patterns, use dp_phase_machine.get_phase_machine()
        to define custom phase graphs, then convert to MealyMachine via
        to_mealy_machine().
    """
    machine = MealyMachine(
        states={DPState.IDLE, DPState.REASONING, DPState.ACTING, DPState.OBSERVING,
                DPState.PLANNING, DPState.DECIDING, DPState.FINALIZING,
                DPState.DONE, DPState.ERROR},
        initial_state=DPState.IDLE,
    )
    
    def always_true(context: TransitionContext) -> bool:
        """Guard that always enables (no condition)."""
        return True
    
    def budget_available(context: TransitionContext) -> bool:
        """Guard: step/token budget not exhausted."""
        steps = context.get("step_count", 0)
        max_steps = context.metadata.get("max_steps", 25)
        tokens = context.metadata.get("tokens_used", 0)
        max_tokens = context.metadata.get("max_tokens", 100000)
        return steps < max_steps and tokens < max_tokens
    
    def has_action(context: TransitionContext) -> bool:
        """Guard: LLM response contains action to execute."""
        return context.get("action_decided", False)
    
    def reasoning_complete(context: TransitionContext) -> bool:
        """Guard: LLM indicates reasoning is complete."""
        return context.get("reasoning_done", False)
    
    def plan_ready(context: TransitionContext) -> bool:
        """Guard: plan is created and ready to execute."""
        return context.get("plan", []) != []
    
    def plan_complete(context: TransitionContext) -> bool:
        """Guard: all plan steps executed."""
        executed = context.get("steps_executed", 0)
        total = len(context.get("plan", []))
        return executed >= total
    
    # === ReAct Pattern ===
    if pattern == "ReAct":
        # IDLE → REASONING on user_message
        machine.add_transition(
            from_state=DPState.IDLE,
            input_symbol=Input.USER_MESSAGE,
            to_state=DPState.REASONING,
            output_symbol=DPOutput.THINK,
            guard=budget_available,
        )
        
        # REASONING → ACTING on action decided
        machine.add_transition(
            from_state=DPState.REASONING,
            input_symbol=Input.LLM_RESPONSE,
            to_state=DPState.ACTING,
            output_symbol=DPOutput.ACT,
            guard=has_action,
        )
        
        # REASONING → FINALIZING on no action (reasoning complete)
        machine.add_transition(
            from_state=DPState.REASONING,
            input_symbol=Input.LLM_RESPONSE,
            to_state=DPState.FINALIZING,
            output_symbol=DPOutput.FINALIZE,
            guard=lambda ctx: not has_action(ctx),
        )
        
        # ACTING → OBSERVING on tool_result
        machine.add_transition(
            from_state=DPState.ACTING,
            input_symbol=Input.BARRIER_COMPLETE,  # placeholder for tool_result
            to_state=DPState.OBSERVING,
            output_symbol=DPOutput.OBSERVE,
            guard=always_true,
        )
        
        # OBSERVING → REASONING (loop back for next action)
        machine.add_transition(
            from_state=DPState.OBSERVING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=DPState.REASONING,
            output_symbol=DPOutput.THINK,
            guard=budget_available,
        )
        
        # OBSERVING → FINALIZING (budget exhausted or done)
        machine.add_transition(
            from_state=DPState.OBSERVING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=DPState.FINALIZING,
            output_symbol=DPOutput.FINALIZE,
            guard=lambda ctx: not budget_available(ctx) or reasoning_complete(ctx),
        )
    
    # === CoT Pattern ===
    elif pattern == "CoT":
        # IDLE → REASONING on user_message
        machine.add_transition(
            from_state=DPState.IDLE,
            input_symbol=Input.USER_MESSAGE,
            to_state=DPState.REASONING,
            output_symbol=DPOutput.THINK,
            guard=budget_available,
        )
        
        # REASONING → REASONING (self-loop, multi-step thinking)
        machine.add_transition(
            from_state=DPState.REASONING,
            input_symbol=Input.LLM_RESPONSE,
            to_state=DPState.REASONING,
            output_symbol=DPOutput.THINK,
            guard=lambda ctx: not reasoning_complete(ctx) and budget_available(ctx),
        )
        
        # REASONING → FINALIZING on reasoning complete
        machine.add_transition(
            from_state=DPState.REASONING,
            input_symbol=Input.LLM_RESPONSE,
            to_state=DPState.FINALIZING,
            output_symbol=DPOutput.FINALIZE,
            guard=reasoning_complete,
        )
    
    # === Accumulator Pattern ===
    elif pattern == "Accumulator":
        # IDLE → DECIDING on user_message
        machine.add_transition(
            from_state=DPState.IDLE,
            input_symbol=Input.USER_MESSAGE,
            to_state=DPState.DECIDING,
            output_symbol=DPOutput.DECIDE,
            guard=budget_available,
        )
        
        # DECIDING → ACTING on action decided
        machine.add_transition(
            from_state=DPState.DECIDING,
            input_symbol=Input.LLM_RESPONSE,
            to_state=DPState.ACTING,
            output_symbol=DPOutput.ACT,
            guard=has_action,
        )
        
        # DECIDING → FINALIZING on no action (ready)
        machine.add_transition(
            from_state=DPState.DECIDING,
            input_symbol=Input.LLM_RESPONSE,
            to_state=DPState.FINALIZING,
            output_symbol=DPOutput.FINALIZE,
            guard=lambda ctx: not has_action(ctx),
        )
        
        # ACTING → DECIDING (loop back to collect more)
        machine.add_transition(
            from_state=DPState.ACTING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=DPState.DECIDING,
            output_symbol=DPOutput.DECIDE,
            guard=budget_available,
        )
    
    # === Plan-Execute Pattern ===
    elif pattern == "PlanExecute":
        # IDLE → PLANNING on user_message
        machine.add_transition(
            from_state=DPState.IDLE,
            input_symbol=Input.USER_MESSAGE,
            to_state=DPState.PLANNING,
            output_symbol=DPOutput.PLAN,
            guard=budget_available,
        )
        
        # PLANNING → ACTING on plan ready
        machine.add_transition(
            from_state=DPState.PLANNING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=DPState.ACTING,
            output_symbol=DPOutput.ACT,
            guard=plan_ready,
        )
        
        # ACTING → ACTING (self-loop, execute plan steps)
        machine.add_transition(
            from_state=DPState.ACTING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=DPState.ACTING,
            output_symbol=DPOutput.ACT,
            guard=lambda ctx: not plan_complete(ctx) and budget_available(ctx),
        )
        
        # ACTING → FINALIZING on plan complete
        machine.add_transition(
            from_state=DPState.ACTING,
            input_symbol=Input.BARRIER_COMPLETE,
            to_state=DPState.FINALIZING,
            output_symbol=DPOutput.FINALIZE,
            guard=plan_complete,
        )
    
    else:
        raise ValueError(f"Unknown DP pattern: {pattern}")
    
    # === Common transitions (all patterns) ===
    
    # FINALIZING → DONE
    machine.add_transition(
        from_state=DPState.FINALIZING,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=DPState.DONE,
        output_symbol=DPOutput.EMIT_RESPONSE,
        guard=always_true,
    )
    
    # DONE → IDLE (ready for next turn)
    machine.add_transition(
        from_state=DPState.DONE,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=DPState.IDLE,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    # Any state → ERROR on budget exhausted
    for state in [DPState.REASONING, DPState.ACTING, DPState.DECIDING, DPState.PLANNING]:
        machine.add_transition(
            from_state=state,
            input_symbol=Input.USER_MESSAGE,  # placeholder for budget_exhausted
            to_state=DPState.ERROR,
            output_symbol=DPOutput.EMIT_ERROR,
            guard=lambda ctx: not budget_available(ctx),
        )
    
    # ERROR → FINALIZING (emit partial response)
    machine.add_transition(
        from_state=DPState.ERROR,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=DPState.FINALIZING,
        output_symbol=DPOutput.FINALIZE,
        guard=always_true,
    )
    
    return machine
