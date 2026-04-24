"""Verifier Design Pattern Plugin (W1).

OC Agent Engine = Planner → Executor → Verifier.  This plugin provides the
Verifier step: after each execution step, evaluate whether the
``success_condition`` (from ``agent.yaml``) is met.

If the condition is not met, the agent loops back with a structured
negative constraint describing what failed and why.

Usage in agent.yaml::

    objective: "Research competitor pricing and produce a report"
    success_condition: "Report contains at least 3 competitors with prices"
    design_pattern: verifier     # or use as overlay in combination with others

The Verifier wraps any inner pattern (default: react) by adding a
EVALUATE phase after each ACT phase.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from mas.runtime.contracts.dp_contract import (
    DesignPatternContract,
    DPAction,
    DPPhase,
    DPState,
)
from ..core_plugins import TypeDPlugin


class VerifierDP(TypeDPlugin, DesignPatternContract):
    """Verifier Design Pattern — evaluate success_condition after each step.

    Parameters
    ----------
    objective:
        High-level goal from ``agent.yaml``.
    success_condition:
        Declarative success criteria to evaluate.
    max_verify_attempts:
        Maximum verification loops before forcing termination.
    """

    plugin_id: str = "dp:verifier@v1"

    def __init__(
        self,
        objective: str = "",
        success_condition: str = "",
        max_verify_attempts: int = 5,
    ) -> None:
        self.objective = objective
        self.success_condition = success_condition
        self.max_verify_attempts = max_verify_attempts

    @property
    def dp_id(self) -> str:
        return "dp:verifier@v1"

    def get_system_prompt_additions(self) -> str:
        return ""

    def _get_dp_instructions(self, available_tools: list) -> str:  # type: ignore[override]
        parts = ["\n=== VERIFIER PROTOCOL ===\n"]
        if self.objective:
            parts.append(f"OBJECTIVE: {self.objective}\n")
        if self.success_condition:
            parts.append(f"SUCCESS CONDITION: {self.success_condition}\n")
        parts.append(
            "After each action, evaluate whether the success condition is met.\n"
            "If YES: output {\"verification\": \"pass\", \"summary\": \"...\"}\n"
            "If NO:  output {\"verification\": \"fail\", \"reason\": \"...\", "
            "\"next_action\": \"...\"}\n"
        )
        return "\n".join(parts)

    def start(self, context: Dict[str, Any]) -> DPState:
        return DPState(
            dp_id=self.dp_id,
            current_phase=DPPhase.INIT,
            step_id=0,
            memory={
                "objective": self.objective or context.get("user_message", ""),
                "success_condition": self.success_condition,
                "verify_attempts": 0,
                "verification_log": [],
                "last_result": None,
            },
            metadata={
                "trace_id": context.get("trace_id"),
                "task_id": context.get("task_id"),
            },
        )

    def next_action(self, state: DPState, llm_response: str) -> DPAction:
        if state.current_phase == DPPhase.INIT:
            state.current_phase = DPPhase.ACT
            return DPAction(
                action_type="llm",
                phase=DPPhase.ACT,
                content=f"Work towards the objective: {state.memory['objective']}",
            )

        if state.current_phase == DPPhase.ACT:
            state.memory["last_result"] = llm_response
            state.current_phase = DPPhase.EVALUATE
            return DPAction(
                action_type="llm",
                phase=DPPhase.EVALUATE,
                content=(
                    f"Evaluate whether the success condition is met.\n"
                    f"Success condition: {state.memory['success_condition']}\n"
                    f"Last result: {llm_response[:2000]}\n"
                    f"Respond with JSON: "
                    f'{{\"verification\": \"pass\"|\"fail\", \"reason\": \"...\"}}'
                ),
            )

        if state.current_phase == DPPhase.EVALUATE:
            state.memory["verify_attempts"] += 1
            passed = self._parse_verification(llm_response)
            state.memory["verification_log"].append({
                "attempt": state.memory["verify_attempts"],
                "passed": passed,
                "response": llm_response[:500],
            })

            if passed:
                state.current_phase = DPPhase.FINALIZE
                return DPAction(
                    action_type="final",
                    phase=DPPhase.FINALIZE,
                    content=state.memory.get("last_result", llm_response),
                )

            # Not passed — loop back to ACT with negative constraint
            state.current_phase = DPPhase.ACT
            return DPAction(
                action_type="llm",
                phase=DPPhase.ACT,
                content=(
                    f"The success condition is NOT met. Reason: {llm_response[:500]}\n"
                    f"Continue working towards: {state.memory['objective']}\n"
                    f"Success condition: {state.memory['success_condition']}"
                ),
            )

        # Fallback
        return DPAction(
            action_type="final",
            phase=DPPhase.FINALIZE,
            content=llm_response,
        )

    def on_action_result(
        self, state: DPState, action: DPAction, result: Any
    ) -> DPState:
        state.step_id += 1
        return state

    def should_continue(self, state: DPState) -> bool:
        if state.current_phase == DPPhase.FINALIZE:
            return False
        if state.memory["verify_attempts"] >= self.max_verify_attempts:
            return False
        return True

    def finalize(self, state: DPState) -> Dict[str, Any]:
        return {
            "objective": state.memory.get("objective", ""),
            "success_condition": state.memory.get("success_condition", ""),
            "verify_attempts": state.memory.get("verify_attempts", 0),
            "verification_log": state.memory.get("verification_log", []),
            "result": state.memory.get("last_result", ""),
            "passed": any(
                v["passed"]
                for v in state.memory.get("verification_log", [])
            ),
        }

    @staticmethod
    def _parse_verification(response: str) -> bool:
        """Parse verification response — look for pass/fail signal."""
        lower = response.lower()
        if '"verification"' in lower and '"pass"' in lower:
            return True
        if '"verification"' in lower and '"fail"' in lower:
            return False
        # Heuristic fallback
        if "success condition is met" in lower or "condition met" in lower:
            return True
        return False
