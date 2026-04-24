"""Stateful ReAct Design Pattern — External / User-Developed Plugin.

⚠️  WARNING
    This is an experimental plugin that ships as an *artifact* of a MAS example,
    not as part of agent-runtime's production-tested built-in registry.
    It demonstrates the external plugin loading mechanism: any user can drop a
    DesignPatternContract subclass in their MAS artifacts folder and reference it
    via ``design_pattern.plugin_path`` in agent.yaml.

    Use at your own risk.

## Architecture

Extends ReAct with an explicit finite-state machine (FSM):
  - Agent progresses through user-defined states (e.g. QUERY → EVAL → REPORT)
  - Each state has its own prompt injected before every LLM call
  - Transitions are triggered by the LLM returning a tag: ``<TRANSITION state="X"/>``
  - If no tag is found, the current state continues (standard ReAct loop within state)
  - State history is tracked in DPState.memory for observability

## Configuration (in agent.yaml)

    design_pattern:
      type: stateful_react
      plugin_path: ../../artifacts/plugins/dp_stateful_react.py
      params:
        initial_state: query
        max_steps_per_state: 5
        states:
          - name: query
            prompt: |
              You are in QUERY state. Your goal is to generate a travel question
              and call the trip-planning tool. Once you have a response, signal
              the transition with: <TRANSITION state="eval"/>
            transitions: [eval]
          - name: eval
            prompt: |
              You are in EVAL state. Rate the quality of the previous response
              (1-10) across four dimensions: completeness, specificity, accuracy,
              usefulness. Then signal: <TRANSITION state="query"/>
            transitions: [query]
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

# These imports work because agent-runtime is installed in the active venv.
from mas.runtime.contracts.dp_contract import (
    DesignPatternContract,
    DPAction,
    DPPhase,
    DPState,
)


# --------------------------------------------------------------------------- #
# Internal helpers                                                             #
# --------------------------------------------------------------------------- #

_TRANSITION_RE = re.compile(r'<TRANSITION\s+state=["\']([^"\']+)["\']', re.IGNORECASE)
_TOOL_CALL_RE = re.compile(r'\{[^{}]*"type"\s*:\s*"tool"[^{}]*\}', re.DOTALL)
_FINAL_RE = re.compile(r'\{[^{}]*"type"\s*:\s*"final"[^{}]*\}', re.DOTALL)


def _parse_transition(text: str) -> Optional[str]:
    """Return target state if output contains a <TRANSITION state="X"/> tag."""
    m = _TRANSITION_RE.search(text)
    return m.group(1) if m else None


def _parse_tool_call(text: str) -> Optional[Dict[str, Any]]:
    """Return parsed JSON tool call dict if present, None otherwise."""
    import json
    m = _TOOL_CALL_RE.search(text)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    return None


# --------------------------------------------------------------------------- #
# Plugin implementation                                                        #
# --------------------------------------------------------------------------- #

class StatefulReactDP(DesignPatternContract):
    """
    Stateful ReAct Design Pattern Plugin.

    Combines ReAct's think-act-observe loop with an explicit FSM:
    - Each state has its own prompt and allowed transitions.
    - The LLM signals state transitions via ``<TRANSITION state="X"/>``.
    - Within a state the agent follows standard ReAct (tool calls → observations).
    - Execution terminates when ``max_total_steps`` is reached or no transition
      target is valid (guard: unknown state is silently ignored).

    This plugin is loaded externally via ``DPFactory.register_from_path`` when
    ``design_pattern.plugin_path`` is present in agent.yaml.
    """

    def __init__(
        self,
        states: List[Dict[str, Any]],
        initial_state: str,
        max_steps_per_state: int = 5,
        max_total_steps: int = 50,
    ) -> None:
        """
        Args:
            states: List of state descriptors, each with:
                    ``name`` (str), ``prompt`` (str), ``transitions`` (list[str]).
            initial_state: Name of the state to start in.
            max_steps_per_state: Max LLM/tool steps before forcing a transition.
            max_total_steps: Hard cap on total steps (guarantees termination).
        """
        self.states: Dict[str, Dict[str, Any]] = {s["name"]: s for s in states}
        self.initial_state = initial_state
        self.max_steps_per_state = max_steps_per_state
        self.max_total_steps = max_total_steps

        if initial_state not in self.states:
            raise ValueError(
                f"initial_state '{initial_state}' not found in states: {list(self.states)}"
            )

    # ------------------------------------------------------------------ #
    # DesignPatternContract — identity                                     #
    # ------------------------------------------------------------------ #

    @property
    def dp_id(self) -> str:
        return "dp:stateful_react@v1"

    # ------------------------------------------------------------------ #
    # DesignPatternContract — lifecycle                                    #
    # ------------------------------------------------------------------ #

    def start(self, context: Dict[str, Any]) -> DPState:
        """Initialize state machine in the initial_state."""
        return DPState(
            dp_id=self.dp_id,
            current_phase=DPPhase.DECIDE,
            step_id=0,
            trace_id=context.get("trace_id"),
            task_id=context.get("task_id"),
            memory={
                "current_state": self.initial_state,
                "steps_in_state": 0,
                "state_history": [],
                "observations": [],
            },
        )

    def next_action(self, state: DPState, input_data: Any) -> DPAction:
        """
        Parse LLM output and decide the next action.

        Priority:
        1. ``<TRANSITION state="X"/>`` tag → transition to target state.
        2. JSON tool call → execute tool (ReAct ACT).
        3. No structured output → treat as intermediate reasoning (continue DECIDE).
        4. Max steps in state reached → force transition to first allowed state.
        """
        text = str(input_data) if not isinstance(input_data, str) else input_data
        mem = state.memory

        # (1) Explicit transition request
        target = _parse_transition(text)
        if target and target in self.states:
            current_st = mem["current_state"]
            allowed = self.states[current_st].get("transitions", [])
            if target in allowed:
                return DPAction(
                    action_type="internal",
                    phase=DPPhase.OBSERVE,
                    content=f"transition:{current_st}→{target}",
                    metadata={"transition_to": target},
                )

        # (2) Tool call
        tool_data = _parse_tool_call(text)
        if tool_data:
            return DPAction(
                action_type="tool",
                phase=DPPhase.ACT,
                tool_name=tool_data.get("tool_name"),
                arguments=tool_data.get("arguments", {}),
            )

        # (3) Max steps in state → force transition
        if mem["steps_in_state"] >= self.max_steps_per_state:
            current_st = mem["current_state"]
            allowed = self.states[current_st].get("transitions", [])
            if allowed:
                forced_target = allowed[0]
                return DPAction(
                    action_type="internal",
                    phase=DPPhase.OBSERVE,
                    content=f"forced_transition:{current_st}→{forced_target}",
                    metadata={"transition_to": forced_target, "forced": True},
                )
            # No transitions defined → finalize
            return DPAction(action_type="final", phase=DPPhase.FINALIZE, content=text)

        # (4) Intermediate reasoning — stay in DECIDE
        return DPAction(action_type="internal", phase=DPPhase.DECIDE, content=text)

    def on_action_result(self, state: DPState, action: DPAction, result: Any) -> DPState:
        """Update memory after an action completes."""
        mem = state.memory
        state.step_id += 1
        mem["steps_in_state"] += 1

        if action.action_type == "tool":
            mem["observations"].append({"tool": action.tool_name, "result": result})
            state.current_phase = DPPhase.DECIDE

        elif action.action_type == "internal" and "transition_to" in action.metadata:
            target = action.metadata["transition_to"]
            mem["state_history"].append(mem["current_state"])
            mem["current_state"] = target
            mem["steps_in_state"] = 0
            state.current_phase = DPPhase.DECIDE

        return state

    def should_continue(self, state: DPState) -> bool:
        return (
            state.step_id < self.max_total_steps
            and state.current_phase != DPPhase.FINALIZE
        )

    def finalize(self, state: DPState) -> Dict[str, Any]:
        return {
            "dp_id": self.dp_id,
            "total_steps": state.step_id,
            "final_state": state.memory.get("current_state"),
            "state_history": state.memory.get("state_history", []),
            "observations": state.memory.get("observations", []),
        }

    # ------------------------------------------------------------------ #
    # BasePlugin hook — prompt injection                                  #
    # ------------------------------------------------------------------ #

    def on_pre_llm_call(self, data: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """Inject the current-state-specific prompt before every LLM call."""
        messages = data.get("messages", [])
        if not messages:
            return data

        # Retrieve current state name from kwargs context if available
        dp_state: Optional[DPState] = kwargs.get("dp_state")
        current_state_name = (
            dp_state.memory.get("current_state", self.initial_state)
            if dp_state
            else self.initial_state
        )

        state_cfg = self.states.get(current_state_name, {})
        state_prompt = state_cfg.get("prompt", "")
        if not state_prompt:
            return data

        injection = (
            f"\n\n=== STATEFUL REACT — STATE: {current_state_name.upper()} ===\n"
            f"{state_prompt}\n"
            f"Signal state transitions with: <TRANSITION state=\"target_state\"/>\n"
            f"===\n"
        )

        for msg in messages:
            if msg.get("role") == "system":
                msg["content"] = msg.get("content", "") + injection
                break

        return data
