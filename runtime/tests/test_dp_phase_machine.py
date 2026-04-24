"""Tests for DPPhaseMachine — the L1↔L3 formal phase automaton bridge.

Coverage:
  1. DPPhaseMachine construction — add_transition chaining, non-determinism guard
  2. Analysis — reachability, dead phases, liveness, liveness_report
  3. Stepping — step(), validate_step()
  4. DOT export — structure of to_dot() output
  5. GenericMealyMachine — step, validate_trace, has_path_through, to_dot
  6. ValidatedDP — pass-through, DPPhaseViolation, env-flag disable
  7. Accumulator canonical machine — transitions, liveness, AccumulatorDP bridge
  8. DPFactory liveness check at register() time (caplog)
  9. Canonical machines — react, event_loop, get_builtin, unknown returns None
"""
from __future__ import annotations

import os
from typing import Any

import pytest

from mas.runtime.contracts.dp_contract import DPAction, DPPhase, DPState
from mas.runtime.contracts.dp_phase_machine import (
    DPPhaseViolation,
    DPPhaseMachine,
    GenericMealyMachine,
    PhaseEdge,
    ValidatedDP,
    accumulator_phase_machine,
    check_dp_liveness,
    event_loop_phase_machine,
    get_builtin_phase_machine,
    react_phase_machine,
)
from mas.library.standard.plugins.design_patterns.dp_accumulator import AccumulatorDP, Signal


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _simple_machine(dp_id: str = "dp:test@v1") -> DPPhaseMachine:
    """A→B--act-->C--done-->D(terminal)."""
    m = DPPhaseMachine(dp_id=dp_id, initial_phase="a", terminal_phase="d")
    m.add_transition("a", "go",  "b")
    m.add_transition("b", "act", "c")
    m.add_transition("c", "done", "d")
    return m


def _stuck_machine() -> DPPhaseMachine:
    """b has no path to terminal; liveness must fail."""
    m = DPPhaseMachine(dp_id="dp:stuck@v1", initial_phase="a", terminal_phase="z")
    m.add_transition("a", "forward", "b")
    m.add_transition("b", "loop",    "b")  # b loops to itself, never reaches z
    return m


# ---------------------------------------------------------------------------
# 1. Construction
# ---------------------------------------------------------------------------

class TestDPPhaseMachineConstruction:
    def test_initial_terminal_stored(self):
        m = DPPhaseMachine("dp:x@v1", "start", "end")
        assert m.initial_phase == "start"
        assert m.terminal_phase == "end"
        assert m.dp_id == "dp:x@v1"

    def test_add_transition_returns_self(self):
        m = DPPhaseMachine("dp:x@v1", "a", "b")
        ret = m.add_transition("a", "go", "b")
        assert ret is m  # supports chaining

    def test_chaining_multiple_transitions(self):
        m = (
            DPPhaseMachine("dp:x@v1", "a", "c")
            .add_transition("a", "step", "b")
            .add_transition("b", "done", "c")
        )
        assert m.step("a", "step") == "b"
        assert m.step("b", "done") == "c"

    def test_nondeterminism_raises_by_default(self):
        m = DPPhaseMachine("dp:x@v1", "a", "z")
        m.add_transition("a", "go", "b")
        with pytest.raises(ValueError, match="Non-deterministic"):
            m.add_transition("a", "go", "c")

    def test_allow_nondeterminism_overwrites(self):
        m = DPPhaseMachine("dp:x@v1", "a", "z")
        m.add_transition("a", "go", "b")
        m.add_transition("a", "go", "c", allow_nondeterminism=True)
        # Last write wins
        assert m.step("a", "go") == "c"

    def test_phases_set_updated_on_add(self):
        m = DPPhaseMachine("dp:x@v1", "a", "z")
        m.add_transition("a", "go", "b")
        assert "b" in m._phases

    def test_dpphase_enum_accepted(self):
        """DPPhase enum values (not just strings) are normalised."""
        m = DPPhaseMachine("dp:x@v1", DPPhase.COLLECT, DPPhase.FINALIZE)
        m.add_transition(DPPhase.COLLECT, "llm_call", DPPhase.DECIDE)
        assert m.initial_phase == "collect"
        assert m.step("collect", "llm_call") == "decide"


# ---------------------------------------------------------------------------
# 2. Analysis — reachability, dead phases, liveness
# ---------------------------------------------------------------------------

