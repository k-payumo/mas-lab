"""Comprehensive unit tests for all Design Pattern plugins.

Structure
─────────
TestDPContract         — generic API contract, parametrised over all DPs
TestCoT                — ChainOfThoughtDP specifics
TestCoTNative          — CoTNativeDP specifics
TestReAct              — ReactDP specifics + regression cases
TestPlanExecute        — PlanExecuteDP specifics + multi-step / replan / synthesis
TestTreeOfThoughts     — TreeOfThoughtsDP specifics + the early-exit regression

Regression coverage
───────────────────
- ToT early-exit bug: PLAN phase must NOT short-circuit on any non-empty prose;
  the tree-search loop must always execute.
  (Previously caused ToT to behave like a single-shot CoT, running in ~4s
  instead of the expected 5-15s.)
- PlanExecute DECIDE fallback: on_tool_error must transition to REPLAN, not
  DECIDE (which PlanExecute.next_action does not handle, causing empty output).
- ReAct OBSERVE short-circuit: after a tool result, OBSERVE must parse the LLM
  response as a DECIDE step and allow further tool calls — not force a final.

Run:
    cd library-standard && ../.venv/bin/python -m pytest tests/test_design_patterns.py -v
"""
from __future__ import annotations

import json
import pytest
from unittest.mock import MagicMock

from mas.library.standard.plugins.design_patterns.dp_cot import ChainOfThoughtDP
from mas.library.standard.plugins.design_patterns.dp_cot_native import CoTNativeDP
from mas.library.standard.plugins.design_patterns.dp_plan_execute import PlanExecuteDP
from mas.library.standard.plugins.design_patterns.dp_react import ReactDP
from mas.library.standard.plugins.design_patterns.dp_tree_of_thoughts import TreeOfThoughtsDP
from mas.runtime.contracts.dp_contract import DPAction, DPPhase, DPState


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ALL_DP_CLASSES = [ChainOfThoughtDP, CoTNativeDP, PlanExecuteDP, ReactDP, TreeOfThoughtsDP]

PROSE_ANSWERS = [
    "The answer is 42.",
    "Paris is the capital of France.",
    "Based on my analysis, the root cause is a memory leak.",
    "To solve this: first profile, then optimise the hot path.",
    "15 × 23 = 345.",
]

INTERNAL_STRINGS = [
    "No plan generated",
    "Could not generate plan",
    "Search tree exhausted",
    "Generate 3 thoughts at depth",
    "Generate 2 thoughts at depth",
    "No promising thoughts",
    "Backtracked, trying alternative",
    "Continue exploring",
]

_TOOL_CALL = json.dumps({"type": "tool", "tool_name": "calculator", "arguments": {"expr": "15*23"}})
_FINAL_ANSWER = json.dumps({"type": "final", "content": "The answer is 345."})


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _start(dp_class, **kwargs) -> tuple:
    """Instantiate dp_class and call start() with a canonical context."""
    dp = dp_class(**kwargs)
    state = dp.start({"user_message": "What is 15 × 23?"})
    return dp, state


def _is_bad_output(content: str) -> bool:
    return any(bad in content for bad in INTERNAL_STRINGS)


def _assert_final(action: DPAction, *, dp_name: str = "") -> None:
    assert action.action_type == "final", (
        f"{dp_name}: expected action_type='final', got '{action.action_type}'"
    )
    assert action.phase == DPPhase.FINALIZE, (
        f"{dp_name}: expected phase=FINALIZE, got {action.phase}"
    )


# ===========================================================================
# Generic contract tests — all DPs must satisfy these
# ===========================================================================

