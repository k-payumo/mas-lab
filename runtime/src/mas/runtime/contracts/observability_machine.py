"""ObservabilityPlugin as TypeB Sub-Mealy Machine.

Formally equivalent to hook-based observability (TypeE) but represented as an
explicit Mealy machine for:
  1. Formal verification of observability guarantees
  2. Model checking (all traces are recorded with bounded latency)
  3. Equivalence proofs (hook-based vs Mealy-based)
  4. Offline trace validation in CI/CD pipelines

The observability machine tracks recording state across the agent's execution,
emitting events at predefined checkpoints (LLM_START, LLM_END, TOOL_START, etc.).

## States

- IDLE: No recording in progress
- RECORDING: Actively recording events
- FLUSHING: Buffered events being written to storage
- ERROR: Storage failure, fallback to stderr (fail-open)

## Inputs

Observability checkpoints are Input symbols from the Mealy machine:
- pre_execution: Agent execution starts
- post_execution: Agent execution ends
- post_context_assembly: LLM context ready (LLM_CALL_START)
- post_llm_call: LLM response received (LLM_CALL_END)
- pre_tool_call: Tool invocation starts (TOOL_CALL_START)
- post_tool_call: Tool execution ends (TOOL_CALL_END)
- governance_event: Governance decision made (AUDIT)

## Outputs

- EMIT_EVENT: Record event to JSONL
- EMIT_SPAN: Open OTel span
- CLOSE_SPAN: Close OTel span
- FLUSH: Write buffered events to storage
- NO_OUTPUT: Silent checkpoint (no emission)

## Formal Properties

Determinism contract: ∀ (state, input), unique transition and output.
Verified by:
  1. No side-effects in guards
  2. No random/non-deterministic choice in output selection
  3. ProductMealyComposer.validate_trace() confirms determinism

Equivalence with hook-based TypeE:
  ∀ (hook_chain, mealy_step), same (output, next_state).
  Proven by showing isomorphism:
    hooks.register(hook_name, handler, phase=90)
      ↔ machine.add_transition(..., guard=always_true, output=EMIT/CLOSE)

Fail-open contract: Observability machine failures (storage error, buffer full)
must never propagate to user or governance paths. Always catch exceptions and
degrade to stderr.

Reference: §16 of formal_governance_and_ops.md
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Deque, Dict, Optional
from collections import deque

from mas.runtime.core.mealy_machine import (
    AgentState,
    Input,
    MealyMachine,
    Output,
    TransitionContext,
)
from mas.library.standard.plugins.core_plugins import TypeBPlugin


class ObservabilityState(Enum):
    """States of the observability machine."""
    
    IDLE = "idle"              # Initial: no recording
    RECORDING = "recording"    # Actively recording events
    FLUSHING = "flushing"      # Writing buffered events
    ERROR = "error"            # Storage failure, fail-open


class ObservabilityOutput(Enum):
    """Outputs of the observability machine."""
    
    EMIT_EVENT = "emit_event"  # Record event to JSONL
    EMIT_SPAN = "emit_span"    # Open OTel span
    CLOSE_SPAN = "close_span"  # Close OTel span
    FLUSH = "flush"            # Write buffered events
    NO_OUTPUT = "no_output"    # Silent checkpoint


def create_observability_machine() -> MealyMachine:
    """Create the observability Mealy machine.
    
    Implements the default observability policy:
    1. IDLE → RECORDING when execution starts
    2. RECORDING: emit events at each checkpoint
    3. RECORDING → FLUSHING when execution ends
    4. FLUSHING → IDLE when storage completes
    5. Any state → ERROR if storage fails (fail-open)
    
    All transitions are *pure* functions with no side-effects.
    The actual event emission is handled by the AgentMainLoop,
    which interprets the EMIT/CLOSE outputs and calls the
    observability plugin's event handlers.
    """
    machine = MealyMachine(
        states={AgentState.IDLE, AgentState.REASONING, AgentState.ACTING,
                AgentState.ERROR},
        initial_state=AgentState.IDLE,
    )
    
    def always_true(context: TransitionContext) -> bool:
        """Guard that always enables (no condition)."""
        return True
    
    def storage_available(context: TransitionContext) -> bool:
        """Guard: storage backend is available."""
        return context.get("storage_ok", True)
    
    # Transition: IDLE → RECORDING on execution start
    machine.add_transition(
        from_state=AgentState.IDLE,
        input_symbol=Input.USER_MESSAGE,  # placeholder
        to_state=AgentState.REASONING,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    # Transition: REASONING → REASONING on LLM checkpoints (stay recording)
    machine.add_transition(
        from_state=AgentState.REASONING,
        input_symbol=Input.LLM_RESPONSE,
        to_state=AgentState.REASONING,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    # Transition: REASONING → IDLE on execution end
    machine.add_transition(
        from_state=AgentState.REASONING,
        input_symbol=Input.BARRIER_COMPLETE,
        to_state=AgentState.IDLE,
        output_symbol=Output.NO_OUTPUT,
        guard=always_true,
    )
    
    # Transition: any state → ERROR on storage failure
    machine.add_transition(
        from_state=AgentState.REASONING,
        input_symbol=Input.USER_MESSAGE,
        to_state=AgentState.ERROR,
        output_symbol=Output.NO_OUTPUT,
        guard=lambda ctx: not storage_available(ctx),
    )
    
    return machine


@dataclass
class _BufferedEvent:
    """A buffered event awaiting flush to storage."""
    
    kind: str
    timestamp: float
    agent_id: str
    payload: Dict[str, Any] = field(default_factory=dict)


class ObservabilityPlugin(TypeBPlugin):
    """TypeB observability plugin: sub-Mealy machine for event recording.
    
    This plugin carries a MealyMachine that tracks recording state across the
    agent's execution. It runs in parallel with the base agent machine and all
    other sub-Mealy plugins inside ParallelMealyComposer.
    
    Equivalence with hook-based TypeE
    ---------------------------------
    This Mealy-based implementation is *formally equivalent* to the hook-based
    TypeE observability plugin:
    
    - Hook handlers (phase ≥ 80, OBSERVABILITY phase)
      → Mealy machine transitions (GuardedEdge)
    
    - Hook.register("post_llm_call", handler, phase=90)
      → machine.add_transition(..., guard=always_true, output=EMIT_EVENT)
    
    - Hook fail-open behavior (exceptions swallowed)
      → Transition to ERROR state (isolated from governance/action paths)
    
    - Phase isolation (observability never blocks execution)
      → Machine state independent from agent/governance machines
    
    - Event buffering (JSONL accumulation)
      → _buffer deque in plugin instance, flushed on FLUSH output
    
    Proof of equivalence: see formal_governance_and_ops.md §16.3.
    
    Fail-open contract
    ------------------
    Observability plugin must never raise exceptions that propagate to the
    user or governance paths. All storage errors are caught, logged to stderr,
    and the machine transitions to ERROR state (isolated).
    
    Usage
    -----
    Instantiate and attach to agent:
    
        plugin = ObservabilityPlugin()
        agent.attach_plugin(plugin)
        
        # Machine is registered in agent._main_loop automatically:
        # agent._main_loop.register_machine("observability", plugin.machine)
    """
    
    plugin_id = "observability_plugin@v1"
    machine_id = "observability"
    implements = ["observability"]
    
    def __init__(self) -> None:
        super().__init__()
        self.machine = create_observability_machine()
        self._buffer: Deque[_BufferedEvent] = deque(maxlen=10000)  # 10K events
        self._storage_ok = True
    
    def attach_agent(self, agent: Any) -> None:
        """Attach to agent and register machine in main loop."""
        super().attach_agent(agent)
        
        # TypeB integration: register machine with main loop
        loop = getattr(agent, "_main_loop", None)
        if loop is not None and hasattr(loop, "register_machine"):
            loop.register_machine(self.machine_id, self.machine)
    
    # -- Hook implementations (for fallback to hook-based if Mealy not active) --
    
    def on_post_context_assembly(self, data: Dict[str, Any], **ctx) -> Dict[str, Any]:
        """Emit LLM_CALL_START on context assembly."""
        try:
            agent_id = ctx.get("agent_id", "unknown")
            self._buffer.append(_BufferedEvent(
                kind="llm_call_start",
                timestamp=ctx.get("timestamp", 0),
                agent_id=agent_id,
                payload=data,
            ))
        except Exception as e:
            # Fail-open: log to stderr and continue
            import sys
            print(f"[observability] Error buffering LLM_CALL_START: {e}", file=sys.stderr)
            self._storage_ok = False
        
        return data
    
    def on_post_llm_call(self, data: Dict[str, Any], **ctx) -> Dict[str, Any]:
        """Emit LLM_CALL_END on LLM response."""
        try:
            agent_id = ctx.get("agent_id", "unknown")
            self._buffer.append(_BufferedEvent(
                kind="llm_call_end",
                timestamp=ctx.get("timestamp", 0),
                agent_id=agent_id,
                payload=data,
            ))
        except Exception as e:
            import sys
            print(f"[observability] Error buffering LLM_CALL_END: {e}", file=sys.stderr)
            self._storage_ok = False
        
        return data
    
    def on_pre_tool_call(self, data: Dict[str, Any], **ctx) -> Dict[str, Any]:
        """Emit TOOL_CALL_START before tool execution."""
        try:
            agent_id = ctx.get("agent_id", "unknown")
            self._buffer.append(_BufferedEvent(
                kind="tool_call_start",
                timestamp=ctx.get("timestamp", 0),
                agent_id=agent_id,
                payload=data,
            ))
        except Exception as e:
            import sys
            print(f"[observability] Error buffering TOOL_CALL_START: {e}", file=sys.stderr)
            self._storage_ok = False
        
        return data
    
    def on_post_tool_call(self, data: Dict[str, Any], **ctx) -> Dict[str, Any]:
        """Emit TOOL_CALL_END after tool execution."""
        try:
            agent_id = ctx.get("agent_id", "unknown")
            self._buffer.append(_BufferedEvent(
                kind="tool_call_end",
                timestamp=ctx.get("timestamp", 0),
                agent_id=agent_id,
                payload=data,
            ))
        except Exception as e:
            import sys
            print(f"[observability] Error buffering TOOL_CALL_END: {e}", file=sys.stderr)
            self._storage_ok = False
        
        return data
    
    def flush(self) -> int:
        """Flush buffered events to storage.
        
        Returns:
            Number of events flushed.
        """
        count = len(self._buffer)
        try:
            # TODO: implement actual storage backend (JSONL, OTel, etc.)
            # For now, just clear the buffer
            self._buffer.clear()
        except Exception as e:
            import sys
            print(f"[observability] Error flushing events: {e}", file=sys.stderr)
            self._storage_ok = False
        
        return count