class TestDPPhaseMachineAnalysis:
    def test_reachable_from_initial(self):
        m = _simple_machine()
        r = m.reachable_from("a")
        assert {"a", "b", "c", "d"} == r

    def test_reachable_from_middle(self):
        m = _simple_machine()
        r = m.reachable_from("b")
        assert "a" not in r
        assert {"b", "c", "d"} == r

    def test_dead_phases_none_for_simple(self):
        m = _simple_machine()
        assert m.dead_phases() == set()

    def test_dead_phases_detected(self):
        m = DPPhaseMachine("dp:x@v1", "a", "d")
        m.add_transition("a", "skip", "d")  # island: b never reachable
        # Manually insert a phase that is not reachable:
        m._phases.add("island")
        dead = m.dead_phases()
        assert "island" in dead

    def test_check_liveness_true_for_simple(self):
        assert _simple_machine().check_liveness() is True

    def test_check_liveness_false_for_stuck(self):
        assert _stuck_machine().check_liveness() is False

    def test_liveness_report_contains_pass(self):
        report = _simple_machine().liveness_report()
        assert "PASS" in report

    def test_liveness_report_contains_fail(self):
        report = _stuck_machine().liveness_report()
        assert "FAIL" in report

    def test_liveness_report_lists_dp_id(self):
        m = accumulator_phase_machine()
        report = m.liveness_report()
        assert m.dp_id in report

    def test_liveness_terminal_phase_reachable(self):
        m = accumulator_phase_machine()
        r = m.reachable_from(m.initial_phase)
        assert m.terminal_phase in r


# ---------------------------------------------------------------------------
# 3. Stepping
# ---------------------------------------------------------------------------

class TestDPPhaseMachineStepping:
    def test_step_declared(self):
        m = _simple_machine()
        assert m.step("a", "go") == "b"
        assert m.step("b", "act") == "c"
        assert m.step("c", "done") == "d"

    def test_step_unknown_returns_none(self):
        m = _simple_machine()
        assert m.step("a", "fly_to_the_moon") is None

    def test_step_wrong_phase_returns_none(self):
        m = _simple_machine()
        assert m.step("z", "go") is None

    def test_validate_step_true(self):
        m = _simple_machine()
        assert m.validate_step("a", "go", "b") is True

    def test_validate_step_wrong_destination(self):
        m = _simple_machine()
        assert m.validate_step("a", "go", "z") is False

    def test_validate_step_unknown_action(self):
        m = _simple_machine()
        assert m.validate_step("a", "???", "b") is False


# ---------------------------------------------------------------------------
# 4. DOT export
# ---------------------------------------------------------------------------

class TestDPPhaseMachineDotExport:
    def test_to_dot_contains_init_marker(self):
        dot = _simple_machine().to_dot()
        assert "_init" in dot
        assert "_init -> " in dot

    def test_to_dot_contains_terminal_doublecircle(self):
        dot = _simple_machine().to_dot()
        assert "doublecircle" in dot

    def test_to_dot_contains_all_phase_names(self):
        m = _simple_machine()
        dot = m.to_dot()
        for phase in ("a", "b", "c", "d"):
            assert phase in dot, f"Expected phase {phase!r} in DOT output"

    def test_to_dot_contains_action_labels(self):
        m = _simple_machine()
        dot = m.to_dot()
        for action in ("go", "act", "done"):
            assert action in dot, f"Expected action {action!r} in DOT output"

    def test_to_dot_is_string(self):
        assert isinstance(_simple_machine().to_dot(), str)


# ---------------------------------------------------------------------------
# 5. GenericMealyMachine
# ---------------------------------------------------------------------------