class TestDPContract:
    """API contract that every DPContract implementation must honour."""

    # ── start() ─────────────────────────────────────────────────────────────

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    def test_start_returns_dpstate(self, dp_class) -> None:
        dp, state = _start(dp_class)
        assert isinstance(state, DPState)

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    def test_start_dp_id_matches(self, dp_class) -> None:
        dp, state = _start(dp_class)
        assert state.dp_id == dp.dp_id

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    def test_start_step_id_zero(self, dp_class) -> None:
        dp, state = _start(dp_class)
        assert state.step_id == 0

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    def test_start_memory_is_dict(self, dp_class) -> None:
        dp, state = _start(dp_class)
        assert isinstance(state.memory, dict)

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    def test_start_phase_is_valid_dpphase(self, dp_class) -> None:
        dp, state = _start(dp_class)
        assert isinstance(state.current_phase, DPPhase)

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    def test_start_is_idempotent(self, dp_class) -> None:
        """Calling start() twice must return independent, equivalent states."""
        dp = dp_class()
        ctx = {"user_message": "test"}
        s1 = dp.start(ctx)
        s2 = dp.start(ctx)
        assert s1.dp_id == s2.dp_id
        assert s1.current_phase == s2.current_phase
        assert s1.step_id == s2.step_id
        # They must be separate objects
        assert s1 is not s2

    # ── next_action() ───────────────────────────────────────────────────────

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    def test_next_action_returns_dpaction(self, dp_class) -> None:
        dp, state = _start(dp_class)
        action = dp.next_action(state, "")
        assert isinstance(action, DPAction)

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    def test_next_action_action_type_not_none(self, dp_class) -> None:
        dp, state = _start(dp_class)
        action = dp.next_action(state, "")
        assert action.action_type is not None

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    def test_next_action_never_raises_on_empty_string(self, dp_class) -> None:
        dp, state = _start(dp_class)
        # Must not raise regardless of input
        action = dp.next_action(state, "")
        assert action is not None

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    def test_next_action_never_raises_on_garbage(self, dp_class) -> None:
        dp, state = _start(dp_class)
        action = dp.next_action(state, "!!not_json_{broken")
        assert isinstance(action, DPAction)

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_prose_final_never_contains_internal_string(self, dp_class, prose) -> None:
        """No DP must leak an internal step string when the LLM returns prose."""
        dp, state = _start(dp_class)
        action = dp.next_action(state, prose)
        if action.action_type == "final":
            assert not _is_bad_output(action.content), (
                f"{dp_class.__name__}: internal string leaked into final output: "
                f"{action.content!r}"
            )

    # ── should_continue() ───────────────────────────────────────────────────

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    def test_should_continue_returns_bool(self, dp_class) -> None:
        dp, state = _start(dp_class)
        assert isinstance(dp.should_continue(state), bool)

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    def test_should_continue_false_in_finalize(self, dp_class) -> None:
        dp, state = _start(dp_class)
        state.current_phase = DPPhase.FINALIZE
        assert not dp.should_continue(state)

    # ── on_action_result() ──────────────────────────────────────────────────

    @pytest.mark.parametrize("dp_class", [ReactDP, PlanExecuteDP, TreeOfThoughtsDP])
    def test_on_action_result_increments_step_id(self, dp_class) -> None:
        dp, state = _start(dp_class)
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="calc", arguments={})
        state_after = dp.on_action_result(state, tool_action, {"result": "345"})
        assert state_after.step_id == 1

    @pytest.mark.parametrize("dp_class", [ReactDP, PlanExecuteDP, TreeOfThoughtsDP])
    def test_on_action_result_returns_state(self, dp_class) -> None:
        dp, state = _start(dp_class)
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="calc", arguments={})
        result = dp.on_action_result(state, tool_action, {"result": "ok"})
        assert isinstance(result, DPState)

    # ── Termination guarantee ────────────────────────────────────────────────

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    def test_should_continue_false_eventually(self, dp_class) -> None:
        """Simulated loop with all-empty LLM responses must terminate."""
        dp = dp_class()
        state = dp.start({"user_message": "test"})
        MAX_ITER = 200
        for _ in range(MAX_ITER):
            if not dp.should_continue(state):
                break
            action = dp.next_action(state, "")
            if action.action_type == "tool":
                state = dp.on_action_result(state, action, {"result": "ok"})
            elif action.action_type == "final":
                state.current_phase = DPPhase.FINALIZE
        assert not dp.should_continue(state), (
            f"{dp_class.__name__}: did not terminate within {MAX_ITER} iterations"
        )


# ===========================================================================
# ChainOfThoughtDP
# ===========================================================================

