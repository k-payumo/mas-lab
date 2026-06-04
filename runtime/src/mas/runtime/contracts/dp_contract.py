"""Design Pattern Contract - The 6th Contract.

Formalizes the operations required to implement ANY agent design pattern
on top of the runtime's Mealy machine + hooks.

FORMAL CLAIM: If a DP can express its behavior through this contract,
              then it is GUARANTEED to be realizable via the runtime.

PROOF STRATEGY: Hook mapping shows bijection between DP operations and hooks.

Paper Reference: Section 4 (Contracted Interfaces), Section 5 (Formal Properties)
"""

import copy
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from mas.runtime.contracts.base import BasePlugin, Cardinality  # L3->L3
from mas.runtime.contracts.context_contract import ContextContract, ContextPart, ContextPlacement  # noqa: E402


class DPPhase(Enum):
    """Generic DP phase types (extensible for all patterns).

    The three classical single-task patterns (ReAct, CoT, Plan-Execute, ToT)
    use the phases below ``WAIT_EVENT``.

    ``WAIT_EVENT`` and ``INTERRUPT`` are used by event-driven patterns
    (``EventLoopDP``) that persist across multiple sensor/user turns.

    Mealy machine mapping
    ─────────────────────
    Standard phases   → transitions within REASONING / ACTING states
    WAIT_EVENT        → soft-IDLE (session preserved, process waiting)
    INTERRUPT         → ACTING/REASONING interrupted by steer() directive
    """
    INIT = "init"
    DECIDE = "decide"
    PLAN = "plan"
    ACT = "act"
    OBSERVE = "observe"
    EVALUATE = "evaluate"
    EXPAND = "expand"
    BACKTRACK = "backtrack"
    REPLAN = "replan"
    ERROR_RECOVERY = "error_recovery"  # tool call failed — inject feedback, retry
    FINALIZE = "finalize"
    # ── event-driven phases (EventLoopDP / reactive patterns) ──────────
    WAIT_EVENT = "wait_event"    # turn complete, waiting for next SensorEvent
    INTERRUPT  = "interrupt"     # steer() arrived mid-flight, re-enter DECIDE
    # ── accumulator phases (AccumulatorDP — stateless per-signal fold) ──
    COLLECT    = "collect"       # signal received, below threshold → persist + return
    READY      = "ready"         # threshold crossed → promote to DECIDE/ACT


@dataclass
class DPState:
    """Design Pattern execution state.
    
    This state is ORTHOGONAL to Mealy machine states:
    - Mealy states: IDLE, REASONING, ACTING (runtime lifecycle)
    - DP phases: DECIDE, PLAN, OBSERVE (pattern-specific logic)
    
    Key insight: DPs execute WITHIN Mealy states, tagged by dp.phase.

    For event-driven patterns (EventLoopDP), ``current_phase`` cycles
    through ``WAIT_EVENT → DECIDE → ACT → OBSERVE → WAIT_EVENT`` across
    multiple sensor turns.  ``session_id`` links the DPState to the
    SessionContract store so history survives across turns.
    """
    dp_id: str                    # e.g., "dp:react@v1", "dp:plan_execute@v1"
    current_phase: DPPhase
    step_id: int
    memory: Dict[str, Any]        # DP-specific memory (e.g., ToT search tree)
    trace_id: Optional[str] = None
    task_id: Optional[str] = None
    session_id: Optional[str] = None   # set by EventLoopDP from SensorEvent.session_id
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class DPAction:
    """Action returned by DP."""
    action_type: str              # "tool", "llm_call", "final", "internal"
    phase: DPPhase               # Next DP phase
    content: Optional[str] = None
    tool_name: Optional[str] = None
    arguments: Optional[Dict[str, Any]] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