class TestGenericMealyMachine:
    def _make(self) -> GenericMealyMachine:
        edges = [
            PhaseEdge("a", "go", "b"),
            PhaseEdge("b", "act", "c"),
            PhaseEdge("c", "done", "d"),
        ]
        return GenericMealyMachine(
            dp_id="dp:test@v1",
            initial_state="a",
            edges=edges,
            terminal_states={"d"},
        )

    def test_step_advances_state(self):
        m = self._make()
        assert m.step("go") == "b"
        assert m.current_state == "b"

    def test_step_raises_on_undeclared(self):
        m = self._make()
        with pytest.raises(ValueError, match="No transition"):
            m.step("fly")

    def test_reset_restores_initial(self):
        m = self._make()
        m.step("go")
        m.reset()
        assert m.current_state == "a"

    def test_validate_trace_valid(self):
        m = self._make()
        trace = [("b", "go"), ("c", "act"), ("d", "done")]
        assert m.validate_trace(trace) is True

    def test_validate_trace_invalid_wrong_state(self):
        m = self._make()
        trace = [("z", "go")]  # "z" is wrong, should be "b"
        assert m.validate_trace(trace) is False

    def test_validate_trace_invalid_unknown_action(self):
        m = self._make()
        trace = [("b", "teleport")]
        assert m.validate_trace(trace) is False

    def test_has_path_through_true(self):
        m = self._make()
        assert m.has_path_through("a", "d", "b") is True

    def test_has_path_through_false_via_not_reachable(self):
        m = self._make()
        # "z" is not reachable from "a"
        assert m.has_path_through("a", "d", "z") is False

    def test_is_deterministic(self):
        assert self._make().is_deterministic() is True

    def test_to_dot_returns_string(self):
        dot = self._make().to_dot()
        assert isinstance(dot, str)
        assert "digraph" in dot

    def test_to_mealy_machine(self):
        pm = _simple_machine()
        gmm = pm.to_mealy_machine()
        assert isinstance(gmm, GenericMealyMachine)
        assert gmm.dp_id == pm.dp_id
        assert gmm.initial_state == pm.initial_phase


# ---------------------------------------------------------------------------
# 6. ValidatedDP
# ---------------------------------------------------------------------------

class _FakeDPState:
    """Minimal DPState-like object for ValidatedDP testing."""
    def __init__(self, phase: str):
        self.current_phase = phase
    def __repr__(self):
        return f"_FakeDPState({self.current_phase!r})"


class _FakeDPAction:
    """Minimal DPAction-like action."""
    def __init__(self, action_type: str, phase: str, payload: Any = None):
        self.action_type = action_type
        self.phase = phase
        self.payload = payload


class _GoodDP:
    """Fake DP whose transitions match the declared phase machine."""
    dp_id = "dp:good@v1"

    def get_phase_machine(self) -> DPPhaseMachine:
        m = DPPhaseMachine(self.dp_id, "a", "d")
        m.add_transition("a", "go",   "b")
        m.add_transition("b", "act",  "c")
        m.add_transition("c", "done", "d")
        return m

    def next_action(self, state, input_data) -> _FakeDPAction:
        if state.current_phase == "a":
            return _FakeDPAction("go", "b")
        if state.current_phase == "b":
            return _FakeDPAction("act", "c")
        return _FakeDPAction("done", "d")

    def on_action_result(self, state, action, result) -> _FakeDPState:
            # Return the declared next phase per the machine: b→c, c→d
            _next = {"b": "c", "c": "d", "a": "b"}
            return _FakeDPState(_next.get(state.current_phase, "d"))
    def should_continue(self, state) -> bool:
        return state.current_phase != "d"

    def finalize(self, state):
        return {}

    def get_hook_mapping(self):
        return {}

    def get_supported_phases(self):
        return ["a", "b", "c", "d"]

    def start(self, context):
        return _FakeDPState("a")


class _BadDP(_GoodDP):
    """Fake DP that transitions to a WRONG undeclared destination."""
    dp_id = "dp:bad@v1"

    def next_action(self, state, input_data) -> _FakeDPAction:
        # Declared: a --go--> b.  But this says the next phase is "z"!
        if state.current_phase == "a":
            return _FakeDPAction("go", "z")   # z is NOT declared
        return _FakeDPAction("done", "d")


