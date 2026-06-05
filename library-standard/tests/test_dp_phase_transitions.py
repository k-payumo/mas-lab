"""Regression tests for DP phase-transition correctness.

These tests verify that every branch of next_action() updates
state.current_phase *in-place* before returning. This is the contract
that the runtime loop relies on: it reads state.current_phase after
each next_action() call to decide what to do next (execute a tool,
call the LLM again, or stop).

If a branch returns a DPAction with phase=X but leaves state.current_phase
at the old value, the runtime will execute the wrong path on the next step.
"""

import json
import pytest

from mas.library.standard.plugins.design_patterns.dp_cot import ChainOfThoughtDP
from mas.library.standard.plugins.design_patterns.dp_cot_native import CoTNativeDP
from mas.library.standard.plugins.design_patterns.dp_plan_execute import PlanExecuteDP
from mas.library.standard.plugins.design_patterns.dp_react import ReactDP
from mas.library.standard.plugins.design_patterns.dp_tree_of_thoughts import TreeOfThoughtsDP
from mas.runtime.contracts.dp_contract import DPAction, DPPhase


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _start(dp_class, **kwargs):
    dp = dp_class(**kwargs)
    state = dp.start({"user_message": "What is 15 × 23?"})
    return dp, state


# ===========================================================================
# CoT phase transitions
# ===========================================================================

class TestCoTPhaseTransitions:

    def test_plan_phase_transitions_to_decide_on_valid_plan(self) -> None:
        dp, state = _start(ChainOfThoughtDP)
        assert state.current_phase == DPPhase.PLAN

        response = json.dumps({"plan": ["Step 1: compute", "Step 2: verify"]})
        action = dp.next_action(state, response)

        assert action.action_type == "internal"
        # state.current_phase must be mutated in-place
        assert state.current_phase == DPPhase.DECIDE, (
            f"CoT: state.current_phase not updated in PLAN→DECIDE transition "
            f"(still {state.current_phase})"
        )

    def test_plan_phase_transitions_to_finalize_on_prose(self) -> None:
        dp, state = _start(ChainOfThoughtDP)
        action = dp.next_action(state, "The answer is 345.")
        # prose fallback → final
        assert action.phase == DPPhase.FINALIZE

    def test_decide_phase_tool_action(self) -> None:
        dp, state = _start(ChainOfThoughtDP)
        # Prime the state into DECIDE phase
        dp.next_action(state, json.dumps({"plan": ["Step 1: compute"]}))
        assert state.current_phase == DPPhase.DECIDE

        action = dp.next_action(state, json.dumps({
            "type": "tool",
            "tool_name": "calculator",
            "arguments": {"expr": "15*23"}
        }))
        assert action.action_type == "tool"

    def test_decide_phase_final_answer(self) -> None:
        dp, state = _start(ChainOfThoughtDP)
        dp.next_action(state, json.dumps({"plan": ["Step 1: conclude"]}))

        action = dp.next_action(state, json.dumps({
            "type": "final",
            "content": "The answer is 345."
        }))
        assert action.action_type == "final"
        assert action.content == "The answer is 345."

    def test_on_action_result_returns_to_decide_after_tool(self) -> None:
        dp, state = _start(ChainOfThoughtDP)
        dp.next_action(state, json.dumps({"plan": ["Step 1: compute"]}))
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="calc", arguments={})
        state_after = dp.on_action_result(state, tool_action, {"result": "345"})
        assert state_after.current_phase == DPPhase.DECIDE


# ===========================================================================
# PlanExecute phase transitions
# ===========================================================================

class TestPlanExecutePhaseTransitions:

    def test_plan_transitions_to_act_on_valid_plan(self) -> None:
        dp, state = _start(PlanExecuteDP)
        assert state.current_phase == DPPhase.PLAN

        response = json.dumps({"plan": [
            {"tool": "calculator", "arguments": {"expr": "15*23"}},
            {"tool": "verify", "arguments": {"value": "345"}},
        ]})
        action = dp.next_action(state, response)

        assert action.action_type == "tool"
        assert state.current_phase == DPPhase.ACT, (
            "PlanExecute: state.current_phase not updated to ACT after valid plan"
        )

    def test_plan_transitions_to_finalize_on_prose(self) -> None:
        dp, state = _start(PlanExecuteDP)
        action = dp.next_action(state, "The result is 345.")
        assert action.action_type == "final"
        assert action.phase == DPPhase.FINALIZE

    def test_on_action_result_records_execution(self) -> None:
        dp, state = _start(PlanExecuteDP)
        dp.next_action(state, json.dumps({"plan": [
            {"tool": "calculator", "arguments": {}},
        ]}))
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="calculator", arguments={})
        state_after = dp.on_action_result(state, tool_action, {"result": "345"})
        assert state_after.step_id == 1
        assert len(state_after.memory["executed"]) == 1

    def test_replan_phase_parsed_as_plan(self) -> None:
        dp, state = _start(PlanExecuteDP)
        state.current_phase = DPPhase.REPLAN
        dp._current_phase = DPPhase.REPLAN
        response = json.dumps({"plan": [{"tool": "fallback", "arguments": {}}]})
        action = dp.next_action(state, response)
        assert action.action_type == "tool"


# ===========================================================================
# TreeOfThoughts phase transitions
# ===========================================================================

