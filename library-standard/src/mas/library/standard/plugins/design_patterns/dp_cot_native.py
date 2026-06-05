"""
Chain of Thought (CoT) Design Pattern Plugin.

This pattern breaks reasoning into sequential steps before taking action.
Injects CoT protocol instructions as a SYSTEM_PATTERN context part via
``collect_context()`` (ContextContract) rather than mutating messages[]
directly via ``on_pre_llm_call``.
"""

import json
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.context_contract import ContextContract, ContextPart, ContextPlacement
from mas.runtime.contracts.dp_contract import DPAction, DPContract, DPPhase, DPState

logger = logging.getLogger(__name__)


class CoTNativeDP(DPContract, ContextContract):
    """
    Chain of Thought (CoT) pattern.

    Uses contracts:
    - collect_context(): Contribute CoT protocol instructions via SYSTEM_PATTERN
      placement (no direct messages[] mutation needed)
    - next_action: Parse structured responses and manage phase transitions

    Phases:
    1. PLAN: Generate a step-by-step plan
    2. DECIDE: Execute reasoning for the current step
    3. ACT: Execute tool or provide final answer
    """
    
    def __init__(self, max_steps: int = 5):
        DPContract.__init__(self)
        ContextContract.__init__(self)
        self.max_steps = max_steps

    @property
    def dp_id(self) -> str:
        return "dp:cot:native"

    # ------------------------------------------------------------------
    # ContextContract: inject CoT instructions as SYSTEM_PATTERN part
    # ------------------------------------------------------------------

    def collect_context(
        self,
        request: Optional[Any] = None,
    ) -> List[ContextPart]:
        """Return CoT protocol instructions as a SYSTEM_PATTERN context part.

        The assembler injects this into the system message in the SYSTEM_PATTERN
        band (priority 10-19), before tools and memory sections.
        """
        return [
            ContextPart(
                content=self.get_system_prompt_additions(),
                placement=ContextPlacement.SYSTEM_PATTERN,
                source="dp:cot:native",
                section_id="dp/cot/protocol",
                priority=10,
                pinned=True,
                provenance={
                    "mechanism": "design_pattern_injection",
                    "trigger": "dp_registered",
                    "actor": "dp:cot:native",
                    "source_type": "design_pattern",
                },
            )
        ]
    
    def get_system_prompt_additions(self) -> str:
        """Inject Chain of Thought instructions into system prompt."""
        return """
=== CHAIN OF THOUGHT REASONING PROTOCOL ===

You MUST follow this structured reasoning format:

Step 1 - PLANNING PHASE:
Respond with a JSON plan breaking the task into reasoning steps:
{
  "type": "plan",
  "plan": ["step 1 description", "step 2 description", "step 3 description"]
}

Step 2+ - REASONING PHASE:
For each step in your plan, provide reasoning:
{
  "type": "next_step",
  "content": "Your reasoning for this specific step"
}

If you need to use a tool:
{
  "type": "tool",
  "tool_name": "tool_to_use",
  "arguments": {"param": "value"}
}

FINAL STEP:
Once all steps are complete, provide your final answer:
{
  "type": "final",
  "content": "Your complete answer synthesizing all reasoning steps"
}

CRITICAL: Always respond with valid JSON in one of these formats. No markdown, no other text.
"""

        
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
            if not plan_steps:
                logger.debug("Plan missing in response data: %s", response_data)
                # LLM responded in prose (no JSON plan) — preserve the actual response
                prose = response_data.get("content", llm_response)
                return DPAction(action_type="final", phase=DPPhase.FINALIZE, content=prose)
            
            state.memory["steps"] = plan_steps
            state.memory["current_step_index"] = 0
            state.current_phase = DPPhase.DECIDE
            
            # Internal action to prompt for first step reasoning
            return DPAction(
                action_type="internal", 
                phase=DPPhase.DECIDE, 
                content=f"Plan generated. Proceeding to step 1: {plan_steps[0]}"
            )

        elif state.current_phase == DPPhase.DECIDE:
            # Reasoning phase for current step
            current_idx = state.memory["current_step_index"]
            steps = state.memory["steps"]
            
            # Check if we need to call a tool or if reasoning is done
            if response_data.get("action") == "tool":
                return DPAction(
                    action_type="tool",
                    phase=DPPhase.ACT,
                    tool_name=response_data.get("tool_name"),
                    arguments=response_data.get("arguments")
                )
            elif response_data.get("action") == "next_step":
                # Move to next step
                next_idx = current_idx + 1
                if next_idx >= len(steps):
                    # All steps complete - move to EVALUATE phase to formulate final answer
                    state.current_phase = DPPhase.EVALUATE
                    return DPAction(
                        action_type="internal",
                        phase=DPPhase.EVALUATE,
                        content="All steps completed. Formulating final answer based on results."
                    )
                else:
                    state.memory["current_step_index"] = next_idx
                    return DPAction(
                        action_type="internal",
                        phase=DPPhase.DECIDE,
                        content=f"Step {current_idx+1} complete. Proceeding to step {next_idx+1}: {steps[next_idx]}"
                    )
            elif response_data.get("action") == "final":
                 # LLM provided final answer
                 return DPAction(
                    action_type="final",
                    phase=DPPhase.FINALIZE,
                    content=response_data.get("content", llm_response)
                )
            else:
                 # Unexpected format - return as is
                 return DPAction(
                    action_type="final",
                    phase=DPPhase.FINALIZE,
                    content=response_data.get("content", llm_response)
                )
        
        elif state.current_phase == DPPhase.EVALUATE:
            # Final answer formulation based on tool results
            if response_data.get("action") == "final":
                return DPAction(
                    action_type="final",
                    phase=DPPhase.FINALIZE,
                    content=response_data.get("content", llm_response)
                )
            else:
                # Fallback if LLM doesn't follow format
                return DPAction(
                    action_type="final",
                    phase=DPPhase.FINALIZE,
                    content=llm_response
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
        """Helper to parse LLM output. In real implementation, this is robust."""
        # Mock implementation
        if "{" in text and "}" in text:
            try:
                start = text.find("{")
                end = text.rfind("}") + 1
                return json.loads(text[start:end])
            except (json.JSONDecodeError, ValueError):
                pass
        return {"content": text}