class TestValidatedDP:
    def test_pass_through_valid_next_action(self):
        dp = ValidatedDP(_GoodDP())
        state = _FakeDPState("a")
        action = dp.next_action(state, {})
        assert action.action_type == "go"

    def test_pass_through_valid_on_action_result(self):
        dp = ValidatedDP(_GoodDP())
        state = _FakeDPState("b")
        action = _FakeDPAction("act", "c")
        # Machine declares b --act--> c, so new_state must have phase "c"
        new_state = dp.on_action_result(state, action, {"type": "act"})
        assert new_state.current_phase == "c"

    def test_violation_raised_on_undeclared_transition(self):
        dp = ValidatedDP(_BadDP())
        state = _FakeDPState("a")
        with pytest.raises(DPPhaseViolation):
            dp.next_action(state, {})

    def test_env_flag_disables_validation(self, monkeypatch):
        monkeypatch.setenv("AGENTRUNTIME_DISABLE_DP_PHASE_VALIDATION", "1")
        dp = ValidatedDP(_BadDP())
        state = _FakeDPState("a")
        # Must NOT raise even though transition is undeclared
        action = dp.next_action(state, {})
        assert action.action_type == "go"

    def test_dp_id_delegated(self):
        inner = _GoodDP()
        dp = ValidatedDP(inner)
        assert dp.dp_id == inner.dp_id

    def test_get_phase_machine_returns_machine(self):
        dp = ValidatedDP(_GoodDP())
        pm = dp.get_phase_machine()
        assert pm is not None
        assert isinstance(pm, DPPhaseMachine)

    def test_repr_contains_inner(self):
        dp = ValidatedDP(_GoodDP())
        assert "ValidatedDP" in repr(dp)

    def test_no_machine_no_violation(self):
        """A DP with no get_phase_machine() must never raise DPPhaseViolation."""
        class NoMachineDP:
            dp_id = "dp:bare@v1"
            def next_action(self, state, input_data):
                return _FakeDPAction("anything", "anywhere")
            def on_action_result(self, state, action, result):
                return _FakeDPState("anywhere")
            def should_continue(self, state): return False
            def finalize(self, state): return {}
            def get_hook_mapping(self): return {}
            def get_supported_phases(self): return []
            def start(self, context): return _FakeDPState("start")

        dp = ValidatedDP(NoMachineDP())
        state = _FakeDPState("anywhere")
        dp.next_action(state, {})  # should not raise

    def test_wraps_accumulator_dp(self):
        """ValidatedDP is drop-in for AccumulatorDP."""
        dp = ValidatedDP(AccumulatorDP(min_signals=1))
        assert dp.dp_id.startswith("dp:")
        pm = dp.get_phase_machine()
        assert pm is not None
        assert pm.check_liveness()


# ---------------------------------------------------------------------------
# 7. Accumulator canonical machine
# ---------------------------------------------------------------------------

class TestAccumulatorPhaseMachine:
    def setup_method(self):
        self.pm = accumulator_phase_machine()

    def test_liveness(self):
        assert self.pm.check_liveness() is True

    def test_collect_self_loop(self):
        assert self.pm.step("collect", "collect") == "collect"

    def test_collect_tool_to_ready(self):
        assert self.pm.step("collect", "tool") == "ready"

    def test_collect_llm_call_to_decide(self):
        assert self.pm.step("collect", "llm_call") == "decide"

    def test_ready_tool_result_to_finalize(self):
        assert self.pm.step("ready", "tool_result") == "finalize"

    def test_decide_llm_call_stays_decide(self):
        assert self.pm.step("decide", "llm_call") == "decide"

    def test_decide_llm_response_to_observe(self):
        assert self.pm.step("decide", "llm_response") == "observe"

    def test_observe_llm_call_to_decide(self):
        assert self.pm.step("observe", "llm_call") == "decide"

    def test_observe_finalize_to_finalize(self):
        assert self.pm.step("observe", "finalize") == "finalize"

    def test_initial_phase_collect(self):
        assert self.pm.initial_phase == "collect"

    def test_terminal_phase_finalize(self):
        assert self.pm.terminal_phase == "finalize"

    def test_accumulator_dp_get_phase_machine(self):
        dp = AccumulatorDP(min_signals=2)
        pm = dp.get_phase_machine()
        assert pm is not None
        assert pm.check_liveness() is True
        assert pm.dp_id == dp.dp_id

    def test_check_dp_liveness_helper(self):
        dp = AccumulatorDP(min_signals=1)
        ok, report = check_dp_liveness(dp)
        assert ok is True
        assert "PASS" in report


# ---------------------------------------------------------------------------
# 8. DPFactory liveness check at registration
# ---------------------------------------------------------------------------

