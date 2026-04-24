"""Plan-and-Execute Design Pattern Plugin.

This pattern generates a plan upfront, then executes steps sequentially.
Self-contained plugin that uses hooks for prompt injection.
"""

import json
import re
from typing import Any, Dict, List
from mas.runtime.contracts.dp_contract import (
    DesignPatternContract,
    DPState,
    DPAction,
    DPPhase
)
from ..core_plugins import TypeDPlugin


class PlanExecuteDP(TypeDPlugin, DesignPatternContract):
    """Plan-and-Execute Design Pattern.

    Registered as a TypeD (TRANSFORMATION-phase) plugin.
    """

    plugin_id: str = "dp:plan_execute@v1"

    def __init__(self, allow_replan: bool = True):
        """
        Initialize Plan-and-Execute DP.
        
        Args:
            allow_replan: Allow replanning on failures
        """
        self.allow_replan = allow_replan
    
    @property
    def dp_id(self) -> str:
        return "dp:plan_execute@v1"
    
    def get_system_prompt_additions(self) -> str:
        # DP instructions injected by _get_dp_instructions via the base on_pre_llm_call.
        return ""

    def _get_dp_instructions(self, available_tools: list) -> str:  # type: ignore[override]
        """Plan-and-Execute protocol appended after the common tool-usage policy."""
        if not available_tools:
            return ""
        return (
            "\n=== PLAN-AND-EXECUTE PROTOCOL ===\n\n"
            "First, output ONLY a JSON object with a \"plan\" array. "
            "Each element is a step with \"tool\" (tool name) and \"arguments\":\n"
            '{"plan": [{"tool": "tool_name", "arguments": {"param": "value"}}, ...]}\n\n'
            "Rules:\n"
            "- Output raw JSON only — no markdown fences, no prose\n"
            "- Every step must reference one of the available tools\n"
            "- After the plan is executed, a final answer will be requested\n"
        )
    
    def start(self, context: Dict[str, Any]) -> DPState:
        """Initialize Plan-and-Execute."""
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
            
            if not plan_steps:
                return DPAction(action_type="final", phase=DPPhase.FINALIZE, content="No plan generated")
            
            # Execute first step
            return DPAction(
                action_type="tool",
                phase=DPPhase.ACT,
                tool_name=plan_steps[0].get("tool", "unknown"),
                arguments=plan_steps[0].get("arguments", {}),
                metadata={"plan_step": 0}
            )
        
        elif state.current_phase == DPPhase.ACT:
            # Execute next plan step
            next_step_idx = len(state.memory["executed"])
            
            if next_step_idx >= len(state.memory["plan"]):
                # Plan complete
                return DPAction(action_type="final", phase=DPPhase.FINALIZE)
            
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
            else:
                state.current_phase = DPPhase.FINALIZE
        else:
            # Success: record and check if plan complete
            state.memory["executed"].append({
                "step": state.step_id,
                "result": result
            })
            
            if len(state.memory["executed"]) >= len(state.memory["plan"]):
                state.current_phase = DPPhase.FINALIZE
        
        return state
    
    def should_continue(self, state: DPState) -> bool:
        """Check if Plan-and-Execute should continue."""
        if state.current_phase == DPPhase.FINALIZE:
            return False
        
        if state.step_id >= 50:
            return False
        
        if not state.memory.get("plan") and state.current_phase not in [DPPhase.PLAN, DPPhase.REPLAN]:
            return False
        
        if len(state.memory.get("failures", [])) >= 3:
            return False
        
        if state.memory.get("plan") and len(state.memory.get("executed", [])) >= len(state.memory["plan"]):
            return False
        
        return True
    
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
