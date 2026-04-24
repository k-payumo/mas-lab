"""Tree-of-Thoughts (ToT) Design Pattern Plugin.

This pattern explores multiple reasoning paths via search.
Self-contained plugin that uses hooks for prompt injection.
"""

import json
from typing import Any, Dict, List
from mas.runtime.contracts.dp_contract import (
    DesignPatternContract,
    DPState,
    DPAction,
    DPPhase
)
from ..core_plugins import TypeDPlugin


class TreeOfThoughtsDP(TypeDPlugin, DesignPatternContract):
    """Tree-of-Thoughts (ToT) Design Pattern.

    Registered as a TypeD (TRANSFORMATION-phase) plugin.
    """

    plugin_id: str = "dp:tree_of_thoughts@v1"

    def __init__(self, depth: int = 3, breadth: int = 3, eval_threshold: float = 0.7):
        """
        Initialize ToT DP.
        
        Args:
            depth: Maximum search depth
            breadth: Number of thoughts per level
            eval_threshold: Score threshold for expansion
        """
        self.depth = depth
        self.breadth = breadth
        self.eval_threshold = eval_threshold
    
    @property
    def dp_id(self) -> str:
        return "dp:tot@v1"
    
    def get_system_prompt_additions(self) -> str:
        # DP instructions injected by _get_dp_instructions via the base on_pre_llm_call.
        return ""

    def _get_dp_instructions(self, available_tools: list) -> str:  # type: ignore[override]
        """Tree-of-Thoughts protocol appended after the common tool-usage policy."""
        return (
            "\n=== TREE-OF-THOUGHTS PROTOCOL ===\n\n"
            "Generate multiple reasoning paths and evaluate them.\n\n"
            "**Generate thoughts** with JSON:\n"
            '```json\n'
            '{\n'
            '  "thoughts": [\n'
            '    {"content": "reasoning path 1", "score": 0.8},\n'
            '    {"content": "reasoning path 2", "score": 0.6}\n'
            '  ]\n'
            '}\n'
            '```\n\n'
            + ('**When a thought requires a tool**, call it via the tool API.\n\n'
               if available_tools else '')
            + '**Mark solution** when found:\n'
            '```json\n'
            '{"is_solution": true, "content": "Final answer"}\n'
            '```\n\n'
            "Explore promising paths, backtrack from dead ends.\n"
        )
    
    def start(self, context: Dict[str, Any]) -> DPState:
        """Initialize Tree-of-Thoughts search."""
        return DPState(
            dp_id=self.dp_id,
            current_phase=DPPhase.PLAN,
            step_id=0,
            memory={
                "problem": context.get("user_message", ""),
                "search_tree": [],  # Stack of thought nodes
                "best_path": None,
                "current_depth": 0,
            },
            metadata={"trace_id": context.get("trace_id"), "task_id": context.get("task_id")}
        )
    
    def next_action(self, state: DPState, llm_response: str) -> DPAction:
        """
        Compute next action based on ToT phase.
        
        Phase transitions:
        - PLAN: Generate k thought candidates
        - EVALUATE: Score thoughts
        - EXPAND: Explore best thought
        - BACKTRACK: Pop from search tree
        """
        if state.current_phase == DPPhase.PLAN:
            # Generate thought candidates
            return DPAction(
                action_type="internal",
                phase=DPPhase.EVALUATE,
                content=f"Generate {self.breadth} thoughts at depth {state.memory['current_depth']}",
                metadata={
                    "prompt_type": "generate_thoughts",
                    "k": self.breadth,
                    "depth": state.memory["current_depth"]
                }
            )
        
        elif state.current_phase == DPPhase.EVALUATE:
            # Parse thought scores
            thoughts = self._parse_thoughts(llm_response)
            state.memory["current_thoughts"] = thoughts
            
            # Find best thought
            if thoughts:
                best_thought = max(thoughts, key=lambda t: t.get("score", 0.0))
                if best_thought.get("score", 0.0) >= self.eval_threshold:
                    return DPAction(
                        action_type="internal",
                        phase=DPPhase.EXPAND,
                        content=f"Expanding: {best_thought.get('content', '')}",
                        metadata={"thought": best_thought}
                    )
            
            # No good thoughts → backtrack
            return DPAction(
                action_type="internal",
                phase=DPPhase.BACKTRACK,
                content="No promising thoughts, backtracking"
            )
        
        elif state.current_phase == DPPhase.EXPAND:
            # Solution check
            if state.memory.get("solution_found"):
                return DPAction(
                    action_type="final",
                    phase=DPPhase.FINALIZE,
                    content=f"Solution found: {state.memory.get('best_path')}"
                )
            
            # Continue search
            return DPAction(
                action_type="internal",
                phase=DPPhase.PLAN,
                content="Continue exploring"
            )
        
        elif state.current_phase == DPPhase.BACKTRACK:
            # Check if tree exhausted
            if not state.memory["search_tree"]:
                return DPAction(
                    action_type="final",
                    phase=DPPhase.FINALIZE,
                    content="Search tree exhausted"
                )
            
            # Pop and retry
            return DPAction(
                action_type="internal",
                phase=DPPhase.PLAN,
                content="Backtracked, trying alternative path"
            )
        
        # Fallback
        return DPAction(action_type="final", phase=DPPhase.FINALIZE, content=llm_response)
    
    def on_action_result(self, state: DPState, action: DPAction, result: Any) -> DPState:
        """
        Update state after action.
        
        Phase transitions:
        - EVALUATE → EXPAND (good score) or BACKTRACK (bad score)
        - EXPAND → PLAN (continue search)
        - BACKTRACK → PLAN (retry with popped state)
        """
        state.step_id += 1
        
        if state.current_phase == DPPhase.EXPAND:
            # Add to search tree
            state.memory["search_tree"].append(result)
            state.memory["current_depth"] += 1
            
            # Check for solution
            if self._is_solution(result):
                state.memory["solution_found"] = True
                state.memory["best_path"] = list(state.memory["search_tree"])
                state.current_phase = DPPhase.FINALIZE
            elif state.memory["current_depth"] >= self.depth:
                # Max depth reached → backtrack
                state.current_phase = DPPhase.BACKTRACK
            else:
                # Continue expanding
                state.current_phase = DPPhase.PLAN
        
        elif state.current_phase == DPPhase.BACKTRACK:
            # Pop from tree
            if state.memory["search_tree"]:
                state.memory["search_tree"].pop()
                state.memory["current_depth"] -= 1
            
            # Retry or terminate
            if state.memory["search_tree"]:
                state.current_phase = DPPhase.PLAN
            else:
                state.current_phase = DPPhase.FINALIZE
        
        return state
    
    def should_continue(self, state: DPState) -> bool:
        """Check if ToT should continue."""
        return (
            state.current_phase != DPPhase.FINALIZE and
            state.step_id < 50 and
            not state.memory.get("solution_found", False)
        )
    
    def finalize(self, state: DPState) -> Dict[str, Any]:
        """Extract final result."""
        return {
            "dp_id": self.dp_id,
            "problem": state.memory["problem"],
            "best_path": state.memory.get("best_path"),
            "search_tree_size": len(state.memory["search_tree"]),
            "steps": state.step_id,
            "solution_found": state.memory.get("solution_found", False),
        }
    
    def _parse_thoughts(self, text: Any) -> List[Dict[str, Any]]:
        """Parse thoughts with scores from LLM."""
        if not isinstance(text, str):
            return []
        
        try:
            parsed = json.loads(text.strip())
            if isinstance(parsed, list):
                return parsed
            if isinstance(parsed, dict) and "thoughts" in parsed:
                return parsed["thoughts"]
        except json.JSONDecodeError:
            pass
        
        # Fallback: dummy thoughts
        return [
            {"content": text[:50], "score": 0.5},
        ]
    
    def _is_solution(self, result: Any) -> bool:
        """Check if result is a valid solution."""
        if isinstance(result, dict):
            return result.get("is_solution", False) or result.get("score", 0.0) >= 0.9
        return False
    
    def get_supported_phases(self) -> List[DPPhase]:
        return [DPPhase.PLAN, DPPhase.EVALUATE, DPPhase.EXPAND, DPPhase.BACKTRACK, DPPhase.FINALIZE]