class TestDPFactoryLiveness:
    def test_register_good_dp_no_warning(self, caplog):
        import logging
        from mas.runtime.contracts.dp_factory import DPFactory

        with caplog.at_level(logging.WARNING, logger="mas.runtime.contracts.dp_factory"):
            DPFactory.register("dp:good_factory_test@v1", AccumulatorDP)

        # No LIVENESS FAIL warning should be present
        assert not any("LIVENESS FAIL" in r.message for r in caplog.records)

    def test_register_bad_dp_logs_warning(self, caplog):
        """A DP declaring a stuck phase machine should log a warning."""
        import logging
        from mas.runtime.contracts.dp_contract import DesignPatternContract
        from mas.runtime.contracts.dp_factory import DPFactory

        class StuckDP(DesignPatternContract):
            dp_id = "dp:stuck_factory_test@v1"

            def get_phase_machine(self):
                m = DPPhaseMachine(self.dp_id, "a", "z")
                m.add_transition("a", "loop", "a")  # loops forever, z unreachable
                return m

            def start(self, context): return DPState(dp_id=self.dp_id, current_phase=DPPhase.COLLECT)
            def next_action(self, state, input_data): return DPAction(action_type="loop", phase=DPPhase.COLLECT)
            def on_action_result(self, state, action, result): return state
            def should_continue(self, state): return False
            def finalize(self, state): return {}
            def get_hook_mapping(self): return {}
            def get_supported_phases(self): return [DPPhase.COLLECT]

        with caplog.at_level(logging.WARNING, logger="mas.runtime.contracts.dp_factory"):
            DPFactory.register("dp:stuck_factory_test@v1", StuckDP)

        assert any("LIVENESS FAIL" in r.message for r in caplog.records), (
            "Expected LIVENESS FAIL warning in DPFactory.register for a stuck DP"
        )

    def test_register_never_raises(self):
        """DPFactory.register must not propagate liveness errors."""
        from mas.runtime.contracts.dp_factory import DPFactory
        from mas.runtime.contracts.dp_contract import DesignPatternContract

        class BrokenMachineDP(DesignPatternContract):
            dp_id = "dp:broken_machine_test@v1"

            def get_phase_machine(self):
                raise RuntimeError("deliberate phase machine error")

            def start(self, context): return DPState(dp_id=self.dp_id, current_phase=DPPhase.COLLECT)
            def next_action(self, state, input_data): return DPAction(action_type="x", phase=DPPhase.COLLECT)
            def on_action_result(self, state, action, result): return state
            def should_continue(self, state): return False
            def finalize(self, state): return {}
            def get_hook_mapping(self): return {}
            def get_supported_phases(self): return [DPPhase.COLLECT]

        # Must not raise
        DPFactory.register("dp:broken_machine_test@v1", BrokenMachineDP)


# ---------------------------------------------------------------------------
# 9. Canonical machines — react, event_loop, get_builtin, unknown
# ---------------------------------------------------------------------------

class TestCanonicalMachines:
    def test_react_liveness(self):
        assert react_phase_machine().check_liveness() is True

    def test_react_initial_phase(self):
        assert react_phase_machine().initial_phase == "decide"

    def test_react_decide_to_act(self):
        pm = react_phase_machine()
        assert pm.step("decide", "llm_response") == "act"

    def test_react_act_to_observe_via_tool_result(self):
        pm = react_phase_machine()
        assert pm.step("act", "tool_result") == "observe"

    def test_react_observe_to_decide(self):
        pm = react_phase_machine()
        assert pm.step("observe", "llm_call") == "decide"

    def test_event_loop_liveness(self):
        assert event_loop_phase_machine().check_liveness() is True

    def test_event_loop_initial_phase(self):
        assert event_loop_phase_machine().initial_phase == "wait_event"

    def test_event_loop_back_to_wait(self):
        pm = event_loop_phase_machine()
        assert pm.step("observe", "sensor_event") == "wait_event"

    def test_get_builtin_accumulator(self):
        m = get_builtin_phase_machine("dp:accumulator@v1")
        assert m is not None
        assert m.check_liveness() is True

    def test_get_builtin_react(self):
        m = get_builtin_phase_machine("dp:react@v1")
        assert m is not None
        assert m.check_liveness() is True

    def test_get_builtin_event_loop(self):
        m = get_builtin_phase_machine("dp:event_loop@v1")
        assert m is not None

    def test_get_builtin_unknown_returns_none(self):
        assert get_builtin_phase_machine("dp:totally_unknown@v99") is None

    def test_get_builtin_preserves_dp_id(self):
        custom_id = "dp:accumulator@v99-custom"
        m = get_builtin_phase_machine(custom_id)
        assert m is not None
        assert m.dp_id == custom_id


# ---------------------------------------------------------------------------
# 10. PhaseEdge dataclass
# ---------------------------------------------------------------------------

class TestPhaseEdge:
    def test_frozen(self):
        e = PhaseEdge("a", "go", "b", "some label")
        with pytest.raises((TypeError, AttributeError)):
            e.from_phase = "x"  # type: ignore[misc]

    def test_default_label(self):
        e = PhaseEdge("a", "go", "b")
        assert e.label == ""

    def test_equality(self):
        e1 = PhaseEdge("a", "go", "b", "lbl")
        e2 = PhaseEdge("a", "go", "b", "lbl")
        assert e1 == e2

    def test_in_set(self):
        e1 = PhaseEdge("a", "go", "b")
        e2 = PhaseEdge("a", "go", "b")
        s = {e1, e2}
        assert len(s) == 1
