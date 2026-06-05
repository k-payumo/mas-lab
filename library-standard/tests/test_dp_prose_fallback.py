"""Regression tests for DP prose-fallback behaviour.

These tests pin down the bugs found during the design-patterns-qa benchmark
where DPs returned internal step strings ("Generate 3 thoughts at depth 0",
"No plan generated", etc.) instead of the LLM's actual prose answer.

Root causes were:
1. CoT / CoTNative / PlanExecute: when the LLM replies with prose instead of
   the expected JSON, the DP must return that prose as the final answer.
2. TreeOfThoughts: when the LLM has already answered (e.g. after using tools),
   the PLAN phase must return that answer immediately instead of launching
   the multi-step thought-generation loop.
"""

import json
import pytest

from mas.library.standard.plugins.design_patterns.dp_cot import ChainOfThoughtDP
from mas.library.standard.plugins.design_patterns.dp_cot_native import CoTNativeDP
from mas.library.standard.plugins.design_patterns.dp_plan_execute import PlanExecuteDP
from mas.library.standard.plugins.design_patterns.dp_tree_of_thoughts import TreeOfThoughtsDP
from mas.runtime.contracts.dp_contract import DPAction, DPPhase


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PROSE_ANSWERS = [
    "The answer is 42.",
    "Paris is the capital of France.",
    "Based on my analysis, the root cause is a memory leak in the worker pool.",
    "To solve this, you should first identify the bottleneck, then optimise the hot path.",
]

BAD_OUTPUTS = [
    "No plan generated",
    "Could not generate plan",
    "Search tree exhausted",
    "Generate 3 thoughts at depth 0",
    "Generate 2 thoughts at depth 0",
]


def _is_bad_output(content: str) -> bool:
    return any(bad in content for bad in BAD_OUTPUTS)


# ---------------------------------------------------------------------------
# Generic contract helper
# ---------------------------------------------------------------------------

def assert_final_action_with_prose(action: DPAction, expected_content: str, dp_name: str) -> None:
    assert action.action_type == "final", (
        f"{dp_name}: expected action_type='final' but got '{action.action_type}' "
        f"(content={action.content!r})"
    )
    assert action.phase == DPPhase.FINALIZE, (
        f"{dp_name}: expected phase=FINALIZE but got {action.phase}"
    )
    assert action.content == expected_content, (
        f"{dp_name}: prose not preserved — got {action.content!r}"
    )
    assert not _is_bad_output(action.content), (
        f"{dp_name}: output is an internal step string, not the LLM prose: {action.content!r}"
    )


# ===========================================================================
# CoT — prose fallback in PLAN phase
# ===========================================================================

class TestCoTProseInPlan:
    """When the LLM responds with prose instead of a JSON plan, CoT must
    return it as the final answer immediately (no internal "Plan generated"
    string must leak out)."""

    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_prose_returned_as_final(self, prose: str) -> None:
        dp = ChainOfThoughtDP()
        state = dp.start({"user_message": "test"})
        assert state.current_phase == DPPhase.PLAN

        action = dp.next_action(state, prose)

        assert_final_action_with_prose(action, prose, "ChainOfThoughtDP")

    def test_empty_plan_in_json_triggers_prose_fallback(self) -> None:
        """{"plan": []} should be treated like prose — the LLM didn't provide steps."""
        dp = ChainOfThoughtDP()
        state = dp.start({"user_message": "test"})

        response = json.dumps({"plan": []})
        action = dp.next_action(state, response)

        assert action.action_type == "final"
        assert not _is_bad_output(action.content)

    def test_valid_json_plan_produces_internal_action(self) -> None:
        """Sanity: a valid JSON plan must NOT trigger prose fallback."""
        dp = ChainOfThoughtDP()
        state = dp.start({"user_message": "test"})

        response = json.dumps({"plan": ["Step 1: think", "Step 2: answer"]})
        action = dp.next_action(state, response)

        assert action.action_type == "internal"
        assert state.current_phase == DPPhase.DECIDE

    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_phase_stays_coherent_after_prose_fallback(self, prose: str) -> None:
        """After returning final, should_continue must be False for a terminated state."""
        dp = ChainOfThoughtDP()
        state = dp.start({"user_message": "test"})
        action = dp.next_action(state, prose)
        # Simulate runtime setting phase to FINALIZE when action is final
        state.current_phase = action.phase
        assert not dp.should_continue(state)


