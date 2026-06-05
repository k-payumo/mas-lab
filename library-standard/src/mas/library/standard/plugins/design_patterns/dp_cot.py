"""Chain of Thought (CoT) Design Pattern Plugin.

This pattern breaks reasoning into sequential steps before taking action.
Fully self-contained plugin that uses hooks for prompt injection.
"""

import json
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.dp_contract import DPAction, DPContract, DPPhase, DPState

from ..core_plugins import TypeDPlugin

logger = logging.getLogger(__name__)

class ChainOfThoughtDP(TypeDPlugin, DPContract):
    """Chain of Thought (CoT) pattern.

    Registered as a TypeD (TRANSFORMATION-phase) plugin.
    """

    plugin_id: str = "dp:cot@v1"

    def __init__(self, max_steps: int = 5):
        self.max_steps = max_steps
        
    @property
    def dp_id(self) -> str:
        return "dp:cot@v1"
    
    def _get_dp_instructions(self, available_tools: list) -> str:  # type: ignore[override]
        """CoT protocol appended after the common tool-usage policy."""
        cot_instructions = """
=== CHAIN OF THOUGHT REASONING PROTOCOL ==="""
        cot_instructions += """

You will solve problems using a structured, step-by-step approach."""

        # The original protocol block that follows (unchanged) — we rebuild it
        # in full so the insertion is unambiguous.
        cot_instructions += """

**PHASE 1 - PLANNING (First response only)**
Create a step-by-step plan. Respond with:
```json
{
  "type": "plan",
  "plan": ["Step 1: description", "Step 2: description", "Step 3: description"]
}
```

**PHASE 2 - EXECUTION (For each step)**
After the plan, you will be prompted to execute each step one at a time.

When you see "Internal Step: Plan generated. Proceeding to step N: [description]", you must:

1. If you need to use a tool to complete this step:
```json
{
  "type": "tool",
  "tool_name": "tool_name",
  "arguments": {"param": "value"}
}
```

2. If the step is complete and you're ready to move to the next step:
```json
{
  "type": "next_step",
  "content": "Brief summary of what was accomplished in this step"
}
```

3. If ALL steps are complete and you have the final answer:
```json
{
  "type": "final",
  "content": "Your complete final answer"
}
```

**CRITICAL RULES:**
- NEVER generate a new plan after the first one
- When prompted with "Internal Step" or "Proceeding to step", EXECUTE that step (use tool or move forward)
- DO NOT respond with type="plan" after the initial planning phase
- Use tools when you need external information or computation
- Use next_step when current step is done and you're ready for the next one
- Use final only when ALL steps are complete

EXECUTE THE CURRENT STEP. DO NOT PLAN AGAIN.
"""

        return cot_instructions

        
    def start(self, input_context: Dict[str, Any]) -> DPState:
        """Initialize CoT state."""
        return DPState(
            dp_id=self.dp_id,
            current_phase=DPPhase.PLAN,
            step_id=0,
            memory={
                "steps": [],
                "current_step_index": 0,
                "history": []
            },
            metadata={"input": input_context.get("user_message", "")}
        )

    def next_action(self, state: DPState, llm_response: str) -> DPAction:
        """Determine next action based on current phase and LLM response."""
        
        # Simple parsing logic (in production, use robust JSON/XML parsing)
        try:
            # Assume LLM returns JSON-like structure or we parse it
            # For simplicity in this example, we assume we get structured content via prompt engineering
            # In a real implementation, we'd have robust parsing here
            response_data = self._parse_response(llm_response)
            logger.debug("Parsed response: %s", response_data)
            logger.debug("Current phase: %s", state.current_phase)
        except Exception as e:
            # Fallback if parsing fails
            logger.debug("Error parsing response: %s", e)
            logger.debug("LLM Response: %s", llm_response)
            return DPAction(
                action_type="final", 
                phase=DPPhase.FINALIZE, 
                content=f"Error parsing response: {llm_response}"
            )

        if state.current_phase == DPPhase.PLAN:
            # Initial phase: We expect a plan
            plan_steps = response_data.get("plan", [])
            logger.debug("Extracted plan steps: %s", plan_steps)
            if not plan_steps:
                logger.debug("Plan missing in response data: %s", response_data)
                # LLM responded in prose (no JSON plan) — preserve the actual response
                prose = response_data.get("content", llm_response)
                return DPAction(action_type="final", phase=DPPhase.FINALIZE, content=prose)
            
            state.memory["steps"] = plan_steps
            state.memory["current_step_index"] = 0
            state.current_phase = DPPhase.DECIDE
            
            # Internal action to prompt for first step reasoning
            action = DPAction(
                action_type="internal", 
                phase=DPPhase.DECIDE, 
                content=f"Plan generated. Proceeding to step 1: {plan_steps[0]}"
            )
            logger.debug("Returning action: type=%s, content=%s", action.action_type, action.content)
            return action

        elif state.current_phase == DPPhase.DECIDE:
            # Reasoning phase for current step
            current_idx = state.memory["current_step_index"]
            steps = state.memory["steps"]
            
            response_type = response_data.get("type", "")
            
            # If LLM sends another plan, ignore it and treat as reasoning
            if response_type == "plan":
                logger.debug("LLM generated plan again in DECIDE phase - treating as reasoning content")
                response_type = "next_step"
                response_data["content"] = f"Continuing with step {current_idx + 1}: {steps[current_idx]}"
            
            # Check if we need to call a tool or if reasoning is done
            if response_type == "tool":
                return DPAction(
                    action_type="tool",
                    phase=DPPhase.ACT,
                    tool_name=response_data.get("tool_name"),
                    arguments=response_data.get("arguments")
                )
            elif response_type == "next_step":
                # Move to next step
                next_idx = current_idx + 1
                if next_idx >= len(steps):
                    return DPAction(
                        action_type="final",
                        phase=DPPhase.FINALIZE,
                        content=response_data.get("content", "Task completed.")
                    )
                else:
                    state.memory["current_step_index"] = next_idx
                    return DPAction(
                        action_type="internal",
                        phase=DPPhase.DECIDE,
                        content=f"Step {current_idx+1} complete. Proceeding to step {next_idx+1}: {steps[next_idx]}"
                    )
            elif response_type == "final":
                 # Final answer
                 return DPAction(
                    action_type="final",
                    phase=DPPhase.FINALIZE,
                    content=response_data.get("content", llm_response)
                )
            else:
                 # Unknown type - assume final answer
                 return DPAction(
                    action_type="final",
                    phase=DPPhase.FINALIZE,
                    content=response_data.get("content", llm_response)
                )

        # Default fallback
        return DPAction(action_type="final", phase=DPPhase.FINALIZE, content=llm_response)

    def on_action_result(self, state: DPState, action: DPAction, result: Any) -> DPState:
        """Update state after tool execution."""
        if action.phase == DPPhase.ACT:
            # Return to reasoning after tool execution
            state.current_phase = DPPhase.DECIDE
            state.memory["history"].append({
                "action": action.tool_name,
                "result": result
            })
            state.step_id += 1
        return state

    def should_continue(self, state: DPState) -> bool:
        return state.current_phase != DPPhase.FINALIZE and state.step_id < self.max_steps

    def finalize(self, state: DPState) -> Dict[str, Any]:
        """Extract final result."""
        return {
            "dp_id": self.dp_id,
            "result": state.memory.get("history", [])[-1] if state.memory.get("history") else None,
            "steps": state.step_id,
            "history": state.memory.get("history", []),
            "terminated_phase": state.current_phase.value,
        }

    def _parse_response(self, text: str) -> Dict[str, Any]:
        """Helper to parse LLM output. Handles markdown code fences and extracts first valid JSON."""
        # Strip markdown code fences if present
        text = text.strip()
        if text.startswith("```json"):
            text = text[7:]
        elif text.startswith("```"):
            text = text[3:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()
        
        # Try to find and parse first valid JSON object
        if "{" in text:
            start = text.find("{")
            # Find matching closing brace
            brace_count = 0
            for i in range(start, len(text)):
                if text[i] == "{":
                    brace_count += 1
                elif text[i] == "}":
                    brace_count -= 1
                    if brace_count == 0:
                        # Found complete JSON
                        try:
                            return json.loads(text[start:i+1])
                        except json.JSONDecodeError:
                            pass
                        break
        
        # Fallback: return text as content
        return {"content": text}
