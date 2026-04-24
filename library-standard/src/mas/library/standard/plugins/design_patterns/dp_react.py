"""ReAct (Reasoning + Acting) Design Pattern Plugin.

This pattern alternates between reasoning and action steps.
Self-contained plugin that uses hooks for prompt injection.
"""

import json
import re
from typing import Any, Dict, List
from mas.runtime.contracts.dp_contract import (
    DesignPatternContract,
    DPState,
    DPAction,
    DPPhase,
)
from ..core_plugins import TypeDPlugin


class ReactDP(TypeDPlugin, DesignPatternContract):
    """ReAct (Reasoning + Acting) Design Pattern.

    Registered as a TypeD (TRANSFORMATION-phase) plugin so it can be
    discovered via ``PluginRegistry.all_implementing('dp')`` and wired into
    HookPlane at the correct phase.
    """

    plugin_id: str = "dp:react@v1"

    def __init__(self, max_steps: int = 25):
        """
        Initialize ReAct DP.
        
        Args:
            max_steps: Maximum ReAct iterations
        """
        self.max_steps = max_steps
    
    @property
    def dp_id(self) -> str:
        return "dp:react@v1"

    def get_system_prompt_additions(self) -> str:
        # Tool-usage policy injected by DesignPatternContract.on_pre_llm_call().
        return ""

    def on_tool_error(
        self,
        state: DPState,
        tool_name: str,
        error: Exception,
        available_tools: List[str],
    ) -> DPAction:
        """ReAct-specific error recovery: log, stay in DECIDE, inject feedback.

        Mealy transition: ACTING → ERROR_RECOVERY → DECIDE.
        The runtime will append the feedback as a user message and re-call the
        LLM on the next step — the LLM sees the corrective instruction and
        retries with a valid tool name.
        """
        state.current_phase = DPPhase.ERROR_RECOVERY
        state.memory.setdefault("tool_errors", []).append(
            {"step": state.step_id, "tool": tool_name, "error": str(error)}
        )
        feedback = (
            f"ToolError: '{tool_name}' is not a valid tool ({error}). "
            f"Valid tools: {available_tools}. "
            "Respond with a tool call using one of the listed names, "
            "or respond with a final answer if no tool is needed."
        )
        state.current_phase = DPPhase.DECIDE
        return DPAction(
            action_type="internal",
            phase=DPPhase.DECIDE,
            content=feedback,
            metadata={"recovery_from": tool_name, "step": state.step_id},
        )

    def start(self, context: Dict[str, Any]) -> DPState:
        """Initialize ReAct execution."""
        return DPState(
            dp_id=self.dp_id,
            current_phase=DPPhase.DECIDE,
            step_id=0,
            memory={
                "history": [],
                "user_message": context.get("user_message", ""),
            },
            metadata={"trace_id": context.get("trace_id"), "task_id": context.get("task_id")}
        )
    
    def next_action(self, state: DPState, llm_response: str) -> DPAction:
        """
        Compute next action based on ReAct phase.

        Phase transitions:
        - DECIDE: Parse LLM response → tool call, intermediate reasoning, or final answer
        - ACT: Tool execution (handled by runtime)
        - OBSERVE: Observation recorded → back to DECIDE
        """
        if state.current_phase == DPPhase.DECIDE:
            # Parse LLM decision
            parsed = self._parse_llm_response(llm_response)

            if parsed.get("type") == "tool":
                return DPAction(
                    action_type="tool",
                    phase=DPPhase.ACT,
                    tool_name=parsed.get("tool_name"),
                    arguments=parsed.get("arguments", {}),
                    metadata={"step": state.step_id}
                )
            elif parsed.get("type") == "final":
                content = parsed.get("content", llm_response)
                return DPAction(
                    action_type="final",
                    phase=DPPhase.FINALIZE,
                    content=parsed.get("content", llm_response),
                )

        elif state.current_phase == DPPhase.OBSERVE:
            # After a tool result the LLM synthesises its findings — parse that
            # response exactly like a DECIDE step instead of forcing an extra
            # "continue reasoning" turn that wastes tokens and latency.
            parsed = self._parse_llm_response(llm_response)
            if parsed.get("type") == "tool":
                return DPAction(
                    action_type="tool",
                    phase=DPPhase.ACT,
                    tool_name=parsed.get("tool_name"),
                    arguments=parsed.get("arguments", {}),
                    metadata={"step": state.step_id},
                )
            return DPAction(
                action_type="final",
                phase=DPPhase.FINALIZE,
                content=parsed.get("content", llm_response),
            )

        # Fallback: finalize
        return DPAction(action_type="final", phase=DPPhase.FINALIZE, content=llm_response)
    
    def on_action_result(self, state: DPState, action: DPAction, result: Any) -> DPState:
        """
        Update state after action execution.
        
        Phase transitions:
        - ACT → OBSERVE: Tool result received
        - OBSERVE → DECIDE: Ready for next reasoning step
        """
        state.memory["history"].append({
            "phase": state.current_phase.value,
            "step": state.step_id,
            "action": action.tool_name if action.tool_name else "internal",
            "result": result
        })
        state.step_id += 1
        
        # Only do ONE phase transition per call
        if state.current_phase == DPPhase.ACT:
            # Tool executed → observe result
            state.current_phase = DPPhase.OBSERVE
        elif state.current_phase == DPPhase.OBSERVE:
            # Observation recorded → decide next action
            state.current_phase = DPPhase.DECIDE
        
        return state
    
    def should_continue(self, state: DPState) -> bool:
        """Check if ReAct should continue."""
        return (
            state.step_id < self.max_steps and
            state.current_phase != DPPhase.FINALIZE
        )
    
    def finalize(self, state: DPState) -> Dict[str, Any]:
        """Extract final result."""
        return {
            "dp_id": self.dp_id,
            "result": state.memory["history"][-1] if state.memory["history"] else None,
            "steps": state.step_id,
            "history": state.memory["history"],
            "terminated_phase": state.current_phase.value,
        }
    
    def _parse_llm_response(self, text: Any) -> Dict[str, Any]:
        """Parse LLM JSON response."""
        if not isinstance(text, str):
            return {"type": "final", "content": str(text)}
        
        cleaned = text.strip()
        # Remove markdown code fences
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        cleaned = cleaned.strip()
        
        # Try to find and parse first valid JSON object
        if "{" in cleaned:
            start = cleaned.find("{")
            # Find matching closing brace
            brace_count = 0
            for i in range(start, len(cleaned)):
                if cleaned[i] == "{":
                    brace_count += 1
                elif cleaned[i] == "}":
                    brace_count -= 1
                    if brace_count == 0:
                        # Found complete JSON
                        try:
                            parsed = json.loads(cleaned[start:i+1])
                            if isinstance(parsed, dict):
                                return parsed
                        except json.JSONDecodeError:
                            pass
                        break
        
        # Fallback: treat as final answer
        return {"type": "final", "content": text}
    
    def get_supported_phases(self) -> List[DPPhase]:
        return [DPPhase.DECIDE, DPPhase.ACT, DPPhase.OBSERVE, DPPhase.FINALIZE]