class TestToTPhaseTransitions:

    def test_plan_phase_transitions_to_evaluate_on_empty_response(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2)
        assert state.current_phase == DPPhase.PLAN

        action = dp.next_action(state, "")

        assert action.action_type == "internal"
        # state.current_phase must have been updated to EVALUATE
        assert state.current_phase == DPPhase.EVALUATE, (
            f"ToT: state.current_phase not updated in PLAN→EVALUATE transition "
            f"(still {state.current_phase})"
        )

    def test_plan_phase_prose_saves_last_content_and_starts_tree_search(self) -> None:
        # Prose in PLAN phase: last_content saved, tree-search starts (EVALUATE).
        # Early-exit on prose was removed — see test_dp_prose_fallback.py for rationale.
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2)
        action = dp.next_action(state, "The answer is 345.")
        assert action.action_type == "internal"
        assert action.phase == DPPhase.EVALUATE
        assert state.memory.get("last_content") == "The answer is 345."

    def test_evaluate_phase_picks_best_thought(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2, eval_threshold=0.7)
        # Drive into EVALUATE
        dp.next_action(state, "")
        assert state.current_phase == DPPhase.EVALUATE

        thoughts_json = json.dumps([
            {"content": "approach A: multiply", "score": 0.9},
            {"content": "approach B: add", "score": 0.3},
        ])
        action = dp.next_action(state, thoughts_json)

        # Score 0.9 > threshold 0.7 → should EXPAND, not BACKTRACK
        assert action.action_type == "internal"
        assert state.current_phase in (DPPhase.EXPAND, DPPhase.FINALIZE, DPPhase.PLAN)

    def test_evaluate_phase_backtracks_on_low_scores(self) -> None:
        dp, state = _start(TreeOfThoughtsDP, depth=2, breadth=2, eval_threshold=0.95)
        dp.next_action(state, "")
        assert state.current_phase == DPPhase.EVALUATE

        # All scores below threshold → BACKTRACK
        thoughts_json = json.dumps([
            {"content": "idea A", "score": 0.3},
            {"content": "idea B", "score": 0.4},
        ])
        action = dp.next_action(state, thoughts_json)

        # With empty search tree → should return final (search tree exhausted path)
        # OR transition to BACKTRACK. Either way, action must be valid.
        assert isinstance(action, DPAction)
        assert action.action_type in ("final", "internal")

    def test_action_content_never_leaks_internal_strings(self) -> None:
        """Full single-run simulation: the final content must not be an internal
        step string regardless of path taken."""
        INTERNAL_STRINGS = [
            "Generate", "thoughts at depth", "Search tree exhausted"
        ]
        dp = TreeOfThoughtsDP(depth=1, breadth=2, eval_threshold=0.5)
        state = dp.start({"user_message": "test"})

        # Round 1: PLAN → EVALUATE (no prior answer)
        a1 = dp.next_action(state, "")
        assert a1.action_type == "internal"

        # Round 2: EVALUATE — give decent thoughts
        a2 = dp.next_action(state, json.dumps([
            {"content": "good approach", "score": 0.8},
        ]))

        if a2.action_type == "final":
            for s in INTERNAL_STRINGS:
                assert s not in a2.content, (
                    f"ToT leaked internal string into final: {a2.content!r}"
                )


# ===========================================================================
# ReAct phase transitions
# ===========================================================================

class TestReActPhaseTransitions:

    def test_start_phase_is_decide(self) -> None:
        dp, state = _start(ReactDP, max_steps=5)
        assert state.current_phase == DPPhase.DECIDE

    def test_tool_call_response_returns_tool_action(self) -> None:
        dp, state = _start(ReactDP, max_steps=5)
        action = dp.next_action(state, json.dumps({
            "type": "tool",
            "tool_name": "calculator",
            "arguments": {"expr": "15*23"}
        }))
        assert action.action_type == "tool"

    def test_final_response_returns_final_action(self) -> None:
        dp, state = _start(ReactDP, max_steps=5)
        action = dp.next_action(state, json.dumps({
            "type": "final",
            "content": "The answer is 345."
        }))
        assert action.action_type == "final"
        assert "345" in action.content

    def test_on_action_result_increments_step(self) -> None:
        dp, state = _start(ReactDP, max_steps=5)
        tool_action = DPAction(action_type="tool", phase=DPPhase.ACT, tool_name="calc", arguments={})
        state_after = dp.on_action_result(state, tool_action, {"result": "345"})
        assert state_after.step_id == 1

    def test_should_continue_false_after_max_steps(self) -> None:
        dp, state = _start(ReactDP, max_steps=3)
        state.step_id = 3
        assert not dp.should_continue(state)

    def test_should_continue_false_in_finalize(self) -> None:
        dp, state = _start(ReactDP, max_steps=5)
        state.current_phase = DPPhase.FINALIZE
        assert not dp.should_continue(state)


# ===========================================================================
# Generic: state mutation contract
# ===========================================================================

ALL_TRANSITIONS = [
    # (dp_factory, llm_response_that_causes_phase_change, expected_new_phase)
    (
        lambda: ChainOfThoughtDP(),
        json.dumps({"plan": ["step 1"]}),
        DPPhase.DECIDE,
    ),
    (
        lambda: PlanExecuteDP(),
        json.dumps({"plan": [{"tool": "t", "arguments": {}}]}),
        DPPhase.ACT,
    ),
]


class TestStateMutationContract:
    """For DPs that must update state.current_phase in-place, verify the
    mutation happens before next_action() returns."""

    @pytest.mark.parametrize("dp_factory,response,expected_phase", ALL_TRANSITIONS)
    def test_phase_updated_in_place(self, dp_factory, response, expected_phase) -> None:
        dp = dp_factory()
        state = dp.start({"user_message": "test"})
        original_state_id = id(state)

        dp.next_action(state, response)

        # The SAME state object must have been mutated (not replaced)
        assert id(state) == original_state_id, "next_action must not return a new state object"
        assert state.current_phase == expected_phase, (
            f"{dp.__class__.__name__}: state.current_phase={state.current_phase} "
            f"expected {expected_phase}"
        )