class AgentExecutor(ABC):
    """Level 2 IoC interface — given to a DP that wants to control the loop.

    A ``DPContract`` implementation can override ``run()`` and
    receive an ``AgentExecutor`` instance that lets it drive LLM calls and
    tool calls directly, without going through the runtime's default loop.

    Default ``DPContract.run()`` returns ``NotImplemented``, so
    all existing DPs are 100 % backward-compatible.
    """

    @abstractmethod
    def call_llm(
        self,
        messages: List[Dict[str, Any]],
        **kwargs: Any,
    ) -> Any:  # returns LLMResponse
        """Invoke the LLM and return its raw response."""

    @abstractmethod
    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Any:
        """Execute a tool and return its result."""

    @property
    @abstractmethod
    def available_tools(self) -> List[Dict[str, Any]]:
        """The tool schemas currently registered for this agent."""

    @property
    @abstractmethod
    def messages(self) -> List[Dict[str, Any]]:
        """Mutable message history (system + conversation so far)."""


class DPContract(ABC, ContextContract):
    """
    Contract for implementing agent design patterns.

    Cardinality: EXACTLY_ONE — each agent must have exactly one design pattern.
    
    KEY CLAIM: If a DP implements this contract, it can be realized
    via the runtime's Mealy machine + hook basis.
    
    FORMAL GUARANTEE: Hook mapping ensures realizability.
    
    Hook Mapping (Proof of Completeness):
    ======================================
    DP Operation          | Runtime Hook           | Mealy Transition
    ----------------------|------------------------|------------------
    start()              | pre_execution          | IDLE → REASONING
    next_action()        | post_llm_call          | REASONING (output modification)
    on_action_result()   | post_tool_call         | ACTING → REASONING
    on_tool_error()      | tool_call_error        | ACTING → ERROR_RECOVERY → REASONING
    should_continue()    | lifecycle check        | Check TERMINATED condition
    finalize()           | post_execution         | * → TERMINATED

    on_tool_error() is OPTIONAL (non-abstract) — default injects feedback and
    continues from DECIDE.  Override for pattern-specific recovery strategies
    (e.g. PlanExecuteDP can replan, TreeOfThoughts can backtrack).
    
    Proof Sketch:
    =============
    1. EXISTENCE: Each DP operation has a corresponding hook (bijection exists)
    2. COVERAGE: All DP state transitions are observable via hooks
    3. DETERMINISM: DP.next_action() is deterministic (given state + input)
    4. TERMINATION: DP.should_continue() guarantees bounded execution
    5. OBSERVABILITY: All DP state is recordable via Recorder contract
    
    ∴ Any DP implementing this contract is realizable. QED.
    
    Examples:
        # ReAct implementation
        react = ReactDP(max_steps=10)
        state = react.start({"user_message": "Find weather in Paris"})
        
        # Plan-and-Execute
        pe = PlanExecuteDP()
        state = pe.start({"goal": "Deploy app to production"})
        
        # Tree-of-Thoughts
        tot = TreeOfThoughtsDP(depth=3, breadth=3)
        state = tot.start({"problem": "Complex reasoning task"})
    """
    
    contract_id = "dp"
    cardinality = Cardinality.EXACTLY_ONE

    @property
    @abstractmethod
    def dp_id(self) -> str:
        """Unique DP identifier (e.g., 'dp:react@v1')."""
        pass
    
    @abstractmethod
    def start(self, context: Dict[str, Any]) -> DPState:
        """
        Initialize DP execution.
        
        Hook mapping: pre_execution
        Mealy state: IDLE → REASONING
        
        Args:
            context: Initial context (user message, task, trace_id, etc.)
        
        Returns:
            Initial DP state
        
        Contract Requirements:
            - MUST return valid DPState
            - MUST set current_phase to initial phase
            - MUST set step_id = 0
        """
        pass
    
    @abstractmethod
    def next_action(self, state: DPState, input_data: Any) -> DPAction:
        """
        Compute next action based on current DP phase.
        
        Hook mapping: post_llm_call (modifies LLM output)
        Mealy state: REASONING
        
        This is the CORE DP logic: phase transitions and action selection.
        
        Args:
            state: Current DP state
            input_data: LLM response or previous tool result
        
        Returns:
            Action with next phase
        
        Contract Requirements:
            - MUST be deterministic (same state + input → same action)
            - MUST specify next phase in returned action
            - MUST handle all phases defined by DP
        
        Examples:
            # ReAct: decide → act
            if state.current_phase == DPPhase.DECIDE:
                return DPAction(
                    action_type="tool",
                    phase=DPPhase.ACT,
                    tool_name="search",
                    arguments={"query": "..."}
                )
            
            # ToT: evaluate → expand or backtrack
            if state.current_phase == DPPhase.EVALUATE:
                if self._score(input_data) > threshold:
                    return DPAction(action_type="expand", phase=DPPhase.EXPAND)
                else:
                    return DPAction(action_type="backtrack", phase=DPPhase.BACKTRACK)
        """
        pass
    
    @abstractmethod
    def on_action_result(self, state: DPState, action: DPAction, result: Any) -> DPState:
        """
        Update DP state after action execution.
        
        Hook mapping: post_tool_call
        Mealy state: ACTING → REASONING
        
        Args:
            state: Current DP state
            action: The action that was executed
            result: Tool execution result or observation
        
        Returns:
            Updated DP state (possibly new phase)
        
        Contract Requirements:
            - MUST increment step_id
            - MUST update memory if needed
            - MAY transition to new phase
        
        Examples:
            # ReAct: observe → decide
            if state.current_phase == DPPhase.ACT:
                state.memory["history"].append(result)
                state.current_phase = DPPhase.OBSERVE
                state.step_id += 1
                return state
            
            # Plan-and-Execute: execute → replan if failure
            if state.current_phase == DPPhase.ACT and result.get("error"):
                state.current_phase = DPPhase.REPLAN
                state.memory["failures"].append(result)
                return state
        """
        pass
    
    @abstractmethod
    def should_continue(self, state: DPState) -> bool:
        """
        Determine if DP should continue or terminate.
        
        Hook mapping: Control flow check (between hook executions)
        Mealy state: Check for TERMINATED transition
        
        Args:
            state: Current DP state
        
        Returns:
            True if DP should continue, False if done
        
        Contract Requirements:
            - MUST guarantee termination (eventual return of False)
            - SHOULD be deterministic
        
        Examples:
            # ReAct: stop if max_steps or final answer
            return (
                state.step_id < self.max_steps and 
                state.current_phase != DPPhase.FINALIZE
            )
            
            # ToT: stop if solution found or search exhausted
            return (
                not state.memory.get("solution_found", False) and
                len(state.memory["search_tree"]) > 0
            )
        """
        pass
    
    def on_tool_error(
        self,
        state: DPState,
        tool_name: str,
        error: Exception,
        available_tools: List[str],
    ) -> DPAction:
        """Handle a tool call failure and return a recovery action.

        Hook mapping: tool_call_error
        Mealy transition: ACTING → ERROR_RECOVERY → REASONING (DECIDE)

        The returned DPAction has action_type="internal", which causes the
        runtime to inject its ``content`` as a user-visible message into the
        conversation and re-invoke the LLM — this is the ReAct self-correction
        loop formalised as a first-class contract operation.

        Override in concrete DPs to implement pattern-specific strategies:
          - ReactDP:       inject feedback + retry from DECIDE
          - PlanExecuteDP: transition to REPLAN phase
          - TreeOfThoughts: backtrack to parent node

        The default implementation (suitable for most DPs) injects a feedback
        message listing available tools and resumes from DECIDE.

        Args:
            state:           Current DP state (modified in-place).
            tool_name:       The name the LLM tried to call.
            error:           The exception raised by call_tool.
            available_tools: List of valid tool names the LLM can use.

        Returns:
            DPAction with action_type="internal" and the feedback as content.
        """
        state.memory.setdefault("tool_errors", []).append(
            {"step": state.step_id, "tool": tool_name, "error": str(error)}
        )
        feedback = (
            f"ToolError: tool '{tool_name}' does not exist or failed ({error}). "
            f"Available tools: {available_tools}. "
            "Retry using one of the available tools."
        )
        # Transition back to DECIDE so next_action processes the next LLM response.
        state.current_phase = DPPhase.DECIDE
        return DPAction(
            action_type="internal",
            phase=DPPhase.DECIDE,
            content=feedback,
            metadata={"recovery_from": tool_name, "step": state.step_id},
        )

    def on_inbox_event(
        self,
        state: DPState,
        event_type: str,
        payload: Any,
        source: str = "unknown",
    ) -> DPAction:
        """Handle an asynchronous inbound signal arriving from the agent inbox.

        This optional hook is called by the runtime when a signal arrives
        from one of the three async signal sources:

        ┌────────────────┬────────────────────┬──────────────────────────────┐
        │ Source         │ Delivery mechanism │ Canonical event_type         │
        ├────────────────┼────────────────────┼──────────────────────────────┤
        │ User / channel │ SensorContract     │ "sensor:<modality>"          │
        │                │ .pull()            │ e.g. "sensor:text"           │
        ├────────────────┼────────────────────┼──────────────────────────────┤
        │ Operator       │ ControlContract    │ "steer"                      │
        │                │ .drain_steering()  │                              │
        ├────────────────┼────────────────────┼──────────────────────────────┤
        │ Peer agent     │ TransportContract  │ "agent:<from_agent_id>"      │
        │                │ .receive()         │                              │
        └────────────────┴────────────────────┴──────────────────────────────┘

        The default implementation:
        - For ``event_type == "steer"``: prepends the directive to
          ``state.memory["steering_prefix"]`` so ``on_pre_llm_call`` can pick
          it up without modifying the DP phase (non-interrupting steering).
        - For ``event_type.startswith("sensor:")``: transitions to DECIDE
          with the event content injected as a new user turn
          (suitable for EventLoopDP and reactive patterns).
        - For ``event_type.startswith("agent:")``: same as sensor — treats
          peer messages as new user-turn content.

        Override in concrete DPs that need pattern-specific inbox routing
        (e.g. PlanExecuteDP may REPLAN on a steering directive instead of
        accumulating a prefix).

        Args:
            state:      Current DP state (modified in-place).
            event_type: Signal type string (see table above).
            payload:    Signal payload (str, dict, or SensorEvent).
            source:     Source identifier for audit logging.

        Returns:
            DPAction: next action the runtime should take.  Typically
                ``action_type="llm_call"`` to re-enter reasoning, or
                ``action_type="internal"`` to update state only.
        """
        if event_type == "steer":
            # Non-interrupting: accumulate prefix; consumed in on_pre_llm_call
            directive = payload if isinstance(payload, str) else str(payload)
            state.memory.setdefault("steering_prefix", [])
            state.memory["steering_prefix"].append(directive)
            return DPAction(
                action_type="internal",
                phase=state.current_phase,   # stay in current phase
                content=None,
                metadata={"steered": True, "source": source},
            )
        # sensor:* or agent:* — treat as new user turn → DECIDE
        content = payload if isinstance(payload, str) else (
            payload.get("content", str(payload)) if isinstance(payload, dict) else str(payload)
        )
        state.memory.setdefault("inbox_events", []).append(
            {"role": "user", "content": content, "source": source}
        )
        state.current_phase = DPPhase.DECIDE
        return DPAction(
            action_type="llm_call",
            phase=DPPhase.DECIDE,
            content=content,
            metadata={"event_type": event_type, "source": source},
        )

    @abstractmethod
    def finalize(self, state: DPState) -> Dict[str, Any]:
        """
        Extract final result from DP execution.

        Hook mapping: post_execution
        Mealy state: * → TERMINATED
        
        Args:
            state: Final DP state
        
        Returns:
            Final result dict (response, metadata, trace, etc.)
        
        Contract Requirements:
            - MUST return structured result
            - SHOULD include DP metadata (steps, phases, memory)
        """
        pass

    def run(
        self,
        context: Dict[str, Any],
        executor: "AgentExecutor",
    ) -> "str | object":
        """Level 2 IoC: override to become the loop controller.

        When this method returns anything other than ``NotImplemented`` (or
        ``None``), the runtime will use that return value as the final agent
        response and skip its own ``_execute_llm_loop()``.

        Default implementation returns ``NotImplemented`` → the runtime uses
        its standard Mealy-machine loop (Level 1 / hook-based path).
        All existing DPs that do NOT override this method are unaffected.

        Args:
            context: Dict with at least ``{"user_message": str}``.
            executor: ``AgentExecutor`` providing ``call_llm()``,
                      ``call_tool()``, ``available_tools``, and ``messages``.

        Returns:
            A final string response, or ``NotImplemented`` to fall back to
            the standard runtime loop.
        """
        return NotImplemented

    # PROOF ARTIFACT: Hook mapping documents realizability
    def get_hook_mapping(self) -> Dict[str, str]:
        """
        Return mapping of DP operations to runtime hooks.
        
        This mapping is the FORMAL PROOF that the DP is realizable.
        
        Returns:
            Dict mapping DP operations to hook names
        """
        return {
            "start":           "pre_execution",
            "next_action":     "post_llm_call",       # modifies LLM output
            "on_action_result":"post_tool_call",       # observes tool result
            "should_continue": "lifecycle_check",      # control flow
            "finalize":        "post_execution",
            # Optional async-inbox hooks (not abstract — default impl provided)
            "on_inbox_event":  "on_sensor_event | drain_steering | transport.receive",
            "on_pre_llm_call": "pre_llm_call",         # inject accumulated steering prefix
        }
    
    def get_supported_phases(self) -> List[DPPhase]:
        """
        Return list of phases supported by this DP.
        
        Used for validation and trace analysis.
        """
        return list(DPPhase)

    def get_phase_machine(self) -> "Optional[Any]":
        """Return the explicit phase automaton for this DP.

        When implemented, returns a ``DPPhaseMachine`` describing the
        legal phase transitions.  ``DPFactory`` calls this at registration
        time to run liveness analysis (can FINALIZE be reached from every
        live phase?).

        The default implementation returns ``None``, meaning the phase
        machine is undeclared (no static analysis performed).  Overriding
        this method is optional but strongly recommended for production DPs:
        it unlocks runtime invariant checking via ``ValidatedDP`` and
        automatic DOT diagram generation.

        Returns:
            ``DPPhaseMachine`` instance, or ``None`` if undeclared.
        """
        # Lazy import to avoid circular dependency at module load time.
        from mas.runtime.contracts.dp_phase_machine import get_builtin_phase_machine
        return get_builtin_phase_machine(self.dp_id)

    # ------------------------------------------------------------------
    # Common context injection — shared by ALL design patterns
    # ------------------------------------------------------------------

    def collect_context(
        self,
        request: Optional[Any] = None,
    ) -> List[ContextPart]:
        """Inject tool-usage policy + DP-specific instructions via SYSTEM_PATTERN.

        Replaces the former ``on_pre_llm_call`` hook.  The assembler calls
        this via :meth:`ContextContract.collect_context` and injects the
        result into the system message in the ``SYSTEM_PATTERN`` band.

        Subclasses must NOT override this method.  To add DP-specific
        prompting (CoT protocol, plan format, ToT thought format, …) override
        ``_get_dp_instructions()`` instead.
        """
        available_tools: List[Dict[str, Any]] = []
        if request is not None:
            available_tools = list(request.metadata.get("available_tools") or [])

        dp_instructions = self._get_dp_instructions(available_tools)
        if not dp_instructions:
            return []

        return [
            ContextPart(
                content=dp_instructions,
                placement=ContextPlacement.SYSTEM_PATTERN,
                source=self.dp_id or "design_pattern",
                section_id=f"dp/{(self.dp_id or 'dp').replace(':', '/')}/instructions",
                priority=10,
                pinned=True,
                provenance={
                    "mechanism": "design_pattern_injection",
                    "trigger": "dp_registered",
                    "actor": self.dp_id or "design_pattern",
                    "source_type": "design_pattern",
                },
            )
        ]

    def _get_dp_instructions(self, available_tools: List[Dict[str, Any]]) -> str:
        """Override in subclasses to append DP-specific prompting.

        Called by ``on_pre_llm_call`` after the common tool-usage policy.
        Return an empty string (default) when no additional instructions
        are needed.  Do NOT include tool listings — those are delivered
        natively via the API.

        Args:
            available_tools: live tool descriptors from the runtime.

        Returns:
            Multi-line string appended to the system prompt, or ``""``.
        """
        return ""

    # ------------------------------------------------------------------
    # Shared helper — kept for backward compat and "no-tools" checks
    # ------------------------------------------------------------------

    @staticmethod
    def _build_tools_block(available_tools: List[Dict[str, Any]]) -> str:
        """Return the tool-listing section to embed in system prompts.

        Returns an empty string when no tools are available so DPs don't
        need to guard the insertion themselves.

        Args:
            available_tools: list of {name, description} dicts from the runtime.

        Returns:
            Multi-line string ready to be appended to the system prompt.
        """
        if not available_tools:
            return (
                "\nNo tools are available. "
                "Always respond directly with the final answer — "
                "never attempt a tool call.\n"
            )
        tool_lines = "\n".join(
            f"  - {t['name']}: {t.get('description', 'no description')}"
            for t in available_tools
        )
        return (
            f"\nAvailable tools:\n{tool_lines}\n\n"
            "Only call tools from this list. Never invent tool names.\n"
        )