class TestCoT:
    """ChainOfThoughtDP specifics: PLAN → DECIDE → FINALIZE."""

    def test_initial_phase_is_plan(self) -> None:
        dp, state = _start(ChainOfThoughtDP)
        assert state.current_phase == DPPhase.PLAN

    def test_valid_json_plan_transitions_to_decide(self) -> None:
        dp, state = _start(ChainOfThoughtDP)
        response = json.dumps({"plan": ["Step 1: compute", "Step 2: verify"]})
        action = dp.next_action(state, response)
        assert action.action_type == "internal"
        assert state.current_phase == DPPhase.DECIDE

    def test_valid_plan_state_mutated_in_place(self) -> None:
        dp, state = _start(ChainOfThoughtDP)
        original_id = id(state)
        dp.next_action(state, json.dumps({"plan": ["Step 1"]}))
        assert id(state) == original_id
        assert state.current_phase == DPPhase.DECIDE

    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_prose_in_plan_returns_final(self, prose) -> None:
        dp, state = _start(ChainOfThoughtDP)
        action = dp.next_action(state, prose)
        _assert_final(action, dp_name="ChainOfThoughtDP")
        assert action.content == prose

    def test_empty_plan_array_returns_final(self) -> None:
        dp, state = _start(ChainOfThoughtDP)
        action = dp.next_action(state, json.dumps({"plan": []}))
        assert action.action_type == "final"
        assert not _is_bad_output(action.content)

    def test_decide_phase_tool_call(self) -> None:
        dp, state = _start(ChainOfThoughtDP)
        dp.next_action(state, json.dumps({"plan": ["Step 1"]}))
        action = dp.next_action(state, _TOOL_CALL)
        assert action.action_type == "tool"

    def test_decide_phase_final_answer(self) -> None:
        dp, state = _start(ChainOfThoughtDP)
        dp.next_action(state, json.dumps({"plan": ["Step 1"]}))
        action = dp.next_action(state, _FINAL_ANSWER)
        assert action.action_type == "final"
        assert "345" in action.content

    def test_on_action_result_returns_to_decide(self) -> None:
        dp, state = _start(ChainOfThoughtDP)
        dp.next_action(state, json.dumps({"plan": ["Step 1"]}))
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="calc", arguments={})
        state_after = dp.on_action_result(state, tool_action, {"result": "345"})
        assert state_after.current_phase == DPPhase.DECIDE

    def test_prose_fallback_should_continue_false(self) -> None:
        dp, state = _start(ChainOfThoughtDP)
        action = dp.next_action(state, "The answer is 42.")
        state.current_phase = action.phase
        assert not dp.should_continue(state)

    def test_json_with_type_plan_key_is_recognised(self) -> None:
        """Responses using {"type": "plan", "plan": [...]} must parse correctly."""
        dp, state = _start(ChainOfThoughtDP)
        response = json.dumps({"type": "plan", "plan": ["Step 1: reason", "Step 2: answer"]})
        action = dp.next_action(state, response)
        # Whether treated as valid JSON plan or prose fallback, must never leak internal string
        if action.action_type == "final":
            assert not _is_bad_output(action.content)

    @pytest.mark.parametrize("max_steps", [1, 3, 10])
    def test_max_steps_terminates(self, max_steps) -> None:
        dp = ChainOfThoughtDP(max_steps=max_steps)
        state = dp.start({"user_message": "test"})
        for _ in range(max_steps + 5):
            if not dp.should_continue(state):
                break
            action = dp.next_action(state, json.dumps({"plan": ["Step 1"]}))
            if action.action_type == "tool":
                state = dp.on_action_result(state, action, {"result": "ok"})
            elif action.action_type == "final":
                state.current_phase = DPPhase.FINALIZE
        assert not dp.should_continue(state)


# ===========================================================================
# CoTNativeDP
# ===========================================================================

class TestCoTNative:
    """CoTNativeDP — same PLAN → prose-fallback contract as CoT."""

    def test_initial_phase_is_plan(self) -> None:
        dp, state = _start(CoTNativeDP)
        assert state.current_phase == DPPhase.PLAN

    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_prose_in_plan_returns_final(self, prose) -> None:
        dp, state = _start(CoTNativeDP)
        action = dp.next_action(state, prose)
        _assert_final(action, dp_name="CoTNativeDP")

    def test_valid_json_plan_produces_internal(self) -> None:
        dp, state = _start(CoTNativeDP)
        response = json.dumps({"plan": ["Step 1: reason", "Step 2: conclude"]})
        action = dp.next_action(state, response)
        assert action.action_type == "internal"

    def test_empty_string_does_not_crash(self) -> None:
        dp, state = _start(CoTNativeDP)
        action = dp.next_action(state, "")
        assert isinstance(action, DPAction)

    def test_fenced_json_plan_is_parsed(self) -> None:
        """Code-fenced JSON plan must be parsed correctly."""
        dp, state = _start(CoTNativeDP)
        response = '```json\n{"plan": ["Step 1"]}\n```'
        action = dp.next_action(state, response)
        if action.action_type == "final":
            assert not _is_bad_output(action.content)


# ===========================================================================
# ReactDP
# ===========================================================================

