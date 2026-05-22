# LAYER: L1 — Mealy Machine Core  (OS analogue: Kernel / Scheduler)
# -------------------------------------------------------------------
"""
Mealy Machine: Formal Model for Agent Runtime.

This module provides an explicit Mealy machine implementation for:
1. Formal verification of governance policies
2. Trace validation in CI/CD pipelines
3. Property-based testing of contract invariants
4. Academic/research contexts requiring formal proofs

## Mealy Machine Definition

A Mealy machine is a 6-tuple: M = (S, I, O, δ, λ, s₀) where:
- S: Finite set of states
- I: Input alphabet (messages, tool results, LLM responses)
- O: Output alphabet (tool calls, agent responses, control signals)
- δ: S × I → S (transition function)
- λ: S × I → O (output function)
- s₀: Initial state

## Key Properties (from Paper)

1. **Outputs on Transitions**: Unlike Moore machines, Mealy machines emit outputs
   during transitions (not on state entry). This enables immediate governance
   enforcement.

2. **Deterministic Governance**: For any (state, input) pair, there is exactly
   one transition and one output. This guarantees reproducible policy enforcement.

3. **Succinctness**: Edge-based logic (Mealy) requires fewer states than
   node-based logic (Moore) for modeling agent behaviors like ReAct loops.

## Usage

### Example 1: Trace Validation

```python
from mas.runtime.mealy_machine import MealyMachine, AgentState, Input, Output

# Define runtime as Mealy machine
machine = MealyMachine(
    states={AgentState.IDLE, AgentState.REASONING, AgentState.ACTING},
    initial_state=AgentState.IDLE
)

# Add transitions with governance rules
machine.add_transition(
    from_state=AgentState.IDLE,
    input=Input.USER_MESSAGE,
    to_state=AgentState.REASONING,
    output=Output.LLM_CALL,
    guard=lambda ctx: ctx.get("approved", False)  # Policy check
)

# Validate execution trace
trace = [
    (AgentState.IDLE, Input.USER_MESSAGE, Output.LLM_CALL),
    (AgentState.REASONING, Input.LLM_RESPONSE, Output.TOOL_CALL),
    (AgentState.ACTING, Input.TOOL_RESULT, Output.AGENT_RESPONSE)
]
assert machine.validate_trace(trace)
```

### Example 2: Property-Based Testing

```python
from hypothesis import given, strategies as st

@given(st.lists(st.sampled_from(Input)))
def test_all_traces_eventually_terminate(inputs):
    machine = create_agent_mealy_machine()
    trace = machine.execute(inputs)
    
    # Property: All valid traces reach terminal state
    assert trace[-1][0] in {AgentState.TERMINATED, AgentState.ERROR}
```

### Example 3: Governance Policy Verification

```python
# Verify: "No tool calls without prior authorization"
machine = MealyMachine(...)

for state in machine.states:
    for input_symbol in machine.input_alphabet:
        next_state, output = machine.transition(state, input_symbol)
        
        # Contract invariant check
        if output == Output.TOOL_CALL:
            # Must have passed through AUTHORIZATION state
            assert machine.has_path_through(
                from_state=AgentState.IDLE,
                to_state=next_state,
                via_state=AgentState.AUTHORIZATION
            )
```

## Relation to Implicit Runtime

The runtime's plugin architecture *implements* a Mealy machine implicitly:

| Mealy Component | Runtime Implementation |
|-----------------|------------------------|
| States (S) | `AgentState` enum (IDLE, REASONING, ACTING, etc.) |
| Inputs (I) | Messages, tool results, LLM responses, delegation results |
| Outputs (O) | Tool calls, **delegation calls**, agent responses, control signals |
| δ (transition) | Framework main loop + before-hooks |
| λ (output) | Plugin chain (SECURITY → ACTION → AUDIT phases) |

Key output distinction:
- ``Output.TOOL_CALL``       — call to a local tool (ToolContract)
- ``Output.DELEGATION_CALL`` — call to another agent (DelegationContract)

Both use the tool-calling transport, but the Mealy machine always knows which
kind of call is in progress via the output symbol.

The explicit `MealyMachine` class here provides *validation* of the implicit behavior.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set, Tuple


class AgentState(Enum):
    """Agent execution states (S)."""
    
    IDLE = "idle"
    REASONING = "reasoning"           # LLM processing
    ACTING = "acting"                 # Tool execution
    COLLECTING = "collecting"         # Awaiting remaining parallel tool results (barrier)
    AUTHORIZATION = "authorization"   # Governance check
    AUDITING = "auditing"            # Post-execution logging
    PAUSED = "paused"                # Human-in-the-loop (debugger / HITL)
    INTERRUPTED = "interrupted"      # Policy-based soft stop (budget, max_steps, etc.)
    ERROR = "error"                  # Unexpected failure state
    TERMINATED = "terminated"        # Clean exit


class Input(Enum):
    """Input alphabet (I)."""
    
    USER_MESSAGE = "user_message"
    LLM_RESPONSE = "llm_response"
    TOOL_RESULT = "tool_result"
    BARRIER_COMPLETE = "barrier_complete"    # all N parallel tool/delegation calls have resolved
    DELEGATION_RESULT = "delegation_result"  # result from an agent-to-agent delegation
    APPROVAL_GRANTED = "approval_granted"
    APPROVAL_DENIED = "approval_denied"
    TIMEOUT = "timeout"
    ERROR_SIGNAL = "error_signal"
    INTERRUPT_SIGNAL = "interrupt_signal"    # policy-based soft stop (budget, max_steps, etc.)
    SHUTDOWN = "shutdown"


class Output(Enum):
    """Output alphabet (O)."""

    LLM_CALL = "llm_call"
    TOOL_CALL = "tool_call"
    DELEGATION_CALL = "delegation_call"  # agent-to-agent delegation (via tool-calling transport)
    AGENT_RESPONSE = "agent_response"
    AUTHORIZATION_REQUEST = "authorization_request"
    AUDIT_LOG = "audit_log"
    PAUSE_EXECUTION = "pause_execution"
    ABORT_EXECUTION = "abort_execution"
    NO_OUTPUT = "no_output"


@dataclass
class TransitionContext:
    """Context available during transition evaluation."""
    
    agent_id: str
    current_input: Any
    history: List[Tuple[AgentState, Input, Output]] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def get(self, key: str, default: Any = None) -> Any:
        """Get metadata value."""
        return self.metadata.get(key, default)


@dataclass
class Transition:
    """A single transition: δ(s, i) = s', λ(s, i) = o."""
    
    from_state: AgentState
    input_symbol: Input
    to_state: AgentState
    output_symbol: Output
    guard: Optional[Callable[[TransitionContext], bool]] = None
    
    def can_fire(self, context: TransitionContext) -> bool:
        """Check if transition is enabled (guard evaluates to True)."""
        if self.guard is None:
            return True
        return self.guard(context)