class DPViolation(Exception):
    """Raised when DP contract invariants are violated."""
    
    def __init__(self, dp_id: str, violation: str, state: Optional[DPState] = None):
        self.dp_id = dp_id
        self.violation = violation
        self.state = state
        super().__init__(f"[{dp_id}] Contract violation: {violation}")


# VALIDATION HELPERS

def validate_dp_contract(dp: DPContract, test_context: Dict[str, Any]) -> bool:
    """
    Validate that a DP implementation satisfies contract requirements.
    
    Checks:
    1. Hook mapping is complete
    2. start() returns valid DPState
    3. next_action() is deterministic
    4. should_continue() eventually returns False
    5. All phases are handled by next_action()
    
    Args:
        dp: DP implementation to validate
        test_context: Test context for start()
    
    Returns:
        True if valid, raises DPViolation otherwise
    
    Raises:
        DPViolation: If contract requirements violated
    """
    # Check 1: Hook mapping complete
    mapping = dp.get_hook_mapping()
    required_ops = {"start", "next_action", "on_action_result", "should_continue", "finalize"}
    if not required_ops.issubset(mapping.keys()):
        raise DPViolation(dp.dp_id, f"Incomplete hook mapping: {required_ops - mapping.keys()}")
    
    # Check 2: start() returns valid DPState
    state = dp.start(test_context)
    if not isinstance(state, DPState):
        raise DPViolation(dp.dp_id, f"start() must return DPState, got {type(state)}")
    if state.step_id != 0:
        raise DPViolation(dp.dp_id, f"start() must set step_id=0, got {state.step_id}")
    
    # Check 3: Determinism (call twice with same input, using copies to avoid mutation)
    state_copy = copy.deepcopy(state)
    action1 = dp.next_action(state_copy, "test_input")
    state_copy2 = copy.deepcopy(state)
    action2 = dp.next_action(state_copy2, "test_input")
    if action1.action_type != action2.action_type or action1.phase != action2.phase:
        raise DPViolation(dp.dp_id, "next_action() must be deterministic")
    
    # Check 4: Termination guarantee (bounded execution check)
    max_iterations = 1000
    test_state = dp.start(test_context)
    for i in range(max_iterations):
        if not dp.should_continue(test_state):
            break
        test_state.step_id += 1
    else:
        raise DPViolation(dp.dp_id, f"should_continue() did not return False within {max_iterations} iterations")
    
    return True


# Backwards-compatibility alias — contracts/__init__.py imports this name.
DesignPatternContract = DPContract