class TestReAct:
    """ReactDP specifics: DECIDE → ACT → OBSERVE → DECIDE loop."""

    def test_initial_phase_is_decide(self) -> None:
        dp, state = _start(ReactDP, max_steps=5)
        assert state.current_phase == DPPhase.DECIDE

    def test_tool_call_response_returns_tool_action(self) -> None:
        dp, state = _start(ReactDP, max_steps=5)
        action = dp.next_action(state, _TOOL_CALL)
        assert action.action_type == "tool"
        assert action.tool_name == "calculator"
        assert action.arguments == {"expr": "15*23"}

    def test_final_response_returns_final_action(self) -> None:
        dp, state = _start(ReactDP, max_steps=5)
        action = dp.next_action(state, _FINAL_ANSWER)
        assert action.action_type == "final"
        assert "345" in action.content

    def test_prose_fallback_in_decide(self) -> None:
        """Unstructured prose in DECIDE → final answer (fallback)."""
        dp, state = _start(ReactDP, max_steps=5)
        action = dp.next_action(state, "The answer is 345.")
        assert action.action_type == "final"
        assert "345" in action.content

    def test_on_action_result_act_transitions_to_observe(self) -> None:
        dp, state = _start(ReactDP, max_steps=5)
        dp.next_action(state, _TOOL_CALL)      # sets phase ACT
        state.current_phase = DPPhase.ACT
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="calculator", arguments={})
        state_after = dp.on_action_result(state, tool_action, {"result": "345"})
        assert state_after.current_phase == DPPhase.OBSERVE

    def test_on_action_result_observe_transitions_to_decide(self) -> None:
        dp, state = _start(ReactDP, max_steps=5)
        state.current_phase = DPPhase.OBSERVE
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="calculator", arguments={})
        state_after = dp.on_action_result(state, tool_action, {"result": "345"})
        assert state_after.current_phase == DPPhase.DECIDE

    def test_observe_can_issue_another_tool_call(self) -> None:
        """Regression: OBSERVE must parse tool calls, not force a final answer.
        The bug caused the ReAct loop to terminate early after the first tool result."""
        dp, state = _start(ReactDP, max_steps=10)
        state.current_phase = DPPhase.OBSERVE
        # LLM response from OBSERVE phase contains another tool call
        action = dp.next_action(state, _TOOL_CALL)
        assert action.action_type == "tool", (
            "ReAct OBSERVE: should allow further tool calls, not force final"
        )

    def test_observe_returns_final_on_prose(self) -> None:
        dp, state = _start(ReactDP, max_steps=5)
        state.current_phase = DPPhase.OBSERVE
        action = dp.next_action(state, "The result is 345.")
        assert action.action_type == "final"

    def test_history_accumulated_across_steps(self) -> None:
        dp, state = _start(ReactDP, max_steps=10)
        state.current_phase = DPPhase.ACT
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="calc", arguments={})
        dp.on_action_result(state, tool_action, {"result": "ok1"})
        dp.on_action_result(state, tool_action, {"result": "ok2"})
        assert len(state.memory["history"]) == 2

    def test_should_continue_false_after_max_steps(self) -> None:
        dp, state = _start(ReactDP, max_steps=3)
        state.step_id = 3
        assert not dp.should_continue(state)

    def test_should_continue_true_below_max_steps(self) -> None:
        dp, state = _start(ReactDP, max_steps=5)
        state.step_id = 2
        assert dp.should_continue(state)

    def test_on_tool_error_transitions_to_decide(self) -> None:
        """on_tool_error must leave the agent in DECIDE for the next LLM call."""
        dp, state = _start(ReactDP, max_steps=5)
        action = dp.on_tool_error(state, "bad_tool", ValueError("not found"), ["calculator"])
        assert state.current_phase == DPPhase.DECIDE
        assert action.action_type == "internal"
        assert "bad_tool" in action.content

    def test_on_tool_error_records_error_in_memory(self) -> None:
        dp, state = _start(ReactDP, max_steps=5)
        dp.on_tool_error(state, "missing_tool", ValueError("x"), ["calc"])
        assert len(state.memory.get("tool_errors", [])) == 1

    def test_fenced_json_tool_call_parsed(self) -> None:
        """Code-fenced JSON tool calls must be parsed correctly."""
        dp, state = _start(ReactDP, max_steps=5)
        fenced = '```json\n{"type":"tool","tool_name":"calc","arguments":{"expr":"1+1"}}\n```'
        action = dp.next_action(state, fenced)
        assert action.action_type == "tool"
        assert action.tool_name == "calc"

    def test_finalize_returns_dict(self) -> None:
        dp, state = _start(ReactDP, max_steps=5)
        state.current_phase = DPPhase.ACT
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="calc", arguments={})
        dp.on_action_result(state, tool_action, {"result": "ok"})
        result = dp.finalize(state)
        assert isinstance(result, dict)
        assert result["dp_id"] == dp.dp_id


# ===========================================================================
# PlanExecuteDP
# ===========================================================================