class MealyMachine:
    """
    Explicit Mealy machine for agent runtime validation.
    
    This class models the agent runtime as a formal Mealy machine,
    enabling property verification, trace validation, and governance
    policy enforcement proofs.
    
    The runtime's implicit Mealy behavior (plugin hooks + framework loops)
    is validated against this explicit model in CI/CD pipelines.
    """
    
    def __init__(
        self,
        states: Set[AgentState],
        initial_state: AgentState,
        input_alphabet: Optional[Set[Input]] = None,
        output_alphabet: Optional[Set[Output]] = None
    ):
        """
        Initialize Mealy machine.
        
        Args:
            states: Finite set of states (S)
            initial_state: Starting state (s₀)
            input_alphabet: Optional input alphabet (I). Defaults to all Input values.
            output_alphabet: Optional output alphabet (O). Defaults to all Output values.
        """
        self.states = states
        self.initial_state = initial_state
        self.current_state = initial_state
        
        self.input_alphabet = input_alphabet or set(Input)
        self.output_alphabet = output_alphabet or set(Output)
        
        # Transition table: (state, input) -> List[Transition]
        self.transitions: Dict[Tuple[AgentState, Input], List[Transition]] = {}
        
        # Execution trace for replay/debugging
        self.trace: List[Tuple[AgentState, Input, Output]] = []
    
    def add_transition(
        self,
        from_state: AgentState,
        input_symbol: Input,
        to_state: AgentState,
        output_symbol: Output,
        guard: Optional[Callable[[TransitionContext], bool]] = None
    ) -> None:
        """
        Add transition: δ(from_state, input_symbol) = to_state,
                       λ(from_state, input_symbol) = output_symbol.
        
        Args:
            from_state: Source state
            input_symbol: Input triggering transition
            to_state: Destination state
            output_symbol: Output emitted during transition
            guard: Optional predicate (context -> bool) gating transition
        """
        transition = Transition(from_state, input_symbol, to_state, output_symbol, guard)
        key = (from_state, input_symbol)
        
        if key not in self.transitions:
            self.transitions[key] = []
        
        self.transitions[key].append(transition)
    
    def step(self, input_symbol: Input, context: Optional[TransitionContext] = None) -> Output:
        """
        Single state transition with output.
        
        δ(current_state, input_symbol) = next_state
        λ(current_state, input_symbol) = output
        
        Args:
            input_symbol: Input triggering transition
            context: Transition context for guard evaluation
        
        Returns:
            Output symbol emitted during transition
        
        Raises:
            ValueError: If no valid transition exists
        """
        if context is None:
            context = TransitionContext(agent_id="default", current_input=input_symbol)
        
        key = (self.current_state, input_symbol)
        
        if key not in self.transitions:
            raise ValueError(
                f"No transition defined for state={self.current_state}, "
                f"input={input_symbol}"
            )
        
        # Find first enabled transition (guard evaluates True)
        for transition in self.transitions[key]:
            if transition.can_fire(context):
                # Execute transition
                self.current_state = transition.to_state
                output = transition.output_symbol
                
                # Record in trace
                self.trace.append((transition.from_state, input_symbol, output))
                context.history.append((transition.from_state, input_symbol, output))
                
                return output
        
        raise ValueError(
            f"No enabled transition for state={self.current_state}, "
            f"input={input_symbol} (all guards failed)"
        )
    
    def execute(
        self,
        inputs: List[Input],
        context: Optional[TransitionContext] = None
    ) -> List[Tuple[AgentState, Input, Output]]:
        """
        Execute sequence of inputs, returning full trace.
        
        Args:
            inputs: Sequence of input symbols
            context: Execution context
        
        Returns:
            Trace: [(state, input, output), ...]
        """
        self.reset()
        trace = []
        
        for input_symbol in inputs:
            try:
                output = self.step(input_symbol, context)
                trace.append((self.current_state, input_symbol, output))
            except ValueError:
                # Invalid transition - record error state
                self.current_state = AgentState.ERROR
                trace.append((AgentState.ERROR, input_symbol, Output.NO_OUTPUT))
                break
        
        return trace
    
    def validate_trace(
        self,
        trace: List[Tuple[AgentState, Input, Output]],
        allow_partial: bool = False
    ) -> bool:
        """
        Validate that a trace is consistent with machine definition.
        
        Args:
            trace: Execution trace to validate
            allow_partial: If True, allow trace to end in non-terminal state
        
        Returns:
            True if trace is valid, False otherwise
        """
        self.reset()
        
        for i, (expected_state, input_symbol, expected_output) in enumerate(trace):
            # Check state consistency
            if self.current_state != expected_state:
                return False
            
            # Attempt transition
            try:
                output = self.step(input_symbol)
                
                # Check output consistency
                if output != expected_output:
                    return False
            
            except ValueError:
                # Invalid transition
                return False
        
        # Check termination (if required)
        if not allow_partial:
            terminal_states = {AgentState.TERMINATED, AgentState.ERROR}
            if self.current_state not in terminal_states:
                return False
        
        return True
    
    def has_path_through(
        self,
        from_state: AgentState,
        to_state: AgentState,
        via_state: AgentState
    ) -> bool:
        """
        Check if all paths from from_state to to_state pass through via_state.
        
        Used for policy verification (e.g., "all tool calls pass through authorization").
        
        Args:
            from_state: Source state
            to_state: Destination state
            via_state: Required intermediate state
        
        Returns:
            True if all paths go through via_state
        """
        # Strategy: check if to_state is reachable from from_state WITHOUT visiting via_state.
        # If NOT reachable → all paths must go through via_state → return True.
        from collections import deque

        # Edge case: if from_state == via_state, trivially all paths include it.
        if from_state == via_state:
            return True

        visited = set()
        queue = deque([from_state])
        visited.add(from_state)

        while queue:
            current = queue.popleft()
            if current == to_state:
                # Found a path that avoids via_state
                return False

            for (state, _), transitions in self.transitions.items():
                if state == current:
                    for transition in transitions:
                        next_state = transition.to_state
                        if next_state not in visited and next_state != via_state:
                            visited.add(next_state)
                            queue.append(next_state)

        # to_state not reachable without via_state → all paths go through it
        return True
    
    def reset(self) -> None:
        """Reset machine to initial state."""
        self.current_state = self.initial_state
        self.trace = []
    
    def get_reachable_states(self, from_state: Optional[AgentState] = None) -> Set[AgentState]:
        """
        Get all states reachable from given state (or initial state).
        
        Args:
            from_state: Starting state (defaults to initial_state)
        
        Returns:
            Set of reachable states
        """
        start = from_state or self.initial_state
        reachable = {start}
        frontier = {start}
        
        while frontier:
            current = frontier.pop()
            
            for (state, _), transitions in self.transitions.items():
                if state == current:
                    for transition in transitions:
                        if transition.to_state not in reachable:
                            reachable.add(transition.to_state)
                            frontier.add(transition.to_state)
        
        return reachable
    
    def is_deterministic(self) -> bool:
        """
        Check if machine is deterministic (at most one transition per (state, input) pair).
        
        Returns:
            True if deterministic, False otherwise
        """
        for (state, input_sym), transitions in self.transitions.items():
            # Check for multiple transitions without guards
            unguarded = [t for t in transitions if t.guard is None]
            if len(unguarded) > 1:
                return False
            
            # With guards, we trust they're mutually exclusive
            # (full verification would require SMT solver)
        
        return True
    
    def to_dot(self) -> str:
        """
        Export machine as Graphviz DOT format for visualization.
        
        Returns:
            DOT format string
        """
        lines = ["digraph MealyMachine {", "  rankdir=LR;"]
        
        # Initial state marker
        lines.append(f'  _start [shape=point];')
        lines.append(f'  _start -> {self.initial_state.value};')
        
        # States
        for state in self.states:
            shape = "doublecircle" if state in {AgentState.TERMINATED, AgentState.ERROR} else "circle"
            lines.append(f'  {state.value} [shape={shape}];')
        
        # Transitions
        for (from_state, input_sym), transitions in self.transitions.items():
            for transition in transitions:
                label = f"{input_sym.value} / {transition.output_symbol.value}"
                if transition.guard:
                    label += " [guarded]"
                
                lines.append(
                    f'  {from_state.value} -> {transition.to_state.value} '
                    f'[label="{label}"];'
                )
        
        lines.append("}")
        return "\n".join(lines)