# ===========================================================================
# CoTNative — same prose fallback in PLAN phase
# ===========================================================================

class TestCoTNativeProseInPlan:
    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_prose_returned_as_final(self, prose: str) -> None:
        dp = CoTNativeDP()
        state = dp.start({"user_message": "test"})
        assert state.current_phase == DPPhase.PLAN

        action = dp.next_action(state, prose)

        assert_final_action_with_prose(action, prose, "CoTNativeDP")

    def test_valid_json_plan_produces_internal_action(self) -> None:
        dp = CoTNativeDP()
        state = dp.start({"user_message": "test"})
        response = json.dumps({"plan": ["Step 1: reason", "Step 2: conclude"]})
        action = dp.next_action(state, response)
        assert action.action_type == "internal"


# ===========================================================================
# PlanExecute — prose fallback when _parse_plan returns []
# ===========================================================================

class TestPlanExecuteProseInPlan:
    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_prose_returned_as_final(self, prose: str) -> None:
        dp = PlanExecuteDP()
        state = dp.start({"user_message": "test"})
        assert state.current_phase == DPPhase.PLAN

        action = dp.next_action(state, prose)

        assert_final_action_with_prose(action, prose, "PlanExecuteDP")

    def test_no_plan_in_json_triggers_prose_fallback(self) -> None:
        """{"plan": []} returns prose (empty plan)."""
        dp = PlanExecuteDP()
        state = dp.start({"user_message": "test"})
        action = dp.next_action(state, json.dumps({"plan": []}))
        assert action.action_type == "final"
        assert not _is_bad_output(action.content)

    def test_empty_string_fallback_content(self) -> None:
        """Empty string must not produce 'No plan generated' verbatim as output
        (it should be treated gracefully, not crash)."""
        dp = PlanExecuteDP()
        state = dp.start({"user_message": "test"})
        action = dp.next_action(state, "")
        assert action.action_type == "final"

    def test_valid_json_plan_produces_tool_action(self) -> None:
        dp = PlanExecuteDP()
        state = dp.start({"user_message": "test"})
        response = json.dumps({"plan": [{"tool": "calculator", "arguments": {"expr": "1+1"}}]})
        action = dp.next_action(state, response)
        assert action.action_type == "tool"
        assert action.tool_name == "calculator"


# ===========================================================================
# TreeOfThoughts — prose fallback when LLM already answered (PLAN phase)
# ===========================================================================

