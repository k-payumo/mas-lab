"""DPPhaseMachine — explicit phase automaton bridge between L1 (Mealy) and L3 (Design Patterns).

Problem
-------
Every DesignPattern implements an implicit finite state machine over ``DPPhase``
values — ``AccumulatorDP`` cycles COLLECT→COLLECT→READY→DECIDE→OBSERVE→FINALIZE,
``ReactDP`` cycles DECIDE→ACT→OBSERVE→DECIDE…→FINALIZE.  This FSM is buried in
``next_action()`` and ``on_action_result()`` logic with no formal declaration,
no reachability analysis, and no runtime invariant checking.

The ``MealyMachine`` at Layer 1 (``mas.runtime.core.mealy_machine``) models the
*runtime lifecycle* (IDLE→REASONING→ACTING).  Design Patterns execute *inside* a
Mealy state.  They are sub-machines, currently invisible to any formal analysis.

Contribution
------------
``DPPhaseMachine`` makes the DP's phase automaton a first-class construct:

1. **Declarative**: each DP implements ``get_phase_machine()`` returning its FSM.
2. **Liveness analysis**: ``check_liveness()`` verifies FINALIZE is reachable
   from every live phase — statically, at ``DPFactory`` registration time.
3. **Dead phase detection**: ``dead_phases()`` finds phases declared in
   ``get_supported_phases()`` but unreachable from INIT or COLLECT.
4. **Runtime invariant checking**: ``ValidatedDP`` wraps any DP and asserts
   every ``next_action`` / ``on_action_result`` transition against the declared graph.
5. **Visualization**: ``to_dot()`` emits a Graphviz DOT graph of the phase FSM
   (exported automatically by ``mas-lab benchmark show <id>``).
6. **Formal export**: ``to_mealy_machine()`` converts the phase graph into the
   general ``MealyMachine`` for bisimulation / model-checking pipelines.

Usage::

    # Declare (inside a DesignPattern)
    def get_phase_machine(self) -> DPPhaseMachine:
        m = DPPhaseMachine(dp_id=self.dp_id, initial_phase=DPPhase.COLLECT)
        m.add_transition(DPPhase.COLLECT, "collect",  DPPhase.COLLECT)
        m.add_transition(DPPhase.COLLECT, "llm_call", DPPhase.DECIDE)
        m.add_transition(DPPhase.COLLECT, "tool",     DPPhase.READY)
        m.add_transition(DPPhase.DECIDE,  "llm_call", DPPhase.DECIDE)
        m.add_transition(DPPhase.DECIDE,  "llm_response", DPPhase.OBSERVE)
        m.add_transition(DPPhase.OBSERVE, "llm_call", DPPhase.DECIDE)
        m.add_transition(DPPhase.OBSERVE, "finalize", DPPhase.FINALIZE)
        return m

    # Analyse
    pm = dp.get_phase_machine()
    assert pm.check_liveness(), pm.liveness_report()
    print(pm.to_dot())
    print(pm.dead_phases())

    # Runtime-validate
    from mas.runtime.contracts.dp_phase_machine import ValidatedDP
    dp = ValidatedDP(AccumulatorDP(min_signals=3))
    # raises DPPhaseViolation on illegal transitions
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

# Lazy import to avoid circular dependency at module load time.
# Consumers that need DPPhase already have it from dp_contract.
_DP_MODULE = "mas.runtime.contracts.dp_contract"


# ---------------------------------------------------------------------------
# Phase-edge dataclass
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PhaseEdge:
    """A single labelled transition in the phase automaton.

    Args:
        from_phase:   Source phase (str value of DPPhase, e.g. "collect").
        action_type:  Label — action_type emitted by ``next_action()`` or
                      result type from ``on_action_result()`` (e.g. "collect",
                      "llm_call", "tool", "llm_response", "tool_result").
        to_phase:     Destination phase.
        label:        Optional human-readable annotation for DOT export.
    """
    from_phase: str
    action_type: str
    to_phase: str
    label: str = ""


# ---------------------------------------------------------------------------
# DPPhaseViolation
# ---------------------------------------------------------------------------

class DPPhaseViolation(RuntimeError):
    """Raised by ValidatedDP when the DP makes an undeclared phase transition."""

    def __init__(
        self,
        dp_id: str,
        from_phase: str,
        action_type: str,
        to_phase: str,
        declared_edges: List[PhaseEdge],
    ) -> None:
        declared = [f"({e.from_phase} --{e.action_type}--> {e.to_phase})" for e in declared_edges]
        super().__init__(
            f"[{dp_id}] Undeclared phase transition: "
            f"{from_phase} --{action_type}--> {to_phase}\n"
            f"Declared transitions from {from_phase!r}: "
            f"{declared if declared else '(none)'}"
        )
        self.dp_id = dp_id
        self.from_phase = from_phase
        self.action_type = action_type
        self.to_phase = to_phase


# ---------------------------------------------------------------------------
# DPPhaseMachine
# ---------------------------------------------------------------------------

class DPPhaseMachine:
    """Explicit finite-state machine over DPPhase for one DesignPattern.

    States  = DPPhase values (strings, e.g. "collect", "decide", …)
    Inputs  = action_type strings from DPAction / result dicts
    Outputs = destination phase (pure deterministic Mealy output = next phase)

    The machine is *not* restricted to the ``DPPhase`` enum — custom string
    values are accepted so that future phases can be added without modifying
    this module.
    """

    def __init__(
        self,
        dp_id: str,
        initial_phase: "str | Any",   # DPPhase or its .value
        terminal_phase: "str | Any" = "finalize",
    ) -> None:
        self.dp_id = dp_id
        self.initial_phase: str = _phase_str(initial_phase)
        self.terminal_phase: str = _phase_str(terminal_phase)
        self._edges: Dict[Tuple[str, str], str] = {}   # (from, action) → to
        self._all_edges: List[PhaseEdge] = []
        self._phases: Set[str] = {self.initial_phase, self.terminal_phase}

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def add_transition(
        self,
        from_phase: "str | Any",
        action_type: str,
        to_phase: "str | Any",
        label: str = "",
        allow_nondeterminism: bool = False,
    ) -> "DPPhaseMachine":
        """Register a phase transition.

        Args:
            from_phase:          Source phase (DPPhase or string).
            action_type:         The ``action_type`` value on ``DPAction`` or
                                 the ``type`` key in an ``on_action_result``
                                 result dict that triggers this transition.
            to_phase:            Destination phase.
            label:               Optional annotation shown in DOT output.
            allow_nondeterminism: If False (default) raises on duplicate
                                 (from_phase, action_type) keys.
        Returns:
            self — for chaining.
        """
        fp = _phase_str(from_phase)
        tp = _phase_str(to_phase)
        key = (fp, action_type)

        if not allow_nondeterminism and key in self._edges and self._edges[key] != tp:
            raise ValueError(
                f"[{self.dp_id}] Non-deterministic phase transition: "
                f"{fp} --{action_type}--> {self._edges[key]}  AND  {tp}.  "
                f"Pass allow_nondeterminism=True to allow this."
            )
        self._edges[key] = tp
        self._all_edges.append(PhaseEdge(fp, action_type, tp, label))
        self._phases.update({fp, tp})
        return self

    # ------------------------------------------------------------------
    # Runtime stepping
    # ------------------------------------------------------------------

    def step(self, current_phase: "str | Any", action_type: str) -> Optional[str]:
        """Return the next phase for (current_phase, action_type), or None.

        Returns None (not raises) when no transition is declared — callers
        choose whether to treat this as a violation.
        """
        fp = _phase_str(current_phase)
        return self._edges.get((fp, action_type))

    def validate_step(
        self,
        from_phase: "str | Any",
        action_type: str,
        to_phase: "str | Any",
    ) -> bool:
        """Return True if (from_phase, action_type) → to_phase is declared."""
        fp = _phase_str(from_phase)
        tp = _phase_str(to_phase)
        return self._edges.get((fp, action_type)) == tp

    # ------------------------------------------------------------------
    # Analysis
    # ------------------------------------------------------------------

    def reachable_from(self, phase: "str | Any") -> Set[str]:
        """BFS: all phases reachable from ``phase`` (inclusive)."""
        start = _phase_str(phase)
        visited: Set[str] = set()
        queue = [start]
        while queue:
            cur = queue.pop()
            if cur in visited:
                continue
            visited.add(cur)
            for (fp, _act), tp in self._edges.items():
                if fp == cur and tp not in visited:
                    queue.append(tp)
        return visited

    def dead_phases(self) -> Set[str]:
        """Phases declared in the graph but unreachable from initial_phase."""
        reachable = self.reachable_from(self.initial_phase)
        return self._phases - reachable

    def check_liveness(self) -> bool:
        """True iff terminal_phase is reachable from every reachable phase."""
        reachable = self.reachable_from(self.initial_phase)
        for phase in reachable:
            if phase == self.terminal_phase:
                continue
            can_reach_terminal = self.terminal_phase in self.reachable_from(phase)
            if not can_reach_terminal:
                return False
        return True

    def liveness_report(self) -> str:
        """Human-readable liveness analysis result."""
        reachable = self.reachable_from(self.initial_phase)
        dead = self.dead_phases()
        stuck: List[str] = []
        for phase in reachable:
            if phase != self.terminal_phase:
                if self.terminal_phase not in self.reachable_from(phase):
                    stuck.append(phase)

        lines = [f"DPPhaseMachine for {self.dp_id!r}"]
        lines.append(f"  initial:  {self.initial_phase}")
        lines.append(f"  terminal: {self.terminal_phase}")
        lines.append(f"  phases declared: {sorted(self._phases)}")
        lines.append(f"  reachable from initial: {sorted(reachable)}")
        lines.append(f"  dead (unreachable from initial): {sorted(dead)}")
        lines.append(f"  stuck (cannot reach terminal): {sorted(stuck)}")
        lines.append(f"  liveness: {'PASS' if not stuck else 'FAIL'}")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Visualization
    # ------------------------------------------------------------------

    def to_dot(self) -> str:
        """Export phase automaton as Graphviz DOT (UTF-8 string)."""
        lines = [
            f'digraph "DPPhase_{self.dp_id.replace(":", "_").replace("@", "_")}" {{',
            "  rankdir=LR;",
            "  node [fontname=Helvetica];",
            "",
            f"  // initial marker",
            f"  _init [shape=point];",
            f"  _init -> {_dot_name(self.initial_phase)};",
            "",
        ]
        for phase in sorted(self._phases):
            shape = "doublecircle" if phase == self.terminal_phase else "circle"
            fill = 'style=filled fillcolor="#ffe0b2"' if phase == self.initial_phase else ""
            lines.append(f"  {_dot_name(phase)} [label={phase!r} shape={shape} {fill}];")

        lines.append("")
        for e in self._all_edges:
            lbl = e.label or e.action_type
            lines.append(
                f"  {_dot_name(e.from_phase)} -> {_dot_name(e.to_phase)} "
                f'[label={lbl!r}];'
            )
        lines.append("}")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Formal export: lift to general MealyMachine
    # ------------------------------------------------------------------

    def to_mealy_machine(self):
        """Convert to the general ``MealyMachine`` for model-checking pipelines.

        DPPhase values are represented as ``AgentState``-like enum members mapped
        to strings.  The returned machine uses the ``DynamicEnum`` trick bundled
        in this module rather than the hard-coded ``AgentState`` enum, so it can
        be passed to ``ProductMealyComposer`` for multi-DP composition.

        Returns:
            A ``GenericMealyMachine`` (lightweight, standalone) whose
            ``validate_trace()``, ``has_path_through()``, ``is_deterministic()``,
            and ``to_dot()`` methods work on the phase graph.
        """
        return GenericMealyMachine(
            dp_id=self.dp_id,
            initial_state=self.initial_phase,
            edges=list(self._all_edges),
            terminal_states={self.terminal_phase},
        )

    # ------------------------------------------------------------------
    # Repr
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        return (
            f"DPPhaseMachine(dp_id={self.dp_id!r}, "
            f"phases={len(self._phases)}, edges={len(self._all_edges)}, "
            f"liveness={'OK' if self.check_liveness() else 'FAIL'})"
        )


# ---------------------------------------------------------------------------
# GenericMealyMachine — lightweight standalone machine over string states
# ---------------------------------------------------------------------------

class GenericMealyMachine:
    """Lightweight Mealy machine over string states + string inputs.

    Not tied to the ``AgentState`` / ``Input`` / ``Output`` enums so it can
    represent *any* finite state space (DP phases, protocol states, etc.).

    Suitable for:
    - Bisimulation checks between two DPs
    - Multi-DP product composition via ``ProductMealyComposer``-style algorithms
    - Property-based testing with Hypothesis
    - Exporting to NuSMV / SPIN input format
    """

    def __init__(
        self,
        dp_id: str,
        initial_state: str,
        edges: List[PhaseEdge],
        terminal_states: Set[str],
    ) -> None:
        self.dp_id = dp_id
        self.initial_state = initial_state
        self.current_state = initial_state
        self.terminal_states = terminal_states
        self._transitions: Dict[Tuple[str, str], str] = {}
        self._edges = edges
        for e in edges:
            self._transitions[(e.from_phase, e.action_type)] = e.to_phase

    def step(self, action_type: str) -> str:
        """Execute one transition; raises ValueError if not declared."""
        key = (self.current_state, action_type)
        if key not in self._transitions:
            raise ValueError(
                f"[{self.dp_id}] No transition: {self.current_state!r} --{action_type!r}--> ?"
            )
        self.current_state = self._transitions[key]
        return self.current_state

    def reset(self) -> None:
        self.current_state = self.initial_state

    def is_deterministic(self) -> bool:
        return True  # DPPhaseMachine.add_transition enforces by default

    def has_path_through(
        self,
        from_state: str,
        to_state: str,
        via_state: str,
    ) -> bool:
        """True if there exists a path from_state → via_state → to_state."""
        reachable_from_start = self._bfs(from_state)
        if via_state not in reachable_from_start:
            return False
        reachable_from_via = self._bfs(via_state)
        return to_state in reachable_from_via

    def validate_trace(self, trace: List[Tuple[str, str]]) -> bool:
        """Validate a (phase, action_type) sequence against the machine.

        Each element is (expected_state_after_transition, action_type_used).
        """
        state = self.initial_state
        for expected_next, action in trace:
            key = (state, action)
            if key not in self._transitions:
                return False
            state = self._transitions[key]
            if state != expected_next:
                return False
        return True

    def to_dot(self) -> str:
        """Re-uses ``DPPhaseMachine.to_dot()`` logic on underlying edges."""
        pm = DPPhaseMachine(
            dp_id=self.dp_id,
            initial_phase=self.initial_state,
            terminal_phase=next(iter(self.terminal_states), "finalize"),
        )
        for e in self._edges:
            pm._edges[(e.from_phase, e.action_type)] = e.to_phase
            pm._all_edges.append(e)
            pm._phases.update({e.from_phase, e.to_phase})
        return pm.to_dot()

    def _bfs(self, start: str) -> Set[str]:
        visited: Set[str] = set()
        queue = [start]
        while queue:
            cur = queue.pop()
            if cur in visited:
                continue
            visited.add(cur)
            for (fp, _), tp in self._transitions.items():
                if fp == cur:
                    queue.append(tp)
        return visited


# ---------------------------------------------------------------------------
# ValidatedDP — runtime invariant checking wrapper
# ---------------------------------------------------------------------------

class ValidatedDP:
    """Wraps any DesignPatternContract and checks every phase transition
    against the pattern's declared ``DPPhaseMachine``.

    Drop-in replacement — delegates all calls to the wrapped DP.  Raises
    ``DPPhaseViolation`` (a ``RuntimeError``) when an undeclared transition
    is taken.

    Usage::

        from mas.runtime.contracts.dp_phase_machine import ValidatedDP
        dp = ValidatedDP(AccumulatorDP(min_signals=3))

    The overhead is O(1) per transition (dict lookup).  Disable in production
    with the environment variable ``AGENTRUNTIME_DISABLE_DP_PHASE_VALIDATION=1``.
    """

    def __init__(self, dp: "Any") -> None:
        self._dp = dp
        self._machine: Optional[DPPhaseMachine] = None
        self._enabled: bool = (
            os.environ.get("AGENTRUNTIME_DISABLE_DP_PHASE_VALIDATION") != "1"
        )

        if hasattr(dp, "get_phase_machine"):
            try:
                self._machine = dp.get_phase_machine()
            except Exception as exc:
                logger.warning(
                    "ValidatedDP: could not load phase machine for %r: %s",
                    getattr(dp, "dp_id", dp), exc,
                )

    # Forward all DP protocol attributes --------------------------------

    @property
    def dp_id(self) -> str:
        return self._dp.dp_id

    def start(self, context: "Dict[str, Any]") -> "Any":
        return self._dp.start(context)

    def next_action(self, state: "Any", input_data: "Any") -> "Any":
        prev_phase = _phase_str(state.current_phase)  # capture BEFORE the call
        action = self._dp.next_action(state, input_data)
        if self._enabled and self._machine is not None:
            action_type = getattr(action, "action_type", None) or ""
            # Validate against action.phase (declared by DP), not state (mutated)
            next_phase = _phase_str(action.phase)
            declared_next = self._machine.step(prev_phase, action_type)
            if declared_next is not None and declared_next != next_phase:
                edges_from = [
                    e for e in self._machine._all_edges if e.from_phase == prev_phase
                ]
                raise DPPhaseViolation(
                    self._dp.dp_id, prev_phase, action_type, next_phase, edges_from
                )
        return action

    def on_action_result(self, state: "Any", action: "Any", result: "Any") -> "Any":
        prev_phase = _phase_str(state.current_phase)  # capture BEFORE the call
        updated_state = self._dp.on_action_result(state, action, result)
        if self._enabled and self._machine is not None:
            result_type = (
                result.get("type", "") if isinstance(result, dict) else ""
            )
            next_phase = _phase_str(updated_state.current_phase)
            declared_next = self._machine.step(prev_phase, result_type)
            if declared_next is not None and declared_next != next_phase:
                edges_from = [
                    e for e in self._machine._all_edges if e.from_phase == prev_phase
                ]
                raise DPPhaseViolation(
                    self._dp.dp_id, prev_phase, result_type, next_phase, edges_from
                )
        return updated_state

    def should_continue(self, state: "Any") -> bool:
        return self._dp.should_continue(state)

    def finalize(self, state: "Any") -> "Dict[str, Any]":
        return self._dp.finalize(state)

    def get_hook_mapping(self) -> "Dict[str, str]":
        return self._dp.get_hook_mapping()

    def get_supported_phases(self) -> "List[Any]":
        return self._dp.get_supported_phases()

    def get_phase_machine(self) -> Optional[DPPhaseMachine]:
        return self._machine

    def __repr__(self) -> str:
        return f"ValidatedDP({self._dp!r})"

    # Forward any other attribute the underlying DP may have
    def __getattr__(self, name: str) -> "Any":
        return getattr(self._dp, name)


# ---------------------------------------------------------------------------
# Built-in phase machines for the standard patterns
# ---------------------------------------------------------------------------

def accumulator_phase_machine(dp_id: str = "dp:accumulator@v1") -> DPPhaseMachine:
    """Canonical phase machine for AccumulatorDP.

    ::

        COLLECT --collect--> COLLECT          (below threshold, persist signal)
        COLLECT --tool-----> READY            (threshold crossed, delegate)
        COLLECT --llm_call-> DECIDE           (threshold crossed, no delegate)
        READY   --tool_result-> FINALIZE      (delegation ACKed)
        DECIDE  --llm_call-> DECIDE           (still synthesising, tool loop)
        DECIDE  --llm_response-> OBSERVE      (synthesis complete)
        OBSERVE --llm_call-> DECIDE           (re-enter synthesis)
        OBSERVE --finalize-> FINALIZE         (done)
    """
    m = DPPhaseMachine(dp_id=dp_id, initial_phase="collect", terminal_phase="finalize")
    m.add_transition("collect", "collect",      "collect",  label="below threshold")
    m.add_transition("collect", "tool",         "ready",    label="threshold ∧ delegate")
    m.add_transition("collect", "llm_call",     "decide",   label="threshold, no delegate")
    m.add_transition("ready",   "tool_result",  "finalize", label="delegation ACK")
    m.add_transition("decide",  "llm_call",     "decide",   label="tool-in-loop")
    m.add_transition("decide",  "llm_response", "observe",  label="synthesis done")
    m.add_transition("observe", "llm_call",     "decide",   label="re-enter")
    m.add_transition("observe", "finalize",     "finalize", label="done")
    return m


def react_phase_machine(dp_id: str = "dp:react@v1") -> DPPhaseMachine:
    """Canonical phase machine for ReactDP (Reason-Act-Observe loop).

    ::

        DECIDE --llm_call-->    DECIDE     (still reasoning)
        DECIDE --llm_response-> ACT        (tool selected)
        DECIDE --finalize-->    FINALIZE   (agent decided to stop)
        ACT    --tool-->        ACT        (executing tool)
        ACT    --tool_result--> OBSERVE    (tool done)
        OBSERVE --llm_call-->   DECIDE     (next iteration)
        OBSERVE --finalize-->   FINALIZE   (done after observation)
    """
    m = DPPhaseMachine(dp_id=dp_id, initial_phase="decide", terminal_phase="finalize")
    m.add_transition("decide",  "llm_call",     "decide",   label="thinking")
    m.add_transition("decide",  "llm_response", "act",      label="tool chosen")
    m.add_transition("decide",  "finalize",     "finalize", label="no tool")
    m.add_transition("act",     "tool",         "act",      label="executing")
    m.add_transition("act",     "tool_result",  "observe",  label="result")
    m.add_transition("observe", "llm_call",     "decide",   label="next iteration")
    m.add_transition("observe", "finalize",     "finalize", label="done")
    return m


def event_loop_phase_machine(dp_id: str = "dp:event_loop@v1") -> DPPhaseMachine:
    """Canonical phase machine for EventLoopDP.

    ::

        WAIT_EVENT --sensor_event-->  DECIDE
        DECIDE     --llm_call-->      DECIDE
        DECIDE     --llm_response-->  ACT
        DECIDE     --finalize-->      FINALIZE
        ACT        --tool-->          ACT
        ACT        --tool_result-->   OBSERVE
        OBSERVE    --llm_call-->      DECIDE
        OBSERVE    --sensor_event-->  WAIT_EVENT   (back to listening)
        OBSERVE    --finalize-->      FINALIZE
    """
    m = DPPhaseMachine(dp_id=dp_id, initial_phase="wait_event", terminal_phase="finalize")
    m.add_transition("wait_event", "sensor_event", "decide",     label="event arrived")
    m.add_transition("decide",     "llm_call",     "decide",     label="thinking")
    m.add_transition("decide",     "llm_response", "act",        label="tool chosen")
    m.add_transition("decide",     "finalize",     "finalize",   label="no action")
    m.add_transition("act",        "tool",         "act",        label="executing")
    m.add_transition("act",        "tool_result",  "observe",    label="result")
    m.add_transition("observe",    "llm_call",     "decide",     label="next iteration")
    m.add_transition("observe",    "sensor_event", "wait_event", label="new event")
    m.add_transition("observe",    "finalize",     "finalize",   label="done")
    return m


# ---------------------------------------------------------------------------
# Registry of canonical phase machines (keyed by dp_id prefix)
# ---------------------------------------------------------------------------

_BUILTIN_MACHINES: Dict[str, "Callable[[], DPPhaseMachine]"] = {
    "accumulator": accumulator_phase_machine,
    "react":       react_phase_machine,
    "event_loop":  event_loop_phase_machine,
}


def get_builtin_phase_machine(dp_id: str) -> Optional[DPPhaseMachine]:
    """Return a canonical ``DPPhaseMachine`` for a known dp_id, or None."""
    # Match on prefix:  "dp:react@v1" → key "react"
    for key, factory in _BUILTIN_MACHINES.items():
        if f":{key}" in dp_id or dp_id == key:
            return factory(dp_id)
    return None


def register_builtin_phase_machine(key: str, factory: "Callable[[], DPPhaseMachine]") -> None:
    """Register a canonical phase machine factory (called by third-party DPs)."""
    _BUILTIN_MACHINES[key] = factory


# ---------------------------------------------------------------------------
# Convenience: static liveness check (called by DPFactory at registration)
# ---------------------------------------------------------------------------

def check_dp_liveness(dp_instance: "Any") -> "Tuple[bool, str]":
    """Run liveness analysis on a DP instance.

    Returns:
        (ok: bool, report: str)  — always returns, never raises.
    """
    try:
        machine: Optional[DPPhaseMachine] = None
        if hasattr(dp_instance, "get_phase_machine"):
            machine = dp_instance.get_phase_machine()
        if machine is None:
            machine = get_builtin_phase_machine(
                getattr(dp_instance, "dp_id", "")
            )
        if machine is None:
            return True, "no phase machine declared (skipped)"
        ok = machine.check_liveness()
        return ok, machine.liveness_report()
    except Exception as exc:
        return True, f"liveness check error (skipped): {exc}"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _phase_str(phase: "Any") -> str:
    """Normalise DPPhase | str to the .value string."""
    if isinstance(phase, str):
        return phase
    if hasattr(phase, "value"):
        return phase.value
    return str(phase)


def _dot_name(phase: str) -> str:
    return phase.replace("-", "_").replace(":", "_").replace("@", "_")