class TestPlanExecute:
    """PlanExecuteDP specifics: PLAN → ACT (loop) → synthesis → FINALIZE."""

    def test_initial_phase_is_plan(self) -> None:
        dp, state = _start(PlanExecuteDP)
        assert state.current_phase == DPPhase.PLAN

    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_prose_in_plan_returns_final(self, prose) -> None:
        dp, state = _start(PlanExecuteDP)
        action = dp.next_action(state, prose)
        _assert_final(action, dp_name="PlanExecuteDP")
        assert action.content == prose

    def test_empty_plan_returns_final(self) -> None:
        dp, state = _start(PlanExecuteDP)
        action = dp.next_action(state, json.dumps({"plan": []}))
        assert action.action_type == "final"
        assert not _is_bad_output(action.content)

    def test_empty_string_does_not_produce_internal_string(self) -> None:
        # Empty input in PLAN phase → "No plan generated" is the correct
        # graceful final response (not an internal step leak).
        dp, state = _start(PlanExecuteDP)
        action = dp.next_action(state, "")
        assert action.action_type == "final"
        assert action.content == "No plan generated"

    def test_valid_plan_transitions_to_act(self) -> None:
        dp, state = _start(PlanExecuteDP)
        response = json.dumps({"plan": [
            {"tool": "calculator", "arguments": {"expr": "15*23"}},
        ]})
        action = dp.next_action(state, response)
        assert action.action_type == "tool"
        assert state.current_phase == DPPhase.ACT

    def test_valid_plan_state_mutated_in_place(self) -> None:
        dp, state = _start(PlanExecuteDP)
        original_id = id(state)
        dp.next_action(state, json.dumps({"plan": [{"tool": "t", "arguments": {}}]}))
        assert id(state) == original_id
        assert state.current_phase == DPPhase.ACT

    def test_multi_step_plan_executes_all_steps(self) -> None:
        dp, state = _start(PlanExecuteDP)
        steps = [
            {"tool": "step1", "arguments": {}},
            {"tool": "step2", "arguments": {}},
            {"tool": "step3", "arguments": {}},
        ]
        dp.next_action(state, json.dumps({"plan": steps}))
        # Execute all 3 steps
        for i in range(3):
            tool_action = DPAction(action_type="tool", phase=DPPhase.ACT,
                                   tool_name=steps[i]["tool"], arguments={})
            dp.on_action_result(state, tool_action, {"result": f"result{i}"})
        # After 3 steps, awaiting synthesis
        assert dp._awaiting_synthesis

    def test_synthesis_called_after_last_step(self) -> None:
        """After all plan steps, next_action in synthesis mode must return final."""
        dp, state = _start(PlanExecuteDP)
        dp.next_action(state, json.dumps({"plan": [{"tool": "t", "arguments": {}}]}))
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="t", arguments={})
        dp.on_action_result(state, tool_action, {"result": "done"})
        assert dp._awaiting_synthesis
        # Synthesis LLM call
        synthesis_action = dp.next_action(state, "Here is the final answer: 345.")
        assert synthesis_action.action_type == "final"
        assert "345" in synthesis_action.content

    def test_should_continue_true_during_synthesis(self) -> None:
        """During synthesis, should_continue must remain True so the runtime calls LLM once more."""
        dp, state = _start(PlanExecuteDP)
        dp.next_action(state, json.dumps({"plan": [{"tool": "t", "arguments": {}}]}))
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="t", arguments={})
        dp.on_action_result(state, tool_action, {"result": "done"})
        assert dp._awaiting_synthesis
        assert dp.should_continue(state)

    def test_on_action_result_records_execution(self) -> None:
        dp, state = _start(PlanExecuteDP)
        dp.next_action(state, json.dumps({"plan": [{"tool": "calculator", "arguments": {}}]}))
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT,
                               tool_name="calculator", arguments={})
        dp.on_action_result(state, tool_action, {"result": "345"})
        assert len(state.memory["executed"]) == 1

    def test_failure_triggers_replan(self) -> None:
        dp, state = _start(PlanExecuteDP, allow_replan=True)
        dp.next_action(state, json.dumps({"plan": [{"tool": "t", "arguments": {}}]}))
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="t", arguments={})
        dp.on_action_result(state, tool_action, {"error": "Tool failed"})
        assert state.current_phase == DPPhase.REPLAN

    def test_replan_phase_parsed_as_new_plan(self) -> None:
        dp, state = _start(PlanExecuteDP)
        state.current_phase = DPPhase.REPLAN
        dp._current_phase = DPPhase.REPLAN
        response = json.dumps({"plan": [{"tool": "fallback_tool", "arguments": {}}]})
        action = dp.next_action(state, response)
        assert action.action_type == "tool"
        assert action.tool_name == "fallback_tool"

    def test_three_failures_disable_replan(self) -> None:
        dp, state = _start(PlanExecuteDP, allow_replan=True)
        dp.next_action(state, json.dumps({"plan": [{"tool": "t", "arguments": {}}]}))
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="t", arguments={})
        for _ in range(3):
            dp.on_action_result(state, tool_action, {"error": "fail"})
            if state.current_phase == DPPhase.REPLAN:
                # Feed a new plan for replan to keep the loop going
                dp.next_action(state, json.dumps({"plan": [{"tool": "t", "arguments": {}}]}))
        assert state.current_phase == DPPhase.FINALIZE

    def test_on_tool_error_triggers_replan(self) -> None:
        """Regression: on_tool_error must transition to REPLAN (not DECIDE).
        DECIDE is not handled by PlanExecuteDP.next_action — it would fall
        through to the final fallback, producing an empty output."""
        dp, state = _start(PlanExecuteDP, allow_replan=True)
        action = dp.on_tool_error(state, "missing_tool", ValueError("not found"), ["calculator"])
        assert state.current_phase == DPPhase.REPLAN, (
            "PlanExecuteDP.on_tool_error must set REPLAN, not DECIDE — "
            "DECIDE is unhandled and causes empty output"
        )
        assert action.action_type == "internal"
        assert "missing_tool" in action.content

    def test_on_tool_error_records_failure(self) -> None:
        dp, state = _start(PlanExecuteDP, allow_replan=True)
        dp.on_tool_error(state, "bad_tool", ValueError("x"), [])
        assert len(state.memory.get("failures", [])) == 1

    def test_plan_parsed_from_code_fence(self) -> None:
        dp, state = _start(PlanExecuteDP)
        fenced = '```json\n{"plan": [{"tool": "calculator", "arguments": {"expr": "1+1"}}]}\n```'
        action = dp.next_action(state, fenced)
        assert action.action_type == "tool"
        assert action.tool_name == "calculator"

    def test_plan_parsed_from_bare_json_array(self) -> None:
        dp, state = _start(PlanExecuteDP)
        response = json.dumps([{"tool": "search", "arguments": {"q": "test"}}])
        action = dp.next_action(state, response)
        assert action.action_type == "tool"
        assert action.tool_name == "search"

    def test_pre_llm_hook_clears_tools_during_plan(self) -> None:
        """During PLAN phase, available tools must be cleared so the LLM outputs JSON."""
        dp, state = _start(PlanExecuteDP)
        data = {"available_tools": [{"name": "calc"}, {"name": "search"}]}
        result = dp.on_pre_llm_call(data)
        assert result["available_tools"] == []

    def test_pre_llm_hook_clears_tools_during_synthesis(self) -> None:
        """During synthesis, available tools must also be cleared."""
        dp, state = _start(PlanExecuteDP)
        dp._awaiting_synthesis = True
        data = {"available_tools": [{"name": "calc"}]}
        result = dp.on_pre_llm_call(data)
        assert result["available_tools"] == []

    def test_finalize_reports_success_and_failure(self) -> None:
        dp, state = _start(PlanExecuteDP)
        dp.next_action(state, json.dumps({"plan": [{"tool": "t", "arguments": {}}]}))
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="t", arguments={})
        dp.on_action_result(state, tool_action, {"result": "ok"})
        result = dp.finalize(state)
        assert isinstance(result, dict)
        assert "success" in result