def create_standard_agent_machine() -> MealyMachine:
    """
    Create standard agent runtime Mealy machine with governance.
    
    This is the reference model for the runtime's implicit behavior.
    
    Returns:
        Configured MealyMachine
    """
    machine = MealyMachine(
        states={
            AgentState.IDLE,
            AgentState.REASONING,
            AgentState.AUTHORIZATION,
            AgentState.ACTING,
            AgentState.COLLECTING,
            AgentState.AUDITING,
            AgentState.PAUSED,
            AgentState.INTERRUPTED,
            AgentState.ERROR,
            AgentState.TERMINATED
        },
        initial_state=AgentState.IDLE
    )
    
    # Standard transitions (see Figure 4 in paper)
    
    # 1. User message → Reasoning
    machine.add_transition(
        AgentState.IDLE, Input.USER_MESSAGE,
        AgentState.REASONING, Output.LLM_CALL
    )
    
    # 2. LLM response → Authorization (if tool call requested)
    machine.add_transition(
        AgentState.REASONING, Input.LLM_RESPONSE,
        AgentState.AUTHORIZATION, Output.AUTHORIZATION_REQUEST,
        guard=lambda ctx: ctx.get("tool_requested", False)
    )
    
    # 3. LLM response → Auditing (if direct response)
    machine.add_transition(
        AgentState.REASONING, Input.LLM_RESPONSE,
        AgentState.AUDITING, Output.AUDIT_LOG,
        guard=lambda ctx: not ctx.get("tool_requested", False)
    )
    
    # 4a. Authorization granted for a regular tool → Acting (TOOL_CALL)
    machine.add_transition(
        AgentState.AUTHORIZATION, Input.APPROVAL_GRANTED,
        AgentState.ACTING, Output.TOOL_CALL,
        guard=lambda ctx: not ctx.get("is_delegation", False)
    )

    # 4b. Authorization granted for an agent delegation → Acting (DELEGATION_CALL).
    # Both paths land in ACTING, but the output symbol distinguishes the call type
    # so that governance plugins can enforce different policies for each.
    machine.add_transition(
        AgentState.AUTHORIZATION, Input.APPROVAL_GRANTED,
        AgentState.ACTING, Output.DELEGATION_CALL,
        guard=lambda ctx: ctx.get("is_delegation", False)
    )

    # 5. Authorization denied → Auditing
    machine.add_transition(
        AgentState.AUTHORIZATION, Input.APPROVAL_DENIED,
        AgentState.AUDITING, Output.ABORT_EXECUTION
    )

    # 6a. Tool result → Reasoning (multi-turn)
    machine.add_transition(
        AgentState.ACTING, Input.TOOL_RESULT,
        AgentState.REASONING, Output.LLM_CALL,
        guard=lambda ctx: ctx.get("continue_reasoning", True)
    )

    # 6b. Tool result → Auditing (final)
    machine.add_transition(
        AgentState.ACTING, Input.TOOL_RESULT,
        AgentState.AUDITING, Output.AUDIT_LOG,
        guard=lambda ctx: not ctx.get("continue_reasoning", True)
    )

    # 7a. Delegation result → Reasoning (multi-turn, mirrors TOOL_RESULT path)
    machine.add_transition(
        AgentState.ACTING, Input.DELEGATION_RESULT,
        AgentState.REASONING, Output.LLM_CALL,
        guard=lambda ctx: ctx.get("continue_reasoning", True)
    )

    # 7b. Delegation result → Auditing (final)
    machine.add_transition(
        AgentState.ACTING, Input.DELEGATION_RESULT,
        AgentState.AUDITING, Output.AUDIT_LOG,
        guard=lambda ctx: not ctx.get("continue_reasoning", True)
    )

    # 8a. Barrier complete → Reasoning (multi-turn: all N parallel calls resolved, loop back)
    machine.add_transition(
        AgentState.ACTING, Input.BARRIER_COMPLETE,
        AgentState.REASONING, Output.LLM_CALL,
        guard=lambda ctx: ctx.get("continue_reasoning", True)
    )

    # 8b. Barrier complete → Auditing (final: all N parallel calls resolved, done)
    machine.add_transition(
        AgentState.ACTING, Input.BARRIER_COMPLETE,
        AgentState.AUDITING, Output.AUDIT_LOG,
        guard=lambda ctx: not ctx.get("continue_reasoning", True)
    )

    # 9. Auditing → Terminated (clean exit)
    machine.add_transition(
        AgentState.AUDITING, Input.SHUTDOWN,
        AgentState.TERMINATED, Output.AGENT_RESPONSE
    )

    # ── COLLECTING barrier transitions ─────────────────────────────────────
    # When N > 1 parallel tool calls are in flight the runtime enters COLLECTING.
    # Each individual TOOL_RESULT decrements the pending counter.  When the last
    # one arrives (parallel_pending == 1 before decrement) the barrier is closed
    # and the machine returns to REASONING.

    # 10a. First partial result while still in ACTING (N > 1 in flight)
    machine.add_transition(
        AgentState.ACTING, Input.TOOL_RESULT,
        AgentState.COLLECTING, Output.NO_OUTPUT,
        guard=lambda ctx: ctx.get("parallel_pending", 1) > 1
    )

    # 10b. Subsequent partial results while already in COLLECTING
    machine.add_transition(
        AgentState.COLLECTING, Input.TOOL_RESULT,
        AgentState.COLLECTING, Output.NO_OUTPUT,
        guard=lambda ctx: ctx.get("parallel_pending", 1) > 1
    )

    # 10c. Last result — barrier fires, back to REASONING
    machine.add_transition(
        AgentState.COLLECTING, Input.TOOL_RESULT,
        AgentState.REASONING, Output.LLM_CALL,
        guard=lambda ctx: ctx.get("parallel_pending", 1) == 1
    )

    # ── PAUSED transitions ─────────────────────────────────────────────────
    # The runtime can enter PAUSED at any point via session.pause().  Resume
    # returns to REASONING so the step loop can continue.

    machine.add_transition(
        AgentState.REASONING, Input.TIMEOUT,
        AgentState.PAUSED, Output.PAUSE_EXECUTION
    )
    machine.add_transition(
        AgentState.PAUSED, Input.USER_MESSAGE,
        AgentState.REASONING, Output.LLM_CALL
    )

    # ── INTERRUPT_SIGNAL transitions ───────────────────────────────────────
    # A soft policy stop (budget ceiling, max_steps) from any active state.
    # Distinct from ERROR so the caller receives "interrupted" status with a
    # partial result rather than an unexpected failure.

    for state in {
        AgentState.IDLE,
        AgentState.REASONING,
        AgentState.ACTING,
        AgentState.COLLECTING,
    }:
        machine.add_transition(
            state, Input.INTERRUPT_SIGNAL,
            AgentState.INTERRUPTED, Output.AGENT_RESPONSE
        )

    # ── ERROR transitions (unexpected failures) ────────────────────────────
    for state in {AgentState.IDLE, AgentState.REASONING, AgentState.ACTING, AgentState.COLLECTING}:
        machine.add_transition(
            state, Input.ERROR_SIGNAL,
            AgentState.ERROR, Output.ABORT_EXECUTION
        )

    return machine
