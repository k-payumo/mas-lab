"""Plan-and-Execute Design Pattern Plugin.

This pattern generates a plan upfront, then executes steps sequentially.
Self-contained plugin that uses hooks for prompt injection.
"""

import json
import re
from typing import Any, Dict, List

from mas.runtime.contracts.dp_contract import DPAction, DPContract, DPPhase, DPState

from ..core_plugins import TypeDPlugin


class PlanExecuteDP(TypeDPlugin, DPContract):
    """Plan-and-Execute Design Pattern.

    Registered as a TypeD (TRANSFORMATION-phase) plugin.
    """

    plugin_id: str = "dp:plan_execute@v1"

    def __init__(self, allow_replan: bool = True, max_steps: int = 20):
        """
        Initialize Plan-and-Execute DP.
        
        Args:
            allow_replan: Allow replanning on failures
            max_steps: Maximum LLM loop iterations (plan + execute + synthesis)
        """
        self.allow_replan = allow_replan
        self.max_steps = max_steps
        self._awaiting_synthesis: bool = False  # set when all steps executed
        self._current_phase: DPPhase = DPPhase.PLAN  # local phase mirror, updated by start/next_action/on_action_result
        self._known_tools: List[Dict[str, Any]] = []  # saved before clearing in on_pre_llm_call
    
    @property
    def dp_id(self) -> str:
        return "dp:plan_execute@v1"
    
    def get_system_prompt_additions(self) -> str:
        # DP instructions injected by _get_dp_instructions via the base on_pre_llm_call.
        return ""

    def _get_dp_instructions(self, available_tools: list) -> str:  # type: ignore[override]
        """Plan-and-Execute protocol appended after the common tool-usage policy.

        When all plan steps have been executed (``_awaiting_synthesis`` is set)
        the LLM is asked to synthesize a complete user-facing answer from the
        tool results already in context instead of generating another plan.
        """
        if self._awaiting_synthesis:
            return (
                "\n=== PLAN-AND-EXECUTE: FINAL SYNTHESIS ===\n\n"
                "All planned steps have been executed.  The results are shown "
                "above in the conversation.  Now write a complete, clear, "
                "user-facing answer that:\n"
                "- Directly addresses the original request\n"
                "- Incorporates all relevant findings from the tool results\n"
                "- Uses plain language (no JSON, no tool names)\n"
                "Output your answer directly — no preamble.\n"
            )
        if self._current_phase not in (DPPhase.PLAN, DPPhase.REPLAN):
            return ""
        # Build a tool listing for the plan so the LLM knows the available names
        # Use _known_tools as fallback in case the assembler ran after
        # on_pre_llm_call already cleared the hook_data list.
        effective_tools = available_tools or self._known_tools
        tool_names = [
            t.get("name", "?") if isinstance(t, dict) else str(t)
            for t in (effective_tools or [])
        ]
        tools_hint = (
            f"\nAvailable tools: {', '.join(tool_names)}\n" if tool_names else ""
        )
        return (
            "\n=== PLAN-AND-EXECUTE PROTOCOL ===\n\n"
            "Output ONLY a JSON object with a \"plan\" array. "
            "Each element is a step with \"tool\" (tool name) and \"arguments\":\n"
            '{"plan": [{"tool": "tool_name", "arguments": {"param": "value"}}, ...]}\n'
            + tools_hint +
            "\nRules:\n"
            "- Output raw JSON only — no markdown fences, no prose\n"
            "- Every step must reference one of the available tools\n"
            "- After all steps execute you will be asked to synthesize a final answer\n"
        )
    
    def start(self, context: Dict[str, Any]) -> DPState:
        """Initialize Plan-and-Execute."""
        self._current_phase = DPPhase.PLAN
        self._awaiting_synthesis = False
        return DPState(
            dp_id=self.dp_id,
            current_phase=DPPhase.PLAN,
            step_id=0,
            memory={
                "goal": context.get("user_message", ""),
                "plan": [],
                "executed": [],
                "failures": [],
            },
            metadata={"trace_id": context.get("trace_id"), "task_id": context.get("task_id")}
        )
    
    def next_action(self, state: DPState, llm_response: str) -> DPAction:
        """
        Compute next action based on Plan-and-Execute phase.
        
        Phase transitions:
        - PLAN: Generate plan via LLM
        - ACT: Execute next step from plan
        - REPLAN: Generate new plan after failure
        """
        if state.current_phase == DPPhase.PLAN or state.current_phase == DPPhase.REPLAN:
            # Parse plan from LLM
            plan_steps = self._parse_plan(llm_response)
            state.memory["plan"] = plan_steps
            state.current_phase = DPPhase.ACT
            self._current_phase = DPPhase.ACT
            
            if not plan_steps:
                # LLM responded in prose (no JSON plan) — preserve the actual response
                prose = llm_response.strip() if llm_response else "No plan generated"
                return DPAction(action_type="final", phase=DPPhase.FINALIZE, content=prose)
            
            # Execute first step
            return DPAction(
                action_type="tool",
                phase=DPPhase.ACT,
                tool_name=plan_steps[0].get("tool", "unknown"),
                arguments=plan_steps[0].get("arguments", {}),
                metadata={"plan_step": 0}
            )
        
        elif state.current_phase == DPPhase.ACT:
            # If the synthesis step just ran, capture the LLM's response as the
            # final answer and clear the flag.
            if self._awaiting_synthesis:
                self._awaiting_synthesis = False
                return DPAction(
                    action_type="final",
                    phase=DPPhase.FINALIZE,
                    content=llm_response,
                )

            # Execute next plan step
            next_step_idx = len(state.memory["executed"])

            if next_step_idx >= len(state.memory["plan"]):
                # Should not be reached; _awaiting_synthesis handles this path.
                return DPAction(action_type="final", phase=DPPhase.FINALIZE, content=llm_response)

            next_step = state.memory["plan"][next_step_idx]
            return DPAction(
                action_type="tool",
                phase=DPPhase.ACT,
                tool_name=next_step.get("tool", "unknown"),
                arguments=next_step.get("arguments", {}),
                metadata={"plan_step": next_step_idx}
            )
        
        # Fallback
        return DPAction(action_type="final", phase=DPPhase.FINALIZE)
    
    def on_action_result(self, state: DPState, action: DPAction, result: Any) -> DPState:
        """
        Update state after action execution.
        
        Phase transitions:
        - ACT (success) → ACT (continue plan) or FINALIZE (plan complete)
        - ACT (failure) → REPLAN (if allowed) or FINALIZE (abort)
        """
        state.step_id += 1
        
        # Check for failure
        is_error = isinstance(result, dict) and result.get("error")
        
        if is_error:
            state.memory["failures"].append({
                "step": state.step_id,
                "result": result
            })
            
            if self.allow_replan and len(state.memory["failures"]) < 3:
                state.current_phase = DPPhase.REPLAN
                self._current_phase = DPPhase.REPLAN
            else:
                state.current_phase = DPPhase.FINALIZE
                self._current_phase = DPPhase.FINALIZE
        else:
            # Success: record and check if plan complete
            state.memory["executed"].append({
                "step": state.step_id,
                "result": result
            })

            if len(state.memory["executed"]) >= len(state.memory["plan"]):
                # All steps done: request a final synthesis LLM call instead of
                # jumping straight to FINALIZE (which would return a raw dict).
                self._awaiting_synthesis = True
                # Keep phase as ACT so should_continue() returns True for the
                # synthesis turn.
        
        return state
    
    def should_continue(self, state: DPState) -> bool:
        """Check if Plan-and-Execute should continue."""
        if state.current_phase == DPPhase.FINALIZE:
            return False

        if state.step_id >= 50:
            return False

        if not state.memory.get("plan") and state.current_phase not in [DPPhase.PLAN, DPPhase.REPLAN]:
            return False

        # Allow synthesis even when failure budget is exhausted — we still have
        # results to synthesise and should not return an empty response.
        if self._awaiting_synthesis:
            return True

        if len(state.memory.get("failures", [])) >= 3:
            return False

        if state.memory.get("plan") and len(state.memory.get("executed", [])) >= len(state.memory["plan"]):
            return False

        return True

    def on_pre_llm_call(self, data: Dict[str, Any], **kwargs: Any) -> Dict[str, Any]:
        """Disable native tool calls during PLAN/REPLAN/synthesis steps.

        The LLM must output raw text (JSON plan or synthesis prose) during
        those phases — native function calling would produce empty text content
        and break plan parsing or leave the synthesis empty.
        """
        needs_text_only = self._awaiting_synthesis or (
            self._current_phase in (DPPhase.PLAN, DPPhase.REPLAN)
        )
        if needs_text_only:
            data = dict(data)
            # Save full tool list before clearing so _get_dp_instructions can
            # still list tool names even when the assembler runs after this hook.
            if data.get("available_tools"):
                self._known_tools = list(data["available_tools"])
            data["available_tools"] = []
        return data

    def on_tool_error(
        self,
        state: "DPState",
        tool_name: str,
        error: Exception,
        available_tools: "List[str]",
    ) -> "DPAction":
        """Override: on tool-not-found, switch to REPLAN instead of DECIDE.

        The default base implementation transitions to DPPhase.DECIDE which
        PlanExecuteDP.next_action() does not handle, causing a fallback
        DPAction(action_type="final", content=None) and an empty output.
        Instead, transition to REPLAN so the LLM generates a corrected plan.
        """
        state.memory.setdefault("failures", []).append(
            {"step": state.step_id, "tool": tool_name, "error": str(error)}
        )
        if self.allow_replan and len(state.memory["failures"]) < 3:
            state.current_phase = DPPhase.REPLAN
            self._current_phase = DPPhase.REPLAN
        else:
            state.current_phase = DPPhase.FINALIZE
            self._current_phase = DPPhase.FINALIZE
        feedback = (
            f"Tool '{tool_name}' is not available. "
            f"Available tools: {available_tools}. "
            "Generate a revised plan using only the available tools."
        )
        return DPAction(
            action_type="internal",
            phase=state.current_phase,
            content=feedback,
            metadata={"recovery_from": tool_name, "step": state.step_id},
        )

    def finalize(self, state: DPState) -> Dict[str, Any]:
        """Extract final result."""
        return {
            "dp_id": self.dp_id,
            "goal": state.memory["goal"],
            "plan": state.memory["plan"],
            "executed": state.memory["executed"],
            "failures": state.memory["failures"],
            "steps": state.step_id,
            "success": len(state.memory["executed"]) == len(state.memory["plan"]),
        }
    
    def _parse_plan(self, text: Any) -> List[Dict[str, Any]]:
        """Parse plan from LLM response.

        Handles:
        - Raw JSON: ``{"plan": [...]}``
        - JSON wrapped in code fences: ```json\\n{...}\\n```
        - JSON array directly: ``[{"tool": ..., "arguments": ...}, ...]``
        """
        if not isinstance(text, str):
            return []

        # Strip code fences (```json ... ``` or ``` ... ```)
        stripped = text.strip()
        fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", stripped)
        if fence_match:
            stripped = fence_match.group(1).strip()

        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict) and "plan" in parsed:
                return parsed["plan"]
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            pass

        # Fallback: find any {...} block or [{...}] block in the text
        for pattern in (r"\{[\s\S]*\}", r"\[[\s\S]*\]"):
            m = re.search(pattern, stripped)
            if m:
                try:
                    parsed = json.loads(m.group(0))
                    if isinstance(parsed, dict) and "plan" in parsed:
                        return parsed["plan"]
                    if isinstance(parsed, list):
                        return parsed
                except json.JSONDecodeError:
                    pass

        return []

    
    def get_supported_phases(self) -> List[DPPhase]:
        return [DPPhase.PLAN, DPPhase.ACT, DPPhase.REPLAN, DPPhase.FINALIZE]