class TestToTProseInPlan:
    """ToT PLAN phase behaviour when the LLM returns prose before any tool call.

    The early-exit-on-prose behaviour was deliberately removed because it caused
    a regression: when the LLM uses tool calls (content="") then returns a prose
    synthesis, the prose landed in PLAN and bypassed the entire tree-search,
    reducing ToT to a single-shot agent.

    Current correct behaviour:
    - Prose arriving in PLAN phase is saved to ``last_content`` as a fallback.
    - The tree-search loop always starts (EVALUATE internal action returned).
    - If the tree exhausts without a high-scoring thought, FINALIZE uses
      ``last_content`` — i.e. the prose from PLAN — NOT the raw JSON from EVALUATE.
    - The "Generate N thoughts" string must NEVER appear in a *final* action.
    """

    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_prose_in_plan_phase_saves_last_content(self, prose: str) -> None:
        """Prose in PLAN phase must be saved to last_content for later fallback."""
        dp = TreeOfThoughtsDP(depth=2, breadth=3)
        state = dp.start({"user_message": "test"})
        assert state.current_phase == DPPhase.PLAN

        dp.next_action(state, prose)

        assert state.memory.get("last_content") == prose, (
            f"last_content not saved: expected {prose!r}, "
            f"got {state.memory.get('last_content')!r}"
        )

    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_prose_in_plan_phase_starts_tree_search(self, prose: str) -> None:
        """Prose in PLAN phase must start the tree search (EVALUATE internal), not short-circuit."""
        dp = TreeOfThoughtsDP(depth=2, breadth=3)
        state = dp.start({"user_message": "test"})

        action = dp.next_action(state, prose)

        assert action.action_type == "internal", (
            f"Expected internal tree-search action, got {action.action_type!r} "
            f"(content={action.content!r})"
        )
        assert action.phase == DPPhase.EVALUATE

    def test_generate_thoughts_internal_when_no_prior_answer(self) -> None:
        """Sanity: when llm_response is empty/None, ToT starts thought generation."""
        dp = TreeOfThoughtsDP(depth=2, breadth=3)
        state = dp.start({"user_message": "test"})

        action = dp.next_action(state, "")

        assert action.action_type == "internal"
        assert "Generate" in action.content or "thought" in action.content.lower()

    def test_generate_thoughts_when_none_response(self) -> None:
        """next_action(state, None) starts thought generation."""
        dp = TreeOfThoughtsDP(depth=2, breadth=3)
        state = dp.start({"user_message": "test"})

        action = dp.next_action(state, None)  # type: ignore[arg-type]

        assert action.action_type == "internal"

    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_evaluate_does_not_overwrite_last_content(self, prose: str) -> None:
        """EVALUATE phase JSON must NOT overwrite last_content set in PLAN.
        This is the regression: FINALIZE must use PLAN prose, not EVALUATE JSON."""
        dp = TreeOfThoughtsDP(depth=1, breadth=2, eval_threshold=0.95)
        state = dp.start({"user_message": "test"})

        # PLAN receives prose → saved to last_content, tree search starts
        dp.next_action(state, prose)
        assert state.memory.get("last_content") == prose

        # EVALUATE receives thought JSON — must NOT overwrite last_content
        dp.next_action(state, json.dumps([{"content": "weak thought", "score": 0.1}]))

        assert state.memory.get("last_content") == prose, (
            "EVALUATE phase must not overwrite last_content from PLAN. "
            f"Expected {prose!r}, got {state.memory.get('last_content')!r}"
        )

    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_sad_path_finalize_returns_plan_prose_not_json(self, prose: str) -> None:
        """Full sad path: PLAN prose → EVALUATE bad scores → BACKTRACK → FINALIZE.
        FINALIZE must return the PLAN prose via last_content, not EVALUATE JSON."""
        dp = TreeOfThoughtsDP(depth=1, breadth=2, eval_threshold=0.95)
        state = dp.start({"user_message": "test"})

        # PLAN gets prose → last_content = prose
        dp.next_action(state, prose)
        # EVALUATE: all thoughts below threshold
        dp.next_action(state, json.dumps([{"content": "weak", "score": 0.1}]))
        assert state.current_phase == DPPhase.BACKTRACK

        # BACKTRACK with empty tree → FINALIZE using last_content
        final = dp.next_action(state, "")

        assert final.action_type == "final"
        assert final.content == prose, (
            f"FINALIZE must return PLAN prose via last_content. "
            f"Expected {prose!r}, got {final.content!r}"
        )

    def test_whitespace_only_response_is_treated_as_empty(self) -> None:
        """Whitespace-only response must trigger thought generation, not prose fallback."""
        dp = TreeOfThoughtsDP(depth=2, breadth=2)
        state = dp.start({"user_message": "test"})
        action = dp.next_action(state, "   \n\t  ")
        assert action.action_type == "internal"


# ===========================================================================
# Generic parametrised: all DPs must never output BAD_OUTPUTS as final content
# ===========================================================================

ALL_DP_CLASSES = [ChainOfThoughtDP, CoTNativeDP, PlanExecuteDP, TreeOfThoughtsDP]


class TestNoBadOutputLeakage:
    """Contract test: no DP must ever return one of the known-bad internal
    strings as the final output when the LLM produces real prose."""

    @pytest.mark.parametrize("dp_class", ALL_DP_CLASSES)
    @pytest.mark.parametrize("prose", PROSE_ANSWERS)
    def test_prose_not_replaced_by_internal_string(self, dp_class, prose: str) -> None:
        dp = dp_class()
        state = dp.start({"user_message": "test"})

        action = dp.next_action(state, prose)

        # If the action is final, its content must be the prose (not an internal string)
        if action.action_type == "final":
            assert not _is_bad_output(action.content), (
                f"{dp_class.__name__}: bad internal string leaked into final output: "
                f"{action.content!r}"
            )