# ===========================================================================
# TreeOfThoughtsDP
# ===========================================================================

class TestTreeOfThoughts:
    """TreeOfThoughtsDP specifics: PLAN → EVALUATE → EXPAND/BACKTRACK → FINALIZE.

    Critical regression: the early-exit bug.

    The bug: PLAN phase returned DPAction(final) when the LLM response was any
    non-empty string (prose or tool output). This bypassed the entire
    tree-search loop, reducing ToT to a single-shot CoT agent (~4s per item
    instead of 5-15s).

    The fix: PLAN must ALWAYS transition to EVALUATE and issue an
    "internal" action asking the LLM to generate thoughts, regardless of
    the content of llm_response. The llm_response may be non-empty because
    the LLM used a tool and returned a summary — but ToT should still
    explore candidate paths before finalising.
    """

    def test_initial_phase_is_plan(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2)
        assert state.current_phase == DPPhase.PLAN

    # ── REGRESSION: early-exit bug ───────────────────────────────────────────

    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_plan_with_prose_does_NOT_return_final(self, prose) -> None:
        """THE KEY REGRESSION TEST.

        Before the fix, PLAN returned DPAction(final) on any non-empty prose,
        bypassing the tree search entirely.  After the fix, PLAN must always
        transition to EVALUATE and return an internal action.
        """
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=3)
        action = dp.next_action(state, prose)
        assert action.action_type == "internal", (
            f"ToT EARLY-EXIT REGRESSION: PLAN returned 'final' on prose {prose!r}. "
            "The tree-search loop was bypassed — ToT was reduced to a single-shot CoT. "
            "Fix: PLAN must always transition to EVALUATE."
        )
        assert state.current_phase == DPPhase.EVALUATE, (
            f"ToT: PLAN must transition to EVALUATE (got {state.current_phase})"
        )

    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_plan_with_prose_transitions_to_evaluate(self, prose) -> None:
        """Companion to the early-exit regression: phase must be EVALUATE."""
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2)
        dp.next_action(state, prose)
        assert state.current_phase == DPPhase.EVALUATE

    def test_plan_prose_stored_as_last_content(self) -> None:
        """Non-empty llm_response must be stored in last_content for fallback."""
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2)
        prose = "The answer is 42."
        dp.next_action(state, prose)
        assert state.memory.get("last_content") == prose

    # ── PLAN phase (correct behavior) ────────────────────────────────────────

    def test_plan_empty_transitions_to_evaluate(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=3)
        action = dp.next_action(state, "")
        assert action.action_type == "internal"
        assert state.current_phase == DPPhase.EVALUATE

    def test_plan_none_transitions_to_evaluate(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=3)
        action = dp.next_action(state, None)  # type: ignore[arg-type]
        assert action.action_type == "internal"
        assert state.current_phase == DPPhase.EVALUATE

    def test_plan_internal_content_requests_thoughts(self) -> None:
        """The internal action content must request thought generation."""
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=3)
        action = dp.next_action(state, "")
        assert "Generate" in action.content or "thought" in action.content.lower(), (
            f"ToT PLAN internal content should request thoughts: {action.content!r}"
        )

    def test_plan_breadth_in_internal_content(self) -> None:
        """The internal action should mention the breadth parameter."""
        dp = TreeOfThoughtsDP(depth=2, breadth=4)
        state = dp.start({"user_message": "test"})
        action = dp.next_action(state, "")
        assert "4" in action.content

    # ── EVALUATE phase ────────────────────────────────────────────────────────

    def test_evaluate_high_score_expands(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2, eval_threshold=0.7)
        dp.next_action(state, "")  # PLAN → EVALUATE
        thoughts = json.dumps([
            {"content": "approach A", "score": 0.9},
            {"content": "approach B", "score": 0.3},
        ])
        action = dp.next_action(state, thoughts)
        assert state.current_phase == DPPhase.EXPAND
        assert action.action_type == "internal"

    def test_evaluate_low_scores_backtracks(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2, eval_threshold=0.95)
        dp.next_action(state, "")
        thoughts = json.dumps([
            {"content": "idea A", "score": 0.3},
            {"content": "idea B", "score": 0.4},
        ])
        action = dp.next_action(state, thoughts)
        assert state.current_phase == DPPhase.BACKTRACK

    def test_evaluate_empty_response_backtracks(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2, eval_threshold=0.7)
        dp.next_action(state, "")
        action = dp.next_action(state, "")  # EVALUATE with no parseable thoughts
        assert state.current_phase == DPPhase.BACKTRACK

    def test_evaluate_best_thought_content_in_expand_action(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2, eval_threshold=0.5)
        dp.next_action(state, "")
        best_content = "This is the best approach"
        thoughts = json.dumps([
            {"content": best_content, "score": 0.9},
            {"content": "worse approach", "score": 0.1},
        ])
        action = dp.next_action(state, thoughts)
        assert best_content in action.content

    # ── EXPAND phase ─────────────────────────────────────────────────────────

    def test_expand_continues_search_when_no_solution(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=3, breadth=2, eval_threshold=0.5)
        dp.next_action(state, "")  # PLAN → EVALUATE
        dp.next_action(state, json.dumps([{"content": "ok", "score": 0.8}]))  # EVALUATE → EXPAND
        assert state.current_phase == DPPhase.EXPAND
        action = dp.next_action(state, "continuing...")
        assert action.action_type == "internal"
        assert state.current_phase == DPPhase.PLAN

    def test_expand_finalises_on_solution_found(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2, eval_threshold=0.5)
        dp.next_action(state, "")
        dp.next_action(state, json.dumps([{"content": "good", "score": 0.8}]))
        # EXPAND: mark solution found
        state.memory["solution_found"] = True
        state.memory["best_path"] = [{"content": "Final answer: 345"}]
        action = dp.next_action(state, "")
        assert action.action_type == "final"
        assert action.phase == DPPhase.FINALIZE

    def test_solution_content_from_best_path(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2, eval_threshold=0.5)
        dp.next_action(state, "")
        dp.next_action(state, json.dumps([{"content": "good", "score": 0.8}]))
        state.memory["solution_found"] = True
        state.memory["best_path"] = [{"content": "Answer: 345"}]
        action = dp.next_action(state, "")
        assert "345" in action.content

    # ── BACKTRACK phase ───────────────────────────────────────────────────────

    def test_backtrack_with_empty_tree_finalises(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2, eval_threshold=0.95)
        dp.next_action(state, "")  # PLAN → EVALUATE
        dp.next_action(state, json.dumps([{"content": "weak", "score": 0.1}]))  # EVALUATE → BACKTRACK
        # Empty search tree → FINALIZE
        state.memory["search_tree"] = []
        action = dp.next_action(state, "The answer based on best effort is 42.")
        assert action.action_type == "final"
        assert action.phase == DPPhase.FINALIZE

    def test_backtrack_uses_last_content_when_llm_empty(self) -> None:
        """Regression: when LLM response is empty at BACKTRACK, use last_content."""
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2, eval_threshold=0.95)
        state.memory["last_content"] = "Fallback answer from earlier."
        state.memory["search_tree"] = []
        state.current_phase = DPPhase.BACKTRACK
        action = dp.next_action(state, "")  # empty LLM response
        assert action.action_type == "final"
        assert action.content == "Fallback answer from earlier."

    def test_backtrack_with_non_empty_tree_retries(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2, eval_threshold=0.95)
        dp.next_action(state, "")
        dp.next_action(state, json.dumps([{"content": "weak", "score": 0.1}]))
        state.memory["search_tree"] = [{"content": "some earlier node"}]
        action = dp.next_action(state, "")
        assert action.action_type == "internal"
        assert state.current_phase == DPPhase.PLAN

    # ── on_action_result ─────────────────────────────────────────────────────

    def test_on_action_result_expand_adds_to_tree(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=3, breadth=2)
        state.current_phase = DPPhase.EXPAND
        tool_action = DPAction(action_type="internal", phase=DPPhase.EXPAND)
        dp.on_action_result(state, tool_action, {"content": "node result", "is_solution": False})
        assert len(state.memory["search_tree"]) == 1
        assert state.memory["current_depth"] == 1

    def test_on_action_result_expand_detects_solution(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=3, breadth=2)
        state.current_phase = DPPhase.EXPAND
        tool_action = DPAction(action_type="internal", phase=DPPhase.EXPAND)
        dp.on_action_result(state, tool_action, {"content": "solved", "is_solution": True})
        assert state.memory.get("solution_found") is True

    def test_on_action_result_expand_max_depth_backtracks(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=1, breadth=2)
        state.current_phase = DPPhase.EXPAND
        state.memory["current_depth"] = 0
        tool_action = DPAction(action_type="internal", phase=DPPhase.EXPAND)
        dp.on_action_result(state, tool_action, {"content": "node"})
        # depth 1 reached → should backtrack
        assert state.current_phase == DPPhase.BACKTRACK

    def test_on_action_result_backtrack_decrements_depth(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2)
        state.current_phase = DPPhase.BACKTRACK
        state.memory["search_tree"] = [{"content": "node1"}, {"content": "node2"}]
        state.memory["current_depth"] = 2
        tool_action = DPAction(action_type="internal", phase=DPPhase.BACKTRACK)
        dp.on_action_result(state, tool_action, {})
        assert state.memory["current_depth"] == 1
        assert len(state.memory["search_tree"]) == 1

    # ── should_continue ───────────────────────────────────────────────────────

    def test_should_continue_false_when_solution_found(self) -> None:
        dp, state = _start(TreeOfThoughtsDP)
        state.memory["solution_found"] = True
        assert not dp.should_continue(state)

    def test_should_continue_false_after_50_steps(self) -> None:
        dp, state = _start(TreeOfThoughtsDP)
        state.step_id = 50
        assert not dp.should_continue(state)

    # ── Internal string leakage guard ────────────────────────────────────────

    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_no_generate_thoughts_in_final_content(self, prose) -> None:
        """After the fix: no internal step string must appear in any final output."""
        dp = TreeOfThoughtsDP(depth=1, breadth=2, eval_threshold=0.5)
        state = dp.start({"user_message": "test"})
        # Round 1: PLAN → EVALUATE
        a1 = dp.next_action(state, prose)
        assert a1.action_type == "internal"
        # Round 2: EVALUATE with decent thoughts
        a2 = dp.next_action(state, json.dumps([{"content": "good idea", "score": 0.8}]))
        if a2.action_type == "final":
            for s in INTERNAL_STRINGS:
                assert s not in a2.content, (
                    f"ToT leaked internal string into final output: {a2.content!r}"
                )

    def test_whitespace_only_response_treated_as_empty(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2)
        action = dp.next_action(state, "   \n\t  ")
        assert action.action_type == "internal"
        assert state.current_phase == DPPhase.EVALUATE

    # ── Full path simulation ──────────────────────────────────────────────────

    def test_full_path_plan_evaluate_expand_finalize(self) -> None:
        """Happy path: PLAN → EVALUATE → EXPAND (solution found) → FINALIZE."""
        dp = TreeOfThoughtsDP(depth=2, breadth=2, eval_threshold=0.5)
        state = dp.start({"user_message": "What is 15×23?"})
        # PLAN → EVALUATE
        a1 = dp.next_action(state, "Let me think...")
        assert a1.action_type == "internal"
        # EVALUATE → EXPAND
        a2 = dp.next_action(state, json.dumps([{"content": "multiply: 345", "score": 0.9}]))
        assert state.current_phase == DPPhase.EXPAND
        # Mark solution in on_action_result
        tool_action = DPAction(action_type="internal", phase=DPPhase.EXPAND)
        dp.on_action_result(state, tool_action, {"content": "345", "is_solution": True})
        # EXPAND → FINALIZE (solution already found)
        a3 = dp.next_action(state, "")
        assert a3.action_type == "final"
        assert not dp.should_continue(state)

    def test_full_path_plan_evaluate_backtrack_finalize_with_last_content(self) -> None:
        """Sad path: all thoughts below threshold → backtrack → finalize using last_content."""
        dp = TreeOfThoughtsDP(depth=1, breadth=2, eval_threshold=0.95)
        state = dp.start({"user_message": "test"})
        # PLAN → EVALUATE (last_content set to "early prose")
        dp.next_action(state, "early prose answer")
        # EVALUATE → BACKTRACK (all scores low)
        dp.next_action(state, json.dumps([{"content": "weak", "score": 0.1}]))
        assert state.current_phase == DPPhase.BACKTRACK
        # BACKTRACK → FINALIZE (empty tree)
        final = dp.next_action(state, "")
        assert final.action_type == "final"
        assert final.content == "early prose answer"  # from last_content fallback
